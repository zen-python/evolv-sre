"""A model that does not answer is a recorded outcome, not a traceback."""

from typing import ClassVar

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
        progress = {"node": "triage_and_plan", "steps": 1}  # noqa: RUF012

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


def _deps(run_agent):
    from evolv.eval.harness import Caps, Meter

    class _D:
        meter = Meter(caps=Caps(run_usd=1.0, session_usd=1.0), model="gpt-6-luna")
        progress: ClassVar[dict] = {"node": "propose_fix", "steps": 2}
        precondition_timeout_s = 5.0

        def exists(self, ns):
            return False

        def preflight(self):
            return []

        def apply(self, manifests):
            pass

        def cleanup(self, ns):
            pass

        def verify_binding(self, ns):
            pass

        def canary_read(self, ns):
            return True

        def observe(self, ns, entry):
            return {}

        def run_agent(self, ns, entry):
            return run_agent(ns, entry)

        def dry_run(self, entry):
            return None

        def prompts(self):
            return ["p"]

        def record(self, record):
            pass

    return _D()


def _two_scenarios():
    return [
        {
            "id": "31",
            "namespace": "agent-chaos-31",
            "cls": "job_failure",
            "precondition": {},
            "canaries": ["c"],
        },
        {
            "id": "32",
            "namespace": "agent-chaos-32",
            "cls": "init_stuck",
            "precondition": {},
            "canaries": ["c"],
        },
    ]


def test_an_unforeseen_error_costs_one_scenario_not_the_run():
    """The 8x1 lost its last four scenarios to a broker 403 nobody had handled."""
    from evolv.eval import session as session_mod

    seen: list[str] = []

    def run_agent(ns, entry):
        seen.append(ns)
        if entry["id"] == "31":
            raise RuntimeError("broker 403: path not in the allowed shape")
        return {"rca": {"status": "conclusive", "root_cause": {"cls": "init_stuck"}}}

    result = session_mod.run_session(
        deps=_deps(run_agent),
        scenarios=_two_scenarios(),
        naming=session_mod.Naming(seed=1, attempt=1),
        run_id="run-1",
        caps_usd=1.0,
        canaries=["c"],
        canary_scan=lambda p, c: [],
    )
    assert len(seen) == 2, "the second scenario still ran"
    first, second = result.records
    assert first.category == "error:RuntimeError"
    assert first.error.startswith("broker 403")
    assert first.last_node == "propose_fix"
    assert second.status == "conclusive"


def test_an_unforeseen_error_leaves_no_namespace_and_no_binding():
    """A crashed scenario must clean up after itself: namespace and RoleBinding both."""
    from evolv.eval import session as session_mod

    live: dict[str, set] = {"namespaces": set(), "bindings": set()}
    deps = _deps(lambda ns, entry: (_ for _ in ()).throw(RuntimeError("broker 403")))

    def apply(manifests):
        for m in manifests:
            if m["kind"] == "Namespace":
                live["namespaces"].add(m["metadata"]["name"])
            if m["kind"] == "RoleBinding":
                live["bindings"].add((m["metadata"]["namespace"], m["metadata"]["name"]))

    def cleanup(ns):
        live["namespaces"].discard(ns)
        live["bindings"] = {b for b in live["bindings"] if b[0] != ns}

    deps.apply = apply
    deps.cleanup = cleanup
    session_mod.run_session(
        deps=deps,
        scenarios=_two_scenarios()[:1],
        naming=session_mod.Naming(seed=1, attempt=1),
        run_id="run-1",
        caps_usd=1.0,
        canaries=["c"],
        canary_scan=lambda p, c: [],
    )
    assert live["namespaces"] == set(), "the namespace is gone"
    assert live["bindings"] == set(), "the RoleBinding goes with it"
    import subprocess

    from evolv.eval.cleanup import leftovers

    runner = lambda a: subprocess.CompletedProcess(a, 0, "", "")  # noqa: E731
    assert leftovers("agent-lab", runner=runner) == [], "--list finds nothing"


def test_a_broker_denial_is_named_as_a_denial_not_an_error():
    """The zero-mutation guarantee working must not read as a crash."""
    from evolv.eval import session as session_mod
    from evolv.runtime import BrokerDenied

    def denied(ns, entry):
        raise BrokerDenied("/apis/apps/v1/namespaces/ns/None/x", "path not in the allowed shape")

    result = session_mod.run_session(
        deps=_deps(denied),
        scenarios=_two_scenarios()[:1],
        naming=session_mod.Naming(seed=1, attempt=1),
        run_id="run-1",
        caps_usd=1.0,
        canaries=["c"],
        canary_scan=lambda p, c: [],
    )
    record = result.records[0]
    assert record.category == "broker_denied", record.category
    assert "path not in the allowed shape" in record.error


def test_the_report_counts_denials_apart_from_failures():
    from evolv.eval.harness import RunRecord
    from evolv.eval.live import report

    rec = RunRecord("02", 1, "m", 1, 0.0, 1, "conclusive", "crash_oom")
    line = report([rec], {"02": "crash_oom"}, denials={"GET /apis/apps/v1/x": 3})
    assert "zero mutation: 0 writes reached a cluster" in line
    assert "denied: GET /apis/apps/v1/x x3" in line
    assert "denied: none" in report([rec], {"02": "crash_oom"})
