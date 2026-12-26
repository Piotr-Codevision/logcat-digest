"""Unit tests for report.py. No API: digests are built by hand."""

import pytest

from logcat_digest.report import format_digest, format_hypothesis, format_issue, format_lines
from logcat_digest.schema import Digest, Hypothesis, Issue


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


def test_format_hypothesis():
    assert format_hypothesis(Hypothesis("A lock.\nOn main.", (479, 495))) == (
        "- A lock. On main. (lines 479, 495)"
    )
    assert format_hypothesis(Hypothesis("A slow disk.", ())) == (
        "- A slow disk. (no evidence in the log)"
    )


def test_format_digest():
    digest = Digest(
        summary="The app froze for 5 s after a slow start.\n",
        issues=(
            issue(),
            Issue("minor", "warning", "Choreographer", 3, (120, 188), "Skipped frames."),
        ),
        hypotheses=(
            Hypothesis("The main thread waits on a lock.", (479, 495)),
            Hypothesis("A slow disk during boot.", ()),
        ),
    )
    assert format_digest(digest) == (
        "# Log digest\n"
        "\n"
        "The app froze for 5 s after a slow start.\n"
        "\n"
        "## Issues (2)\n"
        "\n"
        "1. **critical** · anr · `ActivityManager` · ×1 · line 479\n"
        "   ANR in com.example.app: input dispatching timed out.\n"
        "2. **minor** · warning · `Choreographer` · ×3 · lines 120, 188\n"
        "   Skipped frames.\n"
        "\n"
        "## Hypotheses\n"
        "\n"
        "- The main thread waits on a lock. (lines 479, 495)\n"
        "- A slow disk during boot. (no evidence in the log)\n"
    )


def test_format_digest_of_a_clean_log():
    """No issues: a clear sentence; no hypotheses: no section."""
    assert format_digest(Digest("Nothing unusual.", (), ())) == (
        "# Log digest\n\nNothing unusual.\n\n## Issues (0)\n\nNo issues found.\n"
    )


def test_format_digest_with_hypotheses_but_no_issues():
    out = format_digest(Digest("Quiet.", (), (Hypothesis("A guess.", ()),)))
    assert "No issues found.\n\n## Hypotheses\n\n- A guess." in out
