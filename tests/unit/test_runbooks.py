from evolv.memory.runbooks import Runbook, SqliteRunbookStore, as_hint, signature


def rb(**kw):
    base = dict(
        cluster_fp="fp1",
        signature=signature("Pod", "CrashLoopBackOff", "oom"),
        symptom="pods crashloop in payments",
        root_cause_class="crash_oom",
        evidence_summary="last state OOMKilled exit 137",
    )
    base.update(kw)
    return Runbook(**base)


def test_signature_is_deterministic():
    assert signature("Pod", "CrashLoopBackOff", "oom") == "v2|pod|crashloopbackoff|oom"


def test_a_stored_signature_from_an_older_classification_is_recognisable():
    """The version is what makes a cache miss visible instead of silent."""
    from evolv.memory.runbooks import SIGNATURE_VERSION, signature_version_of

    assert signature_version_of(signature("Pod", "CrashLoopBackOff", "oom")) == SIGNATURE_VERSION
    assert signature_version_of("pod|crashloopbackoff|crash-exit-137") is None
    assert signature_version_of("") is None


def test_persists_across_instances(tmp_path):
    path = tmp_path / "rb.db"
    SqliteRunbookStore(path).upsert(rb())
    store = SqliteRunbookStore(path)
    assert len(store.all("fp1")) == 1


def test_exact_signature_first_then_bm25(tmp_path):
    store = SqliteRunbookStore(tmp_path / "rb.db")
    store.upsert(rb())
    store.upsert(
        rb(
            signature=signature("Deployment", "ProgressDeadlineExceeded", "rollout"),
            symptom="image pull backoff",
            root_cause_class="image_pull",
            evidence_summary="ErrImagePull bad tag",
        )
    )
    exact = store.retrieve("fp1", signature("Pod", "CrashLoopBackOff", "oom"), "anything")
    assert exact[0].root_cause_class == "crash_oom"
    fuzzy = store.retrieve("fp1", "nope|none", "image pull backoff")
    assert fuzzy and fuzzy[0].root_cause_class == "image_pull"


def test_keyed_by_fingerprint(tmp_path):
    store = SqliteRunbookStore(tmp_path / "rb.db")
    store.upsert(rb())
    assert store.retrieve("fp2", signature("Pod", "CrashLoopBackOff", "oom"), "x") == []


def test_confidence_decays_and_verify_pins(tmp_path):
    import time

    old = rb(created_at=time.time() - 90 * 86400)
    assert old.confidence() < 0.3
    old.verified = True
    assert old.confidence() >= 0.5
    hint = as_hint(rb(), time.time())
    assert hint["status"] == "unverified" and "confidence" in hint


def test_verify_and_delete(tmp_path):
    store = SqliteRunbookStore(tmp_path / "rb.db")
    rid = store.upsert(rb())
    store.verify(rid, pinned=True)
    assert store.all()[0].verified and store.all()[0].pinned
    store.delete(rid)
    assert store.all() == []
