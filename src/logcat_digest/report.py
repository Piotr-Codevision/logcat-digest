"""Render the structured result as Markdown for the terminal."""

# Cited lines are listed as the model gave them (the first line of each piece of evidence). Line
# ranges are an idea for later: DESIGN.md, "Potential enhancements", "Line ranges in the report".

from logcat_digest.schema import Digest, Hypothesis, Issue


def format_lines(numbers: tuple[int, ...]) -> str:
    """Cited line numbers as text: "line 479", "lines 479, 512" or "no evidence in the log"."""
    if not numbers:
        return "no evidence in the log"
    if len(numbers) == 1:
        return f"line {numbers[0]}"
    return "lines " + ", ".join(str(n) for n in numbers)


def one_line(text: str) -> str:
    """The model's text on one line: each run of whitespace (line breaks, tabs) becomes a space."""
    return " ".join(text.split())


def format_issue(number: int, issue: Issue) -> str:
    """One numbered issue: a header line, then the description indented under it."""
    header = (
        f"{number}. **{issue.severity}** · {issue.kind} · `{issue.component}` · "
        f"×{issue.count} · {format_lines(issue.line_numbers)}"
    )
    # Three spaces put the description inside the numbered item ("1. " is three characters).
    return f"{header}\n   {one_line(issue.description)}"


def format_hypothesis(hypothesis: Hypothesis) -> str:
    """One hypothesis as a list item, with its evidence: "- A lock. (line 479)"."""
    return f"- {one_line(hypothesis.statement)} ({format_lines(hypothesis.line_numbers)})"


def format_digest(digest: Digest) -> str:
    """The whole digest as Markdown, ending with one "\\n"."""
    parts = ["# Log digest", digest.summary.strip(), f"## Issues ({len(digest.issues)})"]
    if digest.issues:
        items = (format_issue(n, issue) for n, issue in enumerate(digest.issues, start=1))
        parts.append("\n".join(items))
    else:
        parts.append("No issues found.")
    if digest.hypotheses:
        parts.append("## Hypotheses")
        parts.append("\n".join(format_hypothesis(h) for h in digest.hypotheses))
    # A blank line between the parts: Markdown needs one after each heading.
    return "\n\n".join(parts) + "\n"
