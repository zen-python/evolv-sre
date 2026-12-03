# CI gates

`esre diagnose --ci` turns a diagnosis into a verdict a pipeline can act on. Without `--ci` the
exit code answers *"did the agent finish?"*; with it, the code answers *"is the workload healthy?"*

| Exit | Verdict | What a pipeline should do |
| --- | --- | --- |
| `0` | `healthy` — conclusive, no fault found | proceed |
| `1` | `fault` — conclusive, a real failure named | stop, or roll back |
| `2` | `inconclusive` — evidence or budget ran out | page a human; fail closed by default |
| `3` | error | investigate the agent, not the cluster |
| `4` | egress refused by policy | fix `llm_egress` or the endpoint |

What `--ci` also does:

- **Never queues a promotion.** CI has no reviewer; a queued approval is noise. The run says so on
  stderr and moves on.
- **JSON on stdout only**, so `| jq` works without filtering.
- **`--summary FILE`** writes the verdict as an artifact: verdict, exit code, class, resource,
  cited evidence IDs, budget, context, namespace, target, symptom and the postmortem path.
- **No prompts, no colour.**

`--allow-inconclusive` makes exit `2` pass. Use it only where a missed fault is cheaper than a
blocked release.

```bash
esre diagnose --ci -c prod -n payments -t payments/Deployment/checkout \
  -s "post-deploy smoke" --out post.md --summary verdict.json
echo "verdict: $(jq -r .verdict verdict.json) ($?)"
```

## Pre-deployment gate

Check the target is healthy *before* shipping into it.

```yaml
- name: Pre-deploy health
  run: |
    esre diagnose --ci -c "$CTX" -n payments -t payments/Deployment/checkout \
      -s "pre-deploy baseline" --out pre.md --summary pre.json
  # 0 healthy: ship. 1 fault: do not ship into a broken cluster. 2: stop and ask.

- name: Deploy
  run: kubectl rollout status deploy/checkout -n payments --timeout=180s
```

## Post-deployment gate

A fault confirmed *after* rollout is a rollback signal; an inconclusive result is a paging
signal, not a rollback one — the agent does not know, and rolling back on ignorance is how good
deploys get undone.

```yaml
- name: Post-deploy check
  id: post
  continue-on-error: true
  run: |
    esre diagnose --ci -c "$CTX" -n payments -t payments/Deployment/checkout \
      -s "post-deploy smoke" --out post.md --summary post.json

- name: Decide
  run: |
    case "${{ steps.post.outcome }}" in
      success) echo "healthy";;
      failure)
        verdict=$(jq -r .verdict post.json 2>/dev/null || echo unknown)
        if [ "$verdict" = fault ]; then
          echo "::error::fault confirmed after deploy: $(jq -r .cls post.json)"
          kubectl rollout undo deploy/checkout -n payments
          exit 1
        fi
        echo "::warning::inconclusive after deploy; paging a human, not rolling back"
        exit 1
        ;;
    esac
```

## Canary gate

Diagnose a canary namespace while the stable one keeps serving; a fault in the canary blocks
promotion of the rollout and nothing else.

```bash
kubectl -n payments-canary rollout status deploy/checkout --timeout=120s
esre diagnose --ci -c "$CTX" -n payments-canary -s "canary smoke" --summary canary.json
```

## Scheduled drift check

```yaml
on:
  schedule: [{cron: "0 * * * *"}]
jobs:
  drift:
    runs-on: ubuntu-latest
    steps:
      - run: esre diagnose --ci -c "$CTX" -n payments -s "hourly health" --summary drift.json
      - uses: actions/upload-artifact@v4
        if: always()
        with: {name: drift, path: drift.json}
```

## Making a gate trustworthy

A gate that blocks deploys on a model's judgment needs three things:

1. **A pinned model version.** Set `EVOLV_MODEL` explicitly; record it in the artifact. A silent
   model change is a silent gate change.
2. **Fail closed.** Leave `--allow-inconclusive` off unless you have decided a missed fault costs
   less than a blocked release.
3. **Replay before you trust.** Record the incident once and replay it in CI with
   `esre eval runs/<scenario>/*.jsonl`. A prompt change that flips the verdict shows up as drift
   there, before it starts blocking releases.

## Scope and limits

- The agent is read-only: a gate can say a workload is broken, never fix it.
- `healthy` means "no fault found with the evidence available", not "provably correct". Read the
  postmortem when a gate is the last thing between you and production.
- Every gate run costs model tokens; use `EVOLV_MAX_STEPS` to cap the worst case.
