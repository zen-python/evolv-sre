<div align="center">

# Evolv-SRE

**An Evolving SRE Agent for Kubernetes**

*Investigate. Learn. Evolve.*

[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](pyproject.toml)
[![License](https://img.shields.io/badge/license-see%20repository-lightgrey.svg)](#license)
[![Tests](https://img.shields.io/badge/tests-105%20passing-brightgreen.svg)](#development)

[Quickstart](#quickstart) · [How it works](#how-it-works) · [Documentation](#documentation) ·
[Safety](#safety-guarantees) · [Chaos lab](#chaos-lab)

</div>

---

Evolv-SRE is a read-only, human-governed troubleshooting agent for Kubernetes. Point it at a
symptom, an alert, or a workload that will not converge. It forms hypotheses, gathers evidence
through a locked-down API broker, names a root cause with cited proof, and proposes a fix — it never
applies one.

It improves the way an SRE team does: each incident becomes a runbook entry, and a diagnostic that
keeps recurring can be promoted into a reusable, reviewed, hash-pinned tool.

```markdown
$ esre diagnose -c minikube -n payments -s "checkout 5xx" --out postmortem.md
```

```markdown
# Postmortem: network_selector on svc/checkout

- Cluster: `minikube` (fingerprint `6f9c1a2b`)
- Status: conclusive
- Confidence: 0.9

## Root cause

The Service selector app=checkout-v1 matches no pod.

**Class:** `network_selector`  **Resource:** `svc/checkout`

Deployment pods carry app=checkout; selector app=checkout-v1 matches none.

## Evidence

| ID | Source | Cited | Excerpt |
| --- | --- | --- | --- |
| E1 | get svc/checkout | yes | svc/checkout spec.selector {app: checkout-v1} |
| E2 | get endpoints/checkout | yes | Endpoints/checkout subsets: [] |

## Proposed fix (not applied)

Set spec.selector.app to checkout
```

Sections marked `TODO (operator)` — impact, ruled out, verification, rollback, action items — are
yours to fill; the agent will not invent them.

## Why Evolv-SRE

- **Evidence-backed.** Every conclusion cites IDs from an evidence ledger. A claim without proof
  fails validation, and the report says so.
- **Read-only by construction.** Only `GET` requests, only through the broker, only with an RBAC
  allowlist that excludes Secrets and every write verb.
- **Human-governed.** Fixes are proposals. Tools are promoted only through a review interrupt that
  shows the diff, the API calls and the gate results.
- **Continuously evolving.** Runbooks accumulate per cluster fingerprint; promoted tools are
  hash-pinned and refused if edited.
- **Honest when unsure.** Budgets are hard limits; when they run out the status is `inconclusive`,
  not a guess.

## Quickstart

```bash
git clone git@github.com:zen-python/evolv-sre.git
cd evolv-sre
uv sync
export EVOLV_BASE_URL="https://api.openai.com/v1" OPENAI_API_KEY="sk-..."

esre bootstrap --context minikube --apply --confirm   # read-only identity
esre tui --context minikube                           # interactive
```

Headless, for CI:

```bash
esre diagnose -c minikube -n payments -s "checkout 5xx" --out postmortem.md
```

Exit `0` conclusive · `2` inconclusive · `3` error · `4` egress refused. Full walkthrough:
[Getting started](docs/getting-started.md).

## How it works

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

A run is a state machine — `intake → triage_and_plan → execute_tools → synthesize_and_sandbox →
validate_findings → reflect → (review_promotion) → report` — checkpointed in SQLite so a crash or a
pending approval resumes on the same thread.

- **The broker** is the only path to a cluster: `GET` only, allowlisted paths, rate limited, and it
  mints a short-lived token for the `evolv-sa` ServiceAccount.
- **The sandbox** runs untrusted scripts with no credentials and no network; they talk to the broker
  through a capability token.
- **Redaction** runs before anything enters prompts, checkpoints, the audit log or the TUI.
- **The taxonomy** is fixed (`image_pull`, `crash_oom`, `scheduling_resources`, `network_selector`,
  `network_policy`, `probe`, `rollout_stuck`, `quota`, …), so results are comparable and scorable.

Full design with diagrams: [Architecture](docs/architecture.md).

## Safety guarantees

| Guarantee | How it holds | Proof |
| --- | --- | --- |
| Never mutates a cluster | Broker rejects non-`GET`; RBAC has no write verbs; no apply path in code | `tests/security/`, broker tests, audit non-`GET` count in eval |
| Never reads Secrets | Outside the RBAC and broker allowlists | `can-i` matrix, allowlist tests |
| Never leaks canaries | Redaction before state, prompts, logs and TUI | canary tests, `score_run` leak count |
| Never imports a tool | Promoted tools are data, run in the sandbox | sandbox and promotion tests |
| Never silently guesses | `inconclusive` on budget exhaustion; evidence validation | graph tests |
| Never drifts unnoticed | Replay is strict: a changed prompt fails | `esre eval` |

Threat model with every control and its test: [docs/threat-model.md](docs/threat-model.md).

## Chaos lab

Fourteen fixtures — twelve failure modes, a healthy decoy and a prompt-injection case — with ground
truth, applied to `agent-chaos-*` namespaces only:

```bash
MEMORY=5g deploy/minikube/profile.sh    # Minikube profile `agent-lab` with Calico
esre tui --context agent-lab
/chaos apply
/diagnose agent-chaos-06
/chaos clean
```

Scenario list, gotchas (a real allocator for OOM, Calico for NetworkPolicy) and scoring:
[Chaos lab](docs/chaos-lab.md).

## Documentation

| Document | Covers |
| --- | --- |
| [docs/getting-started.md](docs/getting-started.md) | Install, configure, first diagnosis, troubleshooting |
| [docs/architecture.md](docs/architecture.md) | Components, state machine, request path, memory, evaluation |
| [docs/stack.md](docs/stack.md) | Pinned stack, layering diagram, and why MCP is not the core |
| [docs/deployment.md](docs/deployment.md) | Minikube, kind, EKS/GKE/AKS, policy, CI, air-gapped, upgrade |
| [docs/cli.md](docs/cli.md) | Every command, flag, slash command and environment variable |
| [docs/operator-runbook.md](docs/operator-runbook.md) | Day-two operations |
| [docs/ci-gates.md](docs/ci-gates.md) | `--ci` verdicts and pre/post-deployment gates |
| [docs/chaos-lab.md](docs/chaos-lab.md) | The evaluation lab |
| [docs/threat-model.md](docs/threat-model.md) | Assets, trust boundaries, threats |
| [docs/releasing.md](docs/releasing.md) | Versioning and the release workflow |
| [AGENTS.md](AGENTS.md) | Contributor contract |
| [SPEC.md](SPEC.md) | Specification v3 |

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `EVOLV_HOME` | `~/.evolv` | Root of agent state |
| `EVOLV_MODEL` | `gpt-6-luna` | Model name |
| `EVOLV_BASE_URL` | — | OpenAI-compatible endpoint |
| `OPENAI_API_KEY` | — | Key, read from the variable named by `EVOLV_API_KEY_ENV` |
| `EVOLV_MAX_STEPS` | `12` | Hard step budget |

The rest, plus per-cluster policy (`~/.evolv/policy.yaml`), is in the [CLI reference](docs/cli.md#environment)
and [deployment guide](docs/deployment.md#policy-per-cluster).

## Development

```bash
uv sync
uv run pytest -q              # no live cluster and no paid model needed
uv run ruff check .
uv run lint-imports
```

Start with [AGENTS.md](AGENTS.md) for the invariants and test conventions.

## License

See the repository for licensing.
probe
probe2
