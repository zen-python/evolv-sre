from __future__ import annotations

import pytest

from evolv.runtime import _extract_json


def test_extract_json_ignores_trailing_text_with_braces() -> None:
    text = '{"code": "print(1)"} some trailing note {not json}'
    assert _extract_json(text) == {"code": "print(1)"}


def test_extract_json_raises_when_no_object() -> None:
    with pytest.raises(ValueError, match="no JSON object"):
        _extract_json("plain text")
