"""Non-chat workflow helpers for the LinkedIn agent.

Deterministic glue between the chat orchestrator and the database:

- load active pillars and recent posts for topic deduplication,
- enforce the mandatory footer on every draft,
- save drafts as ``'pending'`` rows and mark them ``'published'``.

All database access goes through :mod:`db`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from db import (
    get_active_pillars,
    get_recent_posts,
    insert_post_record,
    mark_post_published,
)

MANDATORY_CLOSING_LINE = "This post is generated and posted by agent."


def ensure_footer(text: str) -> str:
    """Return ``text`` ending with exactly one mandatory footer line.

    The footer always sits on its own final line. If it is already present it
    is removed and re-appended, so the result is normalized rather than
    duplicated.
    """
    body = text.rstrip()
    if body.endswith(MANDATORY_CLOSING_LINE):
        body = body[: -len(MANDATORY_CLOSING_LINE)].rstrip()
    if not body:
        return MANDATORY_CLOSING_LINE
    return f"{body}\n\n{MANDATORY_CLOSING_LINE}"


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
    return Path(__file__).resolve().parent / "drafts" / f"draft_{post_id}.png"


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
    """Mark a post as published, raising if the row does not exist."""
    if not mark_post_published(post_id):
        raise RuntimeError(f"No linkedin_posts row with id {post_id}.")


def main() -> int:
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
