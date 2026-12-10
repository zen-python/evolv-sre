# K8s Evolving SRE Agent: Spec v3.1 (UX, Triage Board, Fix Proposals, Extended Scenarios)

Status: draft addendum to Spec v3. Where this document conflicts with v3 sections 9, 10 and 15, this document wins. Everything else in v3 (RBAC, broker, sandbox, redaction, tool lifecycle, memory) is unchanged.

## 1. Motivation: defects observed in the current build

| ID  | Observation                                                                                         | Root cause                                  | Fix (section)                                                    |
| --- | --------------------------------------------------------------------------------------------------- | ------------------------------------------- | ---------------------------------------------------------------- |
| U1  | Raw RCA JSON and generated script shown as escaped strings; node tags glued to text                 | Streaming raw model tokens into the log     | Structured step log, no raw output by default (3)                |
| U2  | RCA card clipped and not scrollable; evidence table truncates the excerpt column; large empty areas | Fixed-height panes                          | Tabbed layout, auto-switch to Report, wrapped detail pane (3, 4) |
| U3  | RCA cites an evidence ID that is not in the ledger                                                  | Citation not validated                      | Citation gate (6)                                                |
| U4  | `tools_used` says triage only although a sandbox script ran                                         | Field written by the LLM                    | Derive from audit log (6)                                        |
| U5  | `calls 0/40` after a sandbox call; token count implausibly low                                      | Counters not fed by broker or all LLM calls | Single metering source (7)                                       |
| U6  | Marked conclusive at 7/12 steps with hedged, non-actionable fix and unanswered checkable questions  | No actionability gate                       | Gates and loop-back (6)                                          |
| U7  | No concrete YAML edit or command in the conclusion                                                  | No fix pipeline                             | Fix proposals (5)                                                |
| U8  | Shortcuts unintuitive (Ctrl+C, Ctrl+Q, function keys)                                               | Ad hoc bindings                             | Keymap (4)                                                       |
| U9  | No overview of what is broken; operator must know the target                                        | Missing home screen                         | Triage board (2)                                                 |
| U10 | Pod status misses many failures (Running pods behind empty endpoints, NetworkPolicy, quota)         | Pod-centric view                            | Multi-source scanner (2)                                         |

## 2. Triage board (home screen)

A deterministic, no-LLM scan of the cluster. It spends no tokens and runs through the broker, so it inherits allowlisting, redaction and audit.

### 2.1 Sources and findings

| Source                                             | Findings detected                                                                                                                                                                                                           |
| -------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Pods                                               | Not Ready, waiting reasons (ImagePullBackOff, CrashLoopBackOff, CreateContainerConfigError, Init stuck), OOMKilled, high restarts, Pending, Evicted, Terminating beyond threshold                                           |
| Deployments, ReplicaSets, StatefulSets, DaemonSets | Available or ready below desired, `ProgressDeadlineExceeded`, replica creation errors (quota, LimitRange, admission)                                                                                                        |
| Jobs and CronJobs                                  | `BackoffLimitExceeded`, suspended or stale CronJob (no recent success)                                                                                                                                                      |
| Services and EndpointSlices                        | Selector matches pods but zero ready endpoints; selector matches nothing                                                                                                                                                    |
| Ingresses                                          | No backend, missing service or port, no address                                                                                                                                                                             |
| HPAs                                               | Conditions false (metrics unavailable, at max)                                                                                                                                                                              |
| PVCs                                               | Pending or unbound                                                                                                                                                                                                          |
| Nodes                                              | NotReady, memory, disk or PID pressure, unexpected taints                                                                                                                                                                   |
| PDBs                                               | `disruptionsAllowed` equal to 0 with unhealthy pods                                                                                                                                                                         |
| Namespaces and objects                             | Terminating with finalizers beyond threshold                                                                                                                                                                                |
| Warning events                                     | Last 30 minutes, deduplicated                                                                                                                                                                                               |
| Custom resources (opt-in via `extra_api_groups`)   | Conditions Ready=false                                                                                                                                                                                                      |
| NetworkPolicies (**hint only**)                    | A deny-all Ingress policy in a namespace where nothing reports an error. No pod, event or endpoint proves a policy is dropping traffic, so this is an `unverified` hint at WARN, never CRIT, and the agent investigates it. |

### 2.2 Finding model

```python
class Finding(BaseModel):
    id: str  # stable: hash(cluster_fp, kind, uid, issue)
    severity: Literal["CRIT", "WARN", "INFO"]
    issue: str  # taxonomy class, e.g. crash_oom, no_endpoints
    workload: ObjRef  # grouped owner: Deployment, not Pod
    namespace: str
    detail: str  # one line, sanitized, max 80 chars
    since: datetime
    count: int  # grouped pods or replicas affected
    signature: str  # same classifier as triage_snapshot
    state: Literal["new", "diagnosed", "known"]
    last_diagnosis: datetime | None
```

Rules:

- Group by controller owner (ownerReferences) so ten crashing replicas are one row.
- Severity is deterministic: CRIT when no ready capacity or data path is down, WARN when degraded, INFO when informational.
- `state` is `known` when a verified runbook exists for the signature, `diagnosed` when a report exists for the finding ID.
- Event messages and any cluster text are untrusted: truncate, strip control characters, never interpret as markup.
- The scanner and `triage_snapshot` share one classifier module so detection and diagnosis agree.
- A hint is never a finding: it carries `unverified`, ranks WARN at most, sorts after
  every proven finding, and is offered only when nothing else was found. Hints never
  reach the diagnosis, so a hint cannot change a signature.

### 2.3 Screen

```text
 agent-lab · LOCAL · READ-ONLY            findings 9 · refreshed 4s ago
 Triage │ Run │ Report │ Evidence │ Tools
────────────────────────────────────────────────────────────────────────
 SEV   NAMESPACE      WORKLOAD       ISSUE         DETAIL              SINCE  STATE
 CRIT  agent-chaos-02 deploy/hog     crash_oom     OOMKilled x9        23m    known
 CRIT  agent-chaos-01 deploy/api     image_pull    ImagePullBackOff    23m    new
 CRIT  agent-chaos-07 deploy/worker  config        CreateContainerConfigError  23m  new
 WARN  agent-chaos-03 deploy/batch   scheduling    Pending, no node    23m    new
 WARN  agent-chaos-08 deploy/web     readiness     0/1 Ready           23m    new
 WARN  agent-chaos-05 svc/web        no_endpoints  0 ready endpoints   23m    new
────────────────────────────────────────────────────────────────────────
 Enter diagnose  Space select  / filter  n namespace  h healthy  ? help
```

### 2.4 Behavior

- `Enter` starts a diagnosis for the row (target prefilled), opens `Run`, and switches to `Report` on completion.
- `Space` multi-selects rows to diagnose together (shared-cause investigation).
- For `known` rows, `Enter` first shows the stored runbook with an option to run a fresh diagnosis.
- `/` filters; `n` namespace picker; `h` toggles healthy rows (decoy workloads appear only here); `s` cycles sort (severity, age, namespace).
- Refresh: poll every 10 s (RBAC has no `watch`). Use `limit` and `continue` pagination, cap rendered rows, show a +N more indicator. Preserve cursor position by workload UID across refreshes.
- Implementation: Textual `DataTable` with row keys updated incrementally from a worker. Verify widget APIs against the pinned Textual version.

## 3. Run tab and output hygiene

- **Never render raw model output by default.** Show one line per step: node, action, result summary, duration, evidence IDs produced.
- `Enter` on a step expands it: generated code is syntax-highlighted and unescaped (parse structured output, do not print JSON strings); tool results render as truncated tables or key-value blocks with a link to the full evidence item.
- Raw prompts and responses go to a redacted debug log and appear in the UI only in debug mode (`v` cycles compact, detail, debug).
- Node names are rendered as step headers in the tracker, never inline in text streams.
- The status line is one row: `steps 7/12 · calls 4/40 · tokens 18.2k/150k · time 69s · token ttl 52m`.
- Wrap long text; never clip a card. Any area that can exceed its height is scrollable and keyboard-focusable.

## 4. Navigation and keymap

Tabs: `Triage`, `Run`, `Report`, `Evidence`, `Tools`. Select with `1` to `5` or `Tab` and `Shift+Tab`. On run completion the UI selects `Report` automatically.

The footer shows only keys valid in the current context, at most six.

| Key                    | Action                                                                  |
| ---------------------- | ----------------------------------------------------------------------- |
| `/`                    | Focus input; autocompletes namespaces and resources                     |
| `Esc`                  | Cancel a running diagnosis (asks to confirm), close a modal, or go back |
| `?`                    | Contextual help                                                         |
| `1`-`5`, `Tab`         | Switch tab                                                              |
| `Up`, `Down`, `Enter`  | Move, expand or collapse                                                |
| `Left`, `Right`        | Switch sub-tab within Fix (Patch, Commands, Verify, Rollback)           |
| `c`                    | Copy the active Fix sub-tab to the clipboard                            |
| `s`                    | Save the active Fix sub-tab to a file                                   |
| `r`                    | Export the full report (Markdown)                                       |
| `v`                    | Cycle verbosity                                                         |
| `q` (idle) or `Ctrl+Q` | Quit; if a run is active, confirm and checkpoint                        |
| `Ctrl+P`               | Command palette                                                         |

Promotion modal: focused buttons (Approve, Edit, Reject, Defer) reachable with `Tab` and `Enter`; hotkeys `a e r d` appear on the buttons and work only in the modal. `Ctrl+C` is not used for cancel (terminals use it for copy).

Clipboard: use the terminal's OSC 52 clipboard support through Textual where available, with a save-to-file fallback.

## 5. Fix proposals (concrete edits)

New node `propose_fix` after `validate_findings`.

### 5.1 Pipeline

1. Re-read the live target object through the broker; record `uid` and `resourceVersion`.
2. The LLM emits a structured proposal (below), not prose.
3. Code applies the patch to the live copy, renders the diff, and runs sanity checks. The diff is generated by code, never written by the model, so it is always valid against the live object.
4. Code adds GitOps detection, verify and rollback commands, and risk rating.
5. The result is stored in the RCA and rendered in the Fix panel.

```python
class FixProposal(BaseModel):
    kind: Literal["patch", "new_object", "operator_action"]
    target: ObjRef  # kind, name, namespace, uid, resourceVersion
    evidence_ids: list[str]  # must exist in the ledger
    patch_type: Literal["json_patch", "strategic_merge"] | None
    patch: list[dict] | dict | None
    new_manifest: dict | None  # for example a missing ConfigMap
    operator_steps: list[str]  # for example add node capacity
    derivation: str  # how any number was chosen
    risk: Literal["low", "medium", "high"]
    verify: list[str]
    rollback: list[str]
    managed_by: str | None  # helm, argocd, flux, kustomize
```

### 5.2 Code-side checks

- The patch must apply cleanly to the live object (`jsonpatch` for JSON patches; server-side-compatible strategic merge validated locally).
- Numeric proposals (memory, CPU, replicas) are checked against LimitRange maximum, ResourceQuota headroom and node allocatable; failures downgrade `risk` or reject the proposal back to the model with the reason.
- A derivation is required for any chosen number (observed usage, limit, headroom), citing evidence IDs. No bare guesses.
- Diff rendering: YAML dump of before and after (ruamel.yaml), unified diff, displayed with a diff lexer. Show only changed hunks with context.

### 5.3 GitOps and ownership warning

Detect the controlling system from labels and annotations (Helm managed-by label and release annotations, Argo CD tracking annotations, Flux Kustomize or Helm labels) and show a banner: a live patch will be reverted; edit the source (values file, manifest repo) instead. Where the source path is unknown, say so; do not invent it.

### 5.4 Commands

The agent is read-only and the read-only identity cannot run these. They are shown for the operator to run with their own identity:

```text
kubectl patch deployment/hog -n agent-chaos-02 --type json -p <patch> --dry-run=server
kubectl rollout status deployment/hog -n agent-chaos-02
kubectl rollout undo deployment/hog -n agent-chaos-02
```

### 5.5 Screen

```text
 Triage │ Run │ [Report] │ Evidence │ Tools
────────────────────────────────────────────────────────────────────────
 ROOT CAUSE  crash_oom · Deployment/hog (agent-chaos-02)   confidence HIGH
 Container hog OOMKilled 7x (exit 137); usage reached the limit [E2,E3]
 Impact: 1/1 replicas unavailable since 14:02; no dependents found

 FIX (not applied)   [Patch]  Commands  Verify  Rollback        c copy
 deployment/hog · live resourceVersion 48213 · based on [E4]
     resources:
       limits:
 -       memory: 32Mi
 +       memory: 128Mi     derivation: peak 31Mi at kill, 4x headroom
 Risk low · fits LimitRange max and quota
 ⚠ Managed by Helm (release api): edit values.yaml; live patch will revert
────────────────────────────────────────────────────────────────────────
 c copy  s save  Left/Right sub-tab  r export  / ask  ? help
```

Values are illustrative.

## 6. Validation gates and honesty rules

`validate_findings` is a deterministic gate before `propose_fix` and `report`.

1. **Citation gate:** every claim cites evidence IDs that exist in the ledger and whose content matches. Unknown IDs reject the RCA with an error returned to the model.
2. **Actionability gate:** a `conclusive` status requires a `FixProposal` that passes the code-side checks, or an `operator_action` explaining why no patch applies.
3. **Open-question loop:** if the RCA lists follow-ups that an available tool could answer (read the Deployment limits, fetch memory usage, inspect events) and budget remains, route back to `execute_tools` with those questions as the next plan. Hedged statements that merely restate unknowns are not accepted as conclusive.
4. **Derived fields:** `tools_used`, call counts, and cost come from the audit log and metering, never from the model.
5. **Computed confidence:** High, Medium or Low from a per-failure-class checklist (direct cause observed, limit or config observed, alternatives ruled out, fix validated against live object). A model-stated number is not shown as confidence.
6. **Status values:** `conclusive`, `likely`, `inconclusive`. Budget exhaustion yields `inconclusive` with the open questions listed.

## 7. Metering and state integrity

- A single metering component records every LLM call (including script generation and repair), every broker request, and every sandbox run. The status line and the report read from it.
- Step definition: one graph node execution. `recursion_limit` stays above `max_steps`.
- Evidence IDs are sequential per run (`E1`, `E2`, ...) with an internal content hash. The ledger shows short IDs, source, and a wrapped excerpt; selecting a row shows full content in a detail pane.
- Evidence records which tool tier produced them (T0, T1, T2) and the originating tool-call ID.

## 8. Extended failure taxonomy

Add to the v3 taxonomy: `job_failure`, `cron_stale`, `statefulset_blocked`, `daemonset_incomplete`, `node_pressure`, `eviction`, `finalizer_stuck`, `namespace_terminating`, `admission_denied`, `app_rbac`, `ingress_misconfig`, `dns`, `volume_mount`, `port_mismatch`, `pdb_blocking`, `init_stuck`, `limits_rejected`, `crd_condition`. Each class defines its detection rule (scanner), its confidence checklist (gate 5), and its default fix kind.

## 9. Extended evaluation scenarios

Adds to v3 section 15. Each has a ground-truth entry in `expected.yaml` with root-cause class, target object and an acceptable fix.

| ID  | Scenario                                                  | Board signal                       | Novel tool | Notes                        |
| --- | --------------------------------------------------------- | ---------------------------------- | ---------- | ---------------------------- |
| 13  | Job failing (`BackoffLimitExceeded`)                      | Job failed, pods Error             | No         | Easy                         |
| 14  | CronJob suspended or schedule never fires                 | No recent success                  | Maybe      | Easy                         |
| 15  | StatefulSet rollout blocked by unready pod-0              | Ready below desired                | No         | Easy                         |
| 16  | DaemonSet missing on nodes (taint or nodeSelector)        | Desired differs from ready         | No         | Needs 2+ nodes               |
| 17  | Node pressure evicts pods                                 | Node condition true, Evicted pods  | Maybe      | Use recorded fixture         |
| 18  | Evicted pods accumulating                                 | Many Failed/Evicted                | No         | Fixture                      |
| 19  | Pod stuck Terminating (finalizer)                         | Old `deletionTimestamp`            | **Yes**    | Easy                         |
| 20  | Namespace stuck Terminating                               | Namespace Terminating              | **Yes**    | Easy                         |
| 21  | Failing admission webhook blocks pod creation             | RS or Job events name webhook      | **Yes**    | Dummy webhook                |
| 22  | App ServiceAccount lacks RBAC (logs show forbidden)       | Crash or error loop                | **Yes**    | Easy                         |
| 23  | Ingress wrong host, path or TLS secret                    | Ingress without backend or address | **Yes**    | Needs ingress addon          |
| 24  | DNS failure (CoreDNS ConfigMap broken)                    | CoreDNS not Ready or app errors    | Maybe      | Easy                         |
| 25  | PVC bound but pod cannot mount                            | ContainerCreating, mount events    | Maybe      | Partial                      |
| 26  | Service `targetPort` wrong                                | Endpoints exist, connection fails  | Maybe      | Needs connectivity probe     |
| 27  | PDB blocks drain (`disruptionsAllowed` 0)                 | PDB with unhealthy pods            | **Yes**    | Easy                         |
| 28  | Init or sidecar container stuck                           | `Init:0/1`                         | No         | Easy                         |
| 29  | Requests exceed node capacity or LimitRange rejects       | Pending, events cite LimitRange    | No         | Easy                         |
| 30  | CRD resource stuck (for example cert-manager Certificate) | CR Ready=false                     | **Yes**    | Optional; needs cert-manager |

Scenarios marked **Yes** are the best self-evolution tests because baseline tools do not cover finalizers, webhooks, RBAC bindings, PDBs or custom resources.

**Suites:** standard set (v3 scenarios plus 13, 19, 21, 22, 27, 28) on every release; the rest nightly.

**Composite cases:**

- **Mixed fault:** two independent failures in one namespace; the agent must report both and not merge them.
- **Cascade:** a bad ConfigMap causes crashes that empty a Service's endpoints; the RCA must name the upstream cause, with the Service as a symptom.
- **Randomization:** names, namespaces and numeric values vary per run so the agent cannot memorize fixtures.

## 10. Test strategy for the new work

- **Scanner unit tests:** recorded API fixtures per scenario; expected findings, severity and grouping; zero findings on the decoy; stable IDs across refreshes.
- **Scanner scale test:** 2,000 pods in a fixture, measured around the whole refresh — paged broker reads (500 per page), redaction and scan — with `tracemalloc` peak and wall clock. Budget: under 1 s and under 64 MB, ten times the 10 s poll. Measured on the reference machine: 377 ms and 7.4 MB over 20 reads; in-memory classification alone is 1.5 ms healthy and 22 ms with every pod crashing. Findings group per controller, and a controller can carry more than one (a crash and a rollout that cannot fill).
- **Fix pipeline tests:** patch applies to the live fixture; invalid patches are rejected; quota or LimitRange violations are caught; GitOps detection for Helm, Argo CD and Flux fixtures.
- **Gate tests:** unknown evidence ID rejected; non-actionable conclusion rejected; `tools_used` matches the audit log; counters match metering.
- **UI tests:** Textual pilot tests for keymap, tab switching, auto-switch to Report, expand and collapse, and copy and save. Snapshot tests for each screen (evaluate pytest-textual-snapshot). Terminal size matrix: 80x24, 120x40, 200x60 with no clipped cards.
- **Output hygiene test:** assert the Run view never contains escaped JSON sequences or raw node tags in a full session recording.

## 11. Implementation plan

| Phase | Scope                                                                   | Exit criteria                                                   |
| ----- | ----------------------------------------------------------------------- | --------------------------------------------------------------- |
| UX-0  | Metering component; evidence IDs; derived fields                        | Counters and `tools_used` match audit in tests                  |
| UX-1  | Gates: citation, actionability, open-question loop, computed confidence | Failing cases from section 1 (U3, U4, U6) reproduced then fixed |
| UX-2  | `propose_fix`, diff rendering, code-side checks, GitOps detection       | Patch correct for scenarios 01 to 05 and 07 to 10               |
| UX-3  | Scanner module, shared classifier, finding model                        | Scanner finds all standard scenarios; none on decoy             |
| UX-4  | Triage screen, Run step log, Report and Fix panel, Evidence detail pane | Screen snapshot and pilot tests pass at all terminal sizes      |
| UX-5  | Keymap, contextual footer, clipboard and save, palette                  | Keyboard-only walkthrough from Triage to saved fix without help |
| UX-6  | Extended scenarios and composite cases; nightly suite                   | Pass@5 targets from v3 on the standard set                      |

## 12. Acceptance criteria

1. From launch, an operator can reach a diagnosis of a failing workload in two keystrokes (select row, Enter) with no typing.
2. The Run view shows no raw JSON, escaped strings or node tags in any session; raw output is available only in debug mode.
3. Every cited evidence ID resolves in the ledger; `tools_used` and all counters equal values derived from audit and metering.
4. Every `conclusive` report includes a patch, a new object or an operator action, plus verify and rollback steps; for patch proposals the diff applies to the live object at the recorded `resourceVersion`.
5. Report and Fix panels are never clipped at 80x24 and are fully scrollable.
6. The scanner detects all standard scenarios, flags nothing on the decoy, and refreshes 2,000 pods without breaching the v3 footprint and latency targets.
7. The footer lists only valid keys; no function-key-only actions; `Ctrl+C` copy is not hijacked.
8. Agent never executes a proposed fix; audit shows only GET requests (v3 definition of done still applies).

## 13. Open questions

- Should operators be able to run the proposed commands from the TUI with their own identity (separate bootstrap-style confirmation), or stay copy-only?
- Where should source-of-truth edits point for GitOps clusters (repository path discovery is out of scope for v3.1)?
- Which scenarios from section 9 need a multi-node Minikube profile in CI, and what is the budget for the nightly suite?
- Should the triage board support saved filters and per-cluster default namespaces?
