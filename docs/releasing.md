# Releasing

Versioning is [semantic versioning](https://semver.org): `0.y.z` while the surface is still moving,
`y` for breaking changes, `z` for fixes. The version lives in one place, `pyproject.toml`, and must
equal the git tag (`v0.3.1`).

## Cut a release

```bash
# 1. bump the version (and the lockfile's view of the package)
uv version 0.3.2            # rewrites pyproject.toml and uv.lock

# 2. make sure the tree is green
uv run ruff check . && uv run lint-imports && uv run pytest -q

# 3. commit, tag, push
git commit -am "Release 0.3.2"
git tag -a v0.3.2 -m "v0.3.2"
git push origin main --follow-tags
```

## What the tag triggers

`.github/workflows/release.yml` refuses to publish if the tag and `pyproject.toml` disagree, runs the
same checks as CI, then builds and attaches:

| Asset | Contents |
| --- | --- |
| `evolv-sre-<version>.tar.gz` | Source tree, tests, docs, deploy, workflows, `pyproject.toml`, `uv.lock`, the built wheel |
| `evolv_sre-<version>-py3-none-any.whl` | The installable package |
| `evolv_sre-<version>.tar.gz` | The PEP 517 source distribution |
| `SHA256SUMS` | Checksums for everything above |

Release notes are generated from the commits since the previous tag.

## Install from a release

```bash
gh release download v0.3.1 --repo zen-python/evolv-sre --pattern '*.whl'
uv pip install evolv_sre-0.3.1-py3-none-any.whl
# or, from the bundle:
tar -xzf evolv-sre-0.3.1.tar.gz && cd evolv-sre-0.3.1 && uv sync --locked
```

## CI

`.github/workflows/ci.yml` runs on every push to `main` and on pull requests: lint, import
contracts, the full test suite and a CLI smoke test. A red `main` blocks nothing on GitHub by
default; protect the branch with the `test` job as a required check.

