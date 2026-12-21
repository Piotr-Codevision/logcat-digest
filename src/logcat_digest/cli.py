"""Command-line interface.

Only the interface is defined here. The pipeline (parse -> filter -> redact -> LLM -> report)
is still to be implemented.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta

from logcat_digest import __version__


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


def main(argv: list[str] | None = None) -> int:
    # TODO: the dry run (DESIGN.md, "Dry run output"), no API call and no key needed:
    #   - --dry-run with --json: usage error, exit 2 ("not supported yet");
    #   - year = datetime.now().year, decided ONCE and passed to parse_lines(..., year=year) and
    #     to parse_time(): records and time arguments then always use the same year;
    #   - since = parse_time(args.since, year), until = parse_time(args.until, year, end=True)
    #     (each only if given); since >= until -> parser.error("--since must be before --until")
    #     (exit 2);
    #   - read the input -> parse_lines -> filter_records -> redact_records;
    #   - stdout: llm.format_records(...) only;
    #   - stderr: the summary (nothing sent; lines before -> after and %; every rule with hits and
    #     lines; redaction counts per kind; the token estimate of SYSTEM_PROMPT + payload against
    #     --max-tokens-in, with the model), and with --show-redacted the redaction list;
    #   - over budget: one more line on stderr, exit 3; otherwise exit 0.
    build_parser().parse_args(argv)
    print("logcat-digest: not implemented yet", file=sys.stderr)
    return 2
