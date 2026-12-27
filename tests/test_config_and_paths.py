from __future__ import annotations

import pytest

import config
import db
import draft_files


def test_missing_variable_names_the_env_file():
    with pytest.raises(RuntimeError, match="DATABASE_URL is not set") as info:
        db.get_database_url()
    assert str(config.ENV_FILE) in str(info.value)


def test_variable_from_the_environment_is_used(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "  postgresql://example  ")
    assert db.get_database_url() == "postgresql://example"


def test_tests_never_read_the_real_hermes_env_file():
    assert config.ENV_FILE.name == "no-such-file.env"


def test_draft_file_names(tmp_drafts):
    assert draft_files.image_path(16) == tmp_drafts / "draft_16.png"
    assert draft_files.spec_path(16) == tmp_drafts / "draft_16.json"
    assert draft_files.publish_record_path(16) == tmp_drafts / "draft_16.published.json"
    assert draft_files.sample_path("flow") == tmp_drafts / "samples" / "sample_flow.png"


def test_empty_draft_id_is_refused():
    with pytest.raises(ValueError):
        draft_files.image_path("  ")


def test_review_transitions():
    assert db.REVIEW_TRANSITIONS["pending"] == {"approved", "rejected"}
    assert db.REVIEW_TRANSITIONS["approved"] == {"rejected"}
    assert "published" not in db.REVIEW_TRANSITIONS or not db.REVIEW_TRANSITIONS["published"]
