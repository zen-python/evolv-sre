"""A pass is the class and the fix; a broken scenario is not an agent failure."""

from evolv.eval.criteria import fix_problems, passes, precondition_ok
from evolv.graph.numeric import parse_quantity

OOM = {
    "id": "02",
    "cls": "crash_oom",
    "target": "agent-chaos-02/deployment/hog",
    "peak_memory": "31Mi",
    "fix_predicates": ["oom_limit_covers_peak", "targets_owner"],
}
ROOT = "/spec/template/spec/containers/0/resources/limits/memory"


def _out(value: str, cls: str = "crash_oom", target: str = "hog") -> dict:
    return {
        "rca": {"root_cause": {"cls": cls}},
        "fix": {"patch": [{"op": "replace", "path": ROOT, "value": value}]},
        "fix_target": {"name": target},
    }


def test_a_limit_at_the_peak_passes_and_below_it_does_not():
    ok, problems = passes(_out("64Mi"), OOM)
    assert ok, problems
    ok, problems = passes(_out("16Mi"), OOM)
    assert not ok and any("below the observed peak" in p for p in problems)


def test_the_right_class_with_the_wrong_target_fails():
    ok, problems = passes(_out("64Mi", target="payments"), OOM)
    assert not ok and any("fix targets" in p for p in problems)


def test_the_right_fix_with_the_wrong_class_fails():
    ok, problems = passes(_out("64Mi", cls="image_pull"), OOM)
    assert not ok and any("class" in p for p in problems)


def test_a_patch_that_does_not_touch_the_limit_fails():
    problems = fix_problems([{"op": "replace", "path": "/spec/replicas", "value": 2}], {}, OOM)
    assert any("does not change a memory limit" in p for p in problems)


def test_an_unknown_predicate_is_reported_not_ignored():
    problems = fix_problems([], {}, {**OOM, "fix_predicates": ["made_up"]})
    assert any("unknown predicate" in p for p in problems)


def test_an_unparseable_limit_fails():
    problems = fix_problems([{"op": "replace", "path": ROOT, "value": "lots"}], {}, OOM)
    assert any("not a quantity" in p for p in problems)


def test_a_precondition_that_never_held_is_not_a_pass_or_a_fail():
    expected = {"precondition": {"terminated_reason": "OOMKilled"}}
    ok, why = precondition_ok({"terminated_reason": "OOMKilled"}, expected)
    assert ok and why == ""
    ok, why = precondition_ok({"terminated_reason": "Error"}, expected)
    assert not ok and "precondition" in why


def test_the_peak_is_a_real_quantity():
    assert parse_quantity(OOM["peak_memory"]) == 31 * 1024**2
