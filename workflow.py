"""Non-chat workflow helpers for the LinkedIn agent.

Deterministic glue between the chat orchestrator and the database:

- load active pillars, recent posts and the voice guide for drafting,
- enforce the mandatory footer and the draft quality rules (:mod:`draft_quality`),
- save and revise ``'pending'`` drafts, record review decisions, mark ``'published'``,
- list, add, pause and resume content pillars.

All database access goes through :mod:`db`.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any

from db import (
    MAX_ACTIVE_PILLARS,
    ContentPillar,
    DuplicatePillarError,
    LinkedInPost,
    add_pillar,
    approve_post,
    get_active_pillars,
    get_all_pillars,
    get_pending_post_ids,
    get_post,
    get_recent_posts,
    insert_post_record,
    mark_post_published,
    reject_post,
    set_pillar_active,
    update_pending_draft,
)
import draft_files
from draft_quality import (
    QualityReport,
    check_draft,
    describe,
    ensure_footer,
    load_voice_guide,
)


def normalize_topic(topic: str) -> str:
    """Normalize a topic for comparison (case and whitespace insensitive)."""
    return " ".join(topic.casefold().split())


def find_duplicate_topic(topic: str, recent_topics: list[str]) -> str | None:
    """Return the matching recent topic if ``topic`` was already covered."""
    normalized = normalize_topic(topic)
    for recent in recent_topics:
        if normalize_topic(recent) == normalized:
            return recent
    return None


MAX_PILLAR_NAME_CHARS = 60
MAX_PILLAR_ANGLE_CHARS = 400
PILLAR_SIMILARITY = 0.6
_NAME_STOPWORDS = frozenset({"and", "the", "of", "for", "in", "on", "a", "an", "to", "&", "+"})


def _name_words(name: str) -> frozenset[str]:
    cleaned = "".join(ch if ch.isalnum() else " " for ch in name.casefold())
    return frozenset(w for w in cleaned.split() if w not in _NAME_STOPWORDS)


def find_similar_pillar(name: str, pillars: list[ContentPillar]) -> ContentPillar | None:
    """Return an existing pillar whose name shares most of its words with ``name``.

    Uses word overlap (Jaccard) after dropping case, punctuation and filler
    words, so "RPA and Automation Architecture" matches "RPA & Automation Architecture".
    """
    words = _name_words(name)
    if not words:
        return None
    for pillar in pillars:
        other = _name_words(pillar.pillar_name)
        if other and len(words & other) / len(words | other) >= PILLAR_SIMILARITY:
            return pillar
    return None


def load_topic_context(recent_limit: int = 15) -> dict[str, Any]:
    """Load active pillars and recent posts for drafting and deduplication."""
    pillars = get_active_pillars()
    recent_posts = get_recent_posts(recent_limit)
    return {
        "pillars": pillars,
        "recent_posts": recent_posts,
        "recent_topics": [post.topic for post in recent_posts],
    }


def get_draft_image_path(post_id: int) -> Path:
    """Return the local image path for a draft (``drafts/draft_<id>.png``)."""
    return draft_files.image_path(post_id)


def create_pending_draft(
    topic: str,
    draft_text: str,
    pillar_id: int | None = None,
) -> int:
    """Save a ``'pending'`` draft with the footer enforced; return its id."""
    topic = topic.strip()
    if not topic:
        raise ValueError("topic must not be empty")
    if not draft_text.strip():
        raise ValueError("draft_text must not be empty")

    return insert_post_record(
        topic=topic,
        draft_text=ensure_footer(draft_text),
        pillar_id=pillar_id,
        status="pending",
        published_at=None,
    )


def complete_publish(post_id: int) -> None:
    """Mark an approved post as published, raising if it is missing or not approved."""
    if not mark_post_published(post_id):
        raise RuntimeError(f"No 'approved' linkedin_posts row with id {post_id}.")


class DuplicateTopicError(ValueError):
    """Raised when a new draft repeats a recently covered topic."""


class DraftQualityError(ValueError):
    """Raised when a draft fails the quality rules in :mod:`draft_quality`."""

    def __init__(self, report: QualityReport) -> None:
        super().__init__("Draft failed the quality check: " + " ".join(report.errors))
        self.report = report


def review_draft(
    draft_text: str,
    recent_limit: int = 15,
    exclude_post_id: int | None = None,
) -> QualityReport:
    """Check a draft (with the footer applied) against the voice rules and recent posts."""
    recent = [
        p.draft_text
        for p in get_recent_posts(recent_limit)
        if p.id != exclude_post_id
    ]
    return check_draft(ensure_footer(draft_text), recent)


# --- Command-line interface for Hermes ---------------------------------------
#
# Every subcommand prints one JSON object on stdout:
#   success: {"ok": true, ...}            exit code 0
#   failure: {"ok": false, "error": "..."} exit code 1
# Running the script with no subcommand prints a human-readable preview.


def _json_default(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Path):
        return str(value)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return dataclasses.asdict(value)
    raise TypeError(f"Cannot serialize {type(value).__name__}")


def _emit(payload: dict[str, Any]) -> None:
    # ASCII-only output survives any Windows console code page.
    print(json.dumps(payload, default=_json_default, ensure_ascii=True))


def _post_payload(post: LinkedInPost) -> dict[str, Any]:
    image = get_draft_image_path(post.id)
    return {
        "post": post,
        "image_path": image,
        "image_exists": image.is_file(),
    }


def _read_text(text: str | None, text_file: str | None) -> str:
    """Return draft text from --text, or --text-file (``-`` reads stdin), as UTF-8."""
    if text is not None:
        return text
    if text_file == "-":
        return sys.stdin.buffer.read().decode("utf-8")
    if text_file:
        return Path(text_file).expanduser().read_text(encoding="utf-8")
    raise ValueError("Provide --text or --text-file.")


def _emoji_name(emoji: str) -> str:
    """Readable name for an emoji (the JSON output is ASCII-only)."""
    names = [unicodedata.name(c, "") for c in emoji if unicodedata.name(c, "")]
    names = [n for n in names if not n.startswith(("VARIATION SELECTOR", "ZERO WIDTH"))]
    return " + ".join(names).lower() or "emoji"


def _cmd_context(args: argparse.Namespace) -> dict[str, Any]:
    context = load_topic_context(args.limit)
    recent = []
    for post in context["recent_posts"]:
        structure = describe(post.draft_text)
        recent.append(
            {
                "id": post.id,
                "topic": post.topic,
                "status": post.status,
                "created_at": post.created_at,
                "has_image": get_draft_image_path(post.id).is_file(),
                "has_list": structure.has_list,
                "ends_with_question": structure.ends_with_question,
                "has_moment": structure.has_moment,
                "emoji": structure.emoji,
                "emoji_used": list(structure.emoji_used),
                "emoji_names": [_emoji_name(e) for e in structure.emoji_used],
                "chars": structure.chars,
            }
        )
    with_image = sum(1 for r in recent if r["has_image"])
    return {
        "pillars": context["pillars"],
        "recent_topics": context["recent_topics"],
        "recent_posts": recent,
        "image_stats": {"recent": len(recent), "with_image": with_image},
        "voice_guide": load_voice_guide() if not args.no_guide else None,
    }


def _quality_gate(text: str, args: argparse.Namespace, post_id: int | None = None) -> QualityReport:
    report = review_draft(text, args.limit, exclude_post_id=post_id)
    if not report.passed and not args.skip_quality_check:
        raise DraftQualityError(report)
    return report


def _cmd_check_draft(args: argparse.Namespace) -> dict[str, Any]:
    text = _read_text(args.text, args.text_file)
    if args.no_history:
        report = check_draft(ensure_footer(text))
    else:
        report = review_draft(text, args.limit, exclude_post_id=args.post_id)
    return {"quality": report.as_dict()}


def _cmd_update_draft(args: argparse.Namespace) -> dict[str, Any]:
    text = _read_text(args.text, args.text_file)
    if not text.strip():
        raise ValueError("draft_text must not be empty")
    topic = args.topic.strip() if args.topic else None
    if args.topic is not None and not topic:
        raise ValueError("topic must not be empty")
    report = _quality_gate(text, args, post_id=args.post_id)
    post = update_pending_draft(args.post_id, ensure_footer(text), topic)
    return {**_post_payload(post), "quality": report.as_dict()}


def _cmd_check_topic(args: argparse.Namespace) -> dict[str, Any]:
    recent = load_topic_context(args.limit)["recent_topics"]
    match = find_duplicate_topic(args.topic, recent)
    return {"topic": args.topic, "duplicate": match is not None, "matches": match}


def _cmd_create_draft(args: argparse.Namespace) -> dict[str, Any]:
    if not args.allow_duplicate:
        recent = load_topic_context(args.limit)["recent_topics"]
        match = find_duplicate_topic(args.topic, recent)
        if match is not None:
            raise DuplicateTopicError(
                f"Topic was covered recently ({match!r}). "
                "Pick another topic or pass --allow-duplicate."
            )
    text = _read_text(args.text, args.text_file)
    if not args.topic.strip():
        raise ValueError("topic must not be empty")
    report = _quality_gate(text, args)
    post_id = create_pending_draft(args.topic, text, args.pillar_id)
    post = get_post(post_id)
    if post is None:
        raise RuntimeError(f"Draft {post_id} was saved but could not be read back.")
    return {**_post_payload(post), "quality": report.as_dict()}


def _cmd_show(args: argparse.Namespace) -> dict[str, Any]:
    post = get_post(args.post_id)
    if post is None:
        raise LookupError(f"No linkedin_posts row with id {args.post_id}.")
    return _post_payload(post)


def _cmd_approve(args: argparse.Namespace) -> dict[str, Any]:
    return _post_payload(approve_post(args.post_id))


def _cmd_reject(args: argparse.Namespace) -> dict[str, Any]:
    if args.all_pending == bool(args.post_ids):
        raise ValueError("Give one or more post ids, or --all-pending (not both).")
    if not args.all_pending and len(args.post_ids) == 1:
        return _post_payload(reject_post(args.post_ids[0]))
    ids = get_pending_post_ids() if args.all_pending else list(dict.fromkeys(args.post_ids))
    rejected: list[int] = []
    failed: list[dict[str, Any]] = []
    for post_id in ids:
        try:
            reject_post(post_id)
        except Exception as exc:  # report every row, then fail the command
            failed.append({"post_id": post_id, "error": str(exc)})
        else:
            rejected.append(post_id)
    result: dict[str, Any] = {"rejected": rejected, "failed": failed}
    if failed:
        result["ok"] = False
        result["error"] = f"{len(failed)} of {len(ids)} posts could not be rejected."
    return result


def _pillar_payload(pillars: list[ContentPillar]) -> dict[str, Any]:
    active = sum(1 for p in pillars if p.active)
    return {"pillars": pillars, "active": active, "max_active": MAX_ACTIVE_PILLARS}


def _cmd_list_pillars(args: argparse.Namespace) -> dict[str, Any]:
    return _pillar_payload(get_all_pillars())


def _cmd_add_pillar(args: argparse.Namespace) -> dict[str, Any]:
    name, angle = args.name.strip(), args.angle.strip()
    if not name or not angle:
        raise ValueError("--name and --angle must not be empty.")
    if len(name) > MAX_PILLAR_NAME_CHARS:
        raise ValueError(f"--name is longer than {MAX_PILLAR_NAME_CHARS} characters.")
    if len(angle) > MAX_PILLAR_ANGLE_CHARS:
        raise ValueError(f"--angle is longer than {MAX_PILLAR_ANGLE_CHARS} characters.")
    if not args.allow_similar:
        similar = find_similar_pillar(name, get_all_pillars())
        if similar is not None:
            raise DuplicatePillarError(
                f"Too close to pillar {similar.pillar_name!r} (id {similar.id}). "
                "Pick a distinct name, or pass --allow-similar if the user confirmed it."
            )
    pillar = add_pillar(name, angle)
    return {"pillar": pillar, **_pillar_payload(get_all_pillars())}


def _cmd_pause_pillar(args: argparse.Namespace) -> dict[str, Any]:
    return {"pillar": set_pillar_active(args.pillar_id, False)}


def _cmd_resume_pillar(args: argparse.Namespace) -> dict[str, Any]:
    return {"pillar": set_pillar_active(args.pillar_id, True)}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="LinkedIn draft workflow. Subcommands print JSON for Hermes."
    )
    sub = parser.add_subparsers(dest="command")

    def add_limit(p: argparse.ArgumentParser) -> None:
        p.add_argument(
            "--limit", type=int, default=15, help="recent posts to compare against"
        )

    def add_text_source(p: argparse.ArgumentParser) -> None:
        source = p.add_mutually_exclusive_group(required=True)
        source.add_argument("--text", help="draft text")
        source.add_argument(
            "--text-file", help="UTF-8 file with the draft text; - for stdin"
        )

    def add_skip_check(p: argparse.ArgumentParser) -> None:
        p.add_argument(
            "--skip-quality-check",
            action="store_true",
            help="save even if the draft fails the quality rules",
        )

    p = sub.add_parser(
        "context", help="pillars, recent posts, image mix and the voice guide"
    )
    add_limit(p)
    p.add_argument("--no-guide", action="store_true", help="omit the voice guide text")
    p.set_defaults(handler=_cmd_context)

    p = sub.add_parser("check-topic", help="is this topic a recent duplicate?")
    p.add_argument("topic")
    add_limit(p)
    p.set_defaults(handler=_cmd_check_topic)

    p = sub.add_parser("check-draft", help="score a draft against the voice rules")
    add_text_source(p)
    p.add_argument(
        "--post-id", type=int, help="draft being revised (left out of the comparison)"
    )
    p.add_argument(
        "--no-history", action="store_true", help="skip the comparison with recent posts"
    )
    add_limit(p)
    p.set_defaults(handler=_cmd_check_draft)

    p = sub.add_parser("create-draft", help="save a 'pending' draft")
    p.add_argument("--topic", required=True)
    add_text_source(p)
    p.add_argument("--pillar-id", type=int, help="content_pillars id")
    p.add_argument(
        "--allow-duplicate",
        action="store_true",
        help="save even if the topic was covered recently",
    )
    add_skip_check(p)
    add_limit(p)
    p.set_defaults(handler=_cmd_create_draft)

    p = sub.add_parser("update-draft", help="replace the text of a 'pending' draft")
    p.add_argument("post_id", type=int)
    add_text_source(p)
    p.add_argument("--topic", help="new topic (keeps the current one if omitted)")
    add_skip_check(p)
    add_limit(p)
    p.set_defaults(handler=_cmd_update_draft)

    for name, handler, text in (
        ("show", _cmd_show, "show one post"),
        ("approve", _cmd_approve, "approve a pending post"),
    ):
        p = sub.add_parser(name, help=text)
        p.add_argument("post_id", type=int)
        p.set_defaults(handler=handler)

    p = sub.add_parser(
        "reject", help="reject one or more pending or approved posts"
    )
    p.add_argument("post_ids", type=int, nargs="*", metavar="post_id")
    p.add_argument(
        "--all-pending", action="store_true", help="reject every 'pending' post"
    )
    p.set_defaults(handler=_cmd_reject)

    p = sub.add_parser("list-pillars", help="all pillars, active and paused")
    p.set_defaults(handler=_cmd_list_pillars)

    p = sub.add_parser(
        "add-pillar",
        help=f"add an active pillar (only after the user approved it; max {MAX_ACTIVE_PILLARS} active)",
    )
    p.add_argument("--name", required=True, help=f"at most {MAX_PILLAR_NAME_CHARS} characters")
    p.add_argument("--angle", required=True, help=f"at most {MAX_PILLAR_ANGLE_CHARS} characters")
    p.add_argument(
        "--allow-similar",
        action="store_true",
        help="save even if the name is close to an existing pillar",
    )
    p.set_defaults(handler=_cmd_add_pillar)

    for name, handler, text in (
        ("pause-pillar", _cmd_pause_pillar, "stop drafting from a pillar (keeps it)"),
        ("resume-pillar", _cmd_resume_pillar, "make a paused pillar active again"),
    ):
        p = sub.add_parser(name, help=text)
        p.add_argument("pillar_id", type=int)
        p.set_defaults(handler=handler)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command is None:
        return preview()
    try:
        result = args.handler(args)
    except Exception as exc:
        failure: dict[str, Any] = {
            "ok": False,
            "error": str(exc),
            "error_type": type(exc).__name__,
        }
        if isinstance(exc, DraftQualityError):
            failure["quality"] = exc.report.as_dict()
        _emit(failure)
        return 1
    payload = {"ok": True, **result}
    _emit(payload)
    return 0 if payload["ok"] else 1


def preview() -> int:
    """Read-only preview of the current topic context."""
    context = load_topic_context()

    print(f"Active pillars ({len(context['pillars'])}):")
    for pillar in context["pillars"]:
        print(f"  [{pillar.id}] {pillar.pillar_name}")

    print(f"\nRecent topics ({len(context['recent_topics'])}):")
    for topic in context["recent_topics"]:
        print(f"  - {topic}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
