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

## 7. Patch guardrails, as shipped (UX-2)

A fix is proposed after validation and decided by `finalize_status`, which is the only place a
status is set: `validate_findings` -> `propose_fix` -> `finalize_status` -> `reflect` -> `report`.

### 7.1 What a fix may touch

The target comes from the owner chain in evidence, never from the model: a Pod-rooted finding
resolves to the controller whose name its pods carry, and only when the evidence names it. A read
that returns another kind is refused. Container paths resolve per kind (`/spec/template/spec`, or
`/spec/jobTemplate/spec/template/spec` for a CronJob).

### 7.2 Allowlist per failure class

| Class                            | Paths                                                                                   |
| -------------------------------- | --------------------------------------------------------------------------------------- |
| `crash_oom`                      | `<root>/containers/*/resources`                                                         |
| `crash_exit`                     | `<root>/containers/*/{env,envFrom}`                                                     |
| `image_pull`                     | `<root>/containers/*/image`, `<root>/initContainers/*/image`, `<root>/imagePullSecrets` |
| `config_missing_reference`       | `<root>/containers/*/{env,envFrom,volumeMounts}`, `<root>/volumes`                      |
| `scheduling_resources`           | `<root>/containers/*/resources`, `nodeSelector`, `tolerations`, `spec/replicas`         |
| `scheduling_taint`               | `tolerations`, `nodeSelector`                                                           |
| `scheduling_pvc`, `volume_mount` | `<root>/volumes`, `<root>/containers/*/volumeMounts`                                    |
| `network_selector`               | `spec/selector`, `spec/ports`                                                           |
| `network_policy`                 | `spec/{ingress,egress,podSelector}`                                                     |
| `ingress_backend`                | `spec/{rules,tls,defaultBackend}`                                                       |
| `probe`                          | `<root>/containers/*/{readinessProbe,livenessProbe,startupProbe}`                       |
| `quota`, `limits_rejected`       | `spec/hard`, `spec/limits`                                                              |
| `rollout_stuck`                  | `spec/paused` only; the default fix is an `operator_action` (`rollout undo`)            |
| `autoscaling`                    | `spec/{minReplicas,maxReplicas,metrics}`                                                |
| `init_stuck`                     | `<root>/initContainers/*/{command,args}`                                                |
| `pdb_blocking`                   | `spec/{minAvailable,maxUnavailable}`                                                    |

`quota`, `limits_rejected`, `pdb_blocking` and `network_policy` are always **high** risk with an
approver note: they change policy someone else owns.

### 7.3 Denylists inside allowed paths

`hostPath`; container runtime sockets; wildcard tolerations; allow-all and `0.0.0.0/0` network
policy rules; an image change that moves the registry or repository (tag and digest only; `:latest`
warns); `replicas <= 0`; env entries whose name looks like a credential (one pattern list, shared
with redaction) or that introduce a `valueFrom` reference not present in the pre-state; any value
that also appears in cluster-originated text.

### 7.4 Quantity rules

`quantity_direction` returns `increase`, `decrease`, `unknown` or nothing, and `unknown` is never
read as "no change": an unparseable or unmodelled quantity is **at least medium** risk. An increase
whose node allocatable was not read is medium; a `limits` decrease is flagged as a possible OOM.
Node headroom is `status.allocatable` minus the requests of the pods already on the node; when that
read fails the proposal records `unchecked: [node_allocatable]` instead of claiming it checked.

### 7.5 Rejection and retry

A refused proposal returns a structured code (`path_not_allowed`, `repo_change_denied`,
`env_new_reference`, `patch_does_not_apply`, `numeric_rejected`, ...) plus a short message and what
to do instead. The model gets at most two corrections, each counted in the meter and the budget; an
unresolved proposal falls back to an `operator_action` carrying the refused patch and its errors,
so the operator is never left with nothing.

### 7.6 Counters

`steps` counts node executions and **excludes `intake`**, which is run setup. There is one step
counter (`state["steps"]`); the budget keeps no copy, because a copy written into an adding reducer
doubled the count. Evidence ids are sequential per run (`E1`, `E2`, ...) and a citation whose
evidence carries no `subject_refs` is rejected, not capped.
