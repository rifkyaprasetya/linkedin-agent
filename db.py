"""PostgreSQL helpers for the LinkedIn agent.

``DATABASE_URL`` is read through :mod:`config`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

import psycopg
from psycopg.rows import dict_row

from config import require_env

CONNECT_TIMEOUT_SECONDS = 10

PostStatus = Literal["pending", "approved", "rejected", "published"]
ReviewStatus = Literal["approved", "rejected"]

# Review decisions each status may move to. 'published' is set only by
# mark_post_published(), after LinkedIn confirms the post.
REVIEW_TRANSITIONS: dict[str, frozenset[str]] = {
    "pending": frozenset({"approved", "rejected"}),
    "approved": frozenset({"rejected"}),
    "rejected": frozenset(),
    "published": frozenset(),
}

_POST_COLUMNS = "id, pillar_id, topic, draft_text, status, published_at, created_at"


class PostNotFoundError(LookupError):
    """Raised when no linkedin_posts row has the requested id."""


class InvalidStatusTransitionError(ValueError):
    """Raised when a post cannot move from its current status to the requested one."""


class PostNotEditableError(ValueError):
    """Raised when a draft edit targets a post that is no longer 'pending'."""


class PillarNotFoundError(LookupError):
    """Raised when no content_pillars row has the requested id."""


class DuplicatePillarError(ValueError):
    """Raised when a pillar with the same name (case-insensitive) already exists."""


class PillarLimitError(ValueError):
    """Raised when adding or resuming a pillar would exceed MAX_ACTIVE_PILLARS."""


MAX_ACTIVE_PILLARS = 6
_PILLAR_COLUMNS = "id, pillar_name, angle_instructions, active, created_at"


@dataclass(frozen=True)
class ContentPillar:
    id: int
    pillar_name: str
    angle_instructions: str
    active: bool
    created_at: datetime


@dataclass(frozen=True)
class LinkedInPost:
    id: int
    pillar_id: int | None
    topic: str
    draft_text: str
    status: str
    published_at: datetime | None
    created_at: datetime


@dataclass(frozen=True)
class ConnectionInfo:
    database: str
    server_time: datetime
    content_pillars: int
    linkedin_posts: int


def get_database_url() -> str:
    """Return ``DATABASE_URL`` or raise a clear error if it is not configured."""
    return require_env("DATABASE_URL")


def connect() -> psycopg.Connection[dict[str, Any]]:
    """Open a new PostgreSQL connection with a bounded connection timeout."""
    return psycopg.connect(
        get_database_url(),
        connect_timeout=CONNECT_TIMEOUT_SECONDS,
        row_factory=dict_row,
    )


def check_connection() -> ConnectionInfo:
    """Return database name, server time, and row counts for a quick health check."""
    with connect() as conn:
        row = conn.execute(
            """
            select current_database() as database,
                   now() as server_time,
                   (select count(*) from content_pillars) as content_pillars,
                   (select count(*) from linkedin_posts) as linkedin_posts
            """
        ).fetchone()
    if row is None:
        raise RuntimeError("Connection check returned no rows.")
    return ConnectionInfo(**row)


def get_active_pillars() -> list[ContentPillar]:
    """Return all active content pillars."""
    with connect() as conn:
        rows = conn.execute(
            """
            select id, pillar_name, angle_instructions, active, created_at
            from content_pillars
            where active
            order by pillar_name
            """
        ).fetchall()
    return [ContentPillar(**row) for row in rows]


def get_all_pillars() -> list[ContentPillar]:
    """Return every content pillar, active and paused, ordered by id."""
    with connect() as conn:
        rows = conn.execute(
            f"select {_PILLAR_COLUMNS} from content_pillars order by id"
        ).fetchall()
    return [ContentPillar(**row) for row in rows]


def _count_active_pillars(conn: psycopg.Connection[dict[str, Any]]) -> int:
    # Lock the active rows so two concurrent adds cannot both pass the cap.
    rows = conn.execute(
        "select id from content_pillars where active for update"
    ).fetchall()
    return len(rows)


def add_pillar(pillar_name: str, angle_instructions: str) -> ContentPillar:
    """Insert a new active pillar and return it.

    Raises ``DuplicatePillarError`` when the name already exists (ignoring
    case and surrounding spaces) and ``PillarLimitError`` when
    ``MAX_ACTIVE_PILLARS`` pillars are already active.
    """
    name, angle = pillar_name.strip(), angle_instructions.strip()
    if not name or not angle:
        raise ValueError("pillar_name and angle_instructions must not be empty.")
    with connect() as conn:
        active = _count_active_pillars(conn)
        clash = conn.execute(
            "select id, pillar_name from content_pillars"
            " where lower(btrim(pillar_name)) = lower(%s)",
            (name,),
        ).fetchone()
        if clash is not None:
            raise DuplicatePillarError(
                f"Pillar {clash['pillar_name']!r} already exists (id {clash['id']})."
            )
        if active >= MAX_ACTIVE_PILLARS:
            raise PillarLimitError(
                f"{active} pillars are already active (limit {MAX_ACTIVE_PILLARS}). "
                "Pause one before adding another."
            )
        row = conn.execute(
            f"""
            insert into content_pillars (pillar_name, angle_instructions)
            values (%s, %s)
            returning {_PILLAR_COLUMNS}
            """,
            (name, angle),
        ).fetchone()
    if row is None:
        raise RuntimeError("Insert did not return the pillar.")
    return ContentPillar(**row)


def set_pillar_active(pillar_id: int, active: bool) -> ContentPillar:
    """Pause or resume a pillar. Pillars are never deleted, so old posts keep their link.

    Raises ``PillarNotFoundError``, or ``PillarLimitError`` when resuming would
    exceed ``MAX_ACTIVE_PILLARS``.
    """
    with connect() as conn:
        row = conn.execute(
            f"select {_PILLAR_COLUMNS} from content_pillars where id = %s for update",
            (pillar_id,),
        ).fetchone()
        if row is None:
            raise PillarNotFoundError(f"No content_pillars row with id {pillar_id}.")
        if row["active"] == active:
            return ContentPillar(**row)
        if active and _count_active_pillars(conn) >= MAX_ACTIVE_PILLARS:
            raise PillarLimitError(
                f"{MAX_ACTIVE_PILLARS} pillars are already active. Pause one first."
            )
        updated = conn.execute(
            f"update content_pillars set active = %s where id = %s returning {_PILLAR_COLUMNS}",
            (active, pillar_id),
        ).fetchone()
    if updated is None:
        raise RuntimeError("Pillar update did not return the row.")
    return ContentPillar(**updated)


def get_recent_posts(limit: int = 15) -> list[LinkedInPost]:
    """Return the most recent posts, newest first, to avoid repeating topics."""
    if limit < 1:
        raise ValueError("limit must be at least 1")
    with connect() as conn:
        rows = conn.execute(
            """
            select id, pillar_id, topic, draft_text, status, published_at, created_at
            from linkedin_posts
            order by created_at desc
            limit %s
            """,
            (limit,),
        ).fetchall()
    return [LinkedInPost(**row) for row in rows]


def get_post(post_id: int) -> LinkedInPost | None:
    """Return a single post by id, or None if it does not exist."""
    with connect() as conn:
        row = conn.execute(
            """
            select id, pillar_id, topic, draft_text, status, published_at, created_at
            from linkedin_posts
            where id = %s
            """,
            (post_id,),
        ).fetchone()
    return LinkedInPost(**row) if row else None


def get_pending_post_ids() -> list[int]:
    """Return the ids of every 'pending' post, newest first."""
    with connect() as conn:
        rows = conn.execute(
            "select id from linkedin_posts where status = 'pending' order by id desc"
        ).fetchall()
    return [int(row["id"]) for row in rows]


def insert_post_record(
    topic: str,
    draft_text: str,
    pillar_id: int | None = None,
    status: PostStatus = "pending",
    published_at: datetime | None = None,
) -> int:
    """Insert a post record and return its id."""
    with connect() as conn:
        row = conn.execute(
            """
            insert into linkedin_posts (pillar_id, topic, draft_text, status, published_at)
            values (%s, %s, %s, %s, %s)
            returning id
            """,
            (pillar_id, topic, draft_text, status, published_at),
        ).fetchone()
    if row is None:
        raise RuntimeError("Insert did not return an id.")
    return int(row["id"])


def mark_post_published(post_id: int) -> bool:
    """Mark an 'approved' post as published with the current timestamp.

    Returns False when the row is missing or not 'approved' (for example
    already published), so a post can never be marked published twice.
    """
    with connect() as conn:
        row = conn.execute(
            """
            update linkedin_posts
               set status = 'published',
                   published_at = now()
             where id = %s and status = 'approved'
            returning id
            """,
            (post_id,),
        ).fetchone()
    return row is not None


def set_review_status(post_id: int, new_status: ReviewStatus) -> LinkedInPost:
    """Record a review decision and return the updated post.

    Allowed moves are listed in ``REVIEW_TRANSITIONS``. Setting the status a
    post already has changes nothing, so a repeated approval is harmless.
    Raises ``PostNotFoundError`` or ``InvalidStatusTransitionError``.
    """
    if new_status not in ("approved", "rejected"):
        raise ValueError("new_status must be 'approved' or 'rejected'.")
    with connect() as conn:
        # Lock the row so a concurrent publish or review cannot interleave.
        row = conn.execute(
            f"select {_POST_COLUMNS} from linkedin_posts where id = %s for update",
            (post_id,),
        ).fetchone()
        if row is None:
            raise PostNotFoundError(f"No linkedin_posts row with id {post_id}.")
        current = row["status"]
        if current == new_status:
            return LinkedInPost(**row)
        if new_status not in REVIEW_TRANSITIONS.get(current, frozenset()):
            raise InvalidStatusTransitionError(
                f"Post {post_id} is {current!r} and cannot be set to {new_status!r}."
            )
        updated = conn.execute(
            f"update linkedin_posts set status = %s where id = %s returning {_POST_COLUMNS}",
            (new_status, post_id),
        ).fetchone()
    if updated is None:
        raise RuntimeError("Status update did not return the row.")
    return LinkedInPost(**updated)


def update_pending_draft(
    post_id: int,
    draft_text: str,
    topic: str | None = None,
) -> LinkedInPost:
    """Replace the text (and optionally the topic) of a 'pending' draft.

    Raises ``PostNotFoundError`` or ``PostNotEditableError``.
    """
    with connect() as conn:
        row = conn.execute(
            f"select {_POST_COLUMNS} from linkedin_posts where id = %s for update",
            (post_id,),
        ).fetchone()
        if row is None:
            raise PostNotFoundError(f"No linkedin_posts row with id {post_id}.")
        if row["status"] != "pending":
            raise PostNotEditableError(
                f"Post {post_id} is {row['status']!r}; only 'pending' drafts can be edited."
            )
        updated = conn.execute(
            f"""
            update linkedin_posts
               set draft_text = %s,
                   topic = coalesce(%s, topic)
             where id = %s and status = 'pending'
            returning {_POST_COLUMNS}
            """,
            (draft_text, topic, post_id),
        ).fetchone()
    if updated is None:
        raise RuntimeError("Draft update did not return the row.")
    return LinkedInPost(**updated)


def approve_post(post_id: int) -> LinkedInPost:
    """Mark a pending post as approved so post_to_linkedin.py may publish it."""
    return set_review_status(post_id, "approved")


def reject_post(post_id: int) -> LinkedInPost:
    """Mark a pending or approved post as rejected so it is never published."""
    return set_review_status(post_id, "rejected")
