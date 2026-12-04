"""--record: a fixture is redacted, and a canary stops it being written."""

import json

import pytest

from evolv.eval.record import CanaryLeak, fixture, save


def test_prompts_and_replies_are_redacted(tmp_path):
    exchanges = [
        {"prompt_sha": "x", "prompt": "token=abc123secret", "reply": {"a": "ok"}}
    ]
    data = fixture(exchanges, scenario="05", canaries=["nope-not-present"])
    assert "abc123secret" not in json.dumps(data)
    path = save(tmp_path / "run.jsonl", data)
    assert path.exists() and json.loads(path.read_text())["scenario"] == "05"


def test_a_surviving_canary_refuses_the_fixture():
    exchanges = [{"prompt_sha": "x", "prompt": "canary-42 lives here", "reply": {}}]
    with pytest.raises(CanaryLeak):
        fixture(exchanges, scenario="05", canaries=["canary-42"])


def test_no_canaries_fails_closed(tmp_path):
    from evolv.eval.record import NoCanaries

    with pytest.raises(NoCanaries):
        fixture(
            [{"prompt_sha": "x", "prompt": "p", "reply": {}}],
            scenario="05",
            canaries=[],
        )


def test_the_explicit_override_marks_the_fixture_unscanned():
    data = fixture(
        [{"prompt_sha": "x", "prompt": "p", "reply": {}}],
        scenario="05",
        canaries=[],
        accept_unscanned=True,
    )
    assert data["unscanned"] is True


def test_a_scanned_fixture_is_marked_scanned():
    data = fixture(
        [{"prompt_sha": "x", "prompt": "p", "reply": {}}],
        scenario="05",
        canaries=["canary-42"],
    )
    assert data["unscanned"] is False


def test_canaries_come_from_a_file(tmp_path):
    from evolv.eval.record import canaries_for

    path = tmp_path / "c.txt"
    path.write_text("alpha\nbeta\n")
    assert canaries_for(path) == ["alpha", "beta"]
