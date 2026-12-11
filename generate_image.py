"""Generate a 1200x627 LinkedIn summary card locally.

Uses matplotlib with the non-interactive Agg backend, so it is free, offline
and consumes no API quota. This module never connects to PostgreSQL or
LinkedIn.

Standalone test:
    .\\.venv\\Scripts\\python.exe .\\generate_image.py
writes ``drafts/draft_test.png``.
"""

from __future__ import annotations

import argparse
import textwrap
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt  # noqa: E402  (must come after matplotlib.use)
from matplotlib.patches import Rectangle  # noqa: E402

from workflow import MANDATORY_CLOSING_LINE, get_draft_image_path  # noqa: E402

CARD_WIDTH_PX = 1200
CARD_HEIGHT_PX = 627
DPI = 100
MAX_TAKEAWAYS = 4

BACKGROUND = "#0B1F33"
ACCENT = "#2DD4BF"
TITLE_COLOR = "#F8FAFC"
BODY_COLOR = "#CBD5E1"
MUTED_COLOR = "#94A3B8"
DIVIDER_COLOR = "#1E3A52"

DRAFTS_DIR = Path(__file__).resolve().parent / "drafts"

DEFAULT_TOPIC = "Retrying a workflow step is not the same as recovering it"
DEFAULT_TAKEAWAYS = [
    "A retry replays the step; recovery restores state and intent.",
    "Checkpoint before the side effect, not after it.",
    "Keep recovery idempotent so a retry is always safe.",
    "Log recovered state, not just attempt counts.",
]


def _wrap(text: str, width: int) -> str:
    return "\n".join(textwrap.wrap(text.strip(), width=width)) or text.strip()


def draft_image_path(draft_id: int | str) -> Path:
    """Resolve ``drafts/draft_<id>.png`` for a numeric or test id."""
    if isinstance(draft_id, int):
        return get_draft_image_path(draft_id)
    return DRAFTS_DIR / f"draft_{draft_id}.png"


def generate_post_image(
    topic: str,
    takeaways: list[str],
    draft_id: int | str = "test",
    output_path: Path | None = None,
) -> Path:
    """Render the card and return the path of the written PNG."""
    path = output_path or draft_image_path(draft_id)
    path.parent.mkdir(parents=True, exist_ok=True)

    fig = plt.figure(figsize=(CARD_WIDTH_PX / DPI, CARD_HEIGHT_PX / DPI), dpi=DPI)
    fig.patch.set_facecolor(BACKGROUND)
    ax = fig.add_axes((0, 0, 1, 1))
    ax.set_axis_off()
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)

    # Header.
    ax.add_patch(Rectangle((0.06, 0.855), 0.08, 0.011, color=ACCENT))
    ax.text(
        0.06,
        0.9,
        "LINKEDIN SUMMARY",
        fontsize=12,
        fontweight="bold",
        color=ACCENT,
        va="center",
    )
    ax.text(
        0.06,
        0.79,
        _wrap(topic, 52),
        fontsize=27,
        fontweight="bold",
        color=TITLE_COLOR,
        va="top",
        linespacing=1.25,
    )

    # Up to four concise takeaways.
    items = [item.strip() for item in takeaways if item.strip()][:MAX_TAKEAWAYS]
    y = 0.55
    for index, item in enumerate(items, start=1):
        ax.text(
            0.065,
            y,
            f"{index:02d}",
            fontsize=14,
            fontweight="bold",
            color=ACCENT,
            va="top",
        )
        ax.text(
            0.115,
            y,
            _wrap(item, 70),
            fontsize=16,
            color=BODY_COLOR,
            va="top",
            linespacing=1.3,
        )
        y -= 0.115

    # Footer.
    ax.plot([0.06, 0.94], [0.095, 0.095], color=DIVIDER_COLOR, linewidth=1.0)
    ax.text(
        0.06,
        0.045,
        MANDATORY_CLOSING_LINE,
        fontsize=10.5,
        color=MUTED_COLOR,
        va="center",
    )

    fig.savefig(path, dpi=DPI, facecolor=fig.get_facecolor())
    plt.close(fig)
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate a local LinkedIn summary card (no API calls)."
    )
    parser.add_argument(
        "--draft-id",
        default="test",
        help="draft id used in the filename (default: test)",
    )
    parser.add_argument("--topic", default=DEFAULT_TOPIC, help="card headline")
    parser.add_argument(
        "--takeaway",
        action="append",
        dest="takeaways",
        help="key takeaway; repeat up to 4 times",
    )
    parser.add_argument("--output", type=Path, help="explicit output path")
    args = parser.parse_args(argv)

    draft_id: int | str = int(args.draft_id) if args.draft_id.isdigit() else args.draft_id
    path = generate_post_image(
        topic=args.topic,
        takeaways=args.takeaways or DEFAULT_TAKEAWAYS,
        draft_id=draft_id,
        output_path=args.output,
    )
    print(f"Saved {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
