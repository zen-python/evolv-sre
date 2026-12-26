"""Commits directly on main or develop must be refused by the pre-commit hook."""

from __future__ import annotations

from pathlib import Path

import pytest
from scripts import protect_branch

REPO = Path(__file__).parents[2]


@pytest.mark.parametrize("branch", ["main", "develop"])
def test_committing_on_a_protected_branch_is_refused(branch):
    with pytest.raises(protect_branch.ProtectedBranch) as caught:
        protect_branch.guard(branch)
    assert branch in str(caught.value)


@pytest.mark.parametrize("branch", ["fix/anything", "feat/hard-stops", "chore/env-hygiene"])
def test_commits_on_feature_branches_are_allowed(branch):
    assert protect_branch.guard(branch) == branch


def test_the_pre_commit_config_runs_the_guard():
    text = (REPO / ".pre-commit-config.yaml").read_text()
    assert "protect_branch.py" in text
    assert "stages: [commit]" in text or "- commit" in text
