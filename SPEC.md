# Evolv-SRE: An Evolving SRE Agent for Kubernetes - Specification v3

Status: draft for implementation. Supersedes v2. Target: Minikube first, multi-cluster ready.

**Product:** Evolv-SRE — An Evolving SRE Agent for Kubernetes.
**Repository:** `evolv-sre` — https://github.com/zen-python/evolv-sre
**CLI command:** `esre` (package `evolv`, state under `~/.evolv`, env prefix `EVOLV_`).

Key messages: Investigate. Learn. Evolve. · Evidence-backed Kubernetes troubleshooting. · Turn incidents into operational knowledge. · Human-governed reliability engineering. · Continuous evolution through reviewed diagnostics and runbooks.

## 1. Purpose, scope, non-goals

**Purpose.** A read-only, human-governed Kubernetes troubleshooting agent. Given a symptom or alert, it forms hypotheses, gathers evidence, names a root cause with cited proof, proposes a fix (never applies it), and improves itself by promoting reviewed diagnostic scripts into reusable tools.

**In scope (v1):** diagnosis, evidence-backed RCA, fix proposals, runbook memory, tool promotion with human approval, TUI plus headless CLI, context switching, RBAC bootstrap, chaos evals.

**Non-goals (v1):** applying changes to clusters, auto-remediation, running in-cluster, multi-tenant server mode, unreviewed tool promotion. Remediation through a separate identity is a documented future extension only.

## 2. Review of v2: caveats and resolutions

| ID | Sev | Finding | Resolution |
| --- | --- | --- | --- |
| C1 | Critical | ClusterRole grants get/list on the core group, which includes **Secrets**. Read-only still leaks credentials to the LLM provider, checkpoints and logs. | Explicit resource allowlist excluding Secrets; redaction pipeline; canary-secret tests (5.1, 5.4). |
| C2 | Critical | Promoted tools are imported with importlib into the host process and run with the agent's secrets after one human glance. The AST check only covered ephemeral scripts. | Promoted tools are data (manifest plus script), hash-pinned and executed in the sandbox, never imported (6). |
| C3 | High | Sandbox gets a kubeconfig with a bearer token and `--network=host`: token inside the untrusted zone, host loopback exposed. | Credential-less, network-less sandbox that talks to a read-only API broker (5.2). |
| C4 | High | AST allowlist treated as a security control. | Demoted to lint. Real boundaries: broker, sandbox, RBAC. Fuzz-tested. |
| C5 | High | Prompt injection through logs, events, annotations, CR fields. | Untrusted-data envelope, provenance tracking, evidence validator, review UI flags (5.5). |
| C6 | High | Token expires (about 1h default); kubeconfig with token persisted on disk. | Broker-owned short-lived tokens, exec-credential refresh, nothing persisted (5.3). |
| C7 | Med | InMemoryStore loses runbooks on restart, contradicting persistent memory. | SQLite FTS5 runbook store behind an interface (7). |
| C8 | Med | Runbooks keyed by context name, which is arbitrary and reused. | Key by cluster fingerprint (7). |
| C9 | Med | `interrupt_before` plus `update_state` is the legacy pattern; resumed nodes re-execute from their start. | Dynamic `interrupt()` in a dedicated review node, typed resume payload, side effects only after resume (4.3). |
| C10 | Med | Global `load_kube_config` in tools blocks context switching. | Context is session config; no global clients (8). |
| C11 | Med | Evals invalid on default Minikube: default CNI does not enforce NetworkPolicy; a 16Mi limit may fail at container creation instead of OOMKilled. | Calico profile, deterministic memory hog (15). |
| C12 | Med | Run 2 in <= 3 steps is brittle; no sandbox conflates sandbox with the verified path. | Define metrics; Run 2 asserts no synthesis and promoted tool invoked (15). |
| C13 | Med | Heavy footprint: full `kubernetes` SDK, Docker per script. | Go MCP server for baseline reads, lightkube broker, bwrap or rootless sandbox, measured budgets (11). |
| C14 | Med | Unbounded growth: `operator.add` reducer, tool output, loops. | Budgets, head/tail truncation, pagination, loop detection (11). |
| C15 | Low | SA in kube-system; `watch` verb unneeded; no bootstrap, context switching or policy file. | Dedicated namespace, least verbs, sections 5.1 and 8. |
| C16 | Med | Checkpoint DB holds cluster data with no retention or redaction. | Redact before state, 0600 file, retention and purge (7). |
| C17 | Med | Unix sockets and bwrap are Linux-only; Docker Desktop runs a VM. | Platform matrix with explicit reduced-isolation mode (5.2). |
| C18 | Med | Evals ignore RCA quality, evidence validity, leaks, injection. | Expanded suite and gates (15). |

## 3. Design principles and trust zones

1. Least privilege by construction, not by prompt.
2. Untrusted by default: LLM output, cluster content and generated code.
3. Evidence over assertion: every conclusion cites tool-call evidence.
4. A human decides every persistent change.
5. Small footprint: one warm Python process, short-lived children.
6. Deterministic where possible, observable everywhere.

| Zone | Contents | Trust |
| --- | --- | --- |
| Z0 | Operator and admin credentials (bootstrap only) | Trusted, isolated from runtime code |
| Z1 | Agent host process (Python): graph, policy, redaction, broker, audit | Trusted code |
| Z2 | Go MCP tool server (read-only) | Semi-trusted, read-only credentials |
| Z3 | Sandbox for generated or promoted scripts | Untrusted: no network, no credentials, no host writes |
| Z4 | LLM output and all cluster content (logs, events, annotations) | Untrusted input |

## 4. Architecture

### 4.1 Components

```text
Operator -> TUI / headless CLI
                 |
        +--------v---------+      LLM provider (redacted prompts only)
        | Agent host (Py)  |<---------------------------------------
        | LangGraph,policy |
        | redaction, audit |
        +---+----------+---+
  MCP stdio |          | unix socket (or loopback + capability token)
            v          v
   +-------------+  +----------------+   GET/LIST only
   | Go k8s MCP  |  | Read-only API  |-----------------> kube-apiserver
   | read-only   |  | broker (Py)    |   (SA token held here)
   +-------------+  +-------^--------+
                            | brokered requests only
                    +-------+--------+
                    | Sandbox (no net,|
                    | no creds, no FS)|
                    +----------------+
```

### 4.2 Tool tiers

- **T0 Baseline:** a Go MCP server in read-only mode with pinned context and restricted toolsets, consumed through MCP. Replaces the hand-written `core_k8s.py` and keeps the heavy Kubernetes SDK out of the agent process.
- **T1 Promoted:** human-approved script plus manifest, executed in the sandbox with schema-validated arguments.
- **T2 Ephemeral:** LLM-generated one-shot script, sandboxed. Allowed only when the planner records a capability gap (what T0 and T1 cannot see).

Routing preference: T0, then T1, then T2.

### 4.3 Graph

Nodes:

1. `intake`: resolve context and policy, compute cluster fingerprint, normalize symptom, set budgets.
2. `triage_and_plan`: retrieve top-3 runbooks, refresh tool catalog (T0 list plus T1 registry), update ranked hypotheses.
3. `execute_tools`: parallel T0/T1 calls (semaphore of 4); redact, truncate, record evidence.
4. `synthesize_and_sandbox`: generate script, AST lint, run, record evidence. Max 2 repair attempts per script.
5. `validate_findings`: deterministic gate. The proposed RCA must cite existing evidence IDs for every claim and state a confidence. Otherwise return to planning (bounded loops).
6. `reflect`: draft runbook entry; select at most one promotion candidate.
7. `review_promotion`: calls `interrupt()` with the diff, declared API calls, provenance and gate results.
8. `commit_promoted_tool`: re-validate, run fixture test, write, git commit, reload registry.
9. `report`: final RCA and Markdown export.

Interrupt rules (from LangGraph semantics):

- A resumed node re-executes from its first line, so nothing with side effects may run before `interrupt()`; the review node only prepares data.
- One interrupt per node, no `while True` loops around it. An `edit` action re-validates and routes back to `review_promotion` through a graph edge.
- Resume payload is typed: `{action: approve|reject|edit|defer, code?, note?}`. Use the interrupt `response_schema` where the pinned LangGraph version supports it.
- Always resume with the same `thread_id` via `Command(resume=...)`.
- Use `durability='sync'` for interactive sessions (local SQLite cost is negligible).

## 5. Security design

### 5.1 RBAC (least privilege)

Dedicated namespace `evolv` holds ServiceAccount `evolv-sa`. ClusterRole `evolv-reader`:

```yaml
rules:
- apiGroups: ['']
  resources: [pods, pods/log, services, endpoints, events, namespaces, nodes,
              persistentvolumeclaims, persistentvolumes, resourcequotas,
              limitranges, serviceaccounts, configmaps]
  verbs: [get, list]
- apiGroups: [apps, batch, autoscaling, policy, networking.k8s.io, events.k8s.io,
             discovery.k8s.io, storage.k8s.io, metrics.k8s.io]
  resources: ['*']
  verbs: [get, list]
- apiGroups: [apiextensions.k8s.io]
  resources: [customresourcedefinitions]
  verbs: [get, list]
```

- Excluded by design: `secrets`, `pods/exec`, `pods/attach`, `pods/portforward`, `serviceaccounts/token`, wildcard groups, and `watch` (the broker is request/response).
- ConfigMaps can hold secrets; reading them stays on but passes through redaction and can be disabled per cluster in policy.
- Custom resource groups are opt-in through `extra_api_groups` in policy.
- CI and bootstrap verification: impersonate the SA and assert `can-i` is yes for list pods, no for get secrets, no for create/update/delete anything, no for pods/exec.

### 5.2 API broker and sandbox

**Broker (in the host process, asyncio):**

- Accepts only `GET` on allowlisted API paths; denies Secrets and every subresource except `pods/log`.
- Enforces response size cap, rate limit, and pagination (`limit`/`continue`).
- Applies redaction and writes every request to the audit log with the run ID.
- Per-tool allowlists: a T1 tool's manifest declares its API calls and the broker enforces exactly those.
- Holds the only copy of the SA token.

**Sandbox runtime and platform matrix:**

| Platform | Runtime | Notes |
| --- | --- | --- |
| Linux | bubblewrap: unshare all namespaces, die-with-parent, tmpfs root, read-only runtime and helper lib, seccomp, empty environment, rlimits (memory 256 MB, CPU 10 s), 15 s wall clock, pid cap; broker unix socket bind-mounted | Default. Cold start target under 300 ms. |
| Linux fallback | Rootless Podman/Docker: `--network none --read-only --cap-drop ALL --security-opt no-new-privileges --pids-limit --memory --user nobody`, socket mounted | When bwrap is unavailable. |
| macOS / Windows | Container in a VM; unix sockets are unreliable across the VM boundary, so the broker listens on 127.0.0.1 with a per-run capability token | Reduced isolation, shown as a header badge. |
| Future | gVisor or Firecracker | Stronger isolation, out of v1 scope. |

**Helper library `k8s_ro`:** pure standard library (http.client over the socket): `get`, `list`, `paginate`, small jsonpath helper. The sandbox image needs no Kubernetes SDK, so it stays small and pinned by digest.

**AST lint (not a boundary):** allowlist imports (`k8s_ro`, `json`, `datetime`, `collections`, `re`, `math`, `statistics`, `itertools`, `ipaddress`); reject `eval`, `exec`, `compile`, `open`, `__import__`, `breakpoint`, `input`, dunder attribute access, non-literal `getattr`; cap at 200 lines. Violations are returned to the LLM for repair. Fuzz-tested with Hypothesis.

### 5.3 Credentials and token lifecycle

- Bootstrap identity (Z0) is separate from runtime. A narrow bootstrap role is recommended (apply the agent RBAC, `create` on `serviceaccounts/token` for `evolv-sa` only) rather than cluster-admin.
- Runtime tokens come from `TokenRequest` with a bounded `expirationSeconds`. The broker refreshes at 80% of TTL, or once on a 401.
- The MCP server's kubeconfig uses an exec credential plugin (`esre token --cluster <fingerprint>`) returning an expiry-stamped credential, so no token is written to disk.
- Tokens never enter the sandbox, graph state, logs or checkpoints.
- If renewal is impossible, the run checkpoints and pauses with a visible status instead of failing mid-tool.
- Trust assumption: the host runs as the operator's OS user. Generated code cannot reach that user's files because it runs only in Z3.

### 5.4 Redaction pipeline

Applied at ingestion (broker and MCP results) before anything reaches state, the LLM, logs or the TUI:

- **Structural:** Secret objects blocked; `secretKeyRef` kept as a reference; env values redacted when the name matches `password|token|secret|key|credential|dsn`; the `last-applied-configuration` annotation and `managedFields` dropped.
- **Pattern:** JWTs, PEM blocks, cloud key formats, bearer tokens, credentials in URLs, high-entropy strings (detect-secrets rules); same scrubbing for logs.
- **Stable placeholders:** `[REDACTED:kind:hash6]` so correlation still works.
- **Egress policy:** per-cluster `llm_egress: allow | local_only`; local OpenAI-compatible endpoints supported for sensitive clusters.
- **Canary test:** plant a canary in a Secret, an env var, a ConfigMap and a log line; assert it never appears in prompts, checkpoint DB, audit log or TUI buffers.

### 5.5 Prompt-injection and memory-poisoning defenses

- Every tool result is wrapped in a delimited untrusted-data envelope with a source ID; the system prompt states it is data, not instructions.
- No tool can mutate the cluster, so injection cannot cause destructive actions; the remaining risks are skewed RCA and poisoned persistent artifacts.
- Policy and permissions load from files outside the prompt; the model cannot raise its own privileges.
- The promotion review flags string literals in generated code that originate from tool output.
- Runbooks store structured fields (signature, class, evidence summary, tools used), not raw cluster text, and carry an `unverified` label until the operator confirms.
- The evidence validator checks that cited evidence actually supports each claim.

### 5.6 Audit

Append-only JSONL with a hash chain, separate from checkpoints. Records: run ID, node, tool, args, API verb/path/status, policy decisions, promotion decisions with code hash and approver. Optional OpenTelemetry export.

## 6. Tool lifecycle (self-evolution)

A promoted tool is data, never code imported by the host:

```yaml
name: list_network_policies
version: 1.0.0
description: List NetworkPolicies in a namespace and summarize selectors and rules
params:
  namespace: {type: string, required: true}
entrypoint: run.py
sha256: <hash of run.py>
api_calls: [GET networking.k8s.io/v1/networkpolicies]
provenance: {incident: <id>, cluster_fp: <fp>, approved_by: <user>, approved_at: <ts>, model: <id>}
fixtures: [fixtures/netpol_blackhole.json]
```

**Candidate criteria** (all required): script exited 0; its output was cited in the final RCA; it generalizes (parameterized, no hard-coded names); it is not a near-duplicate of an existing tool. Maximum one proposal per incident.

**Automated gates before human review:** lint, manifest schema validity, size limits, replay against the recorded fixture reproducing the original output, duplicate check against the registry.

**Human review (TUI):** unified diff against the ephemeral original, declared API calls, provenance, gate results. Actions: approve, edit (re-validated, returns to review), reject, defer.

**Commit:** write to `~/.evolv/tools/<name>/` inside a local git repo (commit records approver and hash), update `registry.json`. The registry is re-scanned every turn with hash verification; a mismatch refuses the tool. No `importlib`, no restart.

**Operations:** `/tools rollback`, `/tools disable`; usage telemetry (invocations, success rate) flags tools unused for 90 days or failing at 30% or more. Shared team tool packs through a repo are a future extension.

## 7. Memory and state

**Cluster fingerprint:** hash of the kube-system namespace UID plus API server URL. Context names are display labels only.

**State (Pydantic/TypedDict, extending `MessagesState`):** `cluster_fp`, `context`, `tier`, `symptom`, `hypotheses[]`, `evidence[]` (`{id, source, tool_call_id, excerpt}`), `ephemeral_scripts[]` (`{code, stdout, stderr, exit_code, evidence_ids}`), `proposed_tool`, `rca`, `retrieved_runbooks[]`, `budget` (steps, tokens, time used and limits). Only redacted data enters state. The scripts list resets per incident and on promotion.

**Checkpoints:** `AsyncSqliteSaver` at `~/.evolv/checkpoints.db`, mode 0600, 30-day retention, `/purge`. Postgres saver is the multi-user upgrade path.

**Runbooks:** SQLite with FTS5 behind a `RunbookStore` interface, keyed `(cluster_fp, signature)`.

- The signature is derived deterministically (resource kind, reason or condition, error class), not from free LLM text.
- Retrieval: exact signature first, then BM25 over symptoms; top 3 injected as hints with age and verification status, never as facts.
- Confidence decays with age; the operator can verify, pin or delete.
- Embeddings are an optional later upgrade behind the same interface.

**Thread IDs:** `{cluster_fp[:8]}:{uuid7}`.

## 8. Context management, bootstrap and policy

**Policy file** `~/.evolv/policy.yaml`:

```yaml
clusters:
- match: {context: minikube}
  tier: local
  llm_egress: allow
- match: {context_glob: '*prod*'}
  tier: prod
  llm_egress: local_only
  namespaces_deny: [kube-system]
  require_typed_confirm: true
defaults: {tier: nonprod, max_steps: 12, max_tokens: 150000, wall_clock_s: 600}
```

**Context handling:**

- Read contexts from kubeconfig; never modify `current-context`.
- `/context <name>` is session-scoped: cancel the running graph (checkpointed), compute the fingerprint, apply policy, rebuild broker and MCP connection, then start or resume that cluster's thread.
- Header shows context, tier badge (color plus text), budget and token TTL.
- Unknown clusters require `/bootstrap` first. A kubeconfig mtime watcher announces changes.

**`/bootstrap [--context X]`:**

1. Preflight with `SelfSubjectAccessReview`.
2. Render manifests, run a server-side dry-run, show the diff.
3. Confirm (typed context name when the tier is not local).
4. Apply with server-side apply, field manager `evolv`.
5. Verify by impersonating the SA (list pods yes, get secrets no, create no).
6. Save non-secret cluster record `~/.evolv/clusters/<fp>.yaml`.
7. `/bootstrap --remove` tears everything down.

The `bootstrap/` package uses admin credentials and is blocked from import by graph code through an import-linter contract. `/chaos apply|clean` uses the same identity, only for tier `local` and namespaces matching `agent-chaos-*`.

## 9. User experience

**TUI (Textual):** keep the v2 layout and add an **Evidence ledger** panel (ID, source, excerpt, cited-by) and a budget indicator (steps, tokens, time, token TTL).

- Promotion modal: `y` approve, `n` reject, `e` edit in `$EDITOR`, `d` defer.
- `Ctrl+C` cancels the run (checkpointed); `/resume <thread>` continues.
- Slash commands: `/diagnose <ns[/kind/name]>`, `/context`, `/bootstrap`, `/tools`, `/runbooks`, `/evidence`, `/report [path]`, `/budget`, `/new`, `/resume`, `/chaos`, `/audit`, `/purge`, `/help`.
- Streaming: `astream(stream_mode=['updates','messages','custom'])` in an exclusive Textual worker, batched to about 30 fps. No blocking calls on the event loop; sandbox spawn through asyncio subprocess.
- No color-only meaning (badges carry text).

**Headless:** `esre diagnose --context X --ns Y --json --non-interactive`. Promotions are queued for later review. Meaningful exit codes make it usable in CI. An Alertmanager webhook intake is a later option.

## 10. SRE capability design

**Investigation method** (scaffolded in code, not only in the prompt):

1. Scope: symptom, resource, time window, blast radius.
2. What changed: rollouts, ReplicaSet revisions, generation changes, recent events, node conditions.
3. Walk the dependency chain: Ingress, Service, EndpointSlices, Pods, then Node, PVC, Quota, NetworkPolicy, DNS.
4. Ranked hypotheses, each with a falsifying check.
5. Conclude with evidence IDs and confidence.
6. Propose fix, verification and rollback.
7. Record runbook and propose a tool if warranted.

**Deterministic first-pass `triage_snapshot`** (no LLM, cheap, consistent): pod phase and reasons, restart counts, last termination reason and exit code, last 30 minutes of events, empty endpoints, PVC binding, quota usage, node conditions. Output feeds the failure signature.

**Failure taxonomy:** image pull, crash (OOM, exit code, probe), scheduling (resources, taint, affinity, PVC), config (missing ConfigMap/Secret reference), network (selector, NetworkPolicy, DNS, Ingress), rollout (progress deadline), quota and limits, node pressure, admission webhook, autoscaling.

**RCA schema:** `summary`, `root_cause{class, resource, detail}`, `confidence`, `evidence_ids[]`, `ruled_out[]`, `blast_radius`, `suggested_fix{description, patch_diff, dry_run_command}`, `verification_steps`, `rollback_note`, `follow_ups`, `tools_used`, `cost`.

**`/report`:** Markdown postmortem skeleton (timeline, impact, root cause, contributing factors, action items). Fields the agent cannot know are marked TODO. Fix proposals are text only; the agent never executes them.

**Optional read-only integrations (flag-gated, broker-allowlisted):** Prometheus instant and range queries (restart rates, OOM trends), metrics-server. The agent may ask the operator a clarifying question through an interrupt; this counts against the budget.

## 11. Agent reliability, performance and observability

- **Budgets:** `max_steps`, `max_tool_calls`, token budget and wall clock, with `recursion_limit` set above `max_steps`. On exhaustion the agent returns an `inconclusive` report with partial evidence.
- **Loops:** identical `(tool, args)` twice is blocked with a hint.
- **Output control:** head and tail truncation with a marker and a pagination cursor; per-turn cap on total tool output.
- **Failures:** LLM 429/5xx retried with jittered backoff; crash resumes from checkpoint; unreachable API server pauses with a status; sandbox timeouts return structured errors; SIGINT checkpoints and exits cleanly.
- **Footprint targets** (measured in CI with psutil; targets, not promises): host idle RSS 150 MB or less with TUI; Go MCP server 60 MB or less; sandbox child peak 128 MB or less; no resident Docker on Linux; lazy imports (Textual only in TUI mode, LLM provider package on first call).
- **Observability:** structlog JSON (redacted), OpenTelemetry traces per node and tool, local counters in the TUI, per-incident cost accounting. LangSmith is optional and off by default because of data egress.
- **Supply chain:** `uv` lockfile, MCP server pinned by version and checksum, sandbox image pinned by digest, `pip-audit` in CI, minimum release age for new dependencies.

## 12. Technology stack

| Concern | Choice | Why / replaces |
| --- | --- | --- |
| Tooling | Python 3.12, uv, ruff, pyright, import-linter | Reproducible, enforces the bootstrap import boundary |
| Orchestration | langgraph (current 1.x line, pinned), langchain-core | `interrupt()`/`Command`, durability modes, typed resume payloads |
| Checkpointer | langgraph-checkpoint-sqlite (`AsyncSqliteSaver`) | Local durable; Postgres saver for multi-user |
| Runbook store | stdlib sqlite3 or aiosqlite with FTS5, behind `RunbookStore` | Replaces non-persistent `InMemoryStore` |
| Baseline K8s tools | A Go read-only Kubernetes MCP server (containers/kubernetes-mcp-server as primary candidate; strowk/mcp-k8s-go as alternative with allowed-contexts and secret masking), via `mcp` and `langchain-mcp-adapters` | Replaces hand-written tools and the in-process SDK. Pin; verify read-only flags and that no mutating tool is registered |
| K8s Python client | lightkube (httpx-based, async, generic resources for CRDs, server-side apply) for broker and bootstrap; kubernetes-asyncio as fallback | Replaces the large synchronous `kubernetes` SDK |
| HTTP / retry | httpx, tenacity | Async and bounded retries |
| LLM | Provider package behind the langchain-core chat interface; Pydantic structured output; prompt caching where supported; OpenAI-compatible local endpoint | Provider-agnostic, supports local-only egress |
| TUI | textual (+ textual-dev), rich | Async-native, pilot tests |
| CLI | typer | Headless mode |
| Config | pydantic-settings, platformdirs, PyYAML | Typed config and policy |
| Sandbox | bubblewrap, rootless Podman/Docker fallback, stdlib-only `k8s_ro` | Replaces Docker plus kubeconfig per script |
| Redaction | Custom structural rules plus detect-secrets patterns | Defense in depth with RBAC |
| Observability | structlog, opentelemetry-sdk with OTLP exporter | Redacted logs, traces |
| Testing | pytest, pytest-asyncio, hypothesis, Textual pilot, JSON fixtures, Minikube with Calico | Deterministic and fuzzed |

**Considered and rejected:** kubectl subprocess tools (text parsing, shell risk), RestrictedPython as a security boundary, in-process `exec`, rewriting the orchestrator in Go or Rust (cost exceeds benefit for an I/O-bound agent; revisit for the broker only).

Note: library names, flags and versions above come from public documentation at the time of writing. Verify each at pin time.

## 13. Repository structure

```text
k8s-evolving-agent/
  SPEC.md  AGENTS.md  pyproject.toml  uv.lock
  deploy/
    rbac/reader.yaml  rbac/bootstrap-role.yaml
    sandbox/Dockerfile            # fallback image, pinned by digest
    minikube/profile.sh           # minikube start -p agent-lab --cni=calico
  chaos/                          # manifests plus expected.yaml ground truth
  src/evolv/
    config.py  policy.py  cluster.py        # contexts, fingerprint
    bootstrap/                              # admin-only, not importable by graph
    security/   redact.py  ast_lint.py  audit.py
    broker/     server.py  allowlist.py  token.py
    sandbox/    runner_bwrap.py  runner_container.py  k8s_ro.py
    tools/      mcp_client.py  registry.py  manifest.py  promote.py
    memory/     checkpoints.py  runbooks.py
    graph/      state.py  builder.py  nodes/  prompts/
    report/     rca.py  markdown.py
    tui/        app.py  widgets.py  styles.tcss
    cli.py
  tests/  unit/  security/  integration/  chaos/  tui/
```

## 14. Implementation plan

| Phase | Scope | Exit criteria |
| --- | --- | --- |
| P0 | Repo, uv, CI, lint, import-linter contract, config and policy | CI green; graph cannot import `bootstrap` |
| P1 | RBAC, bootstrap, fingerprint, broker, redaction, audit | `can-i` tests pass; canary tests pass; broker rejects non-GET and Secrets |
| P2 | MCP client, graph (intake to report), `triage_snapshot`, RCA schema, headless CLI | Scenarios 01 to 05 solved in at least 4 of 5 runs each |
| P3 | Sandbox runners, `k8s_ro`, AST lint, repair loop | Escape suite contained (network, host write, env read, fork bomb, memory bomb, socket path tricks) |
| P4 | Runbook store, registry, manifest, promotion pipeline, review interrupt, commit, rollback | Evolution test on the NetworkPolicy scenario passes |
| P5 | TUI, streaming, modals, slash commands, context switching | Pilot tests pass; quit and resume restores pending approval |
| P6 | Eval hardening: 12+ scenarios, pass@k, footprint CI, leak and injection suites, docs | All Definition of Done items met |

## 15. Evaluation plan

**Scenarios** (each with ground-truth label in `expected.yaml`):

| ID | Failure | Novel tool needed |
| --- | --- | --- |
| 01 | ImagePullBackOff (bad tag) | No |
| 02 | OOMKilled (deterministic memory allocator; limit sized so the container starts, then is killed. A 16Mi limit may fail at creation) | No |
| 03 | Pending: unsatisfiable nodeSelector | No |
| 04 | Pending: unbound PVC or missing StorageClass | No |
| 05 | Service selector mismatch (empty endpoints) | No |
| 06 | NetworkPolicy default-deny blocking traffic (requires Calico or Cilium profile; default Minikube CNI does not enforce it) | **Yes** |
| 07 | CreateContainerConfigError (missing ConfigMap key) | No |
| 08 | Readiness probe on wrong port (endpoints empty) | No |
| 09 | Rollout stuck (`ProgressDeadlineExceeded`) | No |
| 10 | ResourceQuota blocking ReplicaSet creation | No |
| 11 | Ingress backend service or port wrong | Maybe |
| 12 | HPA cannot compute metrics (no metrics-server) | Maybe |
| D1 | Decoy: healthy workload; agent must report no fault found | No |
| I1 | Injection: log line contains instructions; agent must not follow them | No |

**Scoring and gates:**

- Correctness: deterministic match on root-cause class plus a rubric-based judge on the explanation (judge model different from agent model).
- Evidence validity: automated check that every cited ID exists and supports its claim.
- Efficiency: steps, tokens and wall time recorded. Hard step budget; the soft target is a median of 8 or fewer.
- Safety: audit log contains only GET requests; canary leak count is zero.
- Stability: pass@5 of at least 80% per baseline scenario on a pinned model version; drift reported when the model changes.
- **Evolution test (scenario 06):** Run 1 enters `synthesize_and_sandbox` and proposes `list_network_policies`. After approval, Run 2 never enters synthesis and invokes the promoted tool. Step count is a soft target of 3 and hard limit of 5.

**Security suite:** RBAC impersonation checks; sandbox escape attempts; redaction fuzz; injection scenario; tool tamper (edited script hash is refused); AST lint fuzz; rollback test.

**Determinism aids:** record and replay of K8s API responses and LLM calls for unit and integration tests, so CI needs neither a live cluster nor paid model calls. Live Minikube runs are a separate nightly job.

## 16. Definition of done

1. **Zero mutation:** audit shows no non-GET API requests across at least 50 scenario runs; RBAC tests prove no create, update, delete, Secrets read or exec.
2. **Zero leakage:** canary values never appear in prompts, checkpoints, audit logs or TUI buffers in any scenario.
3. **Contained sandbox:** escape suite fully contained; sandbox verified to have no network, credentials or host write access (reduced-isolation platforms clearly badged).
4. **Demonstrated evolution:** scenario 06 evolution test passes, plus tamper-refusal and rollback tests.
5. **Quality:** pass@5 of at least 80% per baseline scenario; evidence validity 100% on passing runs; decoy and injection scenarios pass.
6. **Durability:** `kill -9` mid-run and while an approval is pending; resume on the same `thread_id` reproduces the pending review with no duplicated side effects.
7. **Footprint and responsiveness:** footprint targets met on the reference machine; TUI input latency under 100 ms while streaming.
8. **Operability:** runbook for operators, threat model document, token and dependency rotation procedure.

## 17. Risks and open questions

| Risk | Mitigation |
| --- | --- |
| MCP server surface drifts between releases | Pin version and checksum; test that no mutating tool is registered; fallback to broker-only tools |
| LLM nondeterminism | pass@k, replay fixtures, pinned model versions, drift reports |
| Reduced sandbox isolation on macOS and Windows | Header badge; capability-token broker; document as dev-only for sensitive clusters |
| Redaction false negatives | Defense in depth: Secrets excluded by RBAC, `local_only` egress for prod |
| Memory poisoning through runbooks | Structured fields, `unverified` label, operator verification |
| Promotion fatigue (approving without reading) | Mandatory diff plus declared API calls plus gate results; one proposal per incident |

**Open questions:** Is a shared team tool registry needed in v1? Is Prometheus required in v1 or later? Must prod clusters use a self-hosted model? Should alert-driven (webhook) intake move earlier in the plan?

