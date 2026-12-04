"""The denylist rules a patch can trip, as a registry.

Every rule has a stable name. The tests drive each one through `propose_fix` and a
meta-test proves this registry and the test table agree, so a rule can never be added
without a case that exercises it end to end (a rule once existed that nothing ran).
"""

from __future__ import annotations

RULES: dict[str, str] = {
    "hostpath_volume": "a hostPath volume mounts the node",
    "runtime_socket": "a container runtime socket is never mounted",
    "wildcard_toleration": "a wildcard toleration removes scheduling constraints",
    "allow_all_rule": "an allow-all or 0.0.0.0/0 network policy rule removes the control",
    "repo_change_denied": "an image fix keeps the registry and repository",
    "latest_tag": ":latest is not reproducible",
    "replicas_nonpositive": "scaling to zero takes the workload down",
    "env_secret_name": "an env name that looks like a credential is not ours to set",
    "env_new_reference": "only a valueFrom reference present in the pre-state may be patched",
    "redacted_placeholder": "a redacted value is never patched",
    "op_cap": "more changes than the cap allows",
    "path_not_allowed": "a class may only touch its allowlisted paths",
}
