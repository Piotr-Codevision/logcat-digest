"""Render the structured result as Markdown for the terminal."""

# Later, not in version 1: line ranges ("lines 6-12"). A Digest holds only the first line of each
# piece of evidence; ranges need the filter's blocks, and Block.last_line and
# KeptRecord.last_line_no are the FIRST line of the last record, so its continuation lines must be
# added to show the real end.

from logcat_digest.schema import Issue


def format_lines(numbers: tuple[int, ...]) -> str:
    """Cited line numbers as text: "line 479", "lines 479, 512" or "no evidence in the log"."""
    if not numbers:
        return "no evidence in the log"
    if len(numbers) == 1:
        return f"line {numbers[0]}"
    return "lines " + ", ".join(str(n) for n in numbers)


def format_issue(number: int, issue: Issue) -> str:
    """One numbered issue: a header line, then the description indented under it."""
    header = (
        f"{number}. **{issue.severity}** · {issue.kind} · `{issue.component}` · "
        f"×{issue.count} · {format_lines(issue.line_numbers)}"
    )
    # split() also removes "\r", tabs and repeated spaces, so the item keeps its two lines.
    description = " ".join(issue.description.split())
    # Three spaces put the description inside the numbered item ("1. " is three characters).
    return f"{header}\n   {description}"
