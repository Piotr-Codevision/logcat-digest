"""Unit tests for llm.py.

Unit tests never call the API: the formatting and the estimate need no client at all.
"""

import pytest

from logcat_digest import llm
from logcat_digest.filters import KeptRecord
from logcat_digest.parser import parse_lines

# Made-up lines for the format_records tests (see tests/fixtures/README.md).
#  1      a normal record
#  2-4    the same record three times (to collapse by hand in a test)
#  5      a crash record with two continuation lines, 6 and 7
SAMPLE_LOG = """\
12-04 11:00:00.000  1100  1100 I ConnectivityService: connected
12-04 11:00:01.000   200   210 D Noise: heartbeat
12-04 11:00:02.000   200   210 D Noise: heartbeat
12-04 11:00:03.000   200   210 D Noise: heartbeat
12-04 11:00:04.000  1500  1500 E AndroidRuntime: FATAL EXCEPTION: main
java.lang.IllegalStateException: example
\tat com.example.app.Net.connect(Net.java:42)
"""


@pytest.fixture
def records():
    # A fixed year: threadtime has none, and a test must not depend on today's date.
    # Index vs line number: records[0] is line 1, records[4] is line 5.
    return parse_lines(SAMPLE_LOG.splitlines(keepends=True), year=2024)


# --- format_records ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("index", "expected"),
    [
        pytest.param(
            0, "1: 12-04 11:00:00.000  1100  1100 I ConnectivityService: connected\n", id="line-1"
        ),
        pytest.param(2, "3: 12-04 11:00:02.000   200   210 D Noise: heartbeat\n", id="line-3"),
    ],
)
def test_format_records_prefixes_each_line_with_its_number(records, index, expected):
    assert llm.format_records([KeptRecord(records[index])]) == expected


def test_format_records_numbers_continuation_lines(records):
    # The crash on line 5 has two continuation lines (6, 7): each keeps its own number, and
    # the text is unchanged (line 7 keeps its tab).
    result = llm.format_records([KeptRecord(records[4])])
    assert result.splitlines() == [
        "5: 12-04 11:00:04.000  1500  1500 E AndroidRuntime: FATAL EXCEPTION: main",
        "6: java.lang.IllegalStateException: example",
        "7: \tat com.example.app.Net.connect(Net.java:42)",
    ]


def test_format_records_marks_a_collapsed_record(records):
    # Two identical records on lines 2 and 4 (filtering dropped line 3 between them): the range
    # comes from last_line_no, not from the count, so it is "2-4", not "2-3".
    kept = KeptRecord(records[1], repeat_count=2, last_line_no=4)

    assert llm.format_records([kept]) == (
        "2-4 (×2): 12-04 11:00:01.000   200   210 D Noise: heartbeat\n"
    )


def test_format_records_keeps_the_order_of_the_input(records):
    # Line 5 before line 1 on purpose: the output follows the input, it is not sorted, and
    # continuation lines stay with their own record. Comparing the numbers is enough.
    result = llm.format_records([KeptRecord(records[4]), KeptRecord(records[0])])

    assert [line.split(":")[0] for line in result.splitlines()] == ["5", "6", "7", "1"]


def test_format_records_on_empty_input():
    # Nothing kept: an empty payload, not a lone "\n".
    assert llm.format_records([]) == ""


# --- estimate_tokens --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param("", 0, id="empty"),
        pytest.param("abcd", 1, id="exactly-four"),
        pytest.param("abcde", 2, id="rounds-up"),
    ],
)
def test_estimate_tokens_is_characters_divided_by_four_rounded_up(text, expected):
    assert llm.estimate_tokens(text) == expected
