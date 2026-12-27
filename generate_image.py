"""Render a hand-drawn style LinkedIn image (1200x627) locally with Pillow.

Free and offline: no API calls, no database, no LinkedIn. Each draft gets a
seeded random "hand" (line wobble, tilt, paper, ink colour), so the same draft
id renders the same image and different drafts look different.

Styles
  notebook  ruled paper, handwritten title and 2-4 points
  sticky    2-4 sticky notes, one idea each
  compare   two columns (before/after, A vs B)
  flow      2-5 boxes joined by arrows
  quote     one handwritten line with a caption

Spec (JSON, via --spec FILE or --spec - for stdin):
  {"style": "flow", "title": "How a retry should work",
   "points": ["Fail", "Classify", "Back off", "Escalate"],
   "left": {"label": "Before", "points": ["..."]},
   "right": {"label": "After", "points": ["..."]},
   "quote": "...", "caption": "...", "highlight": 1}

Standalone test:
    .\\.venv\\Scripts\\python.exe .\\generate_image.py --samples
writes one image per style to drafts/samples/sample_<style>.png.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

import draft_files

ROOT = Path(__file__).resolve().parent
FONTS_DIR = ROOT / "assets" / "fonts"
TITLE_FONT = FONTS_DIR / "Caveat.ttf"
BODY_FONT = FONTS_DIR / "PatrickHand-Regular.ttf"

WIDTH, HEIGHT = 1200, 627
SCALE = 2  # draw at 2x, then downsample for smooth strokes
W, H = WIDTH * SCALE, HEIGHT * SCALE

STYLES = ("notebook", "sticky", "compare", "flow", "quote")
MAX_ITEMS = {"notebook": 4, "sticky": 4, "flow": 5, "compare": 4}
MIN_ITEMS = {"notebook": 2, "sticky": 2, "flow": 2, "compare": 1}

PAPERS = ("#FBF8F1", "#F8F5EE", "#FAF7EF", "#F5F1E6")
INKS = ("#262626", "#1F2F5C", "#2E2A26")
ACCENTS = ("#D2553F", "#2F7D5B", "#2B5FA8", "#C98A1B")
HIGHLIGHTS = ("#FFE45C", "#B8F2A0", "#FFC4D6", "#A8DCFF")
NOTE_COLOURS = ("#FFE873", "#FFC7D9", "#B9E3FF", "#CDEFB0", "#FFD8A8")


class SpecError(ValueError):
    """Raised when an image spec is missing fields or has too much content."""


@dataclass
class Spec:
    style: str
    title: str = ""
    points: list[str] = field(default_factory=list)
    left_label: str = "Before"
    left_points: list[str] = field(default_factory=list)
    right_label: str = "After"
    right_points: list[str] = field(default_factory=list)
    quote: str = ""
    caption: str = ""
    highlight: int | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Spec:
        style = str(data.get("style", "")).strip().lower()
        if style not in STYLES:
            raise SpecError(f"style must be one of {', '.join(STYLES)}.")
        left = data.get("left") or {}
        right = data.get("right") or {}
        spec = cls(
            style=style,
            title=str(data.get("title") or "").strip(),
            points=[str(p).strip() for p in data.get("points") or [] if str(p).strip()],
            left_label=str(left.get("label") or "Before").strip(),
            left_points=[str(p).strip() for p in left.get("points") or [] if str(p).strip()],
            right_label=str(right.get("label") or "After").strip(),
            right_points=[str(p).strip() for p in right.get("points") or [] if str(p).strip()],
            quote=str(data.get("quote") or "").strip(),
            caption=str(data.get("caption") or "").strip(),
            highlight=data.get("highlight"),
        )
        spec.validate()
        return spec

    def validate(self) -> None:
        if self.style == "quote":
            if not self.quote:
                raise SpecError("quote style needs 'quote'.")
            if len(self.quote) > 140:
                raise SpecError("Keep the quote to 140 characters or fewer.")
            return
        if self.style == "compare":
            for side, items in (("left", self.left_points), ("right", self.right_points)):
                if not MIN_ITEMS["compare"] <= len(items) <= MAX_ITEMS["compare"]:
                    raise SpecError(f"compare needs 1 to 4 '{side}' points.")
            items = self.left_points + self.right_points
        else:
            lo, hi = MIN_ITEMS[self.style], MAX_ITEMS[self.style]
            if not lo <= len(self.points) <= hi:
                raise SpecError(f"{self.style} needs {lo} to {hi} points.")
            items = self.points
        for item in items:
            if len(item) > 70:
                raise SpecError(f"Shorten this item to 70 characters or fewer: {item!r}")
        if len(self.title) > 70:
            raise SpecError("Keep the title to 70 characters or fewer.")


# --- Drawing primitives -------------------------------------------------------


def _font(path: Path, size: int, weight: int | None = None) -> ImageFont.FreeTypeFont:
    font = ImageFont.truetype(str(path), size * SCALE)
    if weight is not None:
        try:
            font.set_variation_by_axes([weight])
        except (OSError, AttributeError):
            pass
    return font


def _wobble_points(
    p0: tuple[float, float],
    p1: tuple[float, float],
    rng: np.random.Generator,
    amp: float = 2.2,
    overshoot: float = 5.0,
) -> list[tuple[float, float]]:
    """Points along p0->p1 with a smooth hand tremor and slight overshoot."""
    (x0, y0), (x1, y1) = p0, p1
    length = math.hypot(x1 - x0, y1 - y0) or 1.0
    ux, uy = (x1 - x0) / length, (y1 - y0) / length
    over0, over1 = rng.uniform(0, overshoot * SCALE, 2)
    x0, y0 = x0 - ux * over0, y0 - uy * over0
    x1, y1 = x1 + ux * over1, y1 + uy * over1
    n = max(3, int(length / (10 * SCALE)))
    t = np.linspace(0.0, 1.0, n)
    controls = rng.normal(0, amp * SCALE, 5)
    offset = np.interp(t, np.linspace(0, 1, 5), controls)
    offset += rng.normal(0, amp * SCALE * 0.15, n)
    px, py = -uy, ux
    return [
        (x0 + (x1 - x0) * ti + px * oi, y0 + (y1 - y0) * ti + py * oi)
        for ti, oi in zip(t, offset)
    ]


def _line(draw, p0, p1, rng, colour, width=3.0, amp=2.2, overshoot=5.0) -> None:
    pts = _wobble_points(p0, p1, rng, amp, overshoot)
    draw.line(pts, fill=colour, width=max(1, int(width * SCALE)), joint="curve")


def _rect(draw, box, rng, colour, width=3.0, amp=1.8) -> None:
    x0, y0, x1, y1 = box
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    for i in range(4):
        _line(draw, corners[i], corners[(i + 1) % 4], rng, colour, width, amp, 7.0)


def _arrow(draw, p0, p1, rng, colour, width=3.0) -> None:
    _line(draw, p0, p1, rng, colour, width, amp=2.5, overshoot=0)
    angle = math.atan2(p1[1] - p0[1], p1[0] - p0[0])
    head = 16 * SCALE
    for side in (-1, 1):
        a = angle + math.pi + side * rng.uniform(0.42, 0.55)
        tip = (p1[0] + math.cos(a) * head, p1[1] + math.sin(a) * head)
        _line(draw, p1, tip, rng, colour, width, amp=0.6, overshoot=1)


def _underline(draw, x0, x1, y, rng, colour, width=4.0) -> None:
    _line(draw, (x0, y), (x1, y + rng.uniform(-3, 3) * SCALE), rng, colour, width, 1.5, 8)
    if rng.random() < 0.5:  # a second quick stroke, like a marker pass
        _line(draw, (x0 + 10 * SCALE, y + 6 * SCALE), (x1 - 20 * SCALE, y + 5 * SCALE),
              rng, colour, width * 0.7, 1.5, 4)


def _check(draw, x, y, rng, colour, size=18) -> None:
    s = size * SCALE
    _line(draw, (x, y), (x + s * 0.4, y + s * 0.45), rng, colour, 4, 0.6, 1)
    _line(draw, (x + s * 0.4, y + s * 0.45), (x + s, y - s * 0.5), rng, colour, 4, 0.8, 2)


def _cross(draw, x, y, rng, colour, size=16) -> None:
    s = size * SCALE
    _line(draw, (x, y - s / 2), (x + s, y + s / 2), rng, colour, 4, 0.6, 2)
    _line(draw, (x + s, y - s / 2), (x, y + s / 2), rng, colour, 4, 0.6, 2)


def _bullet(draw, x, y, rng, colour, kind: str) -> None:
    if kind == "check":
        _check(draw, x, y, rng, colour, 16)
    elif kind == "dash":
        _line(draw, (x, y), (x + 18 * SCALE, y + rng.uniform(-2, 2) * SCALE), rng, colour, 4, 0.5, 1)
    else:  # dot
        r = rng.uniform(4.5, 6) * SCALE
        draw.ellipse((x + 4 * SCALE - r, y - r, x + 4 * SCALE + r, y + r), fill=colour)


def _highlight(img: Image.Image, box, rng, colour) -> Image.Image:
    """Marker stroke: ragged edges, slight slant, multiplied into the paper like real ink."""
    overlay = Image.new("RGB", img.size, "white")
    d = ImageDraw.Draw(overlay)
    x0, y0, x1, y1 = box
    slant = rng.uniform(-4, 4) * SCALE
    n = max(4, int((x1 - x0) / (14 * SCALE)))
    xs = np.linspace(x0, x1, n)
    top = [(x, y0 + slant * i / n + rng.normal(0, 1.6 * SCALE)) for i, x in enumerate(xs)]
    bottom = [(x, y1 + slant * i / n + rng.normal(0, 1.6 * SCALE)) for i, x in enumerate(xs)][::-1]
    # Rounded, uneven stroke ends.
    end_r = [(x1 + rng.uniform(2, 8) * SCALE, (y0 + y1) / 2 + slant)]
    end_l = [(x0 - rng.uniform(2, 8) * SCALE, (y0 + y1) / 2)]
    d.polygon(top + end_r + bottom + end_l, fill=colour)
    overlay = overlay.filter(ImageFilter.GaussianBlur(1.2 * SCALE))
    alpha = img.getchannel("A")
    out = ImageChops.multiply(img.convert("RGB"), overlay).convert("RGBA")
    out.putalpha(alpha)
    return out


def _wrap(text: str, font: ImageFont.FreeTypeFont, max_width: float) -> list[str]:
    words, lines, line = text.split(), [], ""
    for word in words:
        trial = f"{line} {word}".strip()
        if font.getlength(trial) <= max_width or not line:
            line = trial
        else:
            lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines


def _fit(text: str, path: Path, max_w: float, max_h: float, start: int, minimum: int,
         weight: int | None = None, max_lines: int = 3):
    """Largest font size (in 1x points) at which ``text`` fits the box."""
    for size in range(start, minimum - 1, -2):
        font = _font(path, size, weight)
        lines = _wrap(text, font, max_w)
        line_h = font.size * 1.1
        if len(lines) <= max_lines and line_h * len(lines) <= max_h and all(
            font.getlength(ln) <= max_w for ln in lines
        ):
            return font, lines, line_h
    font = _font(path, minimum, weight)
    lines = _wrap(text, font, max_w)
    return font, lines, font.size * 1.1


def _text(img: Image.Image, lines: list[str], font, xy, colour, line_h,
          angle: float = 0.0, align: str = "left") -> tuple[float, float]:
    """Draw (optionally tilted) text; return its width and height before tilt."""
    widths = [font.getlength(ln) for ln in lines] or [0]
    tw, th = max(widths), line_h * len(lines) + font.size * 0.3
    pad = 20 * SCALE
    layer = Image.new("RGBA", (int(tw + 2 * pad), int(th + 2 * pad)), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    for i, (ln, lw) in enumerate(zip(lines, widths)):
        dx = (tw - lw) / 2 if align == "center" else 0
        d.text((pad + dx, pad + i * line_h), ln, font=font, fill=colour)
    if angle:
        layer = layer.rotate(angle, resample=Image.BICUBIC, expand=True)
    x, y = xy
    ox = (layer.width - (tw + 2 * pad)) / 2 + pad
    oy = (layer.height - (th + 2 * pad)) / 2 + pad
    img.alpha_composite(layer, (int(x - ox), int(y - oy)))
    return tw, th


def _paper(rng: np.random.Generator) -> Image.Image:
    base = Image.new("RGB", (W, H), PAPERS[rng.integers(len(PAPERS))])
    noise = rng.normal(0, 5.5, (H // 4, W // 4)).astype(np.float32)
    grain = Image.fromarray(np.clip(128 + noise, 0, 255).astype(np.uint8)).resize((W, H), Image.BICUBIC)
    grain = grain.filter(ImageFilter.GaussianBlur(2))
    paper = Image.blend(base, Image.merge("RGB", (grain, grain, grain)), 0.06)
    return paper.convert("RGBA")


def _title(img, draw, spec: Spec, rng, ink, accent, x, y, max_w) -> float:
    """Draw the title with a hand underline; return the y below it."""
    if not spec.title:
        return y
    font, lines, lh = _fit(spec.title, TITLE_FONT, max_w, 130 * SCALE, 64, 40, weight=700, max_lines=2)
    tw, th = _text(img, lines, font, (x, y), ink, lh, angle=rng.uniform(-1.2, 0.8))
    _underline(draw, x, x + min(tw, max_w) * rng.uniform(0.55, 0.9), y + th + 2 * SCALE, rng, accent)
    return y + th + 34 * SCALE


# --- Styles ---------------------------------------------------------------------


def _render_notebook(spec: Spec, rng) -> Image.Image:
    img = _paper(rng)
    draw = ImageDraw.Draw(img)
    ink, accent = INKS[rng.integers(len(INKS))], ACCENTS[rng.integers(len(ACCENTS))]
    margin, left = 110 * SCALE, 150 * SCALE
    y = _title(img, draw, spec, rng, ink, accent, left, 38 * SCALE, W - left - 80 * SCALE)
    text_x, max_w = left + 48 * SCALE, W - left - 130 * SCALE

    # Find a font size and rule spacing at which every point sits on the rules,
    # one blank rule between points.
    for size in range(40, 25, -2):
        font = _font(BODY_FONT, size)
        wrapped = [_wrap(p, font, max_w)[:2] for p in spec.points]
        rows = sum(len(w) for w in wrapped) + len(wrapped) - 1
        gap = min(62 * SCALE, (H - y - 30 * SCALE) / (rows + 0.6))
        if gap >= font.size * 1.15:
            break

    first = y + gap * 0.8
    rule = first - gap
    while rule < H:  # rules span the page, aligned to the text baselines
        draw.line([(0, rule), (W, rule + rng.uniform(-1, 1) * SCALE)], fill="#C9D8EA", width=SCALE)
        rule += gap
    draw.line([(margin, 0), (margin + rng.uniform(-2, 2) * SCALE, H)], fill="#E9A3A3", width=SCALE)

    kind = ("dot", "dash", "check")[rng.integers(3)]
    base = first
    for i, lines in enumerate(wrapped):
        if spec.highlight == i:
            tw = max(font.getlength(ln) for ln in lines)
            box = (text_x - 8 * SCALE, base - font.size * 0.72,
                   text_x + tw + 8 * SCALE, base + font.size * 0.12 + gap * (len(lines) - 1))
            img = _highlight(img, box, rng, HIGHLIGHTS[rng.integers(len(HIGHLIGHTS))])
            draw = ImageDraw.Draw(img)
        _bullet(draw, left, base - font.size * 0.3, rng, accent, kind)
        for ln in lines:
            dx, dy = rng.uniform(-2, 2) * SCALE, rng.uniform(-1.5, 1) * SCALE
            draw.text((text_x + dx, base + dy), ln, font=font, fill=ink, anchor="ls")
            base += gap
        base += gap
    return img


def _render_sticky(spec: Spec, rng) -> Image.Image:
    img = _paper(rng)
    draw = ImageDraw.Draw(img)
    ink, accent = INKS[rng.integers(len(INKS))], ACCENTS[rng.integers(len(ACCENTS))]
    y = _title(img, draw, spec, rng, ink, accent, 70 * SCALE, 30 * SCALE, W - 140 * SCALE)
    n = len(spec.points)
    gap = (36 if n > 2 else 70) * SCALE
    # A note tilted up to 5 degrees is ~9% taller than its side, so leave room for
    # that plus a margin; cap the size so two or three notes still look like notes.
    size = min(
        (W - 2 * 70 * SCALE - gap * (n - 1)) / n,
        (H - y - 70 * SCALE) / 1.1,
        330 * SCALE,
    )
    total = size * n + gap * (n - 1)
    x = (W - total) / 2
    colours = list(rng.permutation(NOTE_COLOURS))
    for i, point in enumerate(spec.points):
        colour = Image.new("RGB", (1, 1), colours[i % len(colours)]).getpixel((0, 0))
        note = Image.new("RGBA", (int(size), int(size)), (*colour, 255))
        nd = ImageDraw.Draw(note)
        glue = tuple(int(c * 0.95) for c in colour)  # slightly darker adhesive strip
        nd.rectangle((0, 0, size, size * 0.12), fill=(*glue, 255))
        font, lines, lh = _fit(point, BODY_FONT, size * 0.8, size * 0.72, 44, 24, max_lines=4)
        block = lh * len(lines)
        for j, ln in enumerate(lines):
            lw = font.getlength(ln)
            nd.text(((size - lw) / 2, (size - block) / 2 + j * lh), ln, font=font, fill=ink)
        angle = rng.uniform(-5, 5)
        pad = int(40 * SCALE)  # room for the blur so the shadow never gets clipped
        shadow = Image.new("RGBA", (int(size) + 2 * pad, int(size) + 2 * pad), (0, 0, 0, 0))
        drop = 8 * SCALE
        ImageDraw.Draw(shadow).rectangle(
            (pad + 4 * SCALE, pad + drop, pad + size - 2 * SCALE, pad + size + drop * 0.6),
            fill=(60, 45, 20, 70),
        )
        shadow = shadow.filter(ImageFilter.GaussianBlur(9 * SCALE)).rotate(angle, resample=Image.BICUBIC, expand=True)
        rotated = note.rotate(angle, resample=Image.BICUBIC, expand=True)
        cx = x + size / 2
        cy = y + (H - y) / 2 - 15 * SCALE + rng.uniform(-10, 10) * SCALE
        # Centre both layers on the same point.
        img.alpha_composite(shadow, (int(cx - shadow.width / 2), int(cy - shadow.height / 2)))
        img.alpha_composite(rotated, (int(cx - rotated.width / 2), int(cy - rotated.height / 2)))
        x += size + gap
    return img


def _render_compare(spec: Spec, rng) -> Image.Image:
    img = _paper(rng)
    draw = ImageDraw.Draw(img)
    ink, accent = INKS[rng.integers(len(INKS))], ACCENTS[rng.integers(len(ACCENTS))]
    y = _title(img, draw, spec, rng, ink, accent, 70 * SCALE, 30 * SCALE, W - 140 * SCALE)
    mid = W / 2 + rng.uniform(-8, 8) * SCALE
    _line(draw, (mid, y - 5 * SCALE), (mid, H - 40 * SCALE), rng, "#8A8A8A", 2.5, 2.5, 4)
    col_w = W / 2 - 130 * SCALE
    rows = max(len(spec.left_points), len(spec.right_points), 1)
    slot = min((H - y - 110 * SCALE) / rows, 100 * SCALE)
    # Centre the label + items block in the space under the title, so short
    # lists don't leave the bottom of the card empty.
    block_h = 80 * SCALE + (rows - 1) * slot + 60 * SCALE
    y += max(0.0, (H - 30 * SCALE - y - block_h) / 2)
    for side, (label, items) in enumerate(((spec.left_label, spec.left_points),
                                           (spec.right_label, spec.right_points))):
        x0 = (90 if side == 0 else 60) * SCALE + side * W / 2
        hfont = _font(TITLE_FONT, 46, weight=700)
        mark = _cross if side == 0 else _check
        mark_colour = "#C0392B" if side == 0 else "#2F7D5B"
        mark(draw, x0, y + 30 * SCALE, rng, mark_colour, 22)
        _text(img, [label], hfont, (x0 + 40 * SCALE, y), ink, hfont.size * 1.1, angle=rng.uniform(-1.5, 1.5))
        for i, item in enumerate(items):
            font, lines, lh = _fit(item, BODY_FONT, col_w, slot * 0.85, 36, 24, max_lines=2)
            ty = y + 80 * SCALE + i * slot
            _bullet(draw, x0, ty + lh * 0.55, rng, mark_colour if side else "#7A7A7A", "dash")
            _text(img, lines, font, (x0 + 36 * SCALE, ty), ink, lh, angle=rng.uniform(-0.8, 0.8))
    return img


def _render_flow(spec: Spec, rng) -> Image.Image:
    img = _paper(rng)
    draw = ImageDraw.Draw(img)
    ink, accent = INKS[rng.integers(len(INKS))], ACCENTS[rng.integers(len(ACCENTS))]
    y = _title(img, draw, spec, rng, ink, accent, 70 * SCALE, 30 * SCALE, W - 140 * SCALE)
    n = len(spec.points)
    arrow_w = 70 * SCALE
    box_w = (W - 2 * 60 * SCALE - arrow_w * (n - 1)) / n
    box_h = min(220 * SCALE, (H - y - 60 * SCALE) * 0.7)
    cy = y + (H - y - 40 * SCALE) / 2
    x = 60 * SCALE
    for i, step in enumerate(spec.points):
        top = cy - box_h / 2 + rng.uniform(-12, 12) * SCALE
        box = (x, top, x + box_w, top + box_h)
        font, lines, lh = _fit(step, BODY_FONT, box_w * 0.82, box_h * 0.75, 40, 22, max_lines=4)
        block = lh * len(lines)
        tw = max(font.getlength(ln) for ln in lines)
        if spec.highlight == i:  # marker stroke behind the words, not the whole box
            ty = top + (box_h - block) / 2
            img = _highlight(img, (x + (box_w - tw) / 2 - 10 * SCALE, ty + lh * 0.1,
                                   x + (box_w + tw) / 2 + 10 * SCALE, ty + block + lh * 0.05),
                             rng, HIGHLIGHTS[rng.integers(len(HIGHLIGHTS))])
            draw = ImageDraw.Draw(img)
        _rect(draw, box, rng, ink, 3.2)
        _text(img, lines, font, (x + (box_w - tw) / 2, top + (box_h - block) / 2 - 6 * SCALE), ink, lh,
              angle=rng.uniform(-1.5, 1.5), align="center")
        if i < n - 1:
            ay = cy + rng.uniform(-8, 8) * SCALE
            _arrow(draw, (x + box_w + 12 * SCALE, ay), (x + box_w + arrow_w - 12 * SCALE, ay), rng, accent, 3.5)
        x += box_w + arrow_w
    if spec.caption:
        font, lines, lh = _fit(spec.caption, BODY_FONT, W - 160 * SCALE, 60 * SCALE, 32, 22, max_lines=1)
        _text(img, lines, font, (80 * SCALE, H - 70 * SCALE), "#555555", lh, angle=rng.uniform(-1, 1))
    return img


def _render_quote(spec: Spec, rng) -> Image.Image:
    img = _paper(rng)
    draw = ImageDraw.Draw(img)
    ink, accent = INKS[rng.integers(len(INKS))], ACCENTS[rng.integers(len(ACCENTS))]
    max_w = W - 260 * SCALE
    font, lines, lh = _fit(spec.quote, TITLE_FONT, max_w, H * 0.55, 96, 50, weight=600, max_lines=3)
    block = lh * len(lines)
    top = (H - block) / 2 - 30 * SCALE
    tw, th = _text(img, lines, font, (130 * SCALE, top), ink, lh, angle=rng.uniform(-1.5, 1))
    _underline(draw, 130 * SCALE, 130 * SCALE + tw * rng.uniform(0.35, 0.7), top + th + 6 * SCALE, rng, accent, 5)
    if spec.caption:
        cfont = _font(BODY_FONT, 30)
        _text(img, [f"\u2014 {spec.caption}"], cfont, (140 * SCALE, top + th + 40 * SCALE), "#555555", cfont.size * 1.1)
    return img


RENDERERS = {
    "notebook": _render_notebook,
    "sticky": _render_sticky,
    "compare": _render_compare,
    "flow": _render_flow,
    "quote": _render_quote,
}


def seed_for(draft_id: int | str) -> int:
    """Stable seed per draft id, so a re-render looks the same."""
    return zlib.crc32(str(draft_id).encode("utf-8"))


def draft_image_path(draft_id: int | str) -> Path:
    try:
        return draft_files.image_path(draft_id)
    except ValueError as exc:
        raise SpecError(str(exc)) from exc


def render(spec: Spec, seed: int) -> Image.Image:
    rng = np.random.default_rng(seed)
    img = RENDERERS[spec.style](spec, rng)
    return img.convert("RGB").resize((WIDTH, HEIGHT), Image.LANCZOS)


def generate_post_image(
    spec: Spec | dict[str, Any],
    draft_id: int | str,
    output_path: Path | None = None,
    seed: int | None = None,
) -> Path:
    """Render ``spec`` and save it; return the PNG path."""
    if not isinstance(spec, Spec):
        spec = Spec.from_dict(spec)
    path = output_path or draft_image_path(draft_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    image = render(spec, seed_for(draft_id) if seed is None else seed)
    tmp = path.with_suffix(".tmp.png")
    image.save(tmp, "PNG", optimize=True)
    tmp.replace(path)  # never leave a half-written image at the target
    return path


SAMPLES: dict[str, dict[str, Any]] = {
    "notebook": {"style": "notebook", "title": "Retrying is not recovering",
                 "points": ["A retry replays the step", "Recovery restores state",
                            "Checkpoint before side effects", "Log what you recovered"],
                 "highlight": 1},
    "sticky": {"style": "sticky", "title": "What I check before blaming the bot",
               "points": ["Did the input change?", "Is the target app slow today?",
                          "Was it ever tested on this data?"]},
    "compare": {"style": "compare", "title": "Exception handling",
                "left": {"label": "Before", "points": ["Retry everything 3x", "Alert on every failure"]},
                "right": {"label": "After", "points": ["Retry only transient errors", "Send business errors to a person"]}},
    "flow": {"style": "flow", "title": "How a failed queue item should move",
             "points": ["Fail", "Classify the error", "Back off and retry", "Hand to a person"],
             "highlight": 1, "caption": "Most of the value is in step 2."},
    "quote": {"style": "quote", "quote": "Clock time is useful context. It is not a sequence.",
              "caption": "lesson from a 2am incident"},
}


def _emit(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=True))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Render a hand-drawn LinkedIn image (no API calls).")
    parser.add_argument("--draft-id", help="draft id used in the filename and the seed")
    parser.add_argument("--spec", help="JSON spec file, or - for stdin")
    parser.add_argument("--style", choices=STYLES, help="quick mode: style without a spec file")
    parser.add_argument("--title", default="")
    parser.add_argument("--point", action="append", dest="points", default=[], help="repeatable")
    parser.add_argument("--quote", default="")
    parser.add_argument("--caption", default="")
    parser.add_argument("--seed", type=int, help="override the per-draft seed for a new look")
    parser.add_argument("--output", type=Path, help="explicit output path")
    parser.add_argument("--samples", action="store_true", help="write drafts/samples/sample_<style>.png for every style")
    args = parser.parse_args(argv)

    try:
        if args.samples:
            paths = [
                str(generate_post_image(data, f"sample_{name}", draft_files.sample_path(name), args.seed))
                for name, data in SAMPLES.items()
            ]
            _emit({"ok": True, "paths": paths})
            return 0
        if args.draft_id is None or not args.draft_id.strip():
            raise SpecError("--draft-id is required and must not be empty.")
        if args.spec:
            raw = sys.stdin.buffer.read() if args.spec == "-" else Path(args.spec).read_bytes()
            data = json.loads(raw.decode("utf-8"))
        elif args.style:
            data = {"style": args.style, "title": args.title, "points": args.points,
                    "quote": args.quote, "caption": args.caption}
        else:
            raise SpecError("Provide --spec, --style, or --samples.")
        spec = Spec.from_dict(data)
        path = generate_post_image(spec, args.draft_id.strip(), args.output, args.seed)
    except (SpecError, json.JSONDecodeError, OSError) as exc:
        _emit({"ok": False, "error": str(exc), "error_type": type(exc).__name__})
        return 1
    _emit({"ok": True, "path": str(path), "style": spec.style, "size": [WIDTH, HEIGHT]})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
