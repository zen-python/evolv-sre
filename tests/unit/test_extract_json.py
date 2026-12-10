from __future__ import annotations

import pytest

from evolv.runtime import _extract_json


def test_extract_json_ignores_trailing_text_with_braces() -> None:
    text = '{"code": "print(1)"} some trailing note {not json}'
    assert _extract_json(text) == {"code": "print(1)"}


def test_extract_json_strips_trailing_commas() -> None:
    text = '{"a": [1, 2,], "b": {"c": 3,},}'
    assert _extract_json(text) == {"a": [1, 2], "b": {"c": 3}}


def test_extract_json_raises_when_no_object() -> None:
    with pytest.raises(ValueError, match="no JSON object"):
        _extract_json("plain text")


def test_stripping_a_trailing_comma_never_rewrites_a_string():
    """A comma-bracket inside a string is data. A regex over the whole text ate it."""
    from evolv.runtime import _extract_json

    assert _extract_json('{"a": "x,]", "b": 1,}') == {"a": "x,]", "b": 1}
    assert _extract_json('{"detail": "limits: [,] and {,}",}') == {"detail": "limits: [,] and {,}"}


def test_a_trailing_comma_nested_in_objects_and_arrays_is_stripped():
    from evolv.runtime import _extract_json

    assert _extract_json('{"a": {"b": 1,}, "c": [1, 2, ],}') == {"a": {"b": 1}, "c": [1, 2]}
