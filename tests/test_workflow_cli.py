"""workflow.py subcommands, run through main() against an in-memory store."""

from __future__ import annotations

import dataclasses
import json

import pytest

import draft_files
import workflow
from conftest import NOW, make_pillar, make_post
from db import (
    REVIEW_TRANSITIONS,
    InvalidStatusTransitionError,
    PostNotEditableError,
    PostNotFoundError,
)


class FakeStore:
    """Stands in for the db helpers workflow.py imports; same rules, no SQL."""

    def __init__(self) -> None:
        self.posts: dict[int, object] = {}
        self.pillars = [make_pillar(1, "RPA & Automation Architecture"),
                        make_pillar(2, "AI & LLM Workflow Engineering")]
        self.next_id = 100

    def add(self, post) -> None:
        self.posts[post.id] = post

    # reads
    def get_active_pillars(self):
        return [p for p in self.pillars if p.active]

    def get_all_pillars(self):
        return list(self.pillars)

    def get_recent_posts(self, limit=15):
        return sorted(self.posts.values(), key=lambda p: p.id, reverse=True)[:limit]

    def get_post(self, post_id):
        return self.posts.get(post_id)

    def get_pending_post_ids(self):
        return sorted((p.id for p in self.posts.values() if p.status == "pending"), reverse=True)

    # writes
    def insert_post_record(self, topic, draft_text, pillar_id=None, status="pending", published_at=None):
        post = make_post(self.next_id, draft_text, status, topic, pillar_id)
        self.add(post)
        self.next_id += 1
        return post.id

    def update_pending_draft(self, post_id, draft_text, topic=None):
        post = self._require(post_id)
        if post.status != "pending":
            raise PostNotEditableError(f"Post {post_id} is {post.status!r}")
        post = dataclasses.replace(post, draft_text=draft_text, topic=topic or post.topic)
        self.add(post)
        return post

    def _review(self, post_id, new_status):
        post = self._require(post_id)
        if post.status != new_status and new_status not in REVIEW_TRANSITIONS.get(post.status, ()):
            raise InvalidStatusTransitionError(f"Post {post_id} is {post.status!r}")
        post = dataclasses.replace(post, status=new_status)
        self.add(post)
        return post

    def approve_post(self, post_id):
        return self._review(post_id, "approved")

    def reject_post(self, post_id):
        return self._review(post_id, "rejected")

    def add_pillar(self, name, angle):
        pillar = make_pillar(len(self.pillars) + 1, name)
        self.pillars.append(pillar)
        return pillar

    def _require(self, post_id):
        if post_id not in self.posts:
            raise PostNotFoundError(f"No linkedin_posts row with id {post_id}.")
        return self.posts[post_id]


NAMES = ("get_active_pillars", "get_all_pillars", "get_recent_posts", "get_post",
         "get_pending_post_ids", "insert_post_record", "update_pending_draft",
         "approve_post", "reject_post", "add_pillar")


@pytest.fixture
def store(monkeypatch) -> FakeStore:
    fake = FakeStore()
    for name in NAMES:
        monkeypatch.setattr(workflow, name, getattr(fake, name))
    return fake


@pytest.fixture
def run(capsys):
    def _run(*argv: str) -> tuple[int, dict]:
        code = workflow.main(list(argv))
        return code, json.loads(capsys.readouterr().out)
    return _run


class TestReject:
    def test_single_id_returns_the_post(self, store, run):
        store.add(make_post(12))
        code, out = run("reject", "12")
        assert code == 0 and out["post"]["status"] == "rejected"

    def test_several_ids_are_deduplicated(self, store, run):
        for i in (5, 7, 8):
            store.add(make_post(i))
        code, out = run("reject", "5", "7", "8", "7")
        assert code == 0
        assert out["rejected"] == [5, 7, 8] and out["failed"] == []

    def test_all_pending_skips_other_statuses(self, store, run):
        store.add(make_post(1))
        store.add(make_post(2, status="published"))
        store.add(make_post(3))
        code, out = run("reject", "--all-pending")
        assert code == 0 and out["rejected"] == [3, 1]
        assert store.posts[2].status == "published"

    def test_partial_failure_reports_both_and_exits_1(self, store, run):
        store.add(make_post(5))
        store.add(make_post(6, status="published"))
        code, out = run("reject", "5", "99", "6")
        assert code == 1 and out["ok"] is False
        assert out["rejected"] == [5]
        assert [f["post_id"] for f in out["failed"]] == [99, 6]
        assert store.posts[5].status == "rejected"

    @pytest.mark.parametrize("argv", [("reject",), ("reject", "5", "--all-pending")])
    def test_needs_ids_or_all_pending_but_not_both(self, store, run, argv):
        store.add(make_post(5))
        code, out = run(*argv)
        assert code == 1 and store.posts[5].status == "pending"

    def test_nothing_pending_is_ok(self, store, run):
        code, out = run("reject", "--all-pending")
        assert code == 0 and out["rejected"] == []


class TestCreateDraft:
    def test_saves_pending_with_the_footer(self, store, run, good_draft):
        body = good_draft.rsplit("\n\n", 1)[0]
        code, out = run("create-draft", "--topic", "Screenshots on failed waits",
                        "--pillar-id", "1", "--text", body)
        assert code == 0 and out["quality"]["passed"]
        saved = store.posts[out["post"]["id"]]
        assert saved.status == "pending"
        assert saved.draft_text.endswith("\n\nThis post is generated and posted by agent.")

    def test_refuses_a_recent_topic_without_saving(self, store, run, good_draft):
        store.add(make_post(1, topic="Screenshots on Failed Waits"))
        code, out = run("create-draft", "--topic", "screenshots on  failed waits", "--text", good_draft)
        assert code == 1 and out["error_type"] == "DuplicateTopicError"
        assert len(store.posts) == 1

    def test_allow_duplicate_saves_anyway(self, store, run, good_draft):
        store.add(make_post(1, topic="Same"))
        code, _ = run("create-draft", "--topic", "Same", "--text", good_draft, "--allow-duplicate")
        assert code == 0 and len(store.posts) == 2

    def test_refuses_a_failing_draft_and_returns_the_report(self, store, run):
        code, out = run("create-draft", "--topic", "No emoji", "--text", "Plain text.")
        assert code == 1 and out["error_type"] == "DraftQualityError"
        assert out["quality"]["passed"] is False
        assert store.posts == {}

    def test_skip_quality_check_saves_a_failing_draft(self, store, run):
        code, _ = run("create-draft", "--topic", "No emoji", "--text", "Plain text.",
                      "--skip-quality-check")
        assert code == 0 and len(store.posts) == 1

    def test_reads_utf8_text_file(self, store, run, good_draft, tmp_path):
        path = tmp_path / "draft_work.txt"
        path.write_text(good_draft, encoding="utf-8")
        code, out = run("create-draft", "--topic", "From file", "--text-file", str(path))
        assert code == 0 and "🧾" in store.posts[out["post"]["id"]].draft_text


class TestReview:
    def test_update_draft_refuses_a_non_pending_row(self, store, run, good_draft):
        store.add(make_post(4, status="approved"))
        code, out = run("update-draft", "4", "--text", good_draft)
        assert code == 1 and out["error_type"] == "PostNotEditableError"

    def test_approve_then_reject_follows_the_transitions(self, store, run):
        store.add(make_post(4))
        assert run("approve", "4")[1]["post"]["status"] == "approved"
        assert run("reject", "4")[1]["post"]["status"] == "rejected"
        code, out = run("approve", "4")
        assert code == 1 and out["error_type"] == "InvalidStatusTransitionError"

    def test_show_missing_row(self, store, run):
        code, out = run("show", "404")
        assert code == 1 and out["error_type"] == "LookupError"


class TestContext:
    def test_reports_image_and_emoji_names(self, store, run, good_draft):
        store.add(make_post(9, good_draft))
        draft_files.DRAFTS_DIR.mkdir(parents=True)
        draft_files.image_path(9).write_bytes(b"png")
        code, out = run("context", "--no-guide")
        assert code == 0
        recent = out["recent_posts"][0]
        assert recent["has_image"] is True
        assert recent["emoji_names"] == ["receipt", "left-pointing magnifying glass"]
        assert out["image_stats"] == {"recent": 1, "with_image": 1}

    def test_check_topic(self, store, run):
        store.add(make_post(1, topic="Retry budgets"))
        assert run("check-topic", "retry  BUDGETS")[1]["duplicate"] is True
        assert run("check-topic", "Waiting on UI state")[1]["duplicate"] is False


class TestPillars:
    def test_add_pillar_saves_a_distinct_name(self, store, run):
        code, out = run("add-pillar", "--name", "Process Discovery", "--angle", "Find what to automate.")
        assert code == 0 and out["pillar"]["pillar_name"] == "Process Discovery"

    def test_add_pillar_refuses_a_near_duplicate(self, store, run):
        code, out = run("add-pillar", "--name", "RPA and Automation Architecture", "--angle", "x")
        assert code == 1 and out["error_type"] == "DuplicatePillarError"
        assert len(store.pillars) == 2

    def test_add_pillar_refuses_a_long_name(self, store, run):
        code, out = run("add-pillar", "--name", "x" * 61, "--angle", "y")
        assert code == 1 and "longer than 60" in out["error"]

    def test_find_similar_pillar_ignores_case_and_filler_words(self):
        pillars = [make_pillar(1, "RPA & Automation Architecture")]
        assert workflow.find_similar_pillar("rpa automation architecture", pillars) is pillars[0]
        assert workflow.find_similar_pillar("Automation Governance", pillars) is None


def test_json_output_is_ascii_only(store, run, capsys, good_draft):
    store.add(make_post(3, good_draft))
    workflow.main(["show", "3"])
    raw = capsys.readouterr().out
    assert raw.isascii() and json.loads(raw)["post"]["created_at"] == NOW.isoformat()
