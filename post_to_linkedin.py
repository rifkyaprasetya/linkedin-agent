"""Publish a LinkedIn post (text or image) through the LinkedIn REST API.

Safety:
- Dry run by default: nothing is sent to LinkedIn unless ``--publish`` is passed.
- Publishing lock: ``--publish`` refuses to run unless the env file sets
  ``LINKEDIN_PUBLISHING_ENABLED=true``. Only the user sets it; it keeps a trial
  week safe whatever an agent runs. ``--check-auth`` and dry runs still work.
- With ``--post-id`` only rows with status ``'approved'`` are published, and
  only with their saved text (``--text`` cannot override an approved draft).
- The token is verified before anything is uploaded.
- A local publish record (``drafts/draft_<id>.published.json``) is written the
  moment LinkedIn returns HTTP 201. While it exists the post is never sent
  again, even if the database update failed; ``--sync-db`` repairs the row.
- ``mark_post_published()`` runs only after the Posts API returns HTTP 201.

Environment variables are loaded by :mod:`config` from ``HERMES_ENV_FILE`` when
set, otherwise ``%LOCALAPPDATA%\\hermes\\.env``. Optional:
``LINKEDIN_API_VERSION`` (``YYYYMM``) overrides the default API version.

Usage:
    .\\.venv\\Scripts\\python.exe .\\post_to_linkedin.py --post-id 1
    .\\.venv\\Scripts\\python.exe .\\post_to_linkedin.py --post-id 1 --publish --json
    .\\.venv\\Scripts\\python.exe .\\post_to_linkedin.py --check-auth
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests

import draft_files
from config import ENV_FILE, load_env
from db import LinkedInPost, get_post, mark_post_published
from draft_quality import check_draft, ensure_footer

load_env()  # LINKEDIN_* variables come from the Hermes env file

LINKEDIN_API_BASE = "https://api.linkedin.com/rest"
LINKEDIN_POSTS_URL = f"{LINKEDIN_API_BASE}/posts"
LINKEDIN_IMAGES_URL = f"{LINKEDIN_API_BASE}/images"
LINKEDIN_IMAGE_INIT_URL = f"{LINKEDIN_IMAGES_URL}?action=initializeUpload"
LINKEDIN_USERINFO_URL = "https://api.linkedin.com/v2/userinfo"
LINKEDIN_FEED_URL = "https://www.linkedin.com/feed/update/"
DEFAULT_LINKEDIN_API_VERSION = "202601"
MAX_COMMENTARY_LENGTH = 3000
REQUEST_TIMEOUT_SECONDS = 30
PUBLISHABLE_STATUS = "approved"
PUBLISHING_SWITCH = "LINKEDIN_PUBLISHING_ENABLED"

# Retries for transient LinkedIn errors. Creating the post is retried only on
# 429 (the request was not processed), never on 5xx, to avoid duplicate posts.
RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
CREATE_RETRY_STATUSES = frozenset({429})
MAX_ATTEMPTS = 4
BACKOFF_SECONDS = 2.0
MAX_BACKOFF_SECONDS = 30.0

IMAGE_READY_TIMEOUT_SECONDS = 60.0
IMAGE_POLL_SECONDS = 2.0

# Characters LinkedIn's "little text" commentary format treats as markup.
# They are escaped with a backslash so the text appears exactly as written.
_RESERVED_CHARS = set("\\|{}@[]()<>#*_~")
_HASHTAG_RE = re.compile(r"(?<![\w#])#([^\W_][\w]*)")


class PublishError(RuntimeError):
    """A publishing step failed; the message says which and what to do."""


class PublishingLocked(PublishError):
    """``--publish`` was refused because the publishing switch is off."""


def publishing_enabled() -> bool:
    """True only when the env file sets ``LINKEDIN_PUBLISHING_ENABLED=true``."""
    return os.environ.get(PUBLISHING_SWITCH, "").lower() == "true"


def require_publishing_enabled() -> None:
    if not publishing_enabled():
        raise PublishingLocked(
            f"Publishing is locked: {PUBLISHING_SWITCH} is not true in the Hermes env file. "
            "Nothing was sent to LinkedIn. Only the user can turn publishing on."
        )


@dataclass
class PublishRecord:
    """What we know about a post that LinkedIn accepted (stored next to the draft)."""

    post_id: int
    post_urn: str
    post_url: str
    published_at: str
    db_updated: bool = False
    image_urn: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


# --------------------------------------------------------------------------- env


def _required_env(name: str) -> str:
    """Return a required environment variable without ever logging its value."""
    value = os.environ.get(name)
    if not value:
        raise PublishError(f"{name} is not set. Add it to {ENV_FILE} or export it.")
    return value


def get_author_urn() -> str:
    """Return the validated personal author URN (``urn:li:person:<sub>``)."""
    urn = _required_env("LINKEDIN_AUTHOR_URN")
    prefix = "urn:li:person:"
    if not urn.startswith(prefix) or not urn[len(prefix) :]:
        raise PublishError("LINKEDIN_AUTHOR_URN must look like urn:li:person:<sub>.")
    return urn


def api_version() -> str:
    return os.environ.get("LINKEDIN_API_VERSION", DEFAULT_LINKEDIN_API_VERSION)


def _api_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "LinkedIn-Version": api_version(),
        "X-Restli-Protocol-Version": "2.0.0",
    }


# ----------------------------------------------------------------------- HTTP


def _response_detail(response: requests.Response) -> str:
    return response.text.strip()[:500] or "(empty response body)"


def _retry_delay(response: requests.Response, attempt: int) -> float:
    retry_after = response.headers.get("Retry-After", "")
    if retry_after.isdigit():
        return min(float(retry_after), MAX_BACKOFF_SECONDS)
    return min(BACKOFF_SECONDS * 2 ** (attempt - 1), MAX_BACKOFF_SECONDS)


def _request(
    session: requests.Session,
    method: str,
    url: str,
    *,
    retry_on: frozenset[int] = RETRY_STATUSES,
    **kwargs: Any,
) -> requests.Response:
    """Send a request, retrying ``retry_on`` statuses with backoff."""
    kwargs.setdefault("timeout", REQUEST_TIMEOUT_SECONDS)
    for attempt in range(1, MAX_ATTEMPTS + 1):
        response = session.request(method, url, **kwargs)
        if response.status_code not in retry_on or attempt == MAX_ATTEMPTS:
            return response
        time.sleep(_retry_delay(response, attempt))
    raise AssertionError("unreachable")


def _fail(step: str, response: requests.Response) -> PublishError:
    """Turn a failed response into an actionable error."""
    code = response.status_code
    if code == 401:
        hint = f"The access token is invalid or expired. Generate a new one and update {ENV_FILE}."
    elif code == 403:
        hint = "The token lacks a required scope (w_member_social) or the author URN is wrong."
    elif code == 426:
        hint = (
            f"LinkedIn no longer accepts API version {api_version()}. "
            "Set LINKEDIN_API_VERSION to a current YYYYMM version."
        )
    elif code == 429:
        hint = "LinkedIn rate limit hit; try again later."
    else:
        hint = _response_detail(response)
    return PublishError(f"{step} failed with HTTP {code}: {hint}")


# ------------------------------------------------------------------ resolving


def resolve_post(post_id: int | None) -> LinkedInPost | None:
    """Load the DB row for ``post_id`` (or None when no id was given)."""
    if post_id is None:
        return None
    post = get_post(post_id)
    if post is None:
        raise PublishError(f"No linkedin_posts row with id {post_id}.")
    return post


def resolve_topic(post: LinkedInPost | None, topic: str | None) -> str:
    if topic:
        return topic
    if post is not None:
        return post.topic
    return "(no topic)"


def resolve_commentary(post: LinkedInPost | None, text: str | None) -> str:
    """Pick the post text, enforce the footer, and check LinkedIn's limit."""
    if post is not None and text is not None:
        raise PublishError(
            "--text cannot be combined with --post-id: a stored post is published "
            "with its approved text. Edit the pending draft instead."
        )
    if text is not None:
        commentary = text
    elif post is not None:
        commentary = post.draft_text
    else:
        raise PublishError("Provide --text or --post-id so there is something to publish.")

    commentary = ensure_footer(commentary)
    if len(commentary) > MAX_COMMENTARY_LENGTH:
        raise PublishError(
            f"Post text is {len(commentary)} characters after the footer; "
            f"LinkedIn allows at most {MAX_COMMENTARY_LENGTH}."
        )
    return commentary


def resolve_image(post_id: int | None, image: str | None, no_image: bool) -> Path | None:
    """Resolve the image to attach, if any."""
    if no_image:
        return None
    if image:
        path = Path(image).expanduser()
        if path.suffix.lower() != ".png":
            raise PublishError("--image must point to a .png file.")
        if not path.is_file():
            raise PublishError(f"Image not found: {path}")
        return path
    if post_id is not None:
        default = draft_files.image_path(post_id)
        if default.is_file():
            return default
    return None


def validate_publishable(post: LinkedInPost | None) -> None:
    """Refuse to publish a row that is not approved (or is already published)."""
    if post is None:
        return
    if post.status == "published":
        raise PublishError(f"Post {post.id} is already published.")
    if post.status != PUBLISHABLE_STATUS:
        raise PublishError(
            f"Post {post.id} has status {post.status!r}; only 'approved' posts can be published."
        )


def validate_quality(commentary: str) -> list[str]:
    """Refuse text that breaks the hard voice rules; return its warnings."""
    report = check_draft(commentary)
    if not report.passed:
        raise PublishError(
            "Post text fails the quality check: " + "; ".join(report.errors)
            + " (pass --skip-quality-check to publish anyway)."
        )
    return list(report.warnings)


# ------------------------------------------------------------------ commentary


def escape_commentary(text: str) -> str:
    """Escape LinkedIn "little text" markup so the post reads exactly as written.

    ``#word`` hashtags become LinkedIn's hashtag template so they stay
    clickable; every other reserved character gets a backslash.
    """
    out: list[str] = []
    pos = 0
    for match in _HASHTAG_RE.finditer(text):
        out.append(_escape_plain(text[pos : match.start()]))
        out.append("{hashtag|\\#|" + match.group(1) + "}")
        pos = match.end()
    out.append(_escape_plain(text[pos:]))
    return "".join(out)


def _escape_plain(text: str) -> str:
    return "".join(f"\\{ch}" if ch in _RESERVED_CHARS else ch for ch in text)


def build_post_payload(
    commentary: str,
    author_urn: str,
    image_urn: str | None = None,
) -> dict[str, Any]:
    """Build the Posts API request body (with media content when an image exists)."""
    payload: dict[str, Any] = {
        "author": author_urn,
        "commentary": escape_commentary(commentary),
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


# ---------------------------------------------------------------- LinkedIn API


def check_auth(token: str, author_urn: str, *, session: requests.Session) -> None:
    """Confirm the token is accepted and belongs to LINKEDIN_AUTHOR_URN. Posts nothing."""
    response = _request(
        session, "GET", LINKEDIN_USERINFO_URL, headers={"Authorization": f"Bearer {token}"}
    )
    if response.status_code != 200:
        raise _fail("LinkedIn auth check", response)
    sub = response.json().get("sub")
    if author_urn != f"urn:li:person:{sub}":
        raise PublishError(
            "The token is valid but belongs to a different member than "
            "LINKEDIN_AUTHOR_URN. Set LINKEDIN_AUTHOR_URN to urn:li:person:<sub> "
            "for this token."
        )


def initialize_image_upload(
    author_urn: str, token: str, *, session: requests.Session
) -> tuple[str, str]:
    """Return ``(upload_url, image_urn)`` from the initializeUpload endpoint."""
    response = _request(
        session,
        "POST",
        LINKEDIN_IMAGE_INIT_URL,
        headers=_api_headers(token),
        json={"initializeUploadRequest": {"owner": author_urn}},
    )
    if response.status_code not in (200, 201):
        raise _fail("LinkedIn image initializeUpload", response)
    try:
        value = response.json()["value"]
        return str(value["uploadUrl"]), str(value["image"])
    except (KeyError, TypeError, ValueError) as exc:
        raise PublishError("LinkedIn image initializeUpload returned an unexpected payload.") from exc


def upload_image(upload_url: str, image_path: Path, *, session: requests.Session) -> None:
    """PUT the binary PNG to the signed upload URL."""
    response = _request(
        session,
        "PUT",
        upload_url,
        data=image_path.read_bytes(),
        headers={"Content-Type": "image/png"},
    )
    if response.status_code not in (200, 201):
        raise _fail("LinkedIn image upload", response)


def wait_for_image(
    image_urn: str,
    token: str,
    *,
    session: requests.Session,
    timeout: float = IMAGE_READY_TIMEOUT_SECONDS,
) -> None:
    """Poll the image until LinkedIn reports it AVAILABLE, so the post includes it."""
    url = f"{LINKEDIN_IMAGES_URL}/{quote(image_urn, safe='')}"
    deadline = time.monotonic() + timeout
    status = "unknown"
    while True:
        response = _request(session, "GET", url, headers=_api_headers(token))
        if response.status_code != 200:
            raise _fail("LinkedIn image status check", response)
        status = str(response.json().get("status", "unknown"))
        if status == "AVAILABLE":
            return
        if status == "PROCESSING_FAILED":
            raise PublishError(f"LinkedIn could not process the image {image_urn}.")
        if time.monotonic() >= deadline:
            raise PublishError(
                f"Image {image_urn} was still {status} after {timeout:.0f}s; nothing was posted. "
                "Try again in a minute."
            )
        time.sleep(IMAGE_POLL_SECONDS)


def publish_post(payload: dict[str, Any], token: str, *, session: requests.Session) -> str:
    """Create the post and return its URN; only HTTP 201 is accepted."""
    response = _request(
        session,
        "POST",
        LINKEDIN_POSTS_URL,
        retry_on=CREATE_RETRY_STATUSES,
        headers=_api_headers(token),
        json=payload,
    )
    if response.status_code != 201:
        raise _fail("LinkedIn publish", response)
    return response.headers.get("x-restli-id", "")


def post_url(post_urn: str) -> str:
    return f"{LINKEDIN_FEED_URL}{post_urn}/" if post_urn else ""


# ------------------------------------------------------------- publish record


def publish_record_path(post_id: int) -> Path:
    return draft_files.publish_record_path(post_id)


def read_publish_record(post_id: int) -> PublishRecord | None:
    path = publish_record_path(post_id)
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    known = {f for f in PublishRecord.__dataclass_fields__ if f != "extra"}
    return PublishRecord(
        **{k: v for k, v in data.items() if k in known},
        extra={k: v for k, v in data.items() if k not in known},
    )


def write_publish_record(record: PublishRecord) -> Path:
    path = publish_record_path(record.post_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {k: v for k, v in record.__dict__.items() if k != "extra"} | record.extra
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(path)
    return path


def sync_db_from_record(post: LinkedInPost) -> PublishRecord:
    """Mark a row published from its local record, without contacting LinkedIn."""
    record = read_publish_record(post.id)
    if record is None:
        raise PublishError(f"No publish record for post {post.id}; nothing to sync.")
    if post.status == "published":
        record.db_updated = True
    elif not mark_post_published(post.id):
        raise PublishError(
            f"Post {post.id} has status {post.status!r}; only an 'approved' row can be "
            "marked published."
        )
    else:
        record.db_updated = True
    write_publish_record(record)
    return record


# ------------------------------------------------------------------------ CLI


def _credential_status() -> dict[str, bool]:
    """Report whether credentials are present, never their values."""
    return {
        "LINKEDIN_ACCESS_TOKEN": bool(os.environ.get("LINKEDIN_ACCESS_TOKEN")),
        "LINKEDIN_AUTHOR_URN": bool(os.environ.get("LINKEDIN_AUTHOR_URN")),
    }


def _emit(result: dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(result, default=str, ensure_ascii=True))
        return
    if not result.get("ok"):
        print(f"Error: {result['error']}", file=sys.stderr)
        return
    mode = result.get("mode")
    if mode == "dry_run":
        print("DRY RUN - nothing was sent to LinkedIn. Re-run with --publish to publish.\n")
        print(f"Post id  : {result['post_id'] or '(none - not stored in DB)'}")
        print(f"Topic    : {result['topic']}")
        print(f"Status   : {result['status'] or '(no DB row)'}")
        print(f"Image    : {result['image'] or '(none - text only)'}")
        print(f"Length   : {result['chars']} characters")
        print(f"API      : LinkedIn-Version {result['api_version']}")
        print("Commentary:")
        print(result["commentary"])
        if result["sent_as"] != result["commentary"]:
            print("\nSent to LinkedIn as (escaped):")
            print(result["sent_as"])
        creds = ", ".join(f"{k}={'set' if v else 'MISSING'}" for k, v in result["credentials"].items())
        print(f"\nCredentials: {creds}")
        print(f"Publishing : {'enabled' if result['publishing_enabled'] else 'LOCKED'}")
    elif mode == "check_auth":
        print("LinkedIn auth OK: token is valid and matches LINKEDIN_AUTHOR_URN.")
    elif mode == "sync_db":
        print(f"Row {result['post_id']} marked published from its record ({result['post_url']}).")
    else:
        print(f"Published: {result.get('post_url') or result.get('post_urn') or '(URN not returned)'}")
    for warning in result.get("warnings", []):
        print(f"Warning: {warning}")


def _publish(args: argparse.Namespace, post: LinkedInPost | None, commentary: str,
             image_path: Path | None) -> dict[str, Any]:
    require_publishing_enabled()
    validate_publishable(post)
    warnings = [] if args.skip_quality_check else validate_quality(commentary)
    if post is not None:
        record = read_publish_record(post.id)
        if record is not None:
            raise PublishError(
                f"Post {post.id} was already sent to LinkedIn ({record.post_url or record.post_urn}). "
                "Not sending it again. Run with --sync-db to mark the row published."
            )

    token = _required_env("LINKEDIN_ACCESS_TOKEN")
    author_urn = get_author_urn()
    session = requests.Session()
    check_auth(token, author_urn, session=session)

    image_urn: str | None = None
    if image_path is not None:
        upload_url, image_urn = initialize_image_upload(author_urn, token, session=session)
        upload_image(upload_url, image_path, session=session)
        wait_for_image(image_urn, token, session=session)

    post_urn = publish_post(build_post_payload(commentary, author_urn, image_urn), token,
                            session=session)
    result: dict[str, Any] = {
        "mode": "published",
        "post_id": post.id if post else None,
        "post_urn": post_urn,
        "post_url": post_url(post_urn),
        "image_urn": image_urn,
        "warnings": warnings,
    }
    if post is None:
        return result

    record = PublishRecord(
        post_id=post.id,
        post_urn=post_urn,
        post_url=post_url(post_urn),
        published_at=datetime.now(timezone.utc).isoformat(),
        image_urn=image_urn,
    )
    write_publish_record(record)
    try:
        updated = mark_post_published(post.id)
    except Exception as exc:
        raise PublishError(
            f"LinkedIn post {post_urn or '(unknown URN)'} was published, but updating the "
            f"database failed: {exc}. Run with --sync-db to fix the row."
        ) from exc
    if not updated:
        raise PublishError(
            f"LinkedIn post {post_urn or '(unknown URN)'} was published, but row {post.id} "
            "was no longer 'approved'. Run with --sync-db once it is resolved."
        )
    record.db_updated = True
    write_publish_record(record)
    result["db_updated"] = True
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Publish a LinkedIn post (dry run by default).")
    parser.add_argument("--post-id", type=int, help="linkedin_posts row id")
    parser.add_argument("--topic", help="topic label (defaults to the row's topic)")
    parser.add_argument("--text", help="post text for a one-off post without --post-id")
    image_group = parser.add_mutually_exclusive_group()
    image_group.add_argument("--image", help="path to a .png image to attach")
    image_group.add_argument("--no-image", action="store_true", help="force a text-only post")
    action = parser.add_mutually_exclusive_group()
    action.add_argument(
        "--publish", action="store_true",
        help="actually send to LinkedIn; without this flag it is a dry run",
    )
    action.add_argument(
        "--check-auth", action="store_true",
        help="only verify the token and author URN with LinkedIn; posts nothing",
    )
    action.add_argument(
        "--sync-db", action="store_true",
        help="mark --post-id published from its local publish record; posts nothing",
    )
    parser.add_argument(
        "--skip-quality-check", action="store_true",
        help="publish even if the text fails the draft quality rules",
    )
    parser.add_argument("--json", action="store_true", help="print one JSON line (for Hermes)")
    return parser


def run(args: argparse.Namespace) -> dict[str, Any]:
    if args.check_auth:
        check_auth(_required_env("LINKEDIN_ACCESS_TOKEN"), get_author_urn(),
                   session=requests.Session())
        return {"mode": "check_auth", "api_version": api_version()}

    post = resolve_post(args.post_id)
    if args.sync_db:
        if post is None:
            raise PublishError("--sync-db needs --post-id.")
        record = sync_db_from_record(post)
        return {"mode": "sync_db", "post_id": post.id, "post_urn": record.post_urn,
                "post_url": record.post_url}

    commentary = resolve_commentary(post, args.text)
    topic = resolve_topic(post, args.topic)
    image_path = resolve_image(args.post_id, args.image, args.no_image)

    if args.publish:
        return _publish(args, post, commentary, image_path)

    warnings: list[str] = []
    if post is not None and post.status != PUBLISHABLE_STATUS:
        warnings.append(f"post {post.id} has status {post.status!r}; --publish would refuse it.")
    if post is not None and read_publish_record(post.id) is not None:
        warnings.append(f"post {post.id} has a publish record; --publish would refuse it.")
    if not publishing_enabled():
        warnings.append(f"publishing is locked ({PUBLISHING_SWITCH} is not true); --publish would refuse.")
    report = check_draft(commentary)
    warnings += [f"quality: {e}" for e in report.errors]
    return {
        "mode": "dry_run",
        "post_id": post.id if post else None,
        "topic": topic,
        "status": post.status if post else None,
        "image": str(image_path) if image_path else None,
        "chars": len(commentary),
        "api_version": api_version(),
        "commentary": commentary,
        "sent_as": escape_commentary(commentary),
        "credentials": _credential_status(),
        "publishing_enabled": publishing_enabled(),
        "warnings": warnings,
    }


def main(argv: list[str] | None = None) -> int:
    # Windows consoles default to cp1252, which cannot print emoji.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    try:
        result = {"ok": True, **run(args)}
    except Exception as exc:
        _emit({"ok": False, "error": str(exc), "error_type": type(exc).__name__}, args.json)
        return 1
    _emit(result, args.json)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
