"""Layout of the ``drafts/`` folder: the one place that knows its file names.

For draft ``<id>``:

- ``draft_<id>.png``             rendered image (attached when publishing)
- ``draft_<id>.json``            image spec it was rendered from
- ``draft_<id>.published.json``  record written once LinkedIn accepted the post
- ``samples/sample_<style>.png`` style samples from ``generate_image.py --samples``
- ``draft_work.txt``             Hermes's scratch file for the draft being checked

Everything in the folder is git-ignored.
"""

from __future__ import annotations

from pathlib import Path

DRAFTS_DIR = Path(__file__).resolve().parent / "drafts"
SAMPLES_DIR = DRAFTS_DIR / "samples"
WORK_FILE = DRAFTS_DIR / "draft_work.txt"


def _stem(draft_id: int | str) -> str:
    key = str(draft_id).strip()
    if not key:
        raise ValueError("draft id must not be empty.")
    return f"draft_{key}"


def image_path(draft_id: int | str) -> Path:
    """``drafts/draft_<id>.png``."""
    return DRAFTS_DIR / f"{_stem(draft_id)}.png"


def spec_path(draft_id: int | str) -> Path:
    """``drafts/draft_<id>.json``."""
    return DRAFTS_DIR / f"{_stem(draft_id)}.json"


def publish_record_path(draft_id: int | str) -> Path:
    """``drafts/draft_<id>.published.json``."""
    return DRAFTS_DIR / f"{_stem(draft_id)}.published.json"


def sample_path(style: str) -> Path:
    """``drafts/samples/sample_<style>.png``."""
    return SAMPLES_DIR / f"sample_{style}.png"
