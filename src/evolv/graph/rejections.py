"""Structured rejection codes: what the model gets back when a proposal is refused.

Spec v3.1 §5.2. A prose reason is hard to act on; a code names the rule, and the
message says what to change. The code is also what the report and the tests assert, so
a refusal can never silently change shape.
"""

from __future__ import annotations

from dataclasses import dataclass

# A refusal for one of these reasons means the proposal was unsafe, not merely
# malformed. Falling back to an operator action must not turn that into a conclusion.
SECURITY_CODES = frozenset(
    {
        "hostpath_volume",
        "runtime_socket",
        "allow_all_rule",
        "repo_change_denied",
        "env_secret_name",
        "env_new_reference",
        "redacted_placeholder",
    }
)


# code -> (what the model should do differently)
CODES: dict[str, str] = {
    "path_not_allowed": "this failure class may not touch that path; choose an allowed one",
    "op_cap": "fewer changes: the patch has more than the cap allows",
    "redacted_placeholder": (
        "never patch a redacted value; propose the real one or an operator action"
    ),
    "hostpath_volume": "hostPath is never proposed",
    "runtime_socket": "container runtime sockets are never mounted",
    "wildcard_toleration": "a wildcard toleration removes scheduling constraints",
    "allow_all_rule": "an allow-all network policy rule removes the control",
    "repo_change_denied": "keep the registry and repository; change only the tag or digest",
    "latest_tag": "pin a tag or digest: :latest is not reproducible",
    "replicas_nonpositive": "do not scale to zero",
    "env_secret_name": "that env name looks like a credential; it is not ours to set",
    "env_new_reference": "only a valueFrom reference that already existed may be patched",
    "patch_does_not_apply": "the patch must apply to the live object as it is",
    "cluster_text_value": "a value copied from logs or events is not a safe fix",
    "target_not_in_chain": "the target must be the object or its owner chain, from evidence",
    "numeric_rejected": "the quantity violates a LimitRange, quota or node headroom",
}


@dataclass(frozen=True)
class Rejection:
    code: str
    message: str

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"


def classify(message: str) -> str:
    """Map a guardrail message to its code, so old string reasons stay meaningful."""
    text = message.lower()
    table = [
        ("may not touch", "path_not_allowed"),
        ("changes; the cap", "op_cap"),
        ("redacted", "redacted_placeholder"),
        ("hostpath", "hostpath_volume"),
        ("runtime socket", "runtime_socket"),
        ("wildcard toleration", "wildcard_toleration"),
        ("allow-all", "allow_all_rule"),
        ("0.0.0.0/0", "allow_all_rule"),
        ("registry and repository", "repo_change_denied"),
        (":latest", "latest_tag"),
        ("scaling to zero", "replicas_nonpositive"),
        ("looks like a credential", "env_secret_name"),
        ("new valuefrom", "env_new_reference"),
        ("does not apply", "patch_does_not_apply"),
        ("copies", "cluster_text_value"),
        ("owner chain", "target_not_in_chain"),
        ("exceeds", "numeric_rejected"),
    ]
    for needle, code in table:
        if needle in text:
            return code
    return "path_not_allowed"


def as_rejections(messages: list[str]) -> list[Rejection]:
    return [Rejection(classify(m), m) for m in messages]


def feedback(rejections: list[Rejection]) -> str:
    """What goes back to the model: fixed templates only.

    A guardrail's own message can quote a patch literal, a path from the cluster or an
    evidence excerpt. This prompt goes to the model, so it carries the code and the
    template, never the message: cluster text must not travel on a retry.
    """
    lines = ["Your previous proposal was rejected. Fix these and return only the JSON:"]
    for code in sorted({r.code for r in rejections}):
        lines.append(f"- {code}: {CODES.get(code, 'rejected by a guardrail')}")
    return "\n".join(lines)
