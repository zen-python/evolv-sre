# Getting started

Ten minutes from clone to a first diagnosis. Commands are shown as you would type them; the CLI
command is `esre`.

## Prerequisites

| Need | Why | Check |
| --- | --- | --- |
| Python 3.12+ | runtime | `python --version` |
| [uv](https://docs.astral.sh/uv/) | install and run | `uv --version` |
| `kubectl` and a kubeconfig | cluster access | `kubectl config get-contexts` |
| A model endpoint | the agent's reasoning | an OpenAI-compatible URL or a hosted key |
| `bwrap` (Linux) or a rootless container runtime | the sandbox | `bwrap --version` |

Without a sandbox runtime the agent still runs; the TUI badges the session as reduced isolation,
and a production cluster should not be pointed at it.

## 1. Install

```bash
git clone git@github.com:zen-python/evolv-sre.git
cd evolv-sre
uv sync
uv run esre --help
```

`uv sync` builds the `esre` entry point inside `.venv`. To install it on your `PATH`:

```bash
uv tool install --editable .      # an editable tool install: code changes apply at once
# or, from a release wheel:
uv tool install evolv_sre-0.3.3-py3-none-any.whl
```

An editable tool install is the one to prefer while developing: a released wheel stays at the
version you installed, so a fix landed in the working tree is invisible to `esre` until you
reinstall. `uv tool list` shows what is installed.

## 2. Configure the model

```bash
export EVOLV_BASE_URL="https://api.openai.com/v1"   # any OpenAI-compatible endpoint
export OPENAI_API_KEY="sk-..."                      # the variable named by api_key_env

`langchain-openai` is a normal dependency, installed by `uv sync`. A headless run imports it only
when the first model call happens, so the CLI stays small.
export EVOLV_HOME="$HOME/.evolv"                    # where state lives (default)
```

The model name defaults to `gpt-6-luna`; override it with `EVOLV_MODEL`. For a self-hosted or
air-gapped model, set `EVOLV_BASE_URL` to the local gateway and keep the cluster on
`llm_egress: local_only` in `~/.evolv/policy.yaml` (see [deployment](deployment.md#air-gapped-and-self-hosted-models)).

## 3. Choose a context

```bash
kubectl config get-contexts
esre tui --context minikube
```

The context name is a label only. The agent fingerprints the cluster from its `kube-system` UID and
API server URL, and keys memory by that fingerprint.

## 4. Bootstrap the read-only identity

```bash
esre bootstrap --context minikube                # preflight + dry run, changes nothing
esre bootstrap --context minikube --apply --confirm
esre bootstrap --context minikube                # verify: prints the can-i matrix
```

You should see every mutating verb and Secrets answered `no`. If the bootstrap identity cannot
mint tokens for `evolv-sa` (Minikube's built-in admin cannot), grant it, or mint by hand:

```bash
kubectl create token evolv-sa -n evolv --duration=10m
```

## 5. Diagnose something

Interactive:

```bash
esre tui --context minikube
```

Then:

```text
/context                    show the context and fingerprint
/diagnose default           diagnose the default namespace
/diagnose default/Deployment/checkout crashloop
/evidence                   re-render the evidence ledger
/report out.md              write a Markdown postmortem
```

Headless, for scripts and CI:

```bash
esre diagnose --context minikube --ns default \
  --symptom "checkout pods restarting" --out postmortem.md
```

Exit codes:

| Code | Meaning |
| --- | --- |
| `0` | Conclusive RCA |
| `2` | Inconclusive: the evidence or budget ran out |
| `3` | Error |
| `4` | Egress refused by policy |

## 6. Try it on a broken cluster

```bash
MEMORY=5g deploy/minikube/profile.sh      # Minikube profile `agent-lab` with Calico
esre tui --context agent-lab
/chaos apply                              # 14 scenarios in agent-chaos-* namespaces
/diagnose agent-chaos-05
/chaos clean
```

See the [chaos lab](chaos-lab.md) for the scenario list and how to score the agent against them.

## Troubleshooting

| Symptom | Cause | Fix |
| --- | --- | --- |
| `token unavailable: 403` on TokenRequest | The bootstrap identity lacks `create serviceaccounts/token` in `evolv` | Grant it, or mint a token with `kubectl create token evolv-sa -n evolv` |
| TLS errors reaching the API server | A private CA the client did not load | The agent reads `certificate-authority`/`-data` and client certs from the kubeconfig; check `kubectl config view --minify` |
| `broker 403: path not allowed` | The path is outside the allowlist (Secrets, exec, subresources) | This is the safeguard working; use an allowed resource |
| Scenario 06 shows no fault | The CNI ignores NetworkPolicy | Use Calico or Cilium (`deploy/minikube/profile.sh`) |
| OOM scenario never OOM-kills | A page-cache read does not count against a cgroup limit | Use a real allocator; the shipped scenario 02 does |
| `esre eval` exits 1 with drift | The prompt changed since the run was recorded | Re-record instead of loosening the check |
