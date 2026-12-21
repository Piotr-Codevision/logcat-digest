"""Command-line interface: arguments, the pipeline run, output streams and exit codes.

The pipeline is parse -> filter -> redact -> LLM -> report. --dry-run runs it up to the payload
and shows what would be sent, with no API call; the real run (LLM and report) comes with
milestone 5. No business logic here: each stage lives in its own module.
"""

from __future__ import annotations

import argparse
import io
import sys
from collections import Counter
from datetime import datetime, timedelta

from logcat_digest import __version__
from logcat_digest.filters import FilterOptions, FilterStats, filter_records
from logcat_digest.llm import SYSTEM_PROMPT, estimate_tokens, format_records
from logcat_digest.parser import parse_lines
from logcat_digest.redact import KINDS, Redaction, redact_records
from logcat_digest.rules import BUILTIN_RULES

# Names of the redaction kinds as the user reads them in the summary and the --show-redacted list.
KIND_LABELS = {
    "SECRET": "secret",
    "EMAIL": "e-mail",
    "IPV6": "IPv6",
    "MAC": "MAC",
    "IPV4": "IPv4",
    "IMEI": "IMEI",
}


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
        help="stop and ask instead of sending more input tokens than this (default: 20000)",
    )
    p.add_argument("--model", help="model ID (default: LOGCAT_DIGEST_MODEL or the cheapest model)")
    p.add_argument("--json", action="store_true", help="print the structured result as JSON")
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
) -> str:
    """The dry-run summary for stderr (DESIGN.md, "Dry run output", point 4).

    Example:
        dry run:  nothing was sent
        lines:    611 -> 74 (-88%)
        rules:    crash 0 hits; anr 1 hit, 31 lines; tombstone 0 hits; boot-loop 0 hits
        redacted: 1 secret, 1 e-mail, 2 IPv4
        tokens:   ~2,150 of 20,000 (estimate; model <model id>)

    Every label is padded to the same width, so the values start in one column. Every line
    ends with "\\n".
    """
    rows: list[tuple[str, str]] = [("dry run:", "nothing was sent")]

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

    Only --dry-run is implemented (DESIGN.md, "Dry run output"): no API call, no API key needed.
    stdout gets the payload and nothing else; the summary and --show-redacted go to stderr.
    """
    parser = build_parser()
    args = parser.parse_args(argv)  # a bad argument: argparse prints the usage, exits with 2

    if args.dry_run and args.json:
        parser.error("--dry-run with --json is not supported yet")
    if not args.dry_run:
        print("logcat-digest: only --dry-run is implemented yet", file=sys.stderr)
        return 2

    year = datetime.now().year  # decided once: the records and --since/--until share it
    since = parse_time(args.since, year) if args.since else None
    until = parse_time(args.until, year, end=True) if args.until else None
    if since is not None and until is not None and since >= until:
        parser.error("--since must be before --until")

    # errors="replace": a broken byte becomes "\ufffd" instead of stopping the whole run.
    # OSError covers a missing file, a directory and no permission; the message names the file.
    try:
        if args.input == "-":
            # The same decoding as for a file. A wrapped stdin (e.g. in tests) is left as is.
            if isinstance(sys.stdin, io.TextIOWrapper):
                sys.stdin.reconfigure(encoding="utf-8", errors="replace")
            records = parse_lines(sys.stdin, year=year)
        else:
            with open(args.input, encoding="utf-8", errors="replace") as f:
                records = parse_lines(f, year=year)
    except OSError as e:
        print(f"logcat-digest: error: {e}", file=sys.stderr)
        return 1

    options = FilterOptions(min_level=args.level, tags=tuple(args.tag), since=since, until=until)
    filtered = filter_records(records, BUILTIN_RULES, options)

    redacted = redact_records(filtered.records)

    payload = format_records(redacted.records)
    print(payload, end="")

    tokens = estimate_tokens(SYSTEM_PROMPT + payload)
    model = args.model or "default"  # model selection comes with milestone 5

    summary = format_summary(filtered.stats, redacted.redactions, tokens, args.max_tokens_in, model)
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

    return 0
