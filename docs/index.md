# Evolv-SRE documentation

**An Evolving SRE Agent for Kubernetes** — *Investigate. Learn. Evolve.*

A read-only, human-governed troubleshooting agent. It investigates an incident, cites the evidence
behind its conclusion, proposes a fix, and gets better over time by promoting reviewed diagnostic
scripts into reusable tools.

## Start here

| If you want to… | Read |
| --- | --- |
| Run it for the first time | [Getting started](getting-started.md) |
| Understand how it works | [Architecture](architecture.md) |
| See the stack and why MCP is not the core | [Technical stack](stack.md) |
| Put it in front of a real cluster | [Deployment](deployment.md) |
| Gate a deployment on a verdict | [CI gates](ci-gates.md) |
| Look up a command or flag | [CLI reference](cli.md) |
| Operate it day to day | [Operator runbook](operator-runbook.md) |
| Know what it defends against | [Threat model](threat-model.md) |
| Break a cluster on purpose and score the agent | [Chaos lab](chaos-lab.md) |
| Change the code | [AGENTS.md](../AGENTS.md) and [SPEC.md](../SPEC.md) |

## At a glance

```mermaid
flowchart LR
    O([Operator]) -->|symptom| A[Evolv-SRE]
    A -->|GET only| B[(API broker)]
    B -->|short-lived token| K[(Kubernetes API)]
    A -->|redacted prompts| M[Model provider]
    A -->|proposal| O
    O -->|approve| R[(Reviewed tools + runbooks)]
    R --> A
```

- **Read-only.** Every request to a cluster is a `GET` through the broker, under an RBAC allowlist
  that excludes Secrets.
- **Evidence-backed.** Each conclusion cites IDs from an evidence ledger; a claim without proof
  does not pass validation.
- **Human-governed.** Fixes are proposed, never applied. Promoted tools need review, are
  hash-pinned, and are refused if edited.
- **Self-improving.** Incidents become runbooks; repeated diagnostics become tools.

## Diagrams

Every diagram is available as a standalone Mermaid source under [`diagrams/`](diagrams/) for export
to SVG or PNG:

| File | Shows |
| --- | --- |
| `diagrams/architecture.mmd` | Components and trust boundaries |
| `diagrams/graph.mmd` | The diagnosis state machine |
| `diagrams/request-path.mmd` | One tool call, end to end |
| `diagrams/promotion.mmd` | The promotion lifecycle |
| `diagrams/deployment.mmd` | Where it runs and what it talks to |

Render any of them with the [Mermaid CLI](https://github.com/mermaid-js/mermaid-cli):

```bash
npx -y @mermaid-js/mermaid-cli -i docs/diagrams/architecture.mmd -o docs/images/architecture.svg
```

## Screenshots

`docs/images/tui.png` is referenced from the [CLI reference](cli.md). To capture it, see
[`docs/images/README.md`](images/README.md).
