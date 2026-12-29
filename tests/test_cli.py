"""Tests for the CLI interface. Unit tests never call the API.

The real run gets a fake client (the `fake_api` fixture replaces anthropic.Anthropic).
"""

import codecs
import io
import json
from datetime import datetime
from types import SimpleNamespace

import anthropic
import pytest

from logcat_digest import __version__, cli
from logcat_digest.cli import (
    build_parser,
    decode_input,
    format_redactions,
    format_summary,
    main,
    parse_time,
)
from logcat_digest.filters import FilterStats
from logcat_digest.llm import Usage
from logcat_digest.redact import Redaction
from logcat_digest.report import format_digest
from logcat_digest.schema import digest_from_dict

# The fake values live with the redaction tests; pytest puts tests/ on sys.path.
from test_redact import FAKE_VALUES
from test_redact import FIXTURE as REDACTION_FIXTURE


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


# --- input decoding ----------------------------------------------------------------------------

LINE = "12-04 10:00:00.000   100   100 E Acme: café ×3\n"  # non-ASCII, so the encoding matters


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        pytest.param(LINE.encode("utf-8"), LINE, id="utf-8"),
        pytest.param(codecs.BOM_UTF8 + LINE.encode("utf-8"), LINE, id="utf-8-bom-removed"),
        pytest.param(codecs.BOM_UTF16_LE + LINE.encode("utf-16-le"), LINE, id="utf-16-le"),
        pytest.param(codecs.BOM_UTF16_BE + LINE.encode("utf-16-be"), LINE, id="utf-16-be"),
        pytest.param(b"bad \xff byte", "bad \ufffd byte", id="broken-byte-replaced"),
        pytest.param(b"", "", id="empty"),
    ],
)
def test_decode_input(data, expected):
    assert decode_input(data) == expected


def utf16_crlf(text: str) -> bytes:
    """What PowerShell's `>` writes: UTF-16 LE with a BOM and CRLF line ends."""
    return codecs.BOM_UTF16_LE + text.replace("\n", "\r\n").encode("utf-16-le")


def test_dry_run_reads_a_utf16_file_like_utf8(log_path, tmp_path, capsys):
    # Same payload, line numbers and summary as the UTF-8 file: BOM and "\r" are gone.
    assert main([log_path, "--dry-run"]) == 0
    expected = capsys.readouterr()

    utf16_path = tmp_path / "log-utf16.txt"
    utf16_path.write_bytes(utf16_crlf(DRY_RUN_LOG))
    assert main([str(utf16_path), "--dry-run"]) == 0

    assert capsys.readouterr() == expected


def test_dry_run_reads_utf16_from_stdin(log_path, monkeypatch, capsys):
    assert main([log_path, "--dry-run"]) == 0
    expected_out, _ = capsys.readouterr()

    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(utf16_crlf(DRY_RUN_LOG))))
    assert main(["--dry-run"]) == 0

    out, _ = capsys.readouterr()
    assert out == expected_out


def test_dry_run_splits_lines_only_on_newline(tmp_path, monkeypatch, capsys):
    # A form feed inside a message is not a line end: str.splitlines() would split there and
    # shift every later line number.
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    path = tmp_path / "log.txt"
    path.write_bytes(
        b"12-04 10:00:00.000   100   100 E Acme: page\x0cbreak\n"
        b"12-04 10:00:01.000   100   100 E Acme: next\n"
    )

    assert main([str(path), "--dry-run"]) == 0

    out, _ = capsys.readouterr()
    assert out == (
        "1: 12-04 10:00:00.000   100   100 E Acme: page\x0cbreak\n"
        "2: 12-04 10:00:01.000   100   100 E Acme: next\n"
    )


NO_RECORDS = [
    pytest.param(b"", id="empty"),
    pytest.param(b"hello\nworld\n", id="not-logcat"),
    # Without a BOM it is read as UTF-8: a NUL after every character, so no line parses.
    pytest.param(DRY_RUN_LOG.encode("utf-16-le"), id="utf-16-without-bom"),
]


@pytest.mark.parametrize("data", NO_RECORDS)
def test_dry_run_without_records_exits_1(data, tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    path = tmp_path / "log.txt"
    path.write_bytes(data)

    assert main([str(path), "--dry-run"]) == 1

    out, err = capsys.readouterr()
    assert out == ""
    assert err == (
        f"logcat-digest: error: no logcat lines found in {path} "
        "(expected the 'adb logcat -v threadtime' format)\n"
    )


def test_real_run_without_records_makes_no_call(monkeypatch, fake_api, capsys):
    # stdin, so the message names it; the important part: nothing is paid for.
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(b"hello\n")))

    assert main([]) == 1

    out, err = capsys.readouterr()
    assert out == ""
    assert "no logcat lines found in standard input" in err
    assert fake_api.calls == []


def test_dry_run_missing_file_exits_1(tmp_path, capsys):
    assert main([str(tmp_path / "missing.log"), "--dry-run"]) == 1

    out, err = capsys.readouterr()
    assert out == ""
    assert err.startswith("logcat-digest: error:")


# --- real run (milestone 5) ---------------------------------------------------------------

# A valid answer for DRY_RUN_LOG (made-up values). It cites lines 1 and 3, which are sent.
REAL_ANSWER = {
    "summary": "Login fails for one user.",
    "issues": [
        {
            "severity": "major",
            "kind": "error",
            "component": "Acme",
            "count": 2,
            "line_numbers": [1, 3],
            "description": "Login and retry fail.",
        }
    ],
    "hypotheses": [],
}


def fake_message(answer=REAL_ANSWER, stop_reason="end_turn"):
    """What client.messages.create() returns, reduced to what llm.read_response reads."""
    text = SimpleNamespace(type="text", text=json.dumps(answer))
    usage = SimpleNamespace(input_tokens=1200, output_tokens=300)
    return SimpleNamespace(stop_reason=stop_reason, content=[text], usage=usage)


@pytest.fixture
def fake_api(monkeypatch):
    """Replaces anthropic.Anthropic in cli.py: no network, and every call is recorded.

    Set `api.response` to a message, or to an exception to raise it from create(). The key is
    a dummy that no server would accept.
    """
    api = SimpleNamespace(calls=[], keys=[], response=fake_message())

    def create(**kwargs):
        api.calls.append(kwargs)
        if isinstance(api.response, Exception):
            raise api.response
        return api.response

    def make_client(api_key):
        api.keys.append(api_key)
        return SimpleNamespace(messages=SimpleNamespace(create=create))

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    # cli.py imports anthropic inside main(); that import returns this same module object,
    # so patching the module itself reaches it.
    monkeypatch.setattr(anthropic, "Anthropic", make_client)
    return api


def test_format_usage_lines_up_with_the_summary():
    usage = Usage(input_tokens=1200, output_tokens=300)
    assert cli.format_usage(usage, "claude-x") == "usage:    1,200 in, 300 out (model claude-x)\n"


def test_label_width_matches_the_summary():
    # LABEL_WIDTH is fixed; format_summary works its width out from its labels. If a longer
    # label is added to the summary, this fails instead of the usage line going out of line.
    stats = FilterStats(lines_before=0, lines_after=0, rule_hits={}, rule_lines={})
    first = format_summary(stats, [], tokens=0, max_tokens=1, model="m").splitlines()[0]
    assert first.index("nothing") == cli.LABEL_WIDTH


def test_format_summary_of_a_real_run_has_no_dry_run_row():
    stats = FilterStats(
        lines_before=0, lines_after=0, rule_hits={"crash": 0}, rule_lines={"crash": 0}
    )

    text = format_summary(stats, [], tokens=0, max_tokens=20_000, model="m", dry_run=False)
    # The same rows as a dry run, minus the first; the column stays where it was.
    assert text.splitlines() == [
        "lines:    0 -> 0",
        "rules:    crash 0 hits",
        "redacted: nothing",
        "tokens:   ~0 of 20,000 (estimate; model m)",
    ]


def test_format_summary_takes_dry_run_only_by_name():
    stats = FilterStats(lines_before=0, lines_after=0, rule_hits={}, rule_lines={})
    # A bare False would not say what it means: the * in the signature forbids it.
    with pytest.raises(TypeError):
        format_summary(stats, [], 0, 20_000, "m", False)


# fake_api comes AFTER log_path in each test: log_path deletes the key, fake_api sets the dummy
# one again (pytest sets fixtures up in the order of the parameters).


def test_real_run_prints_the_digest_as_markdown(log_path, fake_api, capsys):
    assert main([log_path]) == 0

    out, err = capsys.readouterr()
    # stdout is the report and nothing else: exactly what report.py renders, one final "\n".
    assert out == format_digest(digest_from_dict(REAL_ANSWER))
    assert out.startswith("# Log digest\n\n" + REAL_ANSWER["summary"])
    assert not out.endswith("\n\n")
    assert len(fake_api.calls) == 1
    assert "usage:" not in out
    assert err.endswith("usage:    1,200 in, 300 out (model claude-haiku-5-5)\n")


def test_real_run_prints_the_digest_as_json(log_path, fake_api, capsys):
    assert main([log_path, "--json"]) == 0

    out, err = capsys.readouterr()
    digest = json.loads(out)  # stdout is the JSON and nothing else
    assert digest["version"] == 1
    assert digest["summary"] == REAL_ANSWER["summary"]
    assert len(fake_api.calls) == 1
    assert fake_api.keys == ["test-key-not-real"]  # the key from ANTHROPIC_API_KEY, passed on
    assert "dry run" not in err
    assert err.endswith("usage:    1,200 in, 300 out (model claude-haiku-5-5)\n")


def test_real_run_sends_the_payload_but_does_not_print_it(log_path, fake_api, capsys):
    assert main([log_path]) == 0

    out, _ = capsys.readouterr()
    sent = fake_api.calls[0]["messages"][0]["content"]
    assert sent.startswith("1: 12-04 10:00:00.000")
    assert "<EMAIL_1>" in sent
    assert "user@example.com" not in sent  # redacted before it leaves the machine
    assert "1: 12-04" not in out


# Acceptance criterion 5, end to end: no fake value of the redaction fixture leaves the machine.
# --level V keeps every line, so redaction is the only thing that can hide a value.
# (The local half is test_redact.py::test_redact_records_leaves_no_fake_value.)


def leaked(text: str) -> list[str]:
    return [fake for fake in FAKE_VALUES if fake in text]


def test_dry_run_payload_has_no_fake_value(monkeypatch, capsys):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    assert main([str(REDACTION_FIXTURE), "--dry-run", "--level", "V"]) == 0

    out, _ = capsys.readouterr()
    assert out.count("\n") == 17  # every line of the fixture is in the payload
    assert leaked(out) == []


def test_real_run_request_has_no_fake_value(fake_api):
    assert main([str(REDACTION_FIXTURE), "--level", "V"]) == 0

    (call,) = fake_api.calls
    assert call["messages"][0]["content"].count("\n") == 17
    # The whole request, not only the payload: system prompt, schema and all.
    assert leaked(json.dumps(call)) == []


def test_real_run_uses_the_model_option(log_path, fake_api, capsys):
    assert main([log_path, "--model", "claude-x"]) == 0
    assert fake_api.calls[0]["model"] == "claude-x"


@pytest.mark.parametrize("empty", [True, False], ids=["empty-key", "no-key"])
def test_real_run_without_a_key_exits_1_and_sends_nothing(
    log_path, fake_api, monkeypatch, capsys, empty
):
    # An empty value (ANTHROPIC_API_KEY= in a shell) counts as not set, like a missing one.
    if empty:
        monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    else:
        monkeypatch.delenv("ANTHROPIC_API_KEY")
    assert main([log_path]) == 1

    out, err = capsys.readouterr()
    assert out == ""
    assert "ANTHROPIC_API_KEY is not set" in err
    assert fake_api.keys == []  # no client was even made
    assert fake_api.calls == []


def test_real_run_over_budget_exits_3_and_sends_nothing(log_path, fake_api, capsys):
    assert main([log_path, "--max-tokens-in", "1"]) == 3

    out, err = capsys.readouterr()
    assert out == ""
    assert "over budget" in err
    assert fake_api.calls == []


def test_real_run_unusable_answer_exits_1_with_the_usage(log_path, fake_api, capsys):
    fake_api.response = fake_message(stop_reason="max_tokens")
    assert main([log_path]) == 1

    out, err = capsys.readouterr()
    assert out == ""
    assert "logcat-digest: error: the answer was cut off (max_tokens)" in err
    # The cut-off answer was paid for: its usage is shown, on one line, with no blank line.
    assert err.endswith("(max_tokens)\nusage:    1,200 in, 300 out (model claude-haiku-5-5)\n")


def test_real_run_api_error_exits_1(log_path, fake_api, capsys):
    # The error only stores the request; None keeps the test independent of the SDK's HTTP
    # library (httpx2 in this version).
    fake_api.response = anthropic.APIConnectionError(request=None)
    assert main([log_path]) == 1

    out, err = capsys.readouterr()
    assert out == ""
    assert "logcat-digest: API error:" in err


@pytest.mark.parametrize(
    ("cited", "warning"),
    [
        pytest.param([2], "2\n", id="one"),
        pytest.param([2, 40], "2, 40\n", id="two"),
    ],
)
def test_real_run_warns_about_lines_that_were_not_sent(log_path, fake_api, capsys, cited, warning):
    # Line 2 is the I line the default level drops, so the model never saw it; 40 does not exist.
    answer = dict(REAL_ANSWER, hypotheses=[{"statement": "A guess.", "line_numbers": cited}])
    fake_api.response = fake_message(answer)
    assert main([log_path, "--json"]) == 0  # the digest is still shown

    out, err = capsys.readouterr()
    assert json.loads(out)["hypotheses"][0]["line_numbers"] == cited
    assert err.endswith("warning: the answer cites lines that were not sent: " + warning)


def test_real_run_prints_no_warning_for_sent_lines(log_path, fake_api, capsys):
    assert main([log_path]) == 0
    _, err = capsys.readouterr()
    assert "warning" not in err
