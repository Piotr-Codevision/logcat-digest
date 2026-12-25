"""Unit tests for report.py. No API: digests are built by hand."""

import pytest

from logcat_digest.report import format_issue, format_lines
from logcat_digest.schema import Issue


@pytest.mark.parametrize(
    ("numbers", "expected"),
    [
        pytest.param((), "no evidence in the log", id="none"),
        pytest.param((479,), "line 479", id="one"),
        pytest.param((479, 512), "lines 479, 512", id="two"),
        # The model's order is kept, not sorted.
        pytest.param((512, 6, 479), "lines 512, 6, 479", id="three-unsorted"),
    ],
)
def test_format_lines(numbers, expected):
    assert format_lines(numbers) == expected


def issue(description: str = "ANR in com.example.app: input dispatching timed out.") -> Issue:
    """A made-up issue; only the description changes between tests."""
    return Issue(
        severity="critical",
        kind="anr",
        component="ActivityManager",
        count=1,
        line_numbers=(479,),
        description=description,
    )


def test_format_issue():
    assert format_issue(1, issue()) == (
        "1. **critical** · anr · `ActivityManager` · ×1 · line 479\n"
        "   ANR in com.example.app: input dispatching timed out."
    )


def test_format_issue_with_several_lines_and_no_evidence():
    minor = Issue("minor", "warning", "Choreographer", 3, (120, 188), "Skipped frames.")
    assert format_issue(2, minor).splitlines()[0] == (
        "2. **minor** · warning · `Choreographer` · ×3 · lines 120, 188"
    )
    no_evidence = Issue("major", "other", "Acme", 1, (), "Guess.")
    assert format_issue(3, no_evidence).splitlines()[0].endswith("· no evidence in the log")


@pytest.mark.parametrize(
    "description",
    [
        pytest.param("Input\ndispatching timed out.", id="lf"),
        pytest.param("Input\r\ndispatching timed out.", id="crlf"),
        pytest.param("  Input \t dispatching\n\n timed out. ", id="extra-whitespace"),
    ],
)
def test_format_issue_keeps_the_description_on_one_line(description):
    assert format_issue(1, issue(description)).split("\n") == [
        "1. **critical** · anr · `ActivityManager` · ×1 · line 479",
        "   Input dispatching timed out.",
    ]
