"""Tests for the CLI interface. Unit tests never call the API."""

from datetime import datetime

import pytest

from logcat_digest import __version__
from logcat_digest.cli import build_parser, main, parse_time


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


def test_a_bad_time_argument_is_a_usage_error(capsys):
    # A bad value stops before any work: exit code 2, the expected format in the message.
    with pytest.raises(SystemExit) as exc:
        build_parser().parse_args(["--since", "12/04 10:15"])
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert "MM-DD HH:MM:SS" in err and "12/04 10:15" in err
