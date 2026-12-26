"""A live run sees three variables; a sandbox child sees none."""

import subprocess
import sys

import pytest

from evolv.eval.env import allowlisted, redact_env, sandbox_env

FULL = {
    "OPENAI_API_KEY": "sk-fake-key-0123456789",
    "PATH": "/usr/bin",
    "HOME": "/home/x",
    "AWS_SECRET_ACCESS_KEY": "nope",
    "SSH_AUTH_SOCK": "/tmp/s",
    "GITHUB_TOKEN": "nope",
}


@pytest.fixture(autouse=True)
def accept_override_date(monkeypatch):
    """These tests are about plan shape, not the 90-day price check."""
    monkeypatch.setattr("evolv.eval.pricing.is_stale_override", lambda *a, **k: False)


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


# ---- the allowlist is explicit, and it is reported by name only ----

PROXY_NAMES = ("HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy", "no_proxy")


@pytest.mark.parametrize("name", PROXY_NAMES)
def test_each_proxy_spelling_is_passed_when_set(name):
    from evolv.eval.env import allowlisted

    assert allowlisted({name: "http://proxy.test:3128"}) == {name: "http://proxy.test:3128"}


def test_the_model_endpoint_is_passed():
    from evolv.eval.env import allowlisted

    assert allowlisted({"EVOLV_BASE_URL": "http://localhost:11434/v1"}) == {
        "EVOLV_BASE_URL": "http://localhost:11434/v1"
    }


def test_everything_else_is_dropped_even_when_it_looks_useful():
    from evolv.eval.env import allowlisted

    passed = allowlisted(
        {
            "AWS_SECRET_ACCESS_KEY": "x",
            "GITHUB_TOKEN": "y",
            "SHELL": "/bin/zsh",
            "PATH": "/bin",
            "HOME": "/h",
        }
    )
    assert passed == {"PATH": "/bin", "HOME": "/h"}


def test_the_allowlist_is_reported_by_name_only():
    from evolv.eval.env import describe

    line = describe(
        {"OPENAI_API_KEY": "sk-verysecret", "https_proxy": "http://user:ordinary-password@proxy:1"}
    )
    assert "OPENAI_API_KEY" in line and "https_proxy" in line
    assert "sk-verysecret" not in line
    assert "ordinary-password" not in line and "proxy:1" not in line


def test_no_value_appears_in_a_plan_line(monkeypatch):
    from evolv.eval.harness import Caps
    from evolv.eval.runner_live import make_plan

    monkeypatch.setenv("OPENAI_API_KEY", "sk-planted-value")
    monkeypatch.setenv("https_proxy", "http://planted-proxy:3128")
    text = "\n".join(
        make_plan(
            context="agent-lab",
            fingerprint="f",
            scenarios=["02"],
            caps=Caps(),
            runs=1,
            seed=1,
            model="m",
            allow_dirty=True,
        ).lines()
    )
    assert "sk-planted-value" not in text
    assert "planted-proxy" not in text
    assert "OPENAI_API_KEY" in text
