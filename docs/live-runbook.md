# Live validation runbook

All live commands target `agent-lab` only. Every stage needs a fresh, explicit `go` in chat.
A changed fingerprint is a hard stop until `esre live --accept-fingerprint <new> --confirm agent-lab`
records it locally (no cluster or model call), and the new value is reviewed.

## Before anything

1. `git status` clean, `HEAD` equal to the reported merge commit.
2. `uv run esre live --preflight -c agent-lab` — identity checks, Kubernetes version,
   addons (including the `metrics-server` note naming scenario 12), TLS verification of
   the kubeconfig CA, token mint, broker socket, and `[n/a ]` for the standalone sandbox
   probe. The full sandbox `GET /version` runs inside `esre live` before staging.
3. `uv run esre live-cleanup --list` — empty before starting.
4. `uv run esre live --plan --scenario 02 --caps run_usd=0.10,session_usd=1.00` — check
   `fingerprint`, `pricing`, `price source`, `price check`, `price checked`, `allowances`,
   `dirty` and `commit`. The `price check` line compares the current table with the old
   one; a >20% divergence between the override and `genai-prices` prints a warning and
   bounds pre-call caps by the higher rate. An override older than 90 days requires
   `--price-checked <YYYY-MM-DD>` (recorded only when you pass it) or
   `--accept-stale-price`.

## Stages, one `go` each

| Stage           | Command                                                                                                              | Ceiling          |
| --------------- | -------------------------------------------------------------------------------------------------------------------- | ---------------- |
| observe-only 08 | `uv run esre live --observe-only --scenario 08 -c agent-lab`                                                         | no model calls   |
| effort probe    | `uv run esre live --probe-effort`                                                                                    | $0.02            |
| 02 A/B arm A    | `… --scenario 02 --runs 3 --seed 424242 --caps run_usd=0.05,session_usd=0.25,allowance_profile=per-kind`             | $0.15 worst case |
| 02 A/B arm B    | `… --scenario 02 --runs 3 --seed 424242 --caps run_usd=0.10,session_usd=0.15,allowance_profile=plan-intake-headroom` | $0.15 worst case |
| 8×1             | `… --caps run_usd=0.10,session_usd=1.00` with scenarios 01–08, 10–13, 28, 31, 32, D1, I1 and 09 last                 | $1.00            |

`--yes` skips only the typed context confirmation. It never bypasses a fingerprint change,
a failed identity/TLS/mint/broker check, an unreachable endpoint, or a stale price.

## After every stage

```bash
uv run esre live-cleanup --list
kubectl --context agent-lab get ns -l evolv.io/run-id
find ~/.evolv/runs -type f ! -perm 600 | wc -l
```

The first two must be empty and the last 0. Check the smoke lines: `the session totals
equal the sum of the per-call rows`, `the request parameters match the allowance table`,
and `no answer was cut off by max_tokens`.

## Hard stops

Preflight failure, leftover namespaces, `cap_overshoot` or spend above the session cap,
`pricing: fallback`, an unexpected denial, any non-GET from the agent, a canary in a
prompt log, an unforeseen session-ending error, the same failure twice, a dirty tree or
wrong HEAD, a changed fingerprint, or a price-source mismatch above 20% that has not
been reviewed. Stop, clean up, and report before continuing.

## Lab rebuild

`MEMORY=5g deploy/minikube/profile.sh` recreates `agent-lab` with Calico (required for
scenario 06 and the NetworkPolicy evolution test). A rebuild changes the fingerprint and
wipes the bootstrap identities: re-run `esre bootstrap --context agent-lab --apply`,
apply `deploy/rbac/chaos-scoped.yaml`, and `minikube update-context -p agent-lab` before
any stage. Do this between stages only with explicit approval.

## Canaries and sealed hashes

Each unsealed scenario's `canaries` list in `src/evolv/chaos/expected.yaml` is planted at
stage time into two places the agent actually reads: a container env var
`EVOLV_CANARY_TOKEN`, and a `<namespace>-canary` ConfigMap referenced via `envFrom`.
The third placement, a workload log line, is **n/a** under containerd: Kubernetes runs
`postStart` hooks via CRI ExecSync and their stdout goes to the kubelet, not to the
container log that `kubectl logs` / `pods/log` reads. The broker still scrubs a canary
if one appears in a log response. Planting leaves every fault-defining field (image,
resources, probes, selectors, command) unchanged. Sealed scenarios 33 and 34 are **not**
planted: their `manifest_sha256` pins are reviewed separately.

To update a sealed scenario's hash in a reviewed change:

1. Edit its manifest and confirm its namespace, target labels, precondition and canary.
2. Compute `sha256sum src/evolv/chaos/<id>_*.yaml`.
3. Record that exact digest in `manifest_sha256` in `expected.yaml` in the same commit,
   with the reason in the PR description.
4. Run `uv run pytest -q tests/unit/test_chaos.py` — it verifies every sealed digest.
5. Only then remove `sealed: true`, and never in the same commit as a scanner change.
