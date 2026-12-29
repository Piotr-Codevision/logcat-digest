"""Unit tests for parser.py.

The sample log below is hand-written; all values are made up (see tests/fixtures/README.md).
"""

import pytest

from logcat_digest import parser

# Until parse_lines() exists, every test in this file is skipped instead of failing, so
# `make check` stays green. Delete these two lines once the function is implemented.
parse_lines = getattr(parser, "parse_lines", None)
pytestmark = pytest.mark.skipif(parse_lines is None, reason="parse_lines not implemented yet")


# Line numbers (1-based) are noted on the right; tests refer to them.
SAMPLE_LOG = """\
--------- beginning of main
12-04 10:15:00.123  1234  1250 I ActivityManager: Start proc 4321:com.example.app/u0a123
12-04 10:15:00.456     7     7 D init: starting service: example_svc
12-04 10:15:01.001 12345 12399 W Test Tag: a tag that contains a space
12-04 10:15:01.002  4321  4321 I EmptyMsg:
12-04 10:15:02.500  4321  4321 E AndroidRuntime: FATAL EXCEPTION: main
12-04 10:15:02.500  4321  4321 E AndroidRuntime: Process: com.example.app, PID: 4321
12-04 10:15:02.500  4321  4321 E AndroidRuntime: java.lang.NullPointerException: example
12-04 10:15:02.500  4321  4321 E AndroidRuntime: \tat com.example.app.Main.onCreate(Main.java:42)
    a continuation line without a header
--------- beginning of crash
12-04 10:15:03.000  1234  1260 W ActivityManager:   Force finishing activity com.example.app
12-04 10:15:03.100  2335  2339 W earchbox:search: Suspending all threads took: 5.250ms
"""
#  1  buffer marker before any record (orphan)
#  2  ordinary line
#  3  1-digit PID/TID (wide padding), message contains ": "
#  4  5-digit PID/TID, tag with a space
#  5  empty message
#  6-9  crash block; line 9 is a stack-trace frame with its own header
# 10  continuation -> belongs to the record on line 9
# 11  buffer marker in the middle -> also a continuation of line 9
# 12  message with leading spaces (keep them)
# 13  tag containing a colon.


@pytest.fixture
def records():
    """Parse the sample once per test. keepends=True mimics iterating over an open file."""
    return parse_lines(SAMPLE_LOG.splitlines(keepends=True))


@pytest.fixture
def by_line(records):
    """Records indexed by line number, so tests can say `by_line[6]`."""
    return {r.line_no: r for r in records}


def test_ordinary_line(by_line):
    r = by_line[2]
    assert r.pid == 1234
    assert r.tid == 1250
    assert r.level == "I"
    assert r.tag == "ActivityManager"
    assert r.message == "Start proc 4321:com.example.app/u0a123"


@pytest.mark.parametrize(
    ("line_no", "tag", "message"),
    [
        (3, "init", "starting service: example_svc"),
        (4, "Test Tag", "a tag that contains a space"),
        (5, "EmptyMsg", ""),
        (6, "AndroidRuntime", "FATAL EXCEPTION: main"),
        (12, "ActivityManager", "  Force finishing activity com.example.app"),
        (13, "earchbox:search", "Suspending all threads took: 5.250ms"),
    ],
)
def test_tag_and_message_split(by_line, line_no, tag, message):
    r = by_line[line_no]
    assert (r.tag, r.message) == (tag, message)


def test_continuation_lines_keep_their_line_numbers(by_line):
    assert by_line[9].continuation == (
        (10, "    a continuation line without a header"),
        (11, "--------- beginning of crash"),
    )


def test_empty_input():
    assert parse_lines([]) == []


# Open (DESIGN.md, milestone 1 and open questions): tests to write once the behaviour is decided:
# - line 1: what happens to an orphan line before the first record?
# - timestamp of line 2 (depends on the type you choose)
# - "\r\n" line endings: the message must not end with "\r"
# - a date of 02-29 must not raise
# - a line that looks almost like a header (e.g. missing level) becomes a continuation
