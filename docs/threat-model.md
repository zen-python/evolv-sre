# Threat model

Scope: the agent process, its sandbox, the read-only broker, the model provider and the operator.
Each threat names the control that answers it and the test that proves the control.

## Assets

| Asset | Why it matters |
| --- | --- |
| Cluster credentials | A token that can write is an incident waiting to happen |
| Secrets and ConfigMap contents | Credentials and connection strings live there |
| The operator's cluster | The agent must never mutate it |
| Model prompts and responses | They leave the machine; they must carry no secret |
| Promoted tools | Executable knowledge; a poisoned one runs with the agent's reach |
| Runbook memory | Knowledge that shapes every future diagnosis |
| Audit log | The evidence that the above held |

## Trust boundaries

1. **Agent ↔ cluster.** Crossed only by the broker, with a short-lived token for `evolv-sa`.
2. **Agent ↔ model provider.** Prompts are redacted before they leave; `local_only` policy keeps
   a production cluster on a self-hosted model.
3. **Agent ↔ sandbox.** Scripts are untrusted data. They run without credentials, without network,
   and talk to the broker only through a socket with a capability token.
4. **Sandbox ↔ broker.** The broker accepts only `GET`, only allowlisted paths, and rate limits.
5. **Agent ↔ operator.** Promotions are a review interrupt; nothing is applied to a cluster.
6. **Cluster content ↔ agent.** Pod logs, events and manifests are attacker-controlled text.

## Threats

| # | Threat | Control | Proof |
| --- | --- | --- | --- |
| T1 | The agent mutates the cluster | Broker rejects non-GET; RBAC has no write verbs; there is no apply path in the code | `tests/security/` can-i matrix; broker 405 tests; audit non-GET count in `eval` |
| T2 | Secrets leak to the model, checkpoints, logs or TUI | Secrets are outside the RBAC allowlist, the broker allowlist refuses them, redaction runs before state | canary tests; `score_run` counts canary leaks and must report zero |
| T3 | A redaction miss | Defence in depth: allowlist first, redaction second, `local_only` egress for prod | redaction fuzz suite |
| T4 | Prompt injection from logs, events or manifests | Content is evidence, never instruction; the system prompt says so; an injection scenario must still name the real fault | chaos scenario I1 via `esre eval` |
| T5 | Sandbox escape (network, host write, env read, fork bomb, memory bomb, socket path tricks) | bwrap or rootless container, no credentials, no network, resource limits | escape suite in `tests/security/` |
| T6 | Credential theft from the sandbox | The sandbox never holds a token; the broker mints and holds it | sandbox tests assert no token in the environment |
| T7 | A promoted tool is tampered with | Hash-pinned script; an edited script is refused | tamper test in the evolution suite |
| T8 | Memory poisoning through runbooks | Structured fields, `unverified` label until an operator verifies, one proposal per incident | runbook store tests |
| T9 | Promotion fatigue (approve without reading) | Mandatory diff, declared API calls and gate results in the review payload | review tests |
| T10 | The model provider is unavailable or drifts | Replay fixtures, pass@k, drift reported as a replay error | `esre eval` |
| T11 | Reduced isolation on macOS/Windows | The TUI badges the session; documented as dev-only for sensitive clusters | TUI header test |
| T12 | Denial of service through the agent | Token, step and wall-clock budgets; broker rate limit; response size cap | budget tests |
| T13 | The bootstrap identity is misused | `bootstrap` is admin-only, the graph cannot import it (import contract), it is a CLI action with `--confirm` | lint-imports; CLI tests |

## Assumptions

- The operator's kubeconfig and the model credentials are protected by the operator.
- The Kubernetes API server enforces RBAC; the agent does not rely on its own checks alone.
- The container runtime or `bwrap` is sound; the agent assumes the sandbox boundary holds and adds
  no privilege inside it.

## Out of scope for v1

In-cluster multi-tenant service mode, auto-remediation, and running with a write identity under
any flag.
