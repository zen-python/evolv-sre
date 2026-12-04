"""A live run sees three variables; a sandbox child sees none."""

import subprocess
import sys

from evolv.eval.env import allowlisted, redact_env, sandbox_env

FULL = {
    "OPENAI_API_KEY": "sk-fake-key-0123456789",
    "PATH": "/usr/bin",
    "HOME": "/home/x",
    "AWS_SECRET_ACCESS_KEY": "nope",
    "SSH_AUTH_SOCK": "/tmp/s",
    "GITHUB_TOKEN": "nope",
}


def test_only_the_allowlist_survives():
    env = allowlisted(FULL)
    assert set(env) == {"OPENAI_API_KEY", "PATH", "HOME"}
    assert "GITHUB_TOKEN" not in env and "SSH_AUTH_SOCK" not in env


def test_a_missing_variable_is_simply_absent():
    assert allowlisted({"PATH": "/bin"}) == {"PATH": "/bin"}


def test_a_sandbox_child_gets_nothing():
    assert sandbox_env() == {}


def test_a_subprocess_environment_never_carries_the_key():
    env = sandbox_env() or {"PATH": "/usr/bin"}
    out = subprocess.run(
        [sys.executable, "-c", "import os; print(sorted(os.environ))"],
        env=env,
        capture_output=True,
        text=True,
    )
    assert "OPENAI_API_KEY" not in out.stdout


def test_a_printed_environment_redacts_the_key():
    shown = redact_env(FULL)
    assert shown["OPENAI_API_KEY"] == "***" and shown["PATH"] == "/usr/bin"
    assert "sk-fake-key" not in str(shown)


def test_the_key_never_appears_in_a_record_or_a_prompt_log(tmp_path):
    import json

    from evolv.eval.harness import RunRecord
    from evolv.eval.live import assert_clean
    from evolv.eval.promptlog import PromptLog

    key = FULL["OPENAI_API_KEY"]
    log = PromptLog(tmp_path / "prompts.jsonl")
    log.record(json.dumps({"messages": [{"content": "a prompt"}]}).encode())
    records = tmp_path / "runs.json"
    records.write_text(json.dumps([RunRecord("02", 1, "m", 1, 0.0, 1, "x", "y").as_dict()]))
    assert_clean([records, tmp_path / "prompts.jsonl"])
    assert key not in (tmp_path / "prompts.jsonl").read_text()
