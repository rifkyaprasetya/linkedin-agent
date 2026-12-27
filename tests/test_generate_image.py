from __future__ import annotations

import json

import pytest
from PIL import Image

import draft_files
import generate_image as gi


@pytest.mark.parametrize("style", gi.STYLES)
def test_every_style_renders_a_linkedin_sized_png(style):
    path = gi.generate_post_image(gi.SAMPLES[style], 42)
    assert path == draft_files.image_path(42)
    with Image.open(path) as img:
        assert img.size == (gi.WIDTH, gi.HEIGHT)


def test_same_draft_id_renders_the_same_image():
    spec = gi.SAMPLES["notebook"]
    first = gi.generate_post_image(spec, 7).read_bytes()
    assert gi.generate_post_image(spec, 7).read_bytes() == first
    other = gi.generate_post_image(spec, 7, draft_files.image_path(8), seed=gi.seed_for(8))
    assert other.read_bytes() != first


@pytest.mark.parametrize(
    ("spec", "message"),
    [
        ({"style": "poster"}, "style must be one of"),
        ({"style": "notebook", "points": ["only one"]}, "needs 2 to 4 points"),
        ({"style": "flow", "points": ["a"] * 6}, "needs 2 to 5 points"),
        ({"style": "sticky", "points": ["a", "b" * 71]}, "Shorten this item"),
        ({"style": "quote"}, "needs 'quote'"),
        ({"style": "compare", "left": {"points": ["a"]}}, "'right' points"),
    ],
)
def test_bad_specs_are_refused(spec, message):
    with pytest.raises(gi.SpecError, match=message):
        gi.Spec.from_dict(spec)


def test_cli_samples_go_to_the_samples_folder(capsys):
    assert gi.main(["--samples"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert len(out["paths"]) == len(gi.STYLES)
    assert all(str(draft_files.SAMPLES_DIR) in p for p in out["paths"])


def test_cli_renders_from_a_spec_file(tmp_path, capsys):
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps(gi.SAMPLES["compare"]), encoding="utf-8")
    assert gi.main(["--draft-id", "16", "--spec", str(spec)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] and out["style"] == "compare" and out["size"] == [1200, 627]
    assert draft_files.image_path(16).is_file()


def test_cli_reports_a_bad_spec_as_json(capsys):
    assert gi.main(["--draft-id", "1", "--style", "notebook"]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False and out["error_type"] == "SpecError"


def test_cli_needs_a_draft_id(capsys):
    assert gi.main(["--style", "quote", "--quote", "hi"]) == 1
    assert "--draft-id" in json.loads(capsys.readouterr().out)["error"]
