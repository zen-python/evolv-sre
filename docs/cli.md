# CLI reference

The command is `esre`, installed as part of the `evolv-sre` package. Run it as `esre` on your
`PATH` (`uv tool install --editable .`) or as `uv run esre` inside the repository.

```text
esre [OPTIONS] COMMAND [ARGS]...
```

| Command | Purpose |
| --- | --- |
| [`esre diagnose`](#esre-diagnose) | Diagnose a symptom and print the RCA. Never changes the cluster |
| [`esre tui`](#esre-tui) | Start the interactive terminal UI |
| [`esre eval`](#esre-eval) | Replay recorded diagnoses; report pass@k, evidence validity and safety |
| [`esre bootstrap`](#esre-bootstrap) | Preflight, dry-run, apply and verify the read-only identity |
| [`esre tools`](#esre-tools) | List, disable or roll back promoted tools |
| [`esre purge`](#esre-purge) | Drop checkpoints older than the retention window |

## Exit codes

| Code | Meaning |
| --- | --- |
| `0` | Conclusive result (or the command succeeded) |
| `1` | Failure (for `eval`: at least one scenario did not pass pass@k) |
| `2` | Inconclusive diagnosis: evidence or budget ran out |
| `3` | Error |
| `4` | Egress refused by policy (`llm_egress: local_only` with no local endpoint) |

## `esre diagnose`

```text
esre diagnose [OPTIONS]
```

| Option | Short | Meaning |
| --- | --- | --- |
| `--context` | `-c` | Kubeconfig context (default: the current context) |
| `--ns` | `-n` | Namespace to investigate |
| `--target` | `-t` | `ns/kind/name` for a specific workload |
| `--symptom` | `-s` | What the operator observed |
| `--out` | `-o` | Write a Markdown postmortem to this path |
| `--non-interactive` / `--interactive` | | Default `non-interactive`; a promotion is queued rather than prompted |
| `--ci` | | Gate mode: exit `0` healthy, `1` fault, `2` inconclusive; never queues a promotion |
| `--allow-inconclusive` | | With `--ci`, treat inconclusive as a pass |
| `--summary` | | With `--ci`, write the JSON verdict to this path |

```bash
esre diagnose -c minikube -n payments -s "checkout 5xx"
esre diagnose -c minikube -t payments/Deployment/checkout -s "crashloop" -o postmortem.md
```

Promotions found in headless mode are appended to `~/.evolv/pending-promotions.jsonl` for review in
the TUI; nothing is committed without a human.

## `esre tui`

```text
esre tui [--context CONTEXT]
```

| Option | Short | Meaning |
| --- | --- | --- |
| `--context` | `-c` | Context to open with; `/context` switches later |

Slash commands inside the TUI:

| Command | Does |
| --- | --- |
| `/diagnose <ns[/kind/name]> [symptom]` | Start a run |
| `/context [name]` | Show or switch the cluster context |
| `/bootstrap [--remove]` | Bootstrap RBAC for this context |
| `/tools [disable\|rollback NAME [VERSION]]` | Promoted tool registry |
| `/runbooks [forget ID]` | Runbook memory |
| `/evidence` | Re-render the evidence ledger |
| `/report [path]` | Write a Markdown postmortem |
| `/budget` | Step, token and time budget |
| `/new` | Start a fresh thread |
| `/resume [thread]` | Pick up a checkpointed run |
| `/chaos [apply\|clean]` | Apply or remove the chaos scenarios |
| `/audit` | Verify and tail the audit log |
| `/purge` | Drop checkpoints past retention |
| `/help` | The list itself |

A line without a leading slash is treated as `/diagnose`.

![Evolv-SRE terminal UI](images/tui.png)

*Screenshot: `esre tui --context agent-lab`, after `/diagnose agent-chaos-05`.*

## `esre eval`

```text
esre eval [OPTIONS] [RUNS]...
```

| Option | Short | Meaning |
| --- | --- | --- |
| `--context` | `-c` | Context recorded in the runs (default `minikube`) |
| `--k` | | pass@k window (default `5`) |
| `--json` | | Machine-readable summary |

```bash
esre eval runs/scenario-05/*.jsonl --context agent-lab --k 5
esre eval runs/**/*.jsonl --json > eval-report.json
```

Exit `0` only when every scenario passes its pass@k window. A run whose prompt no longer matches
the recording fails as drift; re-record instead of loosening the check. See
[evaluation](../docs/architecture.md#evaluation).

## `esre bootstrap`

```text
esre bootstrap [OPTIONS]
```

| Option | Short | Meaning |
| --- | --- | --- |
| `--context` | `-c` | Context to bootstrap (default: current) |
| `--apply` | | Apply after preflight and dry run |
| `--confirm` | | The context name; required for tiers above `local` |
| `--remove` | | Remove the identity |

```bash
esre bootstrap -c minikube                          # preflight + dry run
esre bootstrap -c minikube --apply --confirm        # local tier: --confirm may be bare
esre bootstrap -c prod-eu-west --apply --confirm prod-eu-west
esre bootstrap -c minikube --remove
```

## `esre tools`

```text
esre tools [ACTION] [--name NAME] [--version VERSION]
```

| Action | Does |
| --- | --- |
| `list` (default) | Show promoted tools, versions and hashes |
| `disable` | Stop using a tool without deleting it |
| `rollback` | Return to a prior version |

```bash
esre tools list
esre tools disable --name list_network_policies
esre tools rollback --name list_network_policies --version 1
```

## `esre purge`

```text
esre purge [--days N]
```

Drops checkpoints older than the retention window (default from
`checkpoint_retention_days`, 30). A row the agent cannot decode is kept, never guessed at.

```bash
esre purge --days 14
```

## Environment

| Variable | Default | Meaning |
| --- | --- | --- |
| `EVOLV_HOME` | `~/.evolv` | Root of agent state |
| `EVOLV_MODEL` | `gpt-6-luna` | Model name |
| `EVOLV_BASE_URL` | — | OpenAI-compatible endpoint |
| `EVOLV_TEMPERATURE` | unset | Sampling temperature; unset sends the provider default, because some models reject `0` |
| `EVOLV_API_KEY_ENV` | `OPENAI_API_KEY` | Which variable holds the key |
| `EVOLV_MAX_STEPS` | `12` | Hard step budget |
| `EVOLV_MAX_TOOL_CALLS` | `40` | Tool calls per run |
| `EVOLV_MAX_TOKENS` | `150000` | Token budget |
| `EVOLV_WALL_CLOCK_S` | `600` | Run time budget |
| `EVOLV_MAX_SCRIPT_REPAIRS` | `2` | Sandbox script repair attempts |
| `EVOLV_MAX_EVIDENCE_EXCERPT` | `2000` | Characters kept per evidence excerpt |
| `EVOLV_MAX_TOOL_OUTPUT_PER_TURN` | `24000` | Characters of tool output per turn |
| `EVOLV_SANDBOX_MEMORY_MB` | `256` | Sandbox memory cap |
| `EVOLV_SANDBOX_WALL_CLOCK_S` | `15` | Sandbox time cap |
| `EVOLV_SANDBOX_CPU_S` | `10` | Sandbox CPU seconds |
| `EVOLV_CHECKPOINT_RETENTION_DAYS` | `30` | Checkpoint retention |
| `EVOLV_MCP_COMMAND` / `EVOLV_MCP_ARGS` | — | Baseline read MCP server |
| `KUBECONFIG` | `~/.kube/config` | Kubeconfig (first path is used) |

Every setting is a `EVOLV_`-prefixed variable of `src/evolv/config.py`; per-cluster policy
(`~/.evolv/policy.yaml`) can override budgets and egress. See [deployment](deployment.md#policy-per-cluster).
