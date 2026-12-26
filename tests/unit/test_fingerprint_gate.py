"""A changed fingerprint is a hard stop, even with --yes."""

from __future__ import annotations

import pytest

from evolv.eval.preflight import FingerprintChanged, check_fingerprint


def test_a_first_seen_fingerprint_is_stored(tmp_path):
    path = tmp_path / "fingerprint"
    assert check_fingerprint("pinned-fp", path) == "recorded"
    assert path.read_text().strip() == "pinned-fp"


def test_the_same_fingerprint_passes(tmp_path):
    path = tmp_path / "fingerprint"
    path.write_text("pinned-fp\n")
    assert check_fingerprint("pinned-fp", path) == "ok"


def test_a_changed_fingerprint_is_a_hard_stop(tmp_path):
    path = tmp_path / "fingerprint"
    path.write_text("pinned-fp\n")
    with pytest.raises(FingerprintChanged) as caught:
        check_fingerprint("observed-fp", path)
    assert caught.value.expected == "pinned-fp"
    assert caught.value.current == "observed-fp"
    assert path.read_text().strip() == "pinned-fp", "a refusal must not overwrite the pin"


def test_only_an_explicit_matching_acceptance_updates_the_pin(tmp_path):
    path = tmp_path / "fingerprint"
    path.write_text("pinned-fp\n")
    with pytest.raises(FingerprintChanged):
        check_fingerprint("observed-fp", path, accept="other-value")
    assert check_fingerprint("observed-fp", path, accept="observed-fp") == "accepted"
    assert path.read_text().strip() == "observed-fp"
