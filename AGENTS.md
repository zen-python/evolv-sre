# AGENTS.md — working on Evolv-SRE

Evolv-SRE is a read-only, human-governed Kubernetes troubleshooting agent. This file is the
contract for anyone, human or agent, changing the code. `SPEC.md` is the design; this is the
practice.

## The invariants you must not break

1. **Read-only toward clusters.** The agent issues only `GET` requests, through the broker, with
   the `evolv-reader` identity. No code path creates, updates, deletes, execs, or reads Secrets.
   The broker enforces this in `broker/server.py` (`method != "GET"` is denied) and
   `broker/allowlist.py` (Secrets are not in the allowlist); tests assert both.
2. **Nothing reaches a cluster without a human.** Fixes are proposed, never applied. Promoted
   tools pass a review interrupt, are hash-pinned, and are tampered with only to be refused.
3. **Redaction before anything leaves the process.** Everything entering graph state, prompts,
   checkpoints, the audit log or the TUI goes through `security/redact.py`. Canary values in tests
   must never surface.
4. **The sandbox is untrusted.** Promoted and ephemeral scripts run in `sandbox/` with no
   credentials and no network, talking only to the broker. They are never imported.
5. **The graph cannot import `bootstrap`.** Enforced by the import-linter contract; `bootstrap`
   runs with the operator's admin identity and is invoked through the CLI only.

## Layout

```text
src/evolv/          the package (installed as `evolv-sre`, the CLI is `esre`)
  cluster.py        contexts, cluster fingerprint, CA and client-cert resolution
  config.py policy.py  settings and per-context policy
  bootstrap/        admin-only identity setup, not importable by the graph
  security/         redact.py ast_lint.py audit.py
  broker/           server.py allowlist.py token.py  the read-only API broker
  sandbox/          bwrap and container runners, k8s_ro client
  tools/            MCP client, registry, manifest, promotion
  memory/           checkpoints.py (SQLite) runbooks.py (FTS5)
  graph/            state.py builder.py nodes/ prompts/
  eval/             replay, scoring, runner  the offline evaluation harness
  chaos/            scenario manifests and expected.yaml ground truth
  report/ tui/ cli.py
tests/              unit/ security/ integration/ tui/
deploy/             rbac/, sandbox/, minikube/profile.sh
```

## Commands

```bash
uv sync                                   # install, build the `esre` entry point
uv run pytest -q                          # full suite (anyio auto mode; no live cluster needed)
uv run pytest -q -m "not slow"            # skip footprint probes
uv run ruff check .                       # lint
uv run lint-imports                       # import contracts
uv run esre --help                        # CLI
```

## Writing tests

- Use `FakeLLM` and `FakeRuntime` from `tests/conftest.py`. They replay scripted responses keyed
  by a substring of the prompt and record calls; the empty key answers anything unclaimed.
- The `agent_home` fixture points `EVOLV_HOME` at a temp directory and resets settings.
- A graph test that must end `conclusive` needs a plan with no `capability_gap` and an empty
  `next_calls`, plus evidence whose ids the fake runtime actually produces
  (`evidence_id(f"{name}:{args}", result)`). The existing promotion tests pin the opposite, a
  mismatched id, so their reflect step proposes a tool; do not "fix" that fixture.
- Evaluate runs through `evolv.eval`: record a live run with `RecordedModel(inner=...)`, commit
  the JSONL under `tests/eval/`, and replay it with `esre eval`. Replay is strict: a changed
  prompt is a drift error, not a silent pass.

## Chaos and the live cluster

- `esre` has no chaos verb by design; the TUI does (`/chaos apply|clean`), and the fixtures live in
  `src/evolv/chaos/`. Every document must name an `agent-chaos-*` namespace; `_guard` refuses
  anything else, so a fixture cannot touch a real workload.
- `expected.yaml` is the ground truth: one entry per scenario with the namespace, target, the
  label the pods carry, the symptom, the root-cause class (from `graph/triage.py`'s taxonomy, or
  `healthy` for the decoy) and whether solving it should promote a tool.
- A local lab is `deploy/minikube/profile.sh` (profile `agent-lab`, Calico so NetworkPolicy is
  enforced; the default CNI ignores it). A memory limit that is too small fails at creation
  instead of OOM-killing, and page-cache reads (`dd`, `head`) never count against a cgroup limit,
  so scenario 02 uses a real allocator.

## Scanner fixtures

`tests/fixtures/scanner/<id>.json` is one recorded snapshot per scenario: the API objects
the agent itself can read, taken from a staged `agent-lab` namespace. Regenerate them with
`uv run python scripts/record_scanner_fixtures.py`, which refuses a path the broker
allowlist denies and a snapshot containing a canary. A fixture that cannot show its
scenario's fault is a bug in the fixture, not in the scanner:
`tests/unit/test_scanner_fixtures.py` asserts one visible fact per scenario and nothing at
all on the decoy.

## House style

- Python 3.12+, `from __future__ import annotations`, ruff-clean, no new dependency without a
  reason written down in the pull request.
- The simplest complete change: extend the layer that owns the invariant rather than guarding in
  callers. Shared behaviour belongs in one place (for example, every HTTP client to a cluster gets
  its CA from `cluster.ca_for`).
- Never weaken a safeguard to make a test pass. If a safeguard blocks the work, the work changes.

## Documentation

User-facing docs live in `docs/` (index: `docs/index.md`); diagrams are Mermaid, with sources in
`docs/diagrams/*.mmd` so they can be exported. When a command, flag or default changes, update
`docs/cli.md` in the same change: it is generated by hand from `esre <cmd> --help` and
`src/evolv/config.py`, and must match both.

## Releases

`pyproject.toml` holds the version; a `v*` tag must equal it or the release job fails. See
[docs/releasing.md](docs/releasing.md).

## Branching

`main` is protected: **every change lands through a pull request**, including when the pushed
history was deliberate. The rules enforced on `main`:

- a pull request is required (admins included, no bypass);
- the `test` job must pass and the branch must be up to date;
- no force pushes, no deletions, conversations resolved.

So the loop is: `git switch -c fix/<topic>`, commit, `git push -u origin fix/<topic>`,
`gh pr create`, wait for `test`, `gh pr merge --squash --delete-branch`, then
`git switch main && git pull --ff-only`. A tag is still cut from `main` after the merge (see
[docs/releasing.md](docs/releasing.md)).

## The audit log

The audit log is the evidence for every claim the agent makes, so its guarantees are tested:

- `broker.request` is written **before** the request is forwarded; `broker.result` after. A request
  with no result is _dangling_: in doubt, never a success, and marked `broker.interrupted` at the
  next startup. `AuditLog.dangling()` and `mark_interrupted()` own that.
- Denials (`broker.denied`) are recorded with the method that arrived, so zero mutation is shown by
  blocked attempts too. `denied_summary()` aggregates repeats into counts.
- If the audit write fails, the broker refuses the request: no unrecorded call reaches a cluster.
- The log rotates at `max_bytes`, keeping each segment's hash chain verifiable on its own.
- `mcp.call` records tool, args hash, redacted args (values replaced by digests) and result hash,
  because T0 calls bypass the broker entirely.
