"""Artifacts are private and gitignored; the model recorded is the provider's answer."""

import json
from pathlib import Path
from typing import ClassVar

from evolv.eval.artifacts import provider_model, runs_dir, write_private


def test_the_runs_directory_is_private(tmp_path):
    path = runs_dir(tmp_path / ".evolv")
    assert path.name == "runs"
    assert path.stat().st_mode & 0o077 == 0, "the directory is owner-only"


def test_an_artifact_is_owner_readable_only(tmp_path):
    path = write_private(tmp_path / "runs" / "rec.json", {"a": 1})
    assert path.stat().st_mode & 0o077 == 0
    assert json.loads(path.read_text()) == {"a": 1}


def test_the_runs_directory_follows_evolv_home(tmp_path, monkeypatch):
    monkeypatch.setenv("EVOLV_HOME", str(tmp_path / "home"))
    assert runs_dir() == tmp_path / "home" / ".evolv" / "runs"


def test_the_runs_directory_is_gitignored():
    ignore = Path(__file__).parents[2] / ".gitignore"
    text = ignore.read_text()
    assert ".evolv/" in text or "runs/" in text


def test_the_provider_model_wins_over_the_alias():
    class _Resp:
        response_metadata: ClassVar[dict] = {"model_name": "gpt-6-luna-2026-03-01"}

    assert provider_model(_Resp(), configured="gpt-6-luna") == "gpt-6-luna-2026-03-01"


def test_a_response_without_a_model_falls_back_to_the_configured_name():
    class _Resp:
        response_metadata: ClassVar[dict] = {}

    assert provider_model(_Resp(), configured="gpt-6-luna") == "gpt-6-luna"
    assert provider_model(object(), configured="") == "unknown"


# ---- every artifact is owner-only, including the one a transport writes ----


def test_the_prompt_log_is_created_owner_only(tmp_path):
    """It is written from an HTTP transport, where `open()` inherits the umask."""
    from evolv.eval.promptlog import PromptLog

    path = tmp_path / "run.prompts.jsonl"
    PromptLog(path).record(b'{"a": 1}')
    assert path.stat().st_mode & 0o077 == 0, oct(path.stat().st_mode)


def test_a_prompt_log_that_already_exists_is_tightened(tmp_path):
    from evolv.eval.promptlog import PromptLog

    path = tmp_path / "run.prompts.jsonl"
    path.write_text("")
    path.chmod(0o644)
    PromptLog(path).record(b'{"a": 2}')
    assert path.stat().st_mode & 0o077 == 0


def test_tighten_fixes_artifacts_an_older_run_left_loose(tmp_path):
    from evolv.eval.artifacts import tighten

    loose = tmp_path / "a.prompts.jsonl"
    loose.write_text("{}")
    loose.chmod(0o644)
    tight = tmp_path / "b.records.json"
    tight.write_text("{}")
    tight.chmod(0o600)
    assert [p.name for p in tighten(tmp_path)] == ["a.prompts.jsonl"]
    assert loose.stat().st_mode & 0o077 == 0
    assert tmp_path.stat().st_mode & 0o077 == 0, "the directory too"
