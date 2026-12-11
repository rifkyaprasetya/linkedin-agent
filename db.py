"""PostgreSQL helpers for the LinkedIn agent.

Environment variables are read from ``HERMES_ENV_FILE`` when set, otherwise
from ``%LOCALAPPDATA%\\hermes\\.env`` (``~/.hermes/.env`` on non-Windows).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import psycopg
from dotenv import load_dotenv
from psycopg.rows import dict_row

CONNECT_TIMEOUT_SECONDS = 10

PostStatus = Literal["pending", "approved", "rejected", "published"]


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


def _default_env_file() -> Path:
    local_appdata = os.environ.get("LOCALAPPDATA")
    if local_appdata:
        return Path(local_appdata) / "hermes" / ".env"
    return Path.home() / ".hermes" / ".env"


ENV_FILE = (
    Path(os.environ["HERMES_ENV_FILE"]).expanduser()
    if os.environ.get("HERMES_ENV_FILE")
    else _default_env_file()
)

load_dotenv(ENV_FILE, override=False)


def get_database_url() -> str:
    """Return ``DATABASE_URL`` or raise a clear error if it is not configured."""
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError(
            f"DATABASE_URL is not set. Add it to {ENV_FILE} or export it in your environment."
        )
    return url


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
    """Mark a post as published with the current timestamp. Returns False if missing."""
    with connect() as conn:
        row = conn.execute(
            """
            update linkedin_posts
               set status = 'published',
                   published_at = now()
             where id = %s
            returning id
            """,
            (post_id,),
        ).fetchone()
    return row is not None
