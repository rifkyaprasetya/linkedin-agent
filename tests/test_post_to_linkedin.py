"""post_to_linkedin.py against a scripted fake session: nothing reaches LinkedIn."""

from __future__ import annotations

import json
from typing import Any

import pytest

import draft_files
import post_to_linkedin as ptl
from conftest import make_post
from draft_quality import MANDATORY_CLOSING_LINE

AUTHOR = "urn:li:person:abc123"


class FakeResponse:
    def __init__(self, status: int, body: Any = None, headers: dict[str, str] | None = None):
        self.status_code = status
        self._body = body
        self.headers = headers or {}
        self.text = json.dumps(body) if body is not None else ""

    def json(self) -> Any:
        return self._body


class FakeSession:
    """Answers requests from a script of (method, url fragment) -> responses."""

    def __init__(self, script: list[tuple[str, str, FakeResponse]]):
        self.script = list(script)
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def request(self, method: str, url: str, **kwargs: Any) -> FakeResponse:
        self.calls.append((method, url, kwargs))
        assert self.script, f"unexpected request {method} {url}"
        want_method, fragment, response = self.script.pop(0)
        assert method == want_method and fragment in url, f"expected {want_method} *{fragment}*, got {method} {url}"
        return response


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(ptl.time, "sleep", lambda _s: None)


@pytest.fixture
def creds(monkeypatch):
    monkeypatch.setenv(ptl.PUBLISHING_SWITCH, "true")
    monkeypatch.setenv("LINKEDIN_ACCESS_TOKEN", "test-token")
    monkeypatch.setenv("LINKEDIN_AUTHOR_URN", AUTHOR)


@pytest.fixture
def run(capsys):
    def _run(*argv: str) -> tuple[int, dict]:
        code = ptl.main([*argv, "--json"])
        return code, json.loads(capsys.readouterr().out)
    return _run


class TestEscaping:
    def test_hashtags_become_templates_and_reserved_chars_are_escaped(self):
        assert ptl.escape_commentary("Use #RPA (retries) @team") == (
            "Use {hashtag|\\#|RPA} \\(retries\\) \\@team"
        )

    def test_a_hash_inside_a_word_is_not_a_hashtag(self):
        assert ptl.escape_commentary("C# and x_y") == "C\\# and x\\_y"

    def test_plain_text_and_emoji_are_unchanged(self):
        assert ptl.escape_commentary("Done. ✅") == "Done. ✅"


class TestResolving:
    def test_text_and_post_id_together_are_refused(self):
        with pytest.raises(ptl.PublishError, match="cannot be combined"):
            ptl.resolve_commentary(make_post(1), "other text")

    def test_footer_is_added(self):
        assert ptl.resolve_commentary(None, "Hi").endswith(f"\n\n{MANDATORY_CLOSING_LINE}")

    def test_text_over_linkedins_limit_is_refused(self):
        with pytest.raises(ptl.PublishError, match="at most 3000"):
            ptl.resolve_commentary(None, "x" * 3000)

    @pytest.mark.parametrize(("status", "message"), [("pending", "only 'approved'"),
                                                      ("rejected", "only 'approved'"),
                                                      ("published", "already published")])
    def test_only_approved_rows_are_publishable(self, status, message):
        with pytest.raises(ptl.PublishError, match=message):
            ptl.validate_publishable(make_post(1, status=status))

    def test_the_draft_image_is_attached_when_it_exists(self):
        assert ptl.resolve_image(5, None, no_image=False) is None
        draft_files.DRAFTS_DIR.mkdir(parents=True)
        draft_files.image_path(5).write_bytes(b"png")
        assert ptl.resolve_image(5, None, no_image=False) == draft_files.image_path(5)
        assert ptl.resolve_image(5, None, no_image=True) is None

    def test_payload_has_media_only_with_an_image(self):
        assert "content" not in ptl.build_post_payload("Hi", AUTHOR)
        payload = ptl.build_post_payload("Hi #ai", AUTHOR, "urn:li:image:1")
        assert payload["content"] == {"media": {"id": "urn:li:image:1"}}
        assert payload["commentary"] == "Hi {hashtag|\\#|ai}"


class TestHttp:
    def test_retries_server_errors_then_succeeds(self):
        session = FakeSession([("GET", "x", FakeResponse(503)), ("GET", "x", FakeResponse(200))])
        assert ptl._request(session, "GET", "https://x").status_code == 200
        assert len(session.calls) == 2

    def test_post_creation_is_not_retried_on_a_server_error(self):
        session = FakeSession([("POST", "/posts", FakeResponse(500, {"message": "boom"}))])
        with pytest.raises(ptl.PublishError, match="HTTP 500"):
            ptl.publish_post({}, "t", session=session)
        assert len(session.calls) == 1

    def test_auth_check_rejects_a_token_for_another_member(self):
        session = FakeSession([("GET", "/userinfo", FakeResponse(200, {"sub": "someone-else"}))])
        with pytest.raises(ptl.PublishError, match="different member"):
            ptl.check_auth("t", AUTHOR, session=session)

    def test_401_says_to_replace_the_token(self):
        session = FakeSession([("GET", "/userinfo", FakeResponse(401))])
        with pytest.raises(ptl.PublishError, match="invalid or expired"):
            ptl.check_auth("t", AUTHOR, session=session)


class TestCli:
    def test_dry_run_sends_nothing(self, run, good_draft):
        code, out = run("--text", good_draft)
        assert code == 0 and out["mode"] == "dry_run"
        assert out["credentials"] == {"LINKEDIN_ACCESS_TOKEN": False, "LINKEDIN_AUTHOR_URN": False}
        assert out["publishing_enabled"] is False

    @pytest.mark.parametrize("value", [None, "", "false", "0", "yes", "TRUE "])
    def test_publish_is_locked_unless_the_switch_is_exactly_true(self, run, monkeypatch, creds,
                                                                 good_draft, value):
        if value is None:
            monkeypatch.delenv(ptl.PUBLISHING_SWITCH)
        else:
            monkeypatch.setenv(ptl.PUBLISHING_SWITCH, value)
        monkeypatch.setattr(ptl, "get_post", lambda _id: make_post(3, good_draft, "approved"))
        marked: list[int] = []
        monkeypatch.setattr(ptl, "mark_post_published", lambda pid: marked.append(pid) or True)
        code, out = run("--post-id", "3", "--publish")  # the offline fixture fails any HTTP call
        assert code == 1 and out["error_type"] == "PublishingLocked"
        assert "LINKEDIN_PUBLISHING_ENABLED" in out["error"] and marked == []
        assert ptl.read_publish_record(3) is None

    def test_switch_accepts_true_in_any_case(self, monkeypatch):
        monkeypatch.setenv(ptl.PUBLISHING_SWITCH, "True")
        assert ptl.publishing_enabled() is True

    def test_check_auth_works_while_locked(self, run, monkeypatch, creds):
        monkeypatch.delenv(ptl.PUBLISHING_SWITCH)
        session = FakeSession([("GET", "userinfo", FakeResponse(200, {"sub": AUTHOR.rsplit(":", 1)[1]}))])
        monkeypatch.setattr(ptl.requests, "Session", lambda: session)
        code, out = run("--check-auth")
        assert code == 0 and out["mode"] == "check_auth"

    def test_publish_without_a_token_fails_before_any_request(self, run, monkeypatch, good_draft):
        monkeypatch.setenv(ptl.PUBLISHING_SWITCH, "true")
        monkeypatch.setattr(ptl, "get_post", lambda _id: make_post(3, good_draft, "approved"))
        code, out = run("--post-id", "3", "--publish")
        assert code == 1 and "LINKEDIN_ACCESS_TOKEN is not set" in out["error"]

    def test_pending_row_is_refused(self, run, monkeypatch, creds, good_draft):
        monkeypatch.setattr(ptl, "get_post", lambda _id: make_post(3, good_draft, "pending"))
        code, out = run("--post-id", "3", "--publish")
        assert code == 1 and "only 'approved'" in out["error"]

    def test_a_row_with_a_publish_record_is_never_sent_again(self, run, monkeypatch, creds, good_draft):
        monkeypatch.setattr(ptl, "get_post", lambda _id: make_post(3, good_draft, "approved"))
        ptl.write_publish_record(ptl.PublishRecord(3, "urn:li:share:9", "https://x/", "2026-12-27"))
        code, out = run("--post-id", "3", "--publish")
        assert code == 1 and "already sent" in out["error"]

    def test_full_publish_with_image(self, run, monkeypatch, creds, good_draft):
        marked: list[int] = []
        monkeypatch.setattr(ptl, "get_post", lambda _id: make_post(3, good_draft + " #rpa", "approved"))
        monkeypatch.setattr(ptl, "mark_post_published", lambda pid: marked.append(pid) or True)
        draft_files.DRAFTS_DIR.mkdir(parents=True)
        draft_files.image_path(3).write_bytes(b"\x89PNG fake")
        session = FakeSession([
            ("GET", "/v2/userinfo", FakeResponse(200, {"sub": "abc123"})),
            ("POST", "initializeUpload", FakeResponse(200, {"value": {
                "uploadUrl": "https://upload.example/put", "image": "urn:li:image:42"}})),
            ("PUT", "upload.example", FakeResponse(201)),
            ("GET", "/rest/images/", FakeResponse(200, {"status": "PROCESSING"})),
            ("GET", "/rest/images/", FakeResponse(200, {"status": "AVAILABLE"})),
            ("POST", "/rest/posts", FakeResponse(201, headers={"x-restli-id": "urn:li:share:77"})),
        ])
        monkeypatch.setattr(ptl.requests, "Session", lambda: session)

        code, out = run("--post-id", "3", "--publish")

        assert code == 0, out
        assert out["post_url"] == "https://www.linkedin.com/feed/update/urn:li:share:77/"
        assert marked == [3]
        payload = session.calls[-1][2]["json"]
        assert payload["content"] == {"media": {"id": "urn:li:image:42"}}
        assert payload["author"] == AUTHOR
        assert "{hashtag|\\#|rpa}" in payload["commentary"]
        record = ptl.read_publish_record(3)
        assert record.db_updated and record.image_urn == "urn:li:image:42"

    def test_db_failure_after_publish_keeps_the_record_and_points_to_sync(self, run, monkeypatch, creds, good_draft):
        monkeypatch.setattr(ptl, "get_post", lambda _id: make_post(3, good_draft, "approved"))
        monkeypatch.setattr(ptl, "mark_post_published", lambda _pid: False)
        session = FakeSession([
            ("GET", "/v2/userinfo", FakeResponse(200, {"sub": "abc123"})),
            ("POST", "/rest/posts", FakeResponse(201, headers={"x-restli-id": "urn:li:share:78"})),
        ])
        monkeypatch.setattr(ptl.requests, "Session", lambda: session)
        code, out = run("--post-id", "3", "--publish")
        assert code == 1 and "--sync-db" in out["error"]
        assert ptl.read_publish_record(3).db_updated is False

    def test_sync_db_marks_the_row_from_the_record(self, run, monkeypatch):
        monkeypatch.setattr(ptl, "get_post", lambda _id: make_post(3, status="approved"))
        monkeypatch.setattr(ptl, "mark_post_published", lambda _pid: True)
        ptl.write_publish_record(ptl.PublishRecord(3, "urn:li:share:9", "https://x/", "2026-12-27"))
        code, out = run("--post-id", "3", "--sync-db")
        assert code == 0 and out["mode"] == "sync_db"
        assert ptl.read_publish_record(3).db_updated is True
