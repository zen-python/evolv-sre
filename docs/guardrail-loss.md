# The guardrail that never ran

`denied_value` gained a `before` parameter so the image rule could compare the registry
and repository of the proposed value with the live one. In the same review round,
`guardrails` gained a `live` parameter to pass it through. Both edits were written as
string replacements against text that the formatter had since rewritten; the
replacements matched nothing, the files were written unchanged, and the work moved on
without a signature check.

Nothing failed, because the registry/repository case was the only denylist rule that
needed a pre-state, and its unit test had been rewritten to drop the pre-state too: it
exercised the bare-repository branch instead. Every other rule is stateless, so none of
them touched the missing parameter. PR #15 therefore reported a rule that could not run.

Two tests now make that class of failure visible:

- `tests/unit/test_denylists_end_to_end.py` drives **every** rule through `propose_fix`,
  and a meta-test fails if the rule registry and the case table disagree.
- `tests/unit/test_state_keys.py` fails if a node returns a key the state schema does
  not declare, because LangGraph drops those silently (that is how `fix_rejections`
  vanished once).

The general lesson: a rule tested only at its helper can be dead in the pipeline while
its test stays green. Test at the entry point the pipeline actually calls.
