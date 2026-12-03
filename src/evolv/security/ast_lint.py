"""AST lint for generated and promoted scripts.

This is a lint, not a security boundary: the broker, the sandbox and RBAC are the
boundaries. Violations are returned to the model for repair.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass

ALLOWED_IMPORTS = {
    "k8s_ro",
    "json",
    "datetime",
    "collections",
    "re",
    "math",
    "statistics",
    "itertools",
    "ipaddress",
    "typing",
    "dataclasses",
}
BANNED_CALLS = {"eval", "exec", "compile", "open", "__import__", "breakpoint", "input"}
BANNED_ATTRS = {
    "__globals__",
    "__builtins__",
    "__subclasses__",
    "__class__",
    "__code__",
    "__dict__",
    "__getattribute__",
}
MAX_LINES = 200


@dataclass(frozen=True)
class LintResult:
    ok: bool
    errors: tuple[str, ...] = ()

    def message(self) -> str:
        return "\n".join(self.errors)


def lint_script(source: str) -> LintResult:
    errors: list[str] = []
    lines = source.count("\n") + 1
    if lines > MAX_LINES:
        errors.append(f"script is {lines} lines; limit is {MAX_LINES}")
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return LintResult(False, (f"syntax error: {exc.msg} (line {exc.lineno})",))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root not in ALLOWED_IMPORTS:
                    errors.append(f"import '{alias.name}' is not allowed")
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".")[0]
            if node.level or root not in ALLOWED_IMPORTS:
                errors.append(f"import from '{node.module}' is not allowed")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in BANNED_CALLS:
                errors.append(f"call to '{node.func.id}' is not allowed (line {node.lineno})")
            elif node.func.id == "getattr" and (
                len(node.args) < 2 or not isinstance(node.args[1], ast.Constant)
            ):
                errors.append(f"non-literal getattr is not allowed (line {node.lineno})")
        elif isinstance(node, ast.Attribute) and node.attr in BANNED_ATTRS:
            errors.append(f"attribute '{node.attr}' is not allowed (line {node.lineno})")
        elif (
            isinstance(node, ast.Attribute)
            and node.attr.startswith("__")
            and node.attr.endswith("__")
        ):
            errors.append(f"dunder attribute '{node.attr}' is not allowed (line {node.lineno})")
    return LintResult(not errors, tuple(errors))
