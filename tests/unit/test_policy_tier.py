"""The tier is the operator's promise about a cluster; one predicate answers it."""

import pytest

from evolv.k8scli import confirm_tier
from evolv.policy import allows_mutation, parse_policy


@pytest.mark.parametrize("tier", ["nonprod", "prod"])
def test_only_local_may_carry_the_chaos_lab(tier):
    assert allows_mutation(tier) is False
    assert allows_mutation("local") is True


def test_only_local_skips_typed_confirmation():
    assert confirm_tier("lab", "local", None) is None
    assert confirm_tier("prod", "prod", None) is not None
    assert confirm_tier("prod", "prod", "prod") is None


def test_an_undeclared_context_is_not_local():
    """The default tier is nonprod: a stranger's cluster is never treated as a lab."""
    assert parse_policy(None).defaults.tier == "nonprod"
    assert allows_mutation(parse_policy(None).for_context("agent-lab").tier) is False


def test_chaos_refusal_names_the_fix():
    from evolv.tui.app import HELP

    assert "/chaos" in HELP  # the command the operator used, still documented
    src = (__import__("pathlib").Path(__file__).parents[2] / "src/evolv/tui/app.py").read_text()
    assert "tier: local" in src, "the refusal must show the policy stanza that unblocks it"
