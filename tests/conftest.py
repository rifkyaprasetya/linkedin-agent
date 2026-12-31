"""Shared fixtures. Every test is offline: no Neon, no LinkedIn, no real drafts/ folder."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path

# Before any project module is imported: point config at an env file that does
# not exist, and drop credentials inherited from the shell, so nothing real loads.
os.environ["HERMES_ENV_FILE"] = str(Path(__file__).parent / "no-such-file.env")
for _name in ("DATABASE_URL", "LINKEDIN_ACCESS_TOKEN", "LINKEDIN_AUTHOR_URN", "LINKEDIN_API_VERSION",
              "LINKEDIN_PUBLISHING_ENABLED"):
    os.environ.pop(_name, None)

import pytest  # noqa: E402
import requests  # noqa: E402

import db  # noqa: E402
import draft_files  # noqa: E402
from db import ContentPillar, LinkedInPost  # noqa: E402

GOOD_DRAFT = """Last week our invoice bot stopped on a vendor portal that had been fine for months. 🧾

The portal had added a cookie banner. Nothing in the log said so; the bot just waited for a button hidden behind it.

What helped was a screenshot on every failed wait. It took ten seconds to see the banner, after an hour of reading logs.

Now each wait in that workflow has a deadline, a screenshot when it expires, and a message naming the element it expected. 🔍

The fix itself was two lines. Finding it was the expensive part.

This post is generated and posted by agent."""

NOW = datetime(2026, 12, 27, 9, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def offline(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail loudly if a test reaches the database or the network."""

    def no_db(*_a, **_k):
        raise AssertionError("tests must not open a database connection")

    def no_http(*_a, **_k):
        raise AssertionError("tests must not make HTTP requests")

    monkeypatch.setattr(db, "connect", no_db)
    monkeypatch.setattr(requests.Session, "request", no_http)


@pytest.fixture(autouse=True)
def tmp_drafts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Redirect drafts/ to a temporary folder for every test."""
    folder = tmp_path / "drafts"
    monkeypatch.setattr(draft_files, "DRAFTS_DIR", folder)
    monkeypatch.setattr(draft_files, "SAMPLES_DIR", folder / "samples")
    monkeypatch.setattr(draft_files, "WORK_FILE", folder / "draft_work.txt")
    return folder


@pytest.fixture
def good_draft() -> str:
    return GOOD_DRAFT


def make_post(post_id: int, text: str = GOOD_DRAFT, status: str = "pending",
              topic: str | None = None, pillar_id: int | None = 1) -> LinkedInPost:
    return LinkedInPost(
        id=post_id, pillar_id=pillar_id, topic=topic or f"Topic {post_id}",
        draft_text=text, status=status, published_at=None, created_at=NOW,
    )


def make_pillar(pillar_id: int, name: str, active: bool = True) -> ContentPillar:
    return ContentPillar(
        id=pillar_id, pillar_name=name, angle_instructions=f"Angle for {name}.",
        active=active, created_at=NOW,
    )
