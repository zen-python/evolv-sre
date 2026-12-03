"""A missing model credential is a configuration error, said plainly."""

import pytest

from evolv.config import reset_settings
from evolv.graph.llm import EgressDenied, chat_model


def test_no_key_and_no_local_endpoint_is_named(tmp_path, monkeypatch):
    monkeypatch.setenv("EVOLV_HOME", str(tmp_path))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("EVOLV_BASE_URL", raising=False)
    reset_settings()
    chat_model.cache_clear()
    with pytest.raises(EgressDenied, match="OPENAI_API_KEY"):
        chat_model()
    reset_settings()
    chat_model.cache_clear()


def test_a_local_endpoint_needs_no_key(tmp_path, monkeypatch):
    monkeypatch.setenv("EVOLV_HOME", str(tmp_path))
    monkeypatch.setenv("EVOLV_BASE_URL", "http://127.0.0.1:8000/v1")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    reset_settings()
    chat_model.cache_clear()
    assert chat_model() is not None
    reset_settings()
    chat_model.cache_clear()
