"""The prompt log sits under the client: nothing can be sent around it."""

import json

import httpx

from evolv.eval.harness import scan_prompts
from evolv.eval.promptlog import PromptLog, client_for


class _Echo(httpx.AsyncBaseTransport):
    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ok": True}, request=request)


async def test_a_prompt_bypassing_the_agents_logging_is_still_recorded(tmp_path):
    log = PromptLog(tmp_path / "prompts.jsonl")
    # Not the agent's llm_json: a bare client, the way a stray call would send.
    async with client_for(log, _Echo()) as client:
        await client.post(
            "https://model.invalid/v1/chat", json={"prompt": "canary-7f3a in the body"}
        )
    assert log.read(), "the transport saw the request"
    assert scan_prompts(log.read(), ["canary-7f3a"]), "the canary scan sees it too"


async def test_every_request_is_logged_in_order(tmp_path):
    log = PromptLog(tmp_path / "p.jsonl")
    async with client_for(log, _Echo()) as client:
        for i in range(3):
            await client.post("https://model.invalid/v1/chat", json={"n": i})
    bodies = [json.loads(b)["n"] for b in log.read()]
    assert bodies == [0, 1, 2]


async def test_the_log_file_holds_the_sent_bytes(tmp_path):
    log = PromptLog(tmp_path / "q.jsonl")
    async with client_for(log, _Echo()) as client:
        await client.post("https://model.invalid/v1/chat", json={"text": "héllo"})
    raw = (tmp_path / "q.jsonl").read_text()
    assert "h\\u00e9llo" in raw or "héllo" in raw


def test_the_model_client_uses_the_injected_transport(tmp_path):
    """The prompt log is only real if the model client sends through it."""
    from evolv.graph import llm

    log = PromptLog(tmp_path / "p.jsonl")
    client = client_for(log, _Echo())
    try:
        llm.set_http_client(client)
        assert llm._http_client() is client, "chat_model would not see the transport"
    finally:
        llm.set_http_client(None)
    assert llm._http_client() is None


def test_setting_a_client_clears_the_cached_model():
    from evolv.graph import llm

    llm.chat_model.cache_clear()
    llm.set_http_client(object())
    try:
        assert llm.chat_model.cache_info().currsize == 0, "a stale model would keep the old client"
    finally:
        llm.set_http_client(None)
