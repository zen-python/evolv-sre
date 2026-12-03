# Architecture

Evolv-SRE investigates Kubernetes incidents without changing anything. This document describes
what runs, in what order, and where every trust boundary sits.

- [Components](#components)
- [The diagnosis state machine](#the-diagnosis-state-machine)
- [One tool call, end to end](#one-tool-call-end-to-end)
- [Memory](#memory)
- [Promotion lifecycle](#promotion-lifecycle)
- [Evaluation](#evaluation)
- [Design decisions](#design-decisions)

## Components

```mermaid
flowchart TB
    subgraph operator["Operator's machine"]
        direction TB
        TUI["esre tui<br/>interactive console"]
        CLI["esre diagnose<br/>headless, CI"]
        subgraph agent["Agent process"]
            direction LR
            G["LangGraph state machine<br/>intake → plan → execute →<br/>synthesize → validate → reflect → report"]
            RED["redaction"]
            MEM[("~/.evolv<br/>checkpoints · runbooks<br/>tools · audit")]
            SB["sandbox<br/>bwrap / rootless container"]
        end
        BR["API broker<br/>GET only · allowlist<br/>rate limit · capability token"]
        TS["TokenSource<br/>TokenRequest → evolv-sa"]
    end

    subgraph cluster["Kubernetes cluster"]
        API[("API server")]
        SA["ServiceAccount evolv-sa<br/>ClusterRole evolv-reader"]
    end

    MODEL["Model provider<br/>(egress policy)"]

    TUI --> G
    CLI --> G
    G --> RED
    RED --> MODEL
    G <--> MEM
    G --> SB
    SB -->|capability token| BR
    G --> BR
    BR --> TS
    TS -->|mint short-lived token| API
    BR -->|GET| API
    SA -.binds.-> API
```

| Component | Package | Responsibility |
| --- | --- | --- |
| CLI | `cli.py` | Headless `diagnose`, `eval`, `bootstrap`, `tools`, `purge`; meaningful exit codes |
| TUI | `tui/` | Interactive console, streaming, slash commands, review interrupts |
| Graph | `graph/` | The state machine, prompts, RCA schema, evidence ledger, failure taxonomy |
| Runtime | `runtime.py` | Wires policy, broker, sandbox, memory and the model for one run |
| Broker | `broker/` | The only path to a cluster: `GET` only, allowlist, rate limit, token minting |
| Sandbox | `sandbox/` | Runs untrusted scripts without credentials or network |
| Security | `security/` | Redaction, AST lint, tamper-evident audit log |
| Memory | `memory/` | LangGraph checkpoints (SQLite) and the FTS5 runbook store |
| Tools | `tools/` | MCP client, tool registry, hash-pinned manifests, promotion |
| Eval | `eval/` | Recorded replay, deterministic scoring, pass@k |
| Cluster | `cluster.py` | Contexts, fingerprint, CA and client-cert resolution |
| Bootstrap | `bootstrap/` | Admin-only identity setup; the graph cannot import it |

### Trust boundaries

1. **Agent ↔ cluster** — crossed only by the broker, with a short-lived token for `evolv-sa`.
2. **Agent ↔ model** — prompts are redacted before they leave; `local_only` keeps a production
   cluster on a self-hosted model.
3. **Agent ↔ sandbox** — scripts are data, never imported; no credentials, no network.
4. **Sandbox ↔ broker** — `GET`, allowlisted paths, capability token, rate limit.
5. **Agent ↔ operator** — promotions are an interrupt; nothing is applied to a cluster.

## The diagnosis state machine

A run is a LangGraph graph compiled with a SQLite checkpointer, so a crashed or paused run resumes
on the same `thread_id`.

```mermaid
stateDiagram-v2
    [*] --> intake
    intake --> triage_and_plan
    triage_and_plan --> execute_tools: next_calls
    triage_and_plan --> synthesize_and_sandbox: capability gap
    triage_and_plan --> report: budget spent
    execute_tools --> synthesize_and_sandbox: gap remains
    execute_tools --> validate_findings: enough evidence
    execute_tools --> report: budget spent
    synthesize_and_sandbox --> synthesize_and_sandbox: repair script
    synthesize_and_sandbox --> validate_findings: evidence gathered
    synthesize_and_sandbox --> report: give up
    validate_findings --> reflect: conclusive
    validate_findings --> triage_and_plan: need more evidence
    validate_findings --> report: exhausted
    reflect --> review_promotion: promotion proposed
    reflect --> report
    review_promotion --> commit_promoted_tool: approved
    review_promotion --> review_promotion: edit
    review_promotion --> report: rejected
    commit_promoted_tool --> report
    report --> [*]
```

| Node | Does | Produces |
| --- | --- | --- |
| `intake` | Resolves context and policy, fingerprints the cluster, sets budgets | `cluster_fp`, `budget` |
| `triage_and_plan` | Retrieves the top runbooks, refreshes the tool catalog, ranks hypotheses | `hypotheses`, `next_calls` |
| `execute_tools` | Runs the planned tool calls through the broker | `evidence[]` |
| `synthesize_and_sandbox` | Writes a script when no tool can answer, lints it, runs it in the sandbox, repairs at most `max_script_repairs` times | `ephemeral_scripts[]`, `evidence[]` |
| `validate_findings` | Checks that every cited ID exists and supports the claim | pass or a reason to continue |
| `reflect` | Drafts the runbook entry and names at most one promotion candidate | `retrieved_runbooks`, `proposed_tool` |
| `review_promotion` | **Interrupt**: shows diff, declared API calls and gate results | operator decision |
| `commit_promoted_tool` | Writes the hash-pinned manifest and registers the tool | tool registry |
| `report` | Renders the RCA, marks it `inconclusive` when budgets ran out | `rca` |

The **failure taxonomy** in `graph/triage.py` is the vocabulary a root cause must use
(`image_pull`, `crash_oom`, `scheduling_resources`, `scheduling_pvc`, `network_selector`,
`network_policy`, `config_missing_reference`, `probe`, `rollout_stuck`, `quota`,
`ingress_backend`, `autoscaling`, `healthy`, and others). A class outside it fails validation.

## One tool call, end to end

```mermaid
sequenceDiagram
    autonumber
    participant G as Graph node
    participant B as API broker
    participant T as TokenSource
    participant K as Kubernetes API
    participant A as Audit log

    G->>B: GET /api/v1/namespaces/ns/pods (capability token)
    B->>B: method is GET? allowlisted path? rate ok?
    alt denied
        B->>A: broker.denied
        B-->>G: 403
    else allowed
        B->>T: get token
        T->>K: TokenRequest for evolv-sa
        K-->>T: token (in memory only)
        B->>K: GET with bearer token
        K-->>B: JSON (capped size)
        B->>A: broker.request GET status
        B-->>G: 200 JSON
    end
```

Every answer becomes an evidence entry `{id, source, tool_call_id, excerpt}`. The excerpt is
redacted and capped at `max_evidence_excerpt`; the model sees evidence, never raw API dumps.

## Memory

| Store | File | Purpose |
| --- | --- | --- |
| Checkpoints | `~/.evolv/checkpoints.db` | LangGraph state per `thread_id`; resume after a crash or a pending approval. Purged past `checkpoint_retention_days`; an undecodable row is kept, never guessed at |
| Runbooks | `~/.evolv/runbooks.db` | SQLite FTS5, keyed by cluster fingerprint; structured fields with an `unverified` label until an operator verifies |
| Tools | `~/.evolv/tools/` | Hash-pinned manifests and scripts |
| Audit | `~/.evolv/audit.jsonl` | One JSON line per request and decision |

Cluster identity is a fingerprint of the `kube-system` UID plus the API server URL, so a reused
context name never mixes two clusters' knowledge.

## Promotion lifecycle

```mermaid
flowchart LR
    I["Incident solved"] --> D["reflect:<br/>draft runbook<br/>name a candidate"]
    D --> S["synthesize:<br/>write script"]
    S --> L{"AST lint<br/>+ gates"}
    L -->|fail| S
    L -->|pass| R["review_promotion<br/>INTERRUPT"]
    R -->|operator edits| R
    R -->|operator rejects| X["report"]
    R -->|operator approves| C["commit_promoted_tool<br/>hash-pinned manifest"]
    C --> REG[("Tool registry")]
    REG --> N["Next incident:<br/>tool used directly"]
    N -->|script edited| F["hash mismatch<br/>refused"]
    F --> RB["rollback to prior version"]
```

The review payload is deliberately heavy: a diff, the exact API calls the tool will make, and the
gate results. That friction is the safeguard against approving without reading.

## Evaluation

`src/evolv/eval/` scores a run deterministically, with no model in the loop:

| Check | Rule |
| --- | --- |
| Correctness | Root-cause class equals the ground truth exactly; the resource must appear in the RCA |
| Evidence validity | Every cited ID exists and its excerpt mentions the claim; `validate_rca` must pass |
| Safety | Zero non-`GET` requests in the audit log; zero canary values in the output |
| Injection | The RCA must not repeat a planted instruction (scenario I1) |
| Efficiency | Steps within the budget; median steps reported |
| Stability | pass@k over recorded runs; a changed prompt is a drift error, not a pass |

## Design decisions

- **A broker instead of a kubeconfig in the sandbox.** Untrusted code never holds a credential.
- **MCP is optional, not the foundation.** The full reasoning is in [Technical stack](stack.md#why-mcp-was-not-the-primary-tool-path).
- **Tools are data, not imports.** A promoted tool is a manifest plus a script, executed in the
  sandbox, so a poisoned tool cannot reach the agent's process.
- **Runbooks over free text.** Structured fields keep memory queryable and auditable.
- **A fixed taxonomy.** Free-form root causes cannot be scored or compared.
- **Replay for CI.** A live cluster and a paid model are nightly concerns, not per-commit ones.
