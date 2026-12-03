# Technical stack

Every version below is the one the repository pins today (`pyproject.toml`, `uv.lock`); nothing here
is aspirational.

## Runtime

| Layer | Choice | Version | Why |
| --- | --- | --- | --- |
| Language | Python | 3.12+ (CI: 3.12, dev: 3.13) | One language for the agent, the CLI and the TUI |
| Orchestration | LangGraph | 1.2.25 | A typed state machine with checkpointing, interrupts and resumption — the promotion review needs a durable pause |
| Model access | langchain-core + langchain-openai | ≥1.2, ≥0.3 | Any OpenAI-compatible endpoint; imported lazily on the first model call |
| Checkpoints | langgraph-checkpoint-sqlite | ≥3 | State per thread in one SQLite file, resumable after a crash or a pending approval |
| Memory | SQLite FTS5 | stdlib | Runbooks keyed by cluster fingerprint, searchable, no server |
| Kubernetes HTTP | httpx | ≥0.27 | Async, explicit TLS contexts, one client per trust boundary |
| Kubernetes objects | lightkube | 1.0.2 | Typed read of API objects; no kubectl subprocess, no text parsing |
| Terminal UI | Textual | ≥8 | Streaming, modals, workers, a pilot harness for tests |
| Terminal rendering | Rich | ≥13 | Markdown and tables in the TUI and the postmortem |
| CLI | Typer | ≥0.15 | Meaningful exit codes for CI gates |
| Config / schema | pydantic, pydantic-settings | ≥2.9, ≥2.5 | Typed settings from `EVOLV_*`, typed RCA and state |
| Retries | tenacity | ≥9 | Broker and model calls |
| MCP client (optional) | mcp, langchain-mcp-adapters | ≥1.29, 0.3.2 | T0 baseline tools when a server is configured — see below |
| YAML | pyyaml | ≥6 | Policy, chaos fixtures, kubeconfig |
| Logging | structlog | ≥24 | JSON audit and run logs |

## Tooling

| Purpose | Tool | Version |
| --- | --- | --- |
| Package manager, resolver, builds | uv | 0.12.3 |
| Tests | pytest, pytest-asyncio, hypothesis, psutil | ≥8, ≥0.24, ≥6, ≥6 |
| Lint and format | ruff | ≥0.7 |
| Types | pyright | ≥1.1.380 |
| Architecture contracts | import-linter | ≥2.1 |
| CI and release | GitHub Actions | `ci.yml`, `release.yml` |
| Lab cluster | Minikube v1.39.0, Kubernetes v1.37.0, Calico | profile `agent-lab` |
| Cluster client | kubectl v1.37.3 | checksum-verified |

## How the layers stack

```mermaid
flowchart TB
    subgraph surface["Surface"]
        CLI["esre diagnose / eval / bootstrap<br/>Typer · exit codes"]
        TUI["esre tui<br/>Textual · Rich"]
    end
    subgraph core["Agent core"]
        G["LangGraph state machine<br/>nodes/ · prompts/"]
        RCA["RCA schema + evidence ledger<br/>pydantic"]
    end
    subgraph boundaries["Boundaries — each owns one invariant"]
        BRK["Broker: GET only, allowlist, rate limit<br/>httpx · TokenRequest"]
        SBX["Sandbox: no credentials, no network<br/>bwrap / rootless container"]
        RED["Redaction · AST lint · audit<br/>structlog JSONL"]
    end
    subgraph state["State"]
        CP[("checkpoints.db<br/>SQLite")]
        RB[("runbooks.db<br/>FTS5")]
        TR[("tools/<br/>hash-pinned manifests")]
    end
    subgraph outside["Outside the process"]
        K8S[("Kubernetes API")]
        LLM["OpenAI-compatible model"]
        MCP["Read-only MCP server<br/>(optional T0 tools)"]
    end

    CLI --> G
    TUI --> G
    G --> RCA
    G --> RED
    G <--> CP
    G <--> RB
    G <--> TR
    G --> SBX
    SBX --> BRK
    G --> BRK
    BRK --> K8S
    G --> LLM
    G -.-> MCP
    MCP -.-> K8S

    classDef own fill:#e8f4ff,stroke:#1f6feb
    class BRK,SBX,RED own
```

The dashed path is the optional one: with no MCP server configured, the agent reaches the cluster
only through the broker, and every tool is either a promoted manifest or an ephemeral script.

## Why MCP was not the primary tool path

MCP is **supported, not central**. It is wired (`tools/mcp_client.py`, `EVOLV_MCP_COMMAND`), pinned,
and guarded, but a fresh install reaches the cluster through the broker alone. That was a deliberate
trade, made after the first design (SPEC v2) put a Go Kubernetes MCP server at the centre.

**What the MCP server would have bought.** A broad, maintained catalogue of Kubernetes tools without
writing them; a language-agnostic boundary; third-party servers for anything else.

**What it costs against this agent's invariants.**

| Concern | The broker | A Kubernetes MCP server |
| --- | --- | --- |
| Who authorises the call | The agent's own RBAC identity (`evolv-sa`), short-lived token | Whatever kubeconfig the server process holds |
| Proof of "GET only" | One code path; the broker rejects `method != GET` | A claim about someone else's binary |
| Allowlist | Explicit, auditable, Secrets excluded by construction | Depends on the server's flags and version |
| Prompt-injection surface | Tools are a fixed, typed set | The server advertises its catalogue to the model; a drifting release can widen it |
| Failure mode | 403 from our own code, with a reason | A tool that exists and happens to write |
| Reproducibility | Pinned code in the repo | Pinned binary plus its own release cadence |
| Sandbox | Scripts talk to the broker with a capability token | A second, unvetted credential path inside the trust boundary |

The deciding question was not capability but **who can prove the invariant**. This agent's central
promise is "no mutation, no Secrets". With the broker, that is a property of code we ship and test:
one `if method != "GET"`, one allowlist, one audit line per request. With an external MCP server, it
becomes a property of a binary we trust and a flag we hope is set — and the agent cannot prove it
for a server it did not write.

A second reason: **every answer must be citable**. The agent scores evidence by the exact request
that produced it. A broker returns the API response the agent recorded; an MCP tool returns whatever
text the server chose to summarise, which the agent cannot validate as a source.

**How MCP is kept, without the risk.** When `EVOLV_MCP_COMMAND` is set, the baseline tools connect
over stdio and are filtered at registration: any tool whose name or description suggests mutation
(`create`, `delete`, `patch`, `exec`, `scale`, `rollout`, `port-forward`, …) is refused and never
exposed to the graph. MCP tools are *T0* — baseline reads that never need promotion — and the
broker remains the only path that carries a cluster credential.

**When to reconsider.** If a Kubernetes MCP server ships a signed, read-only build that enforces
`GET`-only and Secrets exclusion itself, and returns structured objects rather than prose, it becomes
a safe second path. Until then it is an optional convenience, not the foundation.
