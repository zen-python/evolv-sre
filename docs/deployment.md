# Deployment

Evolv-SRE runs on the operator's machine and talks to a cluster over its API. There is no
in-cluster server in v1: you deploy an identity into the cluster, not the agent.

```mermaid
flowchart TB
    subgraph dev["Developer laptop / CI runner"]
        BIN["esre (uv or pipx)"]
        KC["kubeconfig<br/>context + CA + client cert"]
        ST[("~/.evolv")]
    end
    subgraph lab["Local lab"]
        MK["Minikube profile agent-lab<br/>Calico CNI"]
    end
    subgraph prod["Production cluster"]
        RB["RBAC: evolv-reader<br/>no Secrets, no writes"]
        SA["SA evolv-sa"]
    end
    M["Model endpoint<br/>hosted or self-hosted"]

    BIN --> KC
    BIN <--> ST
    BIN -->|GET| MK
    BIN -->|GET| RB
    RB --> SA
    BIN -->|redacted prompts| M
```

## What gets deployed, and what does not

| In the cluster | On the operator's machine |
| --- | --- |
| Namespace `evolv` | `esre` and its `.venv` |
| ServiceAccount `evolv-sa` | `~/.evolv`: checkpoints, runbooks, tools, audit log |
| ClusterRole `evolv-reader` + binding | the kubeconfig the agent reads |
| (optionally) an identity allowed to mint `evolv-sa` tokens | model credentials |

Nothing else. The agent holds no long-lived token; it mints short-lived ones through
TokenRequest and keeps them in memory.

## Local lab: Minikube with Calico

The default Minikube CNI does not enforce NetworkPolicy, so the default-deny scenario would be
invisible. The shipped profile starts a cluster that does:

```bash
MEMORY=5g CPUS=3 deploy/minikube/profile.sh     # profile `agent-lab`
esre bootstrap --context agent-lab --apply --confirm
esre tui --context agent-lab
```

| Variable | Default | Why change it |
| --- | --- | --- |
| `MEMORY` | `8g` | A host that cannot give the node 8G (a WSL VM capped at 8G) needs `5g` |
| `CPUS` | `4` | Smaller laptops |
| `PROFILE` | `agent-lab` | Several labs side by side |

Tear down with `minikube delete -p agent-lab`. The identity can be removed first:

```bash
esre bootstrap --context agent-lab --remove --confirm
```

## kind

```bash
kind create cluster --name evolv
kubectl config use-context kind-evolv
esre bootstrap --context kind-evolv --apply --confirm
```

kind also uses a private CA; the agent reads it from the kubeconfig, so nothing extra is needed.
NetworkPolicy is not enforced by kind's default CNI either: add Calico if you want scenario 06.

## Managed clusters (EKS, GKE, AKS)

The steps are the same; the difference is who may create the identity and mint tokens.

The bootstrap identity needs `create` on `serviceaccounts/token` in namespace `evolv`: the agent
mints its own short-lived token. A client-certificate identity (Minikube's `minikube-user`) carries
no bearer token; the API server authenticates it by its certificate, and a `Bearer` header on the
same connection is ignored.

| Cluster | Bootstrap identity | Notes |
| --- | --- | --- |
| EKS | A role with `create` on the RBAC objects in `evolv` | `aws eks update-kubeconfig`; the CA and the exec credential plugin come from the kubeconfig |
| GKE | A principal with `container.clusterRoleBindings.create` | Google groups as subjects need `gke-security-groups` |
| AKS | A principal with `Microsoft.Authorization/roleAssignments/write` on the cluster | `az aks get-credentials` |

```bash
esre bootstrap --context prod-eu-west --apply --confirm prod-eu-west
```

For any tier above `local`, `--confirm` must repeat the context name; that is the typed
confirmation in the policy. On a production context, also set the policy (next section) so prompts
never leave your network.

## Policy per cluster

`~/.evolv/policy.yaml` overrides defaults per context. The first matching rule wins; unmatched
contexts get the defaults.

```yaml
defaults:
  tier: nonprod
  llm_egress: allow
clusters:
  - match: {context: "minikube"}
    tier: local
  - match: {context_glob: "prod-*"}
    tier: prod
    llm_egress: local_only
    require_typed_confirm: true
    namespaces_deny: [kube-system, kube-public]
    max_steps: 10
    wall_clock_s: 300
```

| Field | Meaning |
| --- | --- |
| `tier` | `local`, `nonprod`, `prod`; `prod` demands typed confirmation |
| `llm_egress` | `allow` or `local_only` (refuse to send prompts off-network) |
| `namespaces_deny` | Namespaces the agent will not investigate |
| `require_typed_confirm` | Mutating setup steps need the context name typed |
| `read_configmaps` | Whether ConfigMaps are readable (Secrets never are) |
| `extra_api_groups` | Additional API groups the allowlist may read |
| `max_steps`, `max_tokens`, `wall_clock_s` | Budgets for a run |

## CI

The headless command is built to gate a pipeline:

```yaml
# .github/workflows/incident-check.yml
- run: uv sync
- run: uv run esre diagnose --context "$CONTEXT" --ns "$NS" --symptom "$SYMPTOM" --json
  env:
    KUBECONFIG: ${{ secrets.KUBECONFIG }}
    OPENAI_API_KEY: ${{ secrets.OPENAI_API_KEY }}
```

Exit `0` means conclusive, `2` inconclusive, `3` error, `4` egress refused. For regression testing
without a cluster or a model, replay recorded runs:

```bash
uv run esre eval runs/*.jsonl --k 5
```

## Air-gapped and self-hosted models

```bash
export EVOLV_BASE_URL="http://llm-gateway.internal:8000/v1"
export OPENAI_API_KEY="local"
```

and in `policy.yaml`, `llm_egress: local_only` for the contexts involved. With `local_only`, a
configured remote endpoint is refused before a prompt is sent. Install the wheel from a mirror:

```bash
uv pip install --index-url https://pypi.internal/simple evolv-sre
```

## Upgrade and rollback

```bash
uv sync                       # pick up a new version
esre --help                   # confirm the CLI
esre purge --days 30          # optional: drop old checkpoints
```

State is forward-compatible within a major version. To go back, check out the earlier tag and
`uv sync` again; runbooks and tool manifests carry their own version and a tool can be rolled back
without touching memory:

```bash
esre tools list
esre tools rollback --name list_network_policies --version 1
esre tools disable --name list_network_policies
```

## Hardening checklist

- [ ] `esre bootstrap` verification shows `no` for every write verb and for Secrets.
- [ ] `policy.yaml` marks production contexts `prod` with `llm_egress: local_only`.
- [ ] The audit log ships to your log pipeline and is retained with incidents.
- [ ] A sandbox runtime is present, or the cluster is non-sensitive and the badge is accepted.
- [ ] The bootstrap identity is rotated on your normal schedule.
