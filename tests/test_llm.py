"""Unit tests for llm.py.

Tests marked `todo` cover functions that are not implemented yet and are skipped; remove the
marker when you start on one. Unit tests never call the API: the formatting and the estimate
need no client at all.
"""

import pytest

todo = pytest.mark.skip(reason="not implemented yet")


# --- format_records ---------------------------------------------------------------------


@todo
def test_format_records_prefixes_each_line_with_its_number():
    # TODO: a record on line 3 gives "3: 12-04 11:00:02.000  1100  1100 I Tag: message\n".
    ...


@todo
def test_format_records_numbers_continuation_lines():
    # TODO: a record on line 12 with continuation lines 13 and 14 gives three lines, numbered
    #   12, 13, 14; the continuation text is unchanged.
    ...


@todo
def test_format_records_marks_a_collapsed_record():
    # TODO: KeptRecord(record on line 2, repeat_count=3, last_line_no=4) gives
    #   "2-4 (×3): <line 2>".
    ...


@todo
def test_format_records_on_empty_input():
    # TODO: format_records([]) == "".
    ...


# --- estimate_tokens --------------------------------------------------------------------


@todo
def test_estimate_tokens_is_characters_divided_by_four_rounded_up():
    # TODO: "" -> 0, "abcd" -> 1, "abcde" -> 2.
    ...
