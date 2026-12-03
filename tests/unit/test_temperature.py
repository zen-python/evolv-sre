"""Some models reject temperature=0 outright; send one only when asked to."""

import pytest

from evolv.config import reset_settings
from evolv.graph.llm import chat_model


@pytest.fixture()
def fresh(tmp_path, monkeypatch):
    monkeypatch.setenv("EVOLV_HOME", str(tmp_path))
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.delenv("EVOLV_BASE_URL", raising=False)
    reset_settings()
    chat_model.cache_clear()
    yield monkeypatch
    reset_settings()
    chat_model.cache_clear()


def test_no_temperature_is_sent_by_default(fresh):
    assert chat_model().temperature is None


def test_an_operator_can_pin_it(fresh):
    fresh.setenv("EVOLV_TEMPERATURE", "0.2")
    assert chat_model().temperature == pytest.approx(0.2)


def test_zero_is_possible_when_the_model_accepts_it(fresh):
    fresh.setenv("EVOLV_TEMPERATURE", "0")
    assert chat_model().temperature == 0
