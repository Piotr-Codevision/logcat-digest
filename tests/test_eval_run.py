"""Unit tests for evals/run_eval.py. No API: run_case and main get a fake `run` function.

pytest finds evals/run_eval.py through `pythonpath = ["evals"]` in pyproject.toml. One test
starts the real CLI, on a missing log and without a key, so nothing can be sent.
"""

import json
import re
import subprocess
from dataclasses import asdict
from datetime import date, datetime

import pytest

import grade
import run_eval
from grade import Check
from logcat_digest import cli
from logcat_digest.llm import Usage
from test_eval_grade import CASE_1, CASE_2, RUN_2026_12_26

GOOD_STDOUT = json.dumps(RUN_2026_12_26)
CASE_1_NAME = "simulator_medium_phone_api_37"
CASE_2_NAME = "simulator_medium_phone_api_37_2_native_crash"
# Every case in evals/cases/ with its args, in sorted order; a new case is added here.
REAL_CASES = {
    CASE_1_NAME: [],
    CASE_2_NAME: ["--level", "E"],
    "simulator_medium_phone_api_37_3_app_crash": ["--level", "E"],
    "simulator_medium_phone_api_37_4_native_app_crash": [],
    "simulator_medium_phone_api_37_5_high_cpu": [
        "--since",
        "12-30 19:32:07",
        "--until",
        "12-30 19:32:11",
    ],
    "simulator_medium_phone_api_37_6_low_memory": [
        "--since",
        "12-30 19:49:36.5",
        "--until",
        "12-30 19:49:43",
    ],
    "simulator_medium_phone_api_37_7_clean": ["--since", "12-31 14:27:56"],
}
USAGE_STDERR = cli.format_usage(Usage(input_tokens=17532, output_tokens=3016), "claude-x")
RESULT_FILE = re.compile(r"\d{4}-\d{2}-\d{2}\.json")


def fake_run(stdout=GOOD_STDOUT, stderr=USAGE_STDERR, exit_code=0, calls=None):
    """A `run` for run_case and main: no subprocess, no API. Records (log, args) in calls."""

    def run(log, args):
        if calls is not None:
            calls.append((log, args))
        return run_eval.CliRun(exit_code, stdout, stderr)

    return run


def never_run(log, args):
    raise AssertionError("run must not be called")


def make_case(cases_dir, name, expected=CASE_1, log=True):
    """Write cases_dir/<name>.expected.json and its log.

    expected: a dict, raw text, or the Path of a real case file to copy. The log content does
    not matter: a fake run never reads it.
    """
    cases_dir.mkdir(parents=True, exist_ok=True)
    if isinstance(expected, dict):
        text = json.dumps(expected)
    elif isinstance(expected, str):
        text = expected
    else:
        text = expected.read_text(encoding="utf-8")
    (cases_dir / f"{name}.expected.json").write_text(text, encoding="utf-8")
    if log:
        (cases_dir / f"{name}.txt").write_text("made-up log line\n", encoding="utf-8")


def case_1_with(**changes):
    data = json.loads(CASE_1.read_text(encoding="utf-8"))
    data.update(changes)
    return data


def real_case(name):
    return next(case for case in run_eval.find_cases() if case.name == name)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


# --- find_cases ---


def test_find_cases_reads_the_real_cases():
    cases = run_eval.find_cases()
    assert [case.name for case in cases] == list(REAL_CASES)
    assert [case.log.name for case in cases] == [f"{name}.txt" for name in REAL_CASES]
    assert all(case.log.is_file() for case in cases)
    assert [case.expected["args"] for case in cases] == list(REAL_CASES.values())
    assert cases[0].expected == grade.load_expected(CASE_1)


def test_find_cases_sorts_by_name(tmp_path):
    for name in ("b", "c", "a"):
        make_case(tmp_path, name)
    assert [case.name for case in run_eval.find_cases(tmp_path)] == ["a", "b", "c"]


def test_find_cases_names_an_expected_file_without_its_log(tmp_path):
    make_case(tmp_path, "c", log=False)
    with pytest.raises(ValueError, match=r"c\.expected\.json: log c\.txt is missing"):
        run_eval.find_cases(tmp_path)


def test_find_cases_rejects_a_folder_named_like_the_log(tmp_path):
    make_case(tmp_path, "c", log=False)
    (tmp_path / "c.txt").mkdir()
    with pytest.raises(ValueError, match=r"log c\.txt is missing"):
        run_eval.find_cases(tmp_path)


def test_find_cases_skips_a_log_without_an_expected_file(tmp_path):
    make_case(tmp_path, "graded")
    (tmp_path / "not_graded_yet.txt").write_text("x\n", encoding="utf-8")
    assert [case.name for case in run_eval.find_cases(tmp_path)] == ["graded"]


@pytest.mark.parametrize(
    "args, message",
    [
        (["--show-redacted"], "not allowed: --show-redacted"),
        (["--json"], "not allowed: --json"),
        (["--dry-run"], "not allowed: --dry-run"),
        (["--level", "E", "--json", "--dry-run"], "not allowed: --dry-run, --json"),
        ("--level E", "must be a list of strings"),
        (["--level", 5], "must be a list of strings"),
        (None, "must be a list of strings"),
    ],
    ids=["show-redacted", "json", "dry-run", "all-named", "string", "int-item", "null"],
)
def test_find_cases_rejects_bad_args(tmp_path, args, message):
    make_case(tmp_path, "c", case_1_with(args=args))
    with pytest.raises(ValueError, match=rf"c\.expected\.json: args: {re.escape(message)}"):
        run_eval.find_cases(tmp_path)


def test_find_cases_passes_on_load_expected_errors(tmp_path):
    make_case(tmp_path, "c", "{not json")
    with pytest.raises(ValueError, match=r"c\.expected\.json: not valid JSON"):
        run_eval.find_cases(tmp_path)


def test_find_cases_rejects_an_empty_case_name(tmp_path):
    make_case(tmp_path, "")
    with pytest.raises(ValueError, match="empty case name"):
        run_eval.find_cases(tmp_path)


def test_find_cases_in_an_empty_folder_fails(tmp_path):
    with pytest.raises(ValueError, match=r"no cases \(\*\.expected\.json\)"):
        run_eval.find_cases(tmp_path)


# --- run_case ---


def test_run_case_grades_a_good_run():
    case = real_case(CASE_1_NAME)
    calls = []
    result = run_eval.run_case(case, fake_run(calls=calls))
    assert calls == [(case.log, [])]
    assert result.error == ""
    assert result.checks == grade.grade(RUN_2026_12_26, case.expected, USAGE_STDERR)
    assert result.passed
    assert result.digest == RUN_2026_12_26
    assert result.stderr == USAGE_STDERR


def test_run_case_passes_the_case_args_and_grades_against_that_case():
    case = real_case(CASE_2_NAME)
    calls = []
    result = run_eval.run_case(case, fake_run(calls=calls))
    assert calls == [(case.log, ["--level", "E"])]
    assert result.error == ""
    assert not result.passed  # the case 1 run has no sensors crash


def test_run_case_reports_a_non_zero_exit_with_the_last_stderr_line():
    stderr = "summary:  612 lines\nlogcat-digest: API error: overloaded\n"
    result = run_eval.run_case(real_case(CASE_1_NAME), fake_run("", stderr, exit_code=1))
    assert result.error == "exit code 1: logcat-digest: API error: overloaded"
    assert result.checks == []
    assert not result.passed
    assert result.stderr == stderr
    assert result.digest is None


def test_run_case_reports_a_non_zero_exit_without_stderr():
    result = run_eval.run_case(real_case(CASE_1_NAME), fake_run("", "", exit_code=3))
    assert result.error == "exit code 3: no stderr"


@pytest.mark.parametrize(
    "stdout, error",
    [
        ("", "stdout is not JSON"),
        ("# Digest\n", "stdout is not JSON"),
        ("[]", "stdout is not a JSON object"),
        ("null", "stdout is not a JSON object"),
    ],
    ids=["empty", "markdown", "list", "null"],
)
def test_run_case_reports_stdout_that_is_not_a_digest(stdout, error):
    result = run_eval.run_case(real_case(CASE_1_NAME), fake_run(stdout, "warning: x\n"))
    assert result.error == error
    assert result.checks == []
    assert not result.passed
    assert result.stderr == "warning: x\n"


def test_run_case_reports_a_timeout():
    def run(log, args):
        raise subprocess.TimeoutExpired("logcat_digest", run_eval.TIMEOUT_SECONDS)

    result = run_eval.run_case(real_case(CASE_1_NAME), run)
    assert result.error == f"timeout after {run_eval.TIMEOUT_SECONDS} s"
    assert result.checks == []
    assert not result.passed


def test_case_result_with_an_error_never_passes():
    passing = [Check("max_issues", passed=True, hard=True)]
    assert run_eval.CaseResult("c", passing).passed
    assert not run_eval.CaseResult("c", passing, error="x").passed


# --- run_cli ---


def test_run_cli_builds_the_command(monkeypatch, tmp_path):
    # Fakes subprocess.run: checks the command and options without starting anything.
    seen = {}

    def fake_subprocess_run(command, **options):
        seen.update(command=command, options=options)
        return subprocess.CompletedProcess(command, 3, "out", "err")

    monkeypatch.setattr(run_eval.subprocess, "run", fake_subprocess_run)
    log = tmp_path / "c.txt"
    cli_run = run_eval.run_cli(log, ["--level", "E"])

    assert cli_run == run_eval.CliRun(3, "out", "err")
    assert seen["command"] == [
        run_eval.sys.executable,
        *("-m", "logcat_digest", str(log), "--json", "--level", "E"),
    ]
    assert seen["options"]["timeout"] == run_eval.TIMEOUT_SECONDS
    assert seen["options"]["check"] is False  # a non-zero exit is a result, not an exception
    assert seen["options"]["capture_output"] is True
    assert seen["options"]["encoding"] == "utf-8"


def test_run_cli_runs_the_real_cli(monkeypatch, tmp_path):
    # One real subprocess, on a log that does not exist: the CLI stops before sending anything.
    # Without a key it could not call the API anyway.
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    cli_run = run_eval.run_cli(tmp_path / "missing.txt", [])
    assert cli_run.exit_code == 1
    assert cli_run.stdout == ""
    assert "missing.txt" in cli_run.stderr


# --- format_result ---


def test_format_result_of_a_pass_with_a_failed_soft_check():
    result = run_eval.CaseResult(
        "c",
        [
            Check("max_issues", passed=True, hard=True),
            Check("should_find: x", passed=False, hard=False, detail="nothing matches in issues"),
        ],
    )
    assert run_eval.format_result(result) == (
        "PASS  c\n  ok    max_issues\n  soft  should_find: x  (nothing matches in issues)\n"
    )


def test_format_result_of_a_failed_hard_check():
    result = run_eval.CaseResult(
        "c",
        [
            Check("max_issues", passed=True, hard=True, detail="4 issues, at most 8"),
            Check("must_find: ANR", passed=False, hard=True, detail="no issue matches"),
        ],
    )
    assert run_eval.format_result(result) == (
        "FAIL  c\n"
        "  ok    max_issues  (4 issues, at most 8)\n"
        "  FAIL  must_find: ANR  (no issue matches)\n"
    )


def test_format_result_of_an_error_shows_the_error_only():
    result = run_eval.CaseResult("c", [], error="exit code 1: API error", stderr="x\n")
    assert run_eval.format_result(result) == "ERROR c\n  exit code 1: API error\n"


# --- usage_from_stderr ---


# usage_from_stderr reads what cli.format_usage writes: building the line with format_usage
# (not by hand) makes a change in that format break this test, not the results file.
def test_usage_from_stderr_reads_format_usage_output():
    usage = cli.format_usage(Usage(input_tokens=17532, output_tokens=3016), "claude-x")
    stderr = "summary:  612 lines\n" + usage + "warning: something\n"
    assert run_eval.usage_from_stderr(stderr) == {
        "input_tokens": 17532,
        "output_tokens": 3016,
        "model": "claude-x",
    }


def test_usage_from_stderr_small_numbers_have_no_separator():
    usage = cli.format_usage(Usage(input_tokens=7, output_tokens=0), "claude-x")
    assert run_eval.usage_from_stderr(usage) == {
        "input_tokens": 7,
        "output_tokens": 0,
        "model": "claude-x",
    }


@pytest.mark.parametrize(
    "stderr",
    [
        "",
        "logcat-digest: API error: overloaded\n",
        # argparse's usage line on exit 2 also starts with "usage:"
        "usage: logcat-digest [-h] [--json] log\nlogcat-digest: error: bad option\n",
    ],
    ids=["empty", "api-error", "argparse-usage"],
)
def test_usage_from_stderr_without_usage_line_is_none(stderr):
    assert run_eval.usage_from_stderr(stderr) is None


# --- write_results ---


def two_results():
    """A good case 1 result (one soft check fails) and a case that could not run."""
    good = run_eval.run_case(real_case(CASE_1_NAME), fake_run())
    error = run_eval.CaseResult(
        "broken", [], error="exit code 1: API error", stderr="logcat-digest: API error\n"
    )
    return good, error


def test_write_results_saves_every_case(tmp_path):
    good, error = two_results()
    path = tmp_path / "2026-12-29.json"
    run_eval.write_results([good, error], path)
    data = read_json(path)

    assert list(data) == ["date", "passed", "cases"]
    datetime.fromisoformat(data["date"])  # raises if it is not an ISO date and time
    assert data["passed"] is False
    assert [case["name"] for case in data["cases"]] == [CASE_1_NAME, "broken"]

    saved = data["cases"][0]
    assert saved["passed"] is True
    assert saved["error"] == ""
    assert saved["usage"] == {"input_tokens": 17532, "output_tokens": 3016, "model": "claude-x"}
    assert saved["checks"] == [asdict(check) for check in good.checks]
    assert saved["digest"] == RUN_2026_12_26
    assert saved["stderr"] == USAGE_STDERR.splitlines()

    assert data["cases"][1] == {
        "name": "broken",
        "passed": False,
        "error": "exit code 1: API error",
        "usage": None,
        "checks": [],
        "digest": None,
        "stderr": ["logcat-digest: API error"],
    }


def test_write_results_passed_when_every_case_passed(tmp_path):
    good, _ = two_results()
    run_eval.write_results([good], tmp_path / "r.json")
    assert read_json(tmp_path / "r.json")["passed"] is True


def test_write_results_keeps_non_ascii_text_and_ends_with_a_newline(tmp_path):
    result = run_eval.CaseResult(
        "c", [Check("must_find: x", passed=False, hard=True, detail="crash → restart, café")]
    )
    run_eval.write_results([result], tmp_path / "r.json")
    text = (tmp_path / "r.json").read_text(encoding="utf-8")
    assert "crash → restart, café" in text
    assert text.endswith("}\n")


def test_write_results_creates_the_folder(tmp_path):
    path = tmp_path / "results" / "new" / "r.json"
    run_eval.write_results([], path)
    assert path.is_file()


def test_write_results_never_overwrites(tmp_path):
    good, error = two_results()
    path = tmp_path / "r.json"
    run_eval.write_results([good], path)
    before = path.read_text(encoding="utf-8")
    with pytest.raises(FileExistsError):
        run_eval.write_results([error], path)
    assert path.read_text(encoding="utf-8") == before


# --- results_path ---


def test_results_path_numbers_a_second_run_on_the_same_day(tmp_path):
    day = date(2026, 12, 29)
    assert run_eval.results_path(tmp_path, day) == tmp_path / "2026-12-29.json"
    (tmp_path / "2026-12-29.json").touch()
    assert run_eval.results_path(tmp_path, day) == tmp_path / "2026-12-29-2.json"
    (tmp_path / "2026-12-29-2.json").touch()
    assert run_eval.results_path(tmp_path, day) == tmp_path / "2026-12-29-3.json"


def test_results_path_in_a_missing_folder(tmp_path):
    day = date(2026, 12, 29)
    assert run_eval.results_path(tmp_path / "no", day) == tmp_path / "no" / "2026-12-29.json"


# --- main ---


@pytest.fixture
def dirs(tmp_path):
    """tmp_path/cases with a copy of case 1 (passes with the 2026-12-26 run), tmp_path/results."""
    cases_dir = tmp_path / "cases"
    make_case(cases_dir, "case_1", CASE_1)
    return cases_dir, tmp_path / "results"


def result_files(results_dir):
    """The results file names; the first run of a day has no number, so it is never sorted."""
    return [path.name for path in results_dir.glob("*.json")] if results_dir.exists() else []


def only_result(results_dir):
    files = result_files(results_dir)
    assert len(files) == 1
    return read_json(results_dir / files[0])


def test_main_returns_0_when_every_case_passes(dirs, capsys):
    cases_dir, results_dir = dirs
    assert run_eval.main([], fake_run(), cases_dir, results_dir) == 0

    [name] = result_files(results_dir)
    assert RESULT_FILE.fullmatch(name)
    data = read_json(results_dir / name)
    assert data["passed"] is True
    assert [case["name"] for case in data["cases"]] == ["case_1"]

    out, err = capsys.readouterr()
    assert out.startswith("PASS  case_1\n")
    assert "running case_1 ..." in err
    assert f"results: {results_dir / name}" in err
    assert "1 of 1 cases passed" in err


def test_main_returns_1_when_a_case_fails(dirs, capsys):
    cases_dir, results_dir = dirs
    make_case(cases_dir, "case_2", CASE_2)
    calls = []
    assert run_eval.main([], fake_run(calls=calls), cases_dir, results_dir) == 1
    assert [log.name for log, _ in calls] == ["case_1.txt", "case_2.txt"]
    out, err = capsys.readouterr()
    assert "PASS  case_1\n" in out
    assert "FAIL  case_2\n" in out
    assert "1 of 2 cases passed" in err
    assert only_result(results_dir)["passed"] is False


def test_main_returns_1_and_still_saves_when_a_case_cannot_run(dirs, capsys):
    cases_dir, results_dir = dirs
    run = fake_run("", "logcat-digest: API error: overloaded\n", exit_code=1)
    assert run_eval.main([], run, cases_dir, results_dir) == 1
    saved = only_result(results_dir)["cases"][0]
    assert saved["error"] == "exit code 1: logcat-digest: API error: overloaded"
    assert "ERROR case_1\n" in capsys.readouterr().out


def test_main_soft_failures_do_not_change_the_exit_code(dirs):
    # The 2026-12-26 run fails case 1's should_not_find (soft) and still passes.
    cases_dir, results_dir = dirs
    assert run_eval.main([], fake_run(), cases_dir, results_dir) == 0
    checks = only_result(results_dir)["cases"][0]["checks"]
    assert any(not check["passed"] and not check["hard"] for check in checks)


def test_main_returns_2_on_a_setup_error_before_any_run(tmp_path, capsys):
    results_dir = tmp_path / "results"
    assert run_eval.main([], never_run, tmp_path / "empty", results_dir) == 2
    assert "evals: no cases" in capsys.readouterr().err
    assert result_files(results_dir) == []


def test_main_returns_2_on_a_bad_case_file_before_any_run(dirs, capsys):
    cases_dir, results_dir = dirs
    make_case(cases_dir, "case_2", case_1_with(args=["--show-redacted"]))
    assert run_eval.main([], never_run, cases_dir, results_dir) == 2
    assert "args: not allowed: --show-redacted" in capsys.readouterr().err
    assert result_files(results_dir) == []


def test_main_check_lists_the_cases_without_running_them(dirs, capsys):
    cases_dir, results_dir = dirs
    make_case(cases_dir, "case_2", CASE_2)
    assert run_eval.main(["--check"], never_run, cases_dir, results_dir) == 0
    assert capsys.readouterr().out == "case_1  (no args)\ncase_2  --level E\n"
    assert result_files(results_dir) == []


def test_main_check_with_a_name_lists_only_that_case(dirs, capsys):
    cases_dir, results_dir = dirs
    make_case(cases_dir, "case_2", CASE_2)
    assert run_eval.main(["--check", "case_2"], never_run, cases_dir, results_dir) == 0
    assert capsys.readouterr().out == "case_2  --level E\n"


def test_main_runs_only_the_named_cases_in_sorted_order(dirs):
    cases_dir, results_dir = dirs
    make_case(cases_dir, "case_2", CASE_2)
    make_case(cases_dir, "case_3", CASE_1)
    calls = []
    run_eval.main(["case_3", "case_1"], fake_run(calls=calls), cases_dir, results_dir)
    assert [log.name for log, _ in calls] == ["case_1.txt", "case_3.txt"]


def test_main_returns_2_on_unknown_case_names(dirs, capsys):
    cases_dir, results_dir = dirs
    assert run_eval.main(["nope", "case_1", "typo"], never_run, cases_dir, results_dir) == 2
    assert "evals: unknown case(s): nope, typo" in capsys.readouterr().err
    assert result_files(results_dir) == []


def test_main_rejects_an_unknown_option(dirs):
    cases_dir, results_dir = dirs
    with pytest.raises(SystemExit) as exc:
        run_eval.main(["--chek"], never_run, cases_dir, results_dir)
    assert exc.value.code == 2


def test_main_second_run_on_the_same_day_keeps_the_first_file(dirs):
    cases_dir, results_dir = dirs
    run_eval.main([], fake_run(), cases_dir, results_dir)
    [first] = result_files(results_dir)
    run_eval.main([], fake_run("", "x\n", exit_code=1), cases_dir, results_dir)
    assert set(result_files(results_dir)) == {first, first.replace(".json", "-2.json")}
    assert read_json(results_dir / first)["passed"] is True  # unchanged
