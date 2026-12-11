"""A model that does not answer is a recorded outcome, not a traceback."""

import httpx

from evolv.eval.harness import LLMUnreachable, llm_failure


def test_a_connection_error_is_named_in_one_line():
    detail = llm_failure(httpx.ConnectError("All connection attempts failed"))
    assert detail and detail.startswith("ConnectError")
    assert "\n" not in detail


def test_a_timeout_is_named_in_one_line():
    assert llm_failure(httpx.ReadTimeout("too slow")) is not None
    assert llm_failure(TimeoutError("asyncio timed out")) is not None


def test_a_server_error_is_named_by_its_status():
    class _Exc(Exception):
        status_code = 503

    assert llm_failure(_Exc()) == "the endpoint answered HTTP 503"


def test_a_client_error_is_not_an_unreachable_endpoint():
    class _Exc(Exception):
        status_code = 401

    assert llm_failure(_Exc()) is None, "a 401 is bad configuration, not an outage"


def test_an_openai_connection_error_is_recognised_by_name():
    class APIConnectionError(Exception):
        pass

    assert llm_failure(APIConnectionError("boom")) is not None


def test_the_cause_is_followed_once():
    inner = httpx.ConnectError("root")
    outer = RuntimeError("wrapped")
    outer.__cause__ = inner
    assert llm_failure(outer) is not None


def test_an_unrelated_error_is_not_translated():
    assert llm_failure(ValueError("a bug")) is None


def test_the_session_records_it_and_still_cleans_up(monkeypatch):
    """The record, the cleanup and the checklist all happen; no exception escapes."""
    from evolv.eval import session as session_mod
    from evolv.eval.harness import Caps, Meter, RunRecord

    calls: list[str] = []

    class _Deps:
        meter = Meter(caps=Caps(run_usd=1.0, session_usd=1.0), model="gpt-6-luna")
        last_progress = {"node": "triage_and_plan", "steps": 1}  # noqa: RUF012

        def exists(self, ns):
            return False

        def preflight(self):
            return []

        precondition_timeout_s = 5.0

        def canary_read(self, ns):
            return True

        def apply(self, manifests):
            calls.append("apply")

        def cleanup(self, ns):
            calls.append("cleanup")

        def verify_binding(self, ns):
            pass

        def observe(self, ns, entry):
            return {}

        def run_agent(self, ns, entry):
            raise LLMUnreachable("ConnectError: All connection attempts failed")

        def dry_run(self, entry):
            return None

        def prompts(self):
            return ["a prompt"]

        def record(self, record):
            calls.append(f"record:{record.category}")

    deps = _Deps()
    result = session_mod.run_session(
        deps=deps,
        scenarios=[
            {
                "id": "02",
                "namespace": "agent-chaos-02",
                "cls": "crash_oom",
                "precondition": {},
                "canaries": ["c"],
            }
        ],
        naming=session_mod.Naming(seed=7, attempt=1),
        run_id="run-1",
        caps_usd=1.0,
        canaries=["c"],
        canary_scan=lambda prompts, canaries: [],
    )
    assert result.records, "a record is written"
    record = result.records[0]
    assert isinstance(record, RunRecord)
    assert record.category == "llm_unreachable"
    assert record.error.startswith("ConnectError")
    assert record.last_node == "triage_and_plan"
    assert "cleanup" in calls, "cleanup runs whatever happens"
    assert result.checks, "the checklist still prints"
    assert result.aborted == "llm_unreachable"
