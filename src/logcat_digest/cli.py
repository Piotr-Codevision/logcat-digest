"""Command-line interface: arguments, the pipeline run, output streams and exit codes.

The pipeline is parse -> filter -> redact -> LLM -> report. --dry-run runs it up to the payload
and shows what would be sent, with no API call. A real run sends the payload and prints the
digest as Markdown, or as JSON with --json. No business logic here: each stage lives in its own
module.
"""

from __future__ import annotations

import argparse
import codecs
import io
import json
import os
import sys
from collections import Counter
from datetime import datetime, timedelta

from logcat_digest import __version__
from logcat_digest.filters import FilterOptions, FilterStats, filter_records
from logcat_digest.llm import (
    SYSTEM_PROMPT,
    LlmError,
    Usage,
    estimate_tokens,
    format_records,
    select_model,
    sent_line_numbers,
    summarize,
    unknown_line_numbers,
)
from logcat_digest.parser import parse_lines
from logcat_digest.redact import KINDS, Redaction, redact_records
from logcat_digest.report import format_digest
from logcat_digest.rules import BUILTIN_RULES
from logcat_digest.schema import digest_to_dict

# The width of the summary's label column: "redacted:" is its longest label, plus one space.
# format_summary works it out from its rows; format_usage, printed below the summary, uses this.
LABEL_WIDTH = len("redacted:") + 1

# Printed to stderr, followed by ": <numbers>", when the answer cites lines that were not sent.
# evals/grade.py imports it to find the line, so the text has one source.
UNSENT_WARNING = "warning: the answer cites lines that were not sent"

# Names of the redaction kinds as the user reads them in the summary and the --show-redacted list.
KIND_LABELS = {
    "SECRET": "secret",
    "EMAIL": "e-mail",
    "IPV6": "IPv6",
    "MAC": "MAC",
    "IPV4": "IPv4",
    "IMEI": "IMEI",
}


def decode_input(data: bytes) -> str:
    """Decode the input by its BOM: UTF-8 (with or without), UTF-16 LE/BE; broken bytes replaced."""
    # UTF-16 without a BOM is not detected; it parses to no records, which main reports.
    if data.startswith(codecs.BOM_UTF8):
        return data.decode("utf-8-sig", errors="replace")
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16", errors="replace")
    return data.decode("utf-8", errors="replace")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="logcat-digest",
        description="Filter Android logcat locally, redact it and summarize it with Claude.",
    )
    p.add_argument(
        "input",
        nargs="?",
        default="-",
        help="log file to read; '-' or omitted reads standard input",
    )
    p.add_argument(
        "--level",
        default="W",
        choices=["V", "D", "I", "W", "E", "F"],
        help="minimum log level to keep (default: W)",
    )
    p.add_argument("--tag", action="append", default=[], help="keep only this tag (repeatable)")
    p.add_argument(
        "--since",
        type=check_time_arg,
        help="keep entries from this time on, e.g. '12-04 10:15:00'",
    )
    p.add_argument(
        "--until",
        type=check_time_arg,
        help="keep entries up to this time, including it, e.g. '12-04 10:30:00'",
    )
    p.add_argument(
        "--max-tokens-in",
        type=int,
        default=20_000,
        help="stop with exit code 3, sending nothing, when the estimated input tokens exceed this "
        "(default: 20000)",
    )
    p.add_argument("--model", help="model ID (default: LOGCAT_DIGEST_MODEL or the cheapest model)")
    p.add_argument(
        "--json", action="store_true", help="print the result as JSON instead of Markdown"
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="show what would be sent and the token estimate; do not call the API",
    )
    p.add_argument(
        "--show-redacted",
        action="store_true",
        help="list what redaction masked before sending",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


# How a time argument looks; used in the help and in error messages.
TIME_FORMAT = "MM-DD HH:MM:SS"


def parse_time(value: str, year: int, *, end: bool = False) -> datetime:
    """`value` ("12-04 15:49:59", optionally with ".759") as a datetime in `year`.

    With end=True the result is the end of the time given, for --until: one second later, or
    one millisecond later if milliseconds were given. Raises ValueError for any other format.
    See docs/DESIGN.md, "CLI behaviour".
    """
    with_ms = "." in value  # copied from the log with milliseconds: "12-04 15:49:59.759"
    time_format = "%Y-%m-%d %H:%M:%S.%f" if with_ms else "%Y-%m-%d %H:%M:%S"
    # The year goes in front: strptime without one uses 1900, which has no 02-29. strptime
    # raises ValueError for anything else ("12/04 10:15", "25:00:00", a trailing space).
    moment = datetime.strptime(f"{year}-{value}", time_format)
    if end:
        moment += timedelta(milliseconds=1) if with_ms else timedelta(seconds=1)
    return moment


def check_time_arg(value: str) -> str:
    """argparse type= for --since/--until: checks the format, returns `value` unchanged.

    Only the format is checked here: the year is not known yet, so main() converts the value
    later with parse_time().
    """
    try:
        parse_time(value, 2000)  # 2000 is a leap year: "02-29 ..." passes the check
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected {TIME_FORMAT}, got {value!r}") from None
    return value


def format_summary(
    stats: FilterStats,
    redactions: list[Redaction],
    tokens: int,
    max_tokens: int,
    model: str,
    *,
    dry_run: bool = True,
) -> str:
    """The summary for stderr, shown before any call (DESIGN.md, "Dry run output", point 4).

    A real run (dry_run=False) leaves out the first row. Example of a dry run:
        dry run:  nothing was sent
        lines:    611 -> 74 (-88%)
        rules:    crash 0 hits; anr 1 hit, 31 lines
        redacted: 1 secret, 1 e-mail, 2 IPv4
        tokens:   ~2,150 of 20,000 (estimate; model <model id>)

    Every label is padded to the same width, so the values start in one column. Every line
    ends with "\\n".
    """
    rows: list[tuple[str, str]] = [("dry run:", "nothing was sent")] if dry_run else []

    text = f"{stats.lines_before} -> {stats.lines_after}"
    if stats.lines_before:  # an empty log has no percent: no division by zero
        change = round((stats.lines_after - stats.lines_before) * 100 / stats.lines_before)
        text += f" ({change}%)"
    rows.append(("lines:", text))

    # Every rule, zero hits included, so a broken rule is visible. A rule can have hits but
    # 0 lines: its block was dropped later by the time window.
    parts: list[str] = []
    for name, hits in stats.rule_hits.items():
        part = f"{name} {hits} {'hit' if hits == 1 else 'hits'}"
        if hits:
            part += f", {stats.rule_lines[name]} lines"
        parts.append(part)
    rows.append(("rules:", "; ".join(parts) or "none"))

    # One Redaction is one distinct value: "2 IPv4" means two different addresses. KINDS gives
    # a fixed order, whatever order the values appeared in.
    counts = Counter(r.kind for r in redactions)
    parts = [f"{counts[kind]} {KIND_LABELS[kind]}" for kind in KINDS if counts[kind]]
    rows.append(("redacted:", ", ".join(parts) or "nothing"))

    # ":," adds the thousands separator: 2,150.
    rows.append(("tokens:", f"~{tokens:,} of {max_tokens:,} (estimate; model {model})"))

    # The longest label plus one space: a new or renamed row keeps the column aligned.
    width = max(len(label) for label, _ in rows) + 1
    return "".join(f"{label:<{width}}{text}\n" for label, text in rows)


def format_usage(usage: Usage, model: str) -> str:
    """The line printed on stderr after every API call, e.g.

        usage:    1,200 in, 300 out (model claude-haiku-5-5)

    The label is LABEL_WIDTH wide, like the summary labels, so the values line up with the
    summary above it. Ends with "\\n".
    """
    # Two f-strings next to each other are joined into one; note the space before "(model".
    return (
        f"{'usage:':<{LABEL_WIDTH}}{usage.input_tokens:,} in, {usage.output_tokens:,} out "
        f"(model {model})\n"
    )


def format_redactions(redactions: list[Redaction]) -> str:
    """The --show-redacted list for stderr: one value per line, in the order of the list.

    Each column is padded to its longest value. Example:
        <EMAIL_1>   e-mail  user@example.com  lines 3, 7
        <SECRET_1>  secret  made-up-token     lines 42

    Holds the originals: stderr only. Every line ends with "\\n"; an empty list gives "".
    """
    # Each column padded to its longest value; default=0 keeps max() working on an empty list.
    placeholder_width = max((len(r.placeholder) for r in redactions), default=0)
    label_width = max((len(KIND_LABELS[r.kind]) for r in redactions), default=0)
    original_width = max((len(r.original) for r in redactions), default=0)

    lines: list[str] = []
    for r in redactions:
        line_numbers = ", ".join(map(str, r.line_numbers))
        lines.append(
            f"{r.placeholder:<{placeholder_width}}  {KIND_LABELS[r.kind]:<{label_width}}  "
            f"{r.original:<{original_width}}  lines {line_numbers}"
        )
    return "".join(line + "\n" for line in lines)


def main(argv: list[str] | None = None) -> int:
    """Run the CLI; returns the exit code: 0 ok, 1 runtime error, 2 usage error, 3 over budget.

    stdout gets one thing only: the payload in a dry run (no API call, no key needed), the
    digest in a real run (Markdown, or JSON with --json). The summary, --show-redacted, the usage,
    warnings and errors go to stderr. Over budget, nothing is sent in either mode.
    """
    parser = build_parser()
    args = parser.parse_args(argv)  # a bad argument: argparse prints the usage, exits with 2

    if args.dry_run and args.json:
        parser.error("--dry-run with --json is not supported yet")

    year = datetime.now().year  # decided once: the records and --since/--until share it
    since = parse_time(args.since, year) if args.since else None
    until = parse_time(args.until, year, end=True) if args.until else None
    if since is not None and until is not None and since >= until:
        parser.error("--since must be before --until")

    # decode_input chooses the encoding by the BOM; a broken byte becomes "\ufffd".
    # OSError covers a missing file, a directory and no permission; the message names the file.
    try:
        if args.input == "-":
            data = sys.stdin.buffer.read()
        else:
            with open(args.input, "rb") as f:
                data = f.read()
    except OSError as e:
        print(f"logcat-digest: error: {e}", file=sys.stderr)
        return 1

    # StringIO splits only on "\n"; str.splitlines() would also split on "\x0b", "\u2028" and
    # others, and shift the line numbers. The parser strips the "\r" of CRLF.
    records = parse_lines(io.StringIO(decode_input(data)), year=year)
    # Empty input, another format, or UTF-16 without a BOM: a digest of nothing is never wanted,
    # and a real run would pay for it.
    if not records:
        source = "standard input" if args.input == "-" else args.input
        print(
            f"logcat-digest: error: no logcat lines found in {source} "
            "(expected the 'adb logcat -v threadtime' format)",
            file=sys.stderr,
        )
        return 1

    options = FilterOptions(min_level=args.level, tags=tuple(args.tag), since=since, until=until)
    filtered = filter_records(records, BUILTIN_RULES, options)

    redacted = redact_records(filtered.records)

    payload = format_records(redacted.records)
    # A real run keeps stdout for the digest.
    if args.dry_run:
        print(payload, end="", file=sys.stdout)

    tokens = estimate_tokens(SYSTEM_PROMPT + payload)
    model = select_model(args.model, os.environ)

    summary = format_summary(
        filtered.stats, redacted.redactions, tokens, args.max_tokens_in, model, dry_run=args.dry_run
    )
    print(summary, end="", file=sys.stderr)
    if args.show_redacted:  # holds the originals: stderr only, never in a saved payload
        print(format_redactions(redacted.redactions), end="", file=sys.stderr)

    if tokens > args.max_tokens_in:
        print(f"over budget: ~{tokens:,} > {args.max_tokens_in:,}", file=sys.stderr)
        print(
            "to reduce it: narrow --since/--until, raise --level, add --tag, "
            "or raise --max-tokens-in",
            file=sys.stderr,
        )
        return 3

    # This is the end of a dry run.
    if args.dry_run:
        return 0

    # The key only from ANTHROPIC_API_KEY, passed explicitly: the SDK then uses no other source.
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        print(
            "logcat-digest: error: ANTHROPIC_API_KEY is not set (--dry-run needs no key)",
            file=sys.stderr,
        )
        return 1
    # Imported here, not at the top: it takes seconds, and only a real run needs it. A dry
    # run, --help and every error before this point start at once.
    import anthropic

    client = anthropic.Anthropic(api_key=api_key)

    try:
        digest, usage = summarize(client, payload, model)
    except LlmError as e:
        print(f"logcat-digest: error: {e}", file=sys.stderr)
        if e.usage is not None:  # the call was paid for even though the answer is unusable
            print(format_usage(e.usage, model), end="", file=sys.stderr)
        return 1
    except anthropic.APIError as e:  # network, bad key, rate limit, server error
        print(f"logcat-digest: API error: {e}", file=sys.stderr)
        return 1

    if args.json:
        # ensure_ascii=False keeps non-ASCII text such as "×" readable.
        print(json.dumps(digest_to_dict(digest), indent=2, ensure_ascii=False), file=sys.stdout)
    else:
        print(format_digest(digest), end="", file=sys.stdout)  # it ends with its own "\n"
    print(format_usage(usage, model), end="", file=sys.stderr)

    # A made-up line number is a warning, not an error: the digest is shown, the warning says
    # what to distrust.
    unknown = unknown_line_numbers(digest, sent_line_numbers(redacted.records))
    if unknown:
        numbers = ", ".join(map(str, unknown))
        print(f"{UNSENT_WARNING}: {numbers}", file=sys.stderr)

    return 0
