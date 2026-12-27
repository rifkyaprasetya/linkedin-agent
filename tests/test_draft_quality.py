from __future__ import annotations

import pytest

from draft_quality import (
    MANDATORY_CLOSING_LINE,
    check_draft,
    count_emoji,
    describe,
    ensure_footer,
    find_emoji,
    has_first_person_moment,
)


def with_body(body: str) -> str:
    return f"{body}\n\n{MANDATORY_CLOSING_LINE}"


class TestEnsureFooter:
    def test_appends_the_closing_line_after_a_blank_line(self):
        assert ensure_footer("Hello") == f"Hello\n\n{MANDATORY_CLOSING_LINE}"

    def test_does_not_duplicate_an_existing_closing_line(self):
        text = f"Hello\n{MANDATORY_CLOSING_LINE}\n\n"
        assert ensure_footer(text) == f"Hello\n\n{MANDATORY_CLOSING_LINE}"

    def test_empty_text_becomes_just_the_closing_line(self):
        assert ensure_footer("   ") == MANDATORY_CLOSING_LINE


class TestEmoji:
    def test_counts_graphemes_not_code_points(self):
        # keycap, flag, ZWJ sequence, skin-toned thumbs up
        assert count_emoji("1\ufe0f\u20e3 \U0001F1EE\U0001F1E9 \U0001F469\u200d\U0001F4BB \U0001F44D\U0001F3FD") == 4

    def test_find_emoji_keeps_order(self):
        assert find_emoji("a 🔁 b ⚠️ c") == ["🔁", "⚠️"]


class TestCheckDraft:
    def test_good_draft_passes(self, good_draft):
        report = check_draft(good_draft)
        assert report.passed, report.errors
        assert report.structure.has_moment

    def test_missing_closing_line_is_an_error(self, good_draft):
        report = check_draft(good_draft.replace(MANDATORY_CLOSING_LINE, ""))
        assert not report.passed
        assert any("last line must be exactly" in e for e in report.errors)

    @pytest.mark.parametrize("emoji", ["", "🔍", "🔍🧾⚙️🚀"])
    def test_emoji_outside_two_to_three_is_an_error(self, good_draft, emoji):
        body = good_draft.replace("🧾", "").replace("🔍", "") + ""
        text = body.replace(MANDATORY_CLOSING_LINE, f"{emoji}\n\n{MANDATORY_CLOSING_LINE}")
        report = check_draft(text)
        assert any("emoji" in e for e in report.errors)

    @pytest.mark.parametrize("phrase", ["This is a game-changer.", "Here\u2019s the thing.", "Let's dive in."])
    def test_ai_phrases_are_errors_even_with_curly_quotes(self, good_draft, phrase):
        text = good_draft.replace("The fix itself", f"{phrase} The fix itself")
        assert not check_draft(text).passed

    def test_too_many_hashtags_is_an_error(self, good_draft):
        text = good_draft.replace("expensive part.", "expensive part. #rpa #ai #bots")
        assert any("hashtags" in e for e in check_draft(text).errors)

    def test_missing_first_person_moment_is_a_warning(self):
        body = "🔍 " + ("A wait should name the state it expects. " * 12).strip() + " ⏳"
        report = check_draft(with_body(body))
        assert report.passed
        assert any("first-person moment" in w for w in report.warnings)

    def test_repeating_the_last_posts_emoji_is_a_warning(self, good_draft):
        report = check_draft(good_draft, recent_texts=[with_body("Old post 🔍 ✅")])
        assert any("also used 🔍" in w for w in report.warnings)

    def test_third_post_in_a_row_without_a_question_is_a_warning(self, good_draft):
        statement = with_body("Old post 🔁 ⚠️ ends on a statement.")
        report = check_draft(good_draft, recent_texts=[statement, statement])
        assert report.passed
        assert any("question to the reader" in w for w in report.warnings)

    def test_ending_with_a_question_after_two_statements_is_fine(self, good_draft):
        statement = with_body("Old post 🔁 ⚠️ ends on a statement.")
        asking = good_draft.replace("expensive part.", "expensive part. What do you screenshot first?")
        report = check_draft(asking, recent_texts=[statement, statement])
        assert not any("question" in w for w in report.warnings)

    def test_one_statement_after_a_question_is_fine(self, good_draft):
        statement = with_body("Old post 🔁 ⚠️ ends on a statement.")
        question = with_body("Old post 🔁 ⚠️ asks what you check first?")
        report = check_draft(good_draft, recent_texts=[statement, question])
        assert not any("question to the reader" in w for w in report.warnings)

    def test_third_list_in_a_row_is_a_warning(self, good_draft):
        listed = with_body("Steps 🔍 ✅\n\n1. one\n2. two\n3. three")
        report = check_draft(listed, recent_texts=[listed, listed])
        assert any("also used a list" in w for w in report.warnings)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Last week I broke production.", True),
        ("We shipped it on Friday.", True),
        ("I'd check the logs first.", False),
        ("I watch the queue every morning.", False),
    ],
)
def test_first_person_moment(text, expected):
    assert has_first_person_moment(text) is expected


def test_describe_ignores_trailing_emoji_when_finding_a_question():
    assert describe(with_body("What do you check first? 🤔")).ends_with_question
