"""Command-line interface.

Only the interface is defined here. The pipeline (parse -> filter -> redact -> LLM -> report)
is still to be implemented.
"""

from __future__ import annotations

import argparse
import sys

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
    p.add_argument("--since", help="keep entries from this time on, e.g. '12-04 10:15:00'")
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


def main(argv: list[str] | None = None) -> int:
    build_parser().parse_args(argv)
    print("logcat-digest: not implemented yet", file=sys.stderr)
    return 2
