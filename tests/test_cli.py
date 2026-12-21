"""Tests for the CLI interface. Unit tests never call the API."""

import io
from datetime import datetime

import pytest

from logcat_digest import __version__
from logcat_digest.cli import (
    build_parser,
    format_redactions,
    format_summary,
    main,
    parse_time,
)
from logcat_digest.filters import FilterStats
from logcat_digest.redact import Redaction


def test_version(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_defaults():
    args = build_parser().parse_args([])
    assert args.input == "-"
    assert args.level == "W"
    assert args.dry_run is False


# --- parse_time -------------------------------------------------------------------------


def test_parse_time_reads_the_log_format():
    assert parse_time("12-04 15:49:59", 2024) == datetime(2024, 12, 4, 15, 49, 59)


def test_parse_time_accepts_milliseconds():
    # A timestamp copied from the log, milliseconds included. datetime counts microseconds:
    # 759 ms = 759000.
    assert parse_time("12-04 15:49:59.759", 2024) == datetime(2024, 12, 4, 15, 49, 59, 759000)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        pytest.param("12-04 15:49:59", datetime(2024, 12, 4, 15, 50, 0), id="seconds"),
        pytest.param(
            "12-04 15:49:59.759", datetime(2024, 12, 4, 15, 49, 59, 760000), id="milliseconds"
        ),
        pytest.param("12-31 23:59:59", datetime(2025, 1, 1, 0, 0, 0), id="new-year"),
    ],
)
def test_parse_time_end_includes_the_time_given(value, expected):
    # --until includes the time given: the end is one unit (second or millisecond) later, so a
    # line at 15:49:59.759 is kept by --until "12-04 15:49:59".
    assert parse_time(value, 2024, end=True) == expected


def test_parse_time_accepts_a_leap_day():
    assert parse_time("02-29 10:00:00", 2024) == datetime(2024, 2, 29, 10, 0, 0)


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("12/04 10:15", id="slashes"),
        pytest.param("12-04 10:15", id="no-seconds"),
        pytest.param("12-04 25:00:00", id="hour-25"),
        pytest.param("13-01 10:00:00", id="month-13"),
        pytest.param("2024-12-04 10:00:00", id="with-year"),
        pytest.param("12-04 15:49:59 ", id="trailing-space"),
        pytest.param("", id="empty"),
    ],
)
def test_parse_time_rejects_other_formats(value):
    with pytest.raises(ValueError):
        parse_time(value, 2024)


# --- --since / --until arguments --------------------------------------------------------


def test_time_arguments_keep_the_text_for_main():
    # Only the format is checked here; main() converts the text once the year is decided.
    argv = ["--since", "12-04 10:00:00", "--until", "12-04 10:30:00"]
    args = build_parser().parse_args(argv)
    assert (args.since, args.until) == ("12-04 10:00:00", "12-04 10:30:00")


@pytest.mark.parametrize("option", ["--since", "--until"])
def test_a_bad_time_argument_is_a_usage_error(capsys, option):
    # A bad value stops before any work: exit code 2, the message names the option, the
    # expected format and the value given.
    with pytest.raises(SystemExit) as exc:
        build_parser().parse_args([option, "12/04 10:15"])
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert option in err and "MM-DD HH:MM:SS" in err and "12/04 10:15" in err


# --- format_summary / format_redactions ---


def test_format_summary_matches_the_design_example():
    stats = FilterStats(
        lines_before=611,
        lines_after=74,
        rule_hits={"crash": 0, "anr": 1, "tombstone": 0, "boot-loop": 0},
        rule_lines={"crash": 0, "anr": 31, "tombstone": 0, "boot-loop": 0},
    )
    # Out of KINDS order on purpose: the summary lists the kinds in KINDS order. The originals
    # do not matter here, only the kinds.
    redactions = [
        Redaction("<IPV4_1>", "IPV4", "10.0.0.1", line_numbers=(11,)),
        Redaction("<IPV4_2>", "IPV4", "192.168.0.1", line_numbers=(6,)),
        Redaction("<EMAIL_1>", "EMAIL", "user@example.com", line_numbers=(591,)),
        Redaction("<SECRET_1>", "SECRET", "made-up-token", line_numbers=(42,)),
    ]

    text = format_summary(stats, redactions, tokens=2150, max_tokens=20_000, model="m")
    assert text.splitlines() == [
        "dry run:  nothing was sent",
        "lines:    611 -> 74 (-88%)",
        "rules:    crash 0 hits; anr 1 hit, 31 lines; tombstone 0 hits; boot-loop 0 hits",
        "redacted: 1 secret, 1 e-mail, 2 IPv4",
        "tokens:   ~2,150 of 20,000 (estimate; model m)",
    ]


def test_format_summary_without_redactions_or_input():
    # An empty log: no percent (it would divide by zero), every rule still listed with 0 hits,
    # and "nothing" instead of an empty redacted row.
    stats = FilterStats(
        lines_before=0,
        lines_after=0,
        rule_hits={"crash": 0, "anr": 0},
        rule_lines={"crash": 0, "anr": 0},
    )

    text = format_summary(stats, [], tokens=0, max_tokens=20_000, model="m")
    assert text.splitlines() == [
        "dry run:  nothing was sent",
        "lines:    0 -> 0",
        "rules:    crash 0 hits; anr 0 hits",
        "redacted: nothing",
        "tokens:   ~0 of 20,000 (estimate; model m)",
    ]


def test_format_redactions_lists_each_value_with_its_lines():
    # Values of different lengths, so each column needs padding. Not in KINDS order: the list
    # keeps the order it was given (redactions() already sorts by kind, then number).
    redactions = [
        Redaction("<IPV4_10>", "IPV4", "10.0.0.1", line_numbers=(12,)),
        Redaction("<EMAIL_1>", "EMAIL", "user@example.com", line_numbers=(3, 7)),
        Redaction("<SECRET_1>", "SECRET", "made-up-token", line_numbers=(42,)),
    ]

    assert format_redactions(redactions).splitlines() == [
        "<IPV4_10>   IPv4    10.0.0.1          lines 12",
        "<EMAIL_1>   e-mail  user@example.com  lines 3, 7",
        "<SECRET_1>  secret  made-up-token     lines 42",
    ]


def test_format_redactions_on_empty_input():
    assert format_redactions([]) == ""


# --- main --dry-run ---

# Made-up lines: an error with an e-mail (kept, redacted) and an info line (dropped by the
# default level W).
DRY_RUN_LOG = """\
12-04 10:00:00.000   100   100 E Acme: login failed for user@example.com
12-04 10:00:05.000   100   100 I Acme: heartbeat
12-04 10:00:09.000   100   100 E Acme: retry failed
"""


@pytest.fixture
def log_path(tmp_path, monkeypatch):
    """DRY_RUN_LOG in a file, with no API key in the environment: the dry run needs none."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    path = tmp_path / "log.txt"
    path.write_text(DRY_RUN_LOG, encoding="utf-8")
    return str(path)


def test_dry_run_prints_only_the_payload_on_stdout(log_path, capsys):
    assert main([log_path, "--dry-run"]) == 0

    out, err = capsys.readouterr()
    assert out == (
        "1: 12-04 10:00:00.000   100   100 E Acme: login failed for <EMAIL_1>\n"
        "3: 12-04 10:00:09.000   100   100 E Acme: retry failed\n"
    )
    assert err.splitlines()[0] == "dry run:  nothing was sent"
    assert "redacted: 1 e-mail" in err


def test_dry_run_keeps_originals_off_stdout(log_path, capsys):
    assert main([log_path, "--dry-run", "--show-redacted"]) == 0

    out, err = capsys.readouterr()
    assert "user@example.com" in err
    assert "user@example.com" not in out


def test_dry_run_applies_the_time_window(log_path, capsys):
    # --until includes the second given: 10:00:00 keeps line 1 only. This also needs the records
    # and the arguments to share one year, or nothing would be in the window.
    assert main([log_path, "--dry-run", "--until", "12-04 10:00:00"]) == 0

    out, _ = capsys.readouterr()
    assert [line.split(":")[0] for line in out.splitlines()] == ["1"]


def test_dry_run_over_budget_exits_3(log_path, capsys):
    # Everything is still printed, so the user can see what made it too big.
    assert main([log_path, "--dry-run", "--max-tokens-in", "1"]) == 3

    out, err = capsys.readouterr()
    assert out.startswith("1: ")
    *_, over, hint = err.splitlines()
    assert over.startswith("over budget: ~") and over.endswith(" > 1")
    assert hint.startswith("to reduce it:")


@pytest.mark.parametrize(
    "argv",
    [
        pytest.param(["--json"], id="dry-run-with-json"),
        pytest.param(
            ["--since", "12-04 10:30:00", "--until", "12-04 10:00:00"],
            id="since-after-until",
        ),
    ],
)
def test_dry_run_usage_errors_exit_2(argv, capsys):
    # parser.error stops before any input is read, so no file is needed.
    with pytest.raises(SystemExit) as exc:
        main(["--dry-run", *argv])
    assert exc.value.code == 2

    out, err = capsys.readouterr()
    assert out == ""
    assert "error:" in err


def test_dry_run_reads_stdin_with_a_broken_byte(monkeypatch, capsys):
    # "-" (the default) reads stdin; a byte that is not UTF-8 is replaced, not a crash.
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    data = b"12-04 10:00:00.000   100   100 E Acme: bad \xff byte\n"
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(data), encoding="ascii"))

    assert main(["--dry-run"]) == 0

    out, _ = capsys.readouterr()
    assert out == "1: 12-04 10:00:00.000   100   100 E Acme: bad \ufffd byte\n"


def test_dry_run_missing_file_exits_1(tmp_path, capsys):
    assert main([str(tmp_path / "missing.log"), "--dry-run"]) == 1

    out, err = capsys.readouterr()
    assert out == ""
    assert err.startswith("logcat-digest: error:")
