"""Publish a LinkedIn post (text or image) through the LinkedIn REST API.

Safety:
- Dry run by default: nothing is sent to LinkedIn unless ``--publish`` is passed.
- When ``--post-id`` is used, only rows with status ``'approved'`` are published.
- ``mark_post_published()`` runs only after the Posts API returns HTTP 201.

Environment variables are loaded by :mod:`db` from ``HERMES_ENV_FILE`` when
set, otherwise ``%LOCALAPPDATA%\\hermes\\.env``.

Usage:
    .\\.venv\\Scripts\\python.exe .\\post_to_linkedin.py --post-id 1
    .\\.venv\\Scripts\\python.exe .\\post_to_linkedin.py --post-id 1 --publish
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any

import requests

from db import ENV_FILE, LinkedInPost, get_post, mark_post_published
from workflow import ensure_footer, get_draft_image_path

LINKEDIN_API_BASE = "https://api.linkedin.com/rest"
LINKEDIN_POSTS_URL = f"{LINKEDIN_API_BASE}/posts"
LINKEDIN_IMAGES_URL = f"{LINKEDIN_API_BASE}/images?action=initializeUpload"
DEFAULT_LINKEDIN_API_VERSION = "202601"
MAX_COMMENTARY_LENGTH = 3000
REQUEST_TIMEOUT_SECONDS = 30
PUBLISHABLE_STATUS = "approved"


def _required_env(name: str) -> str:
    """Return a required environment variable without ever logging its value."""
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"{name} is not set. Add it to {ENV_FILE} or export it.")
    return value


def get_author_urn() -> str:
    """Return the validated personal author URN (``urn:li:person:<sub>``)."""
    urn = _required_env("LINKEDIN_AUTHOR_URN")
    prefix = "urn:li:person:"
    if not urn.startswith(prefix) or not urn[len(prefix) :]:
        raise RuntimeError("LINKEDIN_AUTHOR_URN must look like urn:li:person:<sub>.")
    return urn


def _api_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "LinkedIn-Version": os.environ.get(
            "LINKEDIN_API_VERSION", DEFAULT_LINKEDIN_API_VERSION
        ),
        "X-Restli-Protocol-Version": "2.0.0",
    }


def _response_detail(response: requests.Response) -> str:
    return response.text.strip()[:500] or "(empty response body)"


def resolve_post(post_id: int | None) -> LinkedInPost | None:
    """Load the DB row for ``post_id`` (or None when no id was given)."""
    if post_id is None:
        return None
    post = get_post(post_id)
    if post is None:
        raise RuntimeError(f"No linkedin_posts row with id {post_id}.")
    return post


def resolve_topic(post: LinkedInPost | None, topic: str | None) -> str:
    if topic:
        return topic
    if post is not None:
        return post.topic
    return "(no topic)"


def resolve_commentary(post: LinkedInPost | None, text: str | None) -> str:
    """Pick the post text, enforce the footer, and check LinkedIn's limit."""
    if text is not None:
        commentary = text
    elif post is not None:
        commentary = post.draft_text
    else:
        raise RuntimeError(
            "Provide --text or --post-id so there is something to publish."
        )

    commentary = ensure_footer(commentary)
    if len(commentary) > MAX_COMMENTARY_LENGTH:
        raise RuntimeError(
            f"Post text is {len(commentary)} characters after the footer; "
            f"LinkedIn allows at most {MAX_COMMENTARY_LENGTH}."
        )
    return commentary


def resolve_image(
    post_id: int | None,
    image: str | None,
    no_image: bool,
) -> Path | None:
    """Resolve the image to attach, if any."""
    if no_image:
        return None
    if image:
        path = Path(image).expanduser()
        if path.suffix.lower() != ".png":
            raise RuntimeError("--image must point to a .png file.")
        if not path.is_file():
            raise RuntimeError(f"Image not found: {path}")
        return path
    if post_id is not None:
        default = get_draft_image_path(post_id)
        if default.is_file():
            return default
    return None


def validate_publishable(post: LinkedInPost | None) -> None:
    """Refuse to publish a row that is not approved (or is already published)."""
    if post is None:
        return
    if post.status == "published":
        raise RuntimeError(f"Post {post.id} is already published.")
    if post.status != PUBLISHABLE_STATUS:
        raise RuntimeError(
            f"Post {post.id} has status {post.status!r}; "
            "only 'approved' posts can be published."
        )


def build_post_payload(
    commentary: str,
    author_urn: str,
    image_urn: str | None = None,
) -> dict[str, Any]:
    """Build the Posts API request body (with media content when an image exists)."""
    payload: dict[str, Any] = {
        "author": author_urn,
        "commentary": commentary,
        "visibility": "PUBLIC",
        "distribution": {
            "feedDistribution": "MAIN_FEED",
            "targetEntities": [],
            "thirdPartyDistributionChannels": [],
        },
        "lifecycleState": "PUBLISHED",
        "isReshareDisabledByAuthor": False,
    }
    if image_urn:
        payload["content"] = {"media": {"id": image_urn}}
    return payload


def initialize_image_upload(
    author_urn: str,
    token: str,
    *,
    session: requests.Session,
) -> tuple[str, str]:
    """Return ``(upload_url, image_urn)`` from the initializeUpload endpoint."""
    response = session.post(
        LINKEDIN_IMAGES_URL,
        headers=_api_headers(token),
        json={"initializeUploadRequest": {"owner": author_urn}},
        timeout=REQUEST_TIMEOUT_SECONDS,
    )
    if response.status_code not in (200, 201):
        raise RuntimeError(
            f"LinkedIn image initializeUpload failed with HTTP "
            f"{response.status_code}: {_response_detail(response)}"
        )
    try:
        value = response.json()["value"]
        upload_url = value["uploadUrl"]
        image_urn = value["image"]
    except (KeyError, TypeError, ValueError) as exc:
        raise RuntimeError(
            "LinkedIn image initializeUpload returned an unexpected payload."
        ) from exc
    return str(upload_url), str(image_urn)


def upload_image(
    upload_url: str,
    image_path: Path,
    *,
    session: requests.Session,
) -> None:
    """PUT the binary PNG to the signed upload URL."""
    response = session.put(
        upload_url,
        data=image_path.read_bytes(),
        headers={"Content-Type": "image/png"},
        timeout=REQUEST_TIMEOUT_SECONDS,
    )
    if response.status_code not in (200, 201):
        raise RuntimeError(
            f"LinkedIn image upload failed with HTTP {response.status_code}: "
            f"{_response_detail(response)}"
        )


def publish_post(
    payload: dict[str, Any],
    token: str,
    *,
    session: requests.Session,
) -> str:
    """Create the post and return its URN; only HTTP 201 is accepted."""
    response = session.post(
        LINKEDIN_POSTS_URL,
        headers=_api_headers(token),
        json=payload,
        timeout=REQUEST_TIMEOUT_SECONDS,
    )
    if response.status_code != 201:
        raise RuntimeError(
            f"LinkedIn publish failed with HTTP {response.status_code}: "
            f"{_response_detail(response)}"
        )
    return response.headers.get("x-restli-id", "")


def _print_plan(
    post: LinkedInPost | None,
    topic: str,
    commentary: str,
    image_path: Path | None,
) -> None:
    print(f"Post id  : {post.id if post else '(none - not stored in DB)'}")
    print(f"Topic    : {topic}")
    print(f"Status   : {post.status if post else '(no DB row)'}")
    print(f"Image    : {image_path if image_path else '(none - text only)'}")
    print(f"Length   : {len(commentary)} characters")
    print("Commentary:")
    print(commentary)


def _credential_status() -> str:
    """Report whether credentials are present, never their values."""
    token = "set" if os.environ.get("LINKEDIN_ACCESS_TOKEN") else "MISSING"
    urn = "set" if os.environ.get("LINKEDIN_AUTHOR_URN") else "MISSING"
    return f"LINKEDIN_ACCESS_TOKEN={token}, LINKEDIN_AUTHOR_URN={urn}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Publish a LinkedIn post (dry run by default)."
    )
    parser.add_argument("--post-id", type=int, help="linkedin_posts row id")
    parser.add_argument("--topic", help="topic label (defaults to the row's topic)")
    parser.add_argument("--text", help="post text (overrides the row's draft_text)")
    image_group = parser.add_mutually_exclusive_group()
    image_group.add_argument("--image", help="path to a .png image to attach")
    image_group.add_argument(
        "--no-image", action="store_true", help="force a text-only post"
    )
    parser.add_argument(
        "--publish",
        action="store_true",
        help="actually send to LinkedIn; without this flag it is a dry run",
    )
    args = parser.parse_args(argv)

    try:
        post = resolve_post(args.post_id)
        commentary = resolve_commentary(post, args.text)
        topic = resolve_topic(post, args.topic)
        image_path = resolve_image(args.post_id, args.image, args.no_image)

        if not args.publish:
            print("DRY RUN - nothing was sent to LinkedIn.")
            print("Re-run with --publish to publish for real.\n")
            _print_plan(post, topic, commentary, image_path)
            print(f"\nCredentials: {_credential_status()}")
            if post is not None and post.status != PUBLISHABLE_STATUS:
                print(
                    f"Warning: post {post.id} has status {post.status!r}; "
                    "--publish would refuse it."
                )
            return 0

        validate_publishable(post)
        token = _required_env("LINKEDIN_ACCESS_TOKEN")
        author_urn = get_author_urn()
        session = requests.Session()

        image_urn: str | None = None
        if image_path is not None:
            upload_url, image_urn = initialize_image_upload(
                author_urn, token, session=session
            )
            upload_image(upload_url, image_path, session=session)

        payload = build_post_payload(commentary, author_urn, image_urn)
        post_urn = publish_post(payload, token, session=session)

        if post is not None:
            try:
                updated = mark_post_published(post.id)
            except Exception as exc:
                raise RuntimeError(
                    f"LinkedIn post {post_urn or '(unknown URN)'} was published, "
                    f"but updating the database failed: {exc}"
                ) from exc
            if not updated:
                raise RuntimeError(
                    f"LinkedIn post {post_urn or '(unknown URN)'} was published, "
                    f"but row {post.id} was not found to update."
                )

        print(f"Published: {post_urn or '(URN not returned)'}")
        return 0
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
