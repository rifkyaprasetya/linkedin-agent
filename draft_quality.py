"""Deterministic quality checks for LinkedIn drafts (no database, no network).

The voice guide lives in ``content/voice.md``; this module enforces the parts
of it that can be measured. ``check_draft`` returns errors (the draft must be
revised) and warnings (worth a second look).
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

MANDATORY_CLOSING_LINE = "This post is generated and posted by agent."
VOICE_GUIDE_PATH = Path(__file__).resolve().parent / "content" / "voice.md"

EMOJI_MIN, EMOJI_MAX = 2, 3
MAX_HASHTAGS = 2
BODY_CHARS_MIN, BODY_CHARS_MAX = 500, 1300
LINKEDIN_MAX_CHARS = 3000
MAX_LIST_ITEMS = 4
MAX_PARAGRAPH_SENTENCES = 3
MAX_PARAGRAPH_CHARS = 320
MAX_DASHES = 1

# Phrases that read as machine-written or as LinkedIn boilerplate.
AI_PHRASES: tuple[str, ...] = (
    r"in today'?s (?:fast[- ]paced|digital|ever[- ]changing) (?:world|landscape|age)",
    r"in today'?s world",
    r"ever[- ]evolving",
    r"game[- ]changer",
    r"\bdelv(?:e|es|ing)\b",
    r"let'?s dive in",
    r"dive into",
    r"unlock(?:ing)? the (?:power|potential|secrets?)",
    r"\bunleash",
    r"harness(?:ing)? the power",
    r"elevate your",
    r"navigat(?:e|ing) the (?:complexities|landscape|world)",
    r"\btapestry\b",
    r"\ba testament to\b",
    r"it'?s (?:important|worth) (?:to note|noting)",
    r"\bin conclusion\b",
    r"at the end of the day",
    r"buckle up",
    r"here'?s the (?:kicker|thing)",
    r"secret sauce",
    r"\brevolutioni[sz]e",
    r"cutting[- ]edge",
    r"\bseamless(?:ly)?\b",
    r"\bsynerg",
    r"paradigm shift",
    r"plays? a (?:crucial|pivotal|vital) role",
    r"\ba myriad of\b",
    r"\b(?:it'?s|is) not just (?:about )?",
    r"i'?m (?:thrilled|excited|humbled) to (?:share|announce)",
    r"let that sink in",
    r"\bagree\?\s*$",
    r"thoughts\?\s*$",
)
_AI_PHRASE_RES = [re.compile(p, re.IGNORECASE | re.MULTILINE) for p in AI_PHRASES]
_QUOTE_FOLD = str.maketrans({"\u2018": "'", "\u2019": "'", "\u02bc": "'", "\u201c": '"', "\u201d": '"'})

# A first-person moment: something that happened to the writer, not a hypothetical
# ("I'd check...") or a general rule ("I watch...").
_PAST_VERBS = (
    r"(?!(?:need|feed|proceed|succeed|exceed|speed|seed|bleed|breed|heed|embed)\b)\w+ed|"
    r"was|were|had|did|saw|made|found|broke|got|ran|wrote|built|took|lost|spent|"
    r"thought|knew|told|said|went|came|left|kept|caught|shipped|learnt|felt|stopped|"
    r"started|began|chose|forgot|hit|read|sent|won|paid|sat|stood|fell|led|gave|threw"
)
_MOMENT_RES = (
    re.compile(rf"\b(?:i|we)\s+(?:(?:just|finally|once|recently|never|actually|then|first)\s+)?(?:{_PAST_VERBS})\b", re.I),
    re.compile(r"\b(?:i|we)\s*'(?:ve|d)\s+(?:been|seen|had|learned|learnt|spent|watched|shipped|broken|built|found|made)\b", re.I),
    re.compile(r"\b(?:i|we)\s+used\s+to\b", re.I),
    re.compile(r"\b(?:my|our)\s+(?:team|bot|first|last|old|client|manager)\b", re.I),
    re.compile(r"\blast\s+(?:week|month|year|quarter|sprint|night|friday|monday|time)\b", re.I),
    re.compile(r"\b(?:yesterday|this (?:week|morning|month)|earlier this (?:week|month|year))\b", re.I),
    re.compile(r"\b(?:\w+|\d+)\s+(?:days|weeks|months|years)\s+ago\b", re.I),
)


def has_first_person_moment(text: str) -> bool:
    """True if the text recounts something that happened to the writer."""
    plain = text.translate(_QUOTE_FOLD)
    return any(r.search(plain) for r in _MOMENT_RES)


_LIST_ITEM_RE =re.compile(r"^\s*(?:[-*\u2022\u25aa\u25cf\u2013]|\d+[.)])\s+\S")
_HASHTAG_RE = re.compile(r"(?<![\w&])#[A-Za-z][\w]*")
_SENTENCE_END_RE = re.compile(r"[.!?]+(?:\s|$)")

_ZWJ = 0x200D
_VARIATION_SELECTORS = {0xFE0E, 0xFE0F}
_SKIN_TONES = range(0x1F3FB, 0x1F400)
_KEYCAP = 0x20E3
_REGIONAL = range(0x1F1E6, 0x1F200)
_EMOJI_RANGES = (
    range(0x1F000, 0x1FB00),
    range(0x2600, 0x27C0),
    range(0x2300, 0x2400),
    range(0x2B00, 0x2C00),
)


def _is_emoji(cp: int) -> bool:
    return any(cp in r for r in _EMOJI_RANGES)


def find_emoji(text: str) -> list[str]:
    """Return each emoji as a person sees it: ZWJ sequences, flags and modifiers stay whole."""
    found: list[str] = []
    chars = [ord(c) for c in text]
    i = 0
    while i < len(chars):
        cp = chars[i]
        start = i
        # Keycap: digit, # or * + optional FE0F + U+20E3 (e.g. 1️⃣).
        if chr(cp) in "0123456789#*":
            j = i + 1
            if j < len(chars) and chars[j] in _VARIATION_SELECTORS:
                j += 1
            if j < len(chars) and chars[j] == _KEYCAP:
                found.append(text[start : j + 1])
                i = j + 1
                continue
        if cp in _REGIONAL:
            i += 2 if i + 1 < len(chars) and chars[i + 1] in _REGIONAL else 1
            found.append(text[start:i])
            continue
        if _is_emoji(cp):
            i += 1
            # Swallow modifiers and anything joined by ZWJ into this emoji.
            while i < len(chars):
                nxt = chars[i]
                if nxt in _VARIATION_SELECTORS or nxt in _SKIN_TONES or nxt == _KEYCAP:
                    i += 1
                elif nxt == _ZWJ and i + 1 < len(chars):
                    i += 2
                else:
                    break
            found.append(text[start:i])
            continue
        i += 1
    return found


def _emoji_key(emoji: str) -> str:
    """Compare emoji without variation selectors or skin tones (⚠ and ⚠️ are one emoji)."""
    return "".join(c for c in emoji if ord(c) not in _VARIATION_SELECTORS and ord(c) not in _SKIN_TONES)


def count_emoji(text: str) -> int:
    """Count emoji as a person sees them: ZWJ sequences, flags and modifiers count once."""
    return len(find_emoji(text))


def split_body(text: str) -> tuple[str, bool]:
    """Return (body without closing line, whether the text ends with the closing line)."""
    stripped = text.rstrip()
    if stripped.endswith(MANDATORY_CLOSING_LINE):
        body = stripped[: -len(MANDATORY_CLOSING_LINE)].rstrip()
        return body, True
    return stripped, False


def ensure_footer(text: str) -> str:
    """Return ``text`` ending with exactly one mandatory closing line, on its own line.

    An existing closing line is removed and re-appended, so the result is
    normalized rather than duplicated.
    """
    body, _ = split_body(text)
    if not body:
        return MANDATORY_CLOSING_LINE
    return f"{body}\n\n{MANDATORY_CLOSING_LINE}"


def _paragraphs(body: str) -> list[str]:
    return [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]


@dataclass(frozen=True)
class DraftStructure:
    """Measurable shape of a draft, used to spot posts that all look alike."""

    chars: int
    emoji: int
    hashtags: int
    list_items: int
    ends_with_question: bool
    has_moment: bool
    emoji_used: tuple[str, ...] = ()

    @property
    def has_list(self) -> bool:
        return self.list_items >= 3


def describe(text: str) -> DraftStructure:
    body, _ = split_body(text)
    lines = body.splitlines()
    last_line = next((ln.strip() for ln in reversed(lines) if ln.strip()), "")
    # Ignore trailing hashtags, emoji and spaces when looking for a final "?".
    last_line = _HASHTAG_RE.sub("", last_line)
    tail = "".join(
        c for c in last_line
        if not (_is_emoji(ord(c)) or ord(c) in _VARIATION_SELECTORS or ord(c) == _ZWJ)
    ).rstrip()
    emoji_found = find_emoji(body)
    return DraftStructure(
        chars=len(body),
        emoji=len(emoji_found),
        hashtags=len(_HASHTAG_RE.findall(body)),
        list_items=sum(1 for ln in lines if _LIST_ITEM_RE.match(ln)),
        ends_with_question=tail.endswith("?"),
        has_moment=has_first_person_moment(body),
        emoji_used=tuple(dict.fromkeys(emoji_found)),
    )


@dataclass
class QualityReport:
    passed: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    structure: DraftStructure | None = None

    def as_dict(self) -> dict[str, Any]:
        data = asdict(self)
        if self.structure is not None:
            data["structure"]["has_list"] = self.structure.has_list
        return data


def check_draft(text: str, recent_texts: list[str] | None = None) -> QualityReport:
    """Check a draft against the voice rules.

    ``recent_texts`` are earlier posts, newest first; they are used to warn when
    this draft repeats the structure of the last two or the emoji of the last one.
    """
    errors: list[str] = []
    warnings: list[str] = []
    body, has_closing = split_body(text)
    structure = describe(text)

    if not has_closing:
        errors.append(f"The last line must be exactly: {MANDATORY_CLOSING_LINE}")
    elif not text.rstrip()[: -len(MANDATORY_CLOSING_LINE)].endswith("\n\n"):
        warnings.append("Put a blank line before the closing line.")
    if not body:
        errors.append("The post has no body text.")

    if not EMOJI_MIN <= structure.emoji <= EMOJI_MAX:
        errors.append(
            f"Use {EMOJI_MIN} to {EMOJI_MAX} emoji; found {structure.emoji}."
        )
    if structure.hashtags > MAX_HASHTAGS:
        errors.append(f"Use at most {MAX_HASHTAGS} hashtags; found {structure.hashtags}.")

    # Curly quotes (common in model output) would slip past patterns written with '.
    plain = body.translate(_QUOTE_FOLD)
    for pattern in _AI_PHRASE_RES:
        match = pattern.search(plain)
        if match:
            errors.append(f"Rephrase in your own words: {match.group(0).strip()!r}.")

    total = len(text.rstrip())
    if total > LINKEDIN_MAX_CHARS:
        errors.append(f"The post is {total} characters; LinkedIn allows {LINKEDIN_MAX_CHARS}.")
    if body and not BODY_CHARS_MIN <= structure.chars <= BODY_CHARS_MAX:
        warnings.append(
            f"Body is {structure.chars} characters; aim for "
            f"{BODY_CHARS_MIN} to {BODY_CHARS_MAX}."
        )

    dashes = body.count("\u2014") + body.count(" \u2013 ")
    if dashes > MAX_DASHES:
        warnings.append(
            f"{dashes} long dashes; use commas, colons or full stops for most of them."
        )

    if body and not structure.has_moment:
        warnings.append(
            "No first-person moment. Add one the user really had (\"Last week I...\", "
            "\"We shipped...\"); if you know none, ask the user for one in the review "
            "message. Never invent it."
        )

    if structure.list_items > MAX_LIST_ITEMS:
        warnings.append(
            f"The list has {structure.list_items} items; keep it to {MAX_LIST_ITEMS} or fewer."
        )

    for para in _paragraphs(body):
        if any(_LIST_ITEM_RE.match(ln) for ln in para.splitlines()):
            continue
        sentences = len(_SENTENCE_END_RE.findall(para))
        if sentences > MAX_PARAGRAPH_SENTENCES or len(para) > MAX_PARAGRAPH_CHARS:
            warnings.append(f"Split this long paragraph: {para[:60]!r}...")

    recent = [describe(t) for t in (recent_texts or [])[:2]]
    if recent:
        last = {_emoji_key(e) for e in recent[0].emoji_used}
        repeated = [e for e in structure.emoji_used if _emoji_key(e) in last]
        if repeated:
            warnings.append(
                f"The last post also used {' '.join(repeated)}; pick different emoji."
            )
    if len(recent) == 2:
        if structure.has_list and all(r.has_list for r in recent):
            warnings.append(
                "The last two posts also used a list; try a story, opinion or comparison."
            )
        if structure.ends_with_question and all(r.ends_with_question for r in recent):
            warnings.append(
                "The last two posts also ended with a question; end on a thought or next step."
            )
        if not structure.ends_with_question and not any(r.ends_with_question for r in recent):
            warnings.append(
                "The last two posts ended on a statement too; end this one with a question "
                "to the reader about their own experience."
            )

    return QualityReport(
        passed=not errors, errors=errors, warnings=warnings, structure=structure
    )


def load_voice_guide() -> str:
    """Return the voice guide text, or an empty string if the file is missing."""
    try:
        return VOICE_GUIDE_PATH.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""
