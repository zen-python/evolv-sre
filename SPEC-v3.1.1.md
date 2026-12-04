# Spec v3.1.1 — delta to v3.1

Status: addendum. Everything here extends `SPEC-v3.1.md`; where they disagree, this file wins.
`SPEC-v3.1.md` is left as written.

## 1. The `A0` tier

v3.1 §7 names T0, T1 and T2. Evidence also comes from the deterministic triage snapshot, which is
neither a model tool nor a script, so it gets its own tier:

| Tier | Source                                                           | Credentials                     |
| ---- | ---------------------------------------------------------------- | ------------------------------- |
| `A0` | `triage_snapshot`, deterministic API reads before any model call | the broker                      |
| `T0` | Baseline MCP tools                                               | the MCP server's own kubeconfig |
| `T1` | Promoted tools, run in the sandbox                               | the broker, by capability token |
| `T2` | Ephemeral scripts written for one incident                       | the broker, by capability token |

Every evidence item records its tier, so a report can say what kind of evidence a claim rests on.

## 2. Structured open questions

An RCA no longer carries free-text `follow_ups`. It carries `open_questions`:

```json
{
  "kind": "read_object",
  "target": "deploy/hog",
  "question": "what is the configured memory limit?"
}
```

Rules, all enforced in `graph/questions.py`:

- `kind` must be one the table maps to a tool (`read_object`, `events`, `logs`, `metrics`,
  `endpoints`); a question with an unknown kind is dropped and listed in `dropped_questions`.
- Questions are deduplicated on the normalized `(kind, target)` pair.
- A question the ledger already answers is skipped. "Answers" means the question's own words or a
  fact its kind is specifically about appear in a cited excerpt — not merely the target's name.
- The loop is capped (`MAX_LOOPS = 2`) and only runs while steps + `RESERVED_STEPS` stay under the
  limit, so the report always has a slot (and `propose_fix` will, in UX-2).

## 3. `subject_refs` on evidence

v3.1 §6.1 requires a cited id to exist. That is not enough: a real id cited for another workload is
still a wrong citation. Every evidence item now carries `subjects`: the objects it concerns.

- Set by the tool wrapper, never by the model.
- T0/T1: read from the API result (`kind`, `metadata.name`, `metadata.namespace`, `metadata.uid`).
- T2: derived from the broker request paths the script used for that run, from the audit log.
- `A0`: the target the run was asked about.

A citation passes when one of its subjects is the RCA target, an object on that target's owner chain
(Pod → ReplicaSet → Deployment, EndpointSlice → Service), or an object the RCA declares related.
Evidence without subjects falls back to the excerpt check; evidence with subjects must satisfy the
subject check.

## 4. The audit contract

The audit log is the evidence for every claim, so its guarantees are now explicit.

| Event            | When                            | Contents                                              |
| ---------------- | ------------------------------- | ----------------------------------------------------- |
| `broker.request` | before the request is forwarded | run, method, path, tool                               |
| `broker.result`  | after a response                | run, path, status, bytes                              |
| `broker.denied`  | when a request is refused       | the method that arrived, path, status, reason         |
| `mcp.call`       | per T0 call                     | tool, args hash, result hash, ok/error, redacted args |

- **Write-ahead.** A `broker.request` with no matching `broker.result` is _in doubt_, never a
  success. Reconciliation and the zero-mutation report list dangling requests separately, and
  requests left over from a crash are marked `interrupted` at startup.
- **Denials are recorded**, so zero mutation can be shown by blocked attempts and not only by
  allowed ones.
- **Fail closed.** If the audit write fails, the request is refused and never forwarded.
- **Bounded.** The log is capped and rotated, and repeated identical denials aggregate into a count
  rather than one line each.
- **Unwritable is visible.** The status line reports an unwritable audit log rather than a generic
  error.
- **Hash chain.** Each line carries `prev` and `hash`; `AuditLog.verify()` recomputes the chain and
  fails if any line is edited. A test edits a middle line and expects the failure.

## 5. Reconciliation

The meter and the audit are independent witnesses of one run, and the suite compares them:

- broker requests = metered tool calls; sandbox runs = metered sandbox runs;
- `mcp.call` lines are compared with the API server's own audit log in live runs;
- a run that calls nothing shows zero of both.

T0 calls bypass the broker, so their audit line is written by the MCP client. Proving the
"only GET requests" claim for T0 needs the live comparison: it is a slow test that reports
`skipped: needs agent-lab` when no cluster is present, and the definition of done does not count a
skipped test as passing.

## 6. Definition of done: T0 verified live

A skipped live test is not a pass. The definition of done carries a separate line:

- [ ] **T0 verified live** — the pinned MCP server's `mcp.call` lines are compared with the API
      server's own audit log in a run against `agent-lab`, and every request is a `GET`. Until that
      line is checked, "only GET requests" is proven for the broker and not for T0.

CI prints the skip reason (`skipped: needs agent-lab`) for both live tests so the gap is visible in
every run rather than assumed closed.
