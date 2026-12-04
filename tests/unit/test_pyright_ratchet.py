"""The pyright ratchet: the tree's error count may fall, never rise."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))
import pyright_ratchet


def test_the_same_count_passes():
    assert pyright_ratchet.check(79, 79) == 0


def test_one_new_error_fails(capsys):
    assert pyright_ratchet.check(80, 79) == 1
    assert "1 new" in capsys.readouterr().err


def test_a_lower_count_passes_and_says_so(capsys):
    assert pyright_ratchet.check(70, 79) == 0
    assert "lower it to 70" in capsys.readouterr().out


def test_a_committed_baseline_exists():
    baseline = json.loads(pyright_ratchet.BASELINE.read_text())
    assert isinstance(baseline["errors"], int)
