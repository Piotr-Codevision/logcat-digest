"""Run every eval case against the real API, grade it and save the result. Costs money.

For each cases/<name>.expected.json (with its log cases/<name>.txt) the runner:

1. runs the real CLI in a subprocess: `python -m logcat_digest <log> --json <case args>`;
2. reads stdout as the digest (JSON) and keeps stderr (usage line, warnings);
3. grades both with grade.grade() and prints one block per case;
4. writes everything to results/<date>.json, so runs can be compared over time.

Exit codes: 0 every case passed, 1 a case failed or could not run, 2 usage or setup error.

Never run by tests or CI: unit tests pass a fake `run` function (see run_case). `make eval` runs
it by hand; `--check` reads the cases only, with no API call.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import asdict, dataclass
from datetime import date, datetime
from pathlib import Path

import grade

EVALS = Path(__file__).parent
CASES = EVALS / "cases"
RESULTS = EVALS / "results"

# The CLI's stderr goes into the results file, so it must never hold original values: no
# --show-redacted. --json is added by the runner; --dry-run sends nothing and prints no digest.
FORBIDDEN_ARGS = frozenset({"--show-redacted", "--json", "--dry-run"})

# One API call; the CLI has its own client timeout, this is only a guard against a hang.
TIMEOUT_SECONDS = 300

# cli.format_usage's line: three groups, the input tokens, the output tokens and the model.
USAGE_LINE = re.compile(r"^usage:\s+([\d,]+) in, ([\d,]+) out \(model (\S+)\)$", re.MULTILINE)


@dataclass(frozen=True)
class Case:
    name: str  # e.g. "simulator_medium_phone_api_37"
    log: Path  # cases/<name>.txt
    expected: dict  # grade.load_expected(cases/<name>.expected.json)


@dataclass(frozen=True)
class CliRun:
    exit_code: int
    stdout: str
    stderr: str


@dataclass(frozen=True)
class CaseResult:
    name: str
    checks: list[grade.Check]  # empty when the case could not run
    error: str = ""  # why the case could not run, e.g. "exit code 1: API error: ..."
    stderr: str = ""  # the CLI's stderr, kept for the results file (usage, warnings)
    digest: dict | None = None  # the parsed stdout, kept for the results file

    @property
    def passed(self) -> bool:
        return not self.error and grade.passed(self.checks)


def find_cases(cases_dir: Path = CASES) -> list[Case]:
    """Every <name>.expected.json with its <name>.txt, sorted by name.

    A setup problem is a ValueError naming the file, so main() reports it and exits 2 before
    anything is sent.
    """
    expected_paths = sorted(cases_dir.glob("*.expected.json"))
    if not expected_paths:  # an empty run is a setup mistake, not a pass
        raise ValueError(f"no cases (*.expected.json) in {cases_dir}")
    cases: list[Case] = []
    for path in expected_paths:
        name = path.name.removesuffix(".expected.json")  # Path.stem would drop ".json" only
        if not name:  # a file called just ".expected.json"
            raise ValueError(f"{path}: empty case name")
        # Only expected files are listed, so a .txt without one (not graded yet) is skipped.
        log_path = cases_dir / f"{name}.txt"
        if not log_path.is_file():  # a Path is always truthy; is_file() also rejects a folder
            raise ValueError(f"{path}: log {log_path.name} is missing")
        # Raises ValueError naming the file for a bad file, including a missing "args".
        expected = grade.load_expected(path)
        args = expected["args"]  # [] is valid: the case runs with the defaults
        if not isinstance(args, list) or not all(isinstance(arg, str) for arg in args):
            raise ValueError(f"{path}: args: must be a list of strings")
        forbidden = sorted(FORBIDDEN_ARGS.intersection(args))
        if forbidden:
            raise ValueError(f"{path}: args: not allowed: {', '.join(forbidden)}")
        cases.append(Case(name, log_path, expected))
    return cases


def run_cli(log: Path, args: list[str]) -> CliRun:
    """Run the real CLI on one log with --json; the only function here that calls the API."""
    # sys.executable: the venv Python running this script, so the same installed package.
    # The environment is inherited, so ANTHROPIC_API_KEY reaches the CLI; never print it.
    result = subprocess.run(
        [sys.executable, "-m", "logcat_digest", str(log), "--json", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",  # a bad byte must not end a paid run; parsing and grading report it
        timeout=TIMEOUT_SECONDS,  # subprocess.TimeoutExpired is handled by run_case
        check=False,  # a non-zero exit is a result to report, not an exception
    )
    return CliRun(result.returncode, result.stdout, result.stderr)


def run_case(case: Case, run=run_cli) -> CaseResult:
    """Run and grade one case. A case that cannot run is a CaseResult with error, not a crash.

    `run` is run_cli by default; tests pass a fake with the same signature, so no API is called.
    """
    try:
        cli: CliRun = run(case.log, case.expected["args"])
    except subprocess.TimeoutExpired:  # the child is killed; nothing to keep
        return CaseResult(case.name, [], error=f"timeout after {TIMEOUT_SECONDS} s")
    # The whole stderr is kept on every result: it explains a failure better than one line,
    # and it holds no original values (--show-redacted is forbidden).
    if cli.exit_code != 0:  # 1 API or runtime error, 2 bad args in the case, 3 over budget
        lines = cli.stderr.strip().splitlines()
        last = lines[-1] if lines else "no stderr"
        return CaseResult(
            case.name, [], error=f"exit code {cli.exit_code}: {last}", stderr=cli.stderr
        )
    try:
        digest = json.loads(cli.stdout)
    except json.JSONDecodeError:
        return CaseResult(case.name, [], error="stdout is not JSON", stderr=cli.stderr)
    if not isinstance(digest, dict):  # e.g. [] or null would crash grade()
        return CaseResult(case.name, [], error="stdout is not a JSON object", stderr=cli.stderr)
    checks = grade.grade(digest, case.expected, cli.stderr)
    return CaseResult(case.name, checks, stderr=cli.stderr, digest=digest)


def format_result(result: CaseResult) -> str:
    """The block printed for one case, e.g.

        PASS  simulator_medium_phone_api_37
          ok    max_issues
          FAIL  must_find: ANR in com.android.vending  (no issue matches)
          soft  should_not_find: ...  (matched by issue(s) 2)

    Ends with "\\n".
    """
    # The name starts in column 6 on every first line: "PASS  ", "FAIL  ", "ERROR ".
    if result.error:  # a case that could not run has no checks
        return f"ERROR {result.name}\n  {result.error}\n"
    lines = [f"{'PASS' if result.passed else 'FAIL'}  {result.name}"]
    for check in result.checks:
        # A failed soft check is "soft", so it never looks like a failed run.
        state = "ok" if check.passed else "FAIL" if check.hard else "soft"
        detail = f"  ({check.detail})" if check.detail else ""
        lines.append(f"  {state:<5} {check.name}{detail}")
    return "\n".join(lines) + "\n"


def usage_from_stderr(stderr: str) -> dict | None:
    """The CLI's usage line as {"input_tokens": ..., "output_tokens": ..., "model": ...}.

    For the results file: what a run cost, and which model gave the digest. None if missing.
    """
    # The line comes from cli.format_usage, e.g.
    #     usage:    17,532 in, 3,016 out (model claude-haiku-5-5)
    # Matching the numbers too matters: argparse's own "usage: logcat-digest [-h] ..." line
    # (exit 2) also starts with "usage:". re.MULTILINE makes ^ and $ match at every line.
    match = USAGE_LINE.search(stderr)
    if match is None:
        return None
    input_tokens, output_tokens, model = match.groups()
    return {
        "input_tokens": int(input_tokens.replace(",", "")),  # int("17,532") is a ValueError
        "output_tokens": int(output_tokens.replace(",", "")),
        "model": model,
    }


def write_results(results: list[CaseResult], path: Path) -> None:
    """Save one run: {"date": ..., "passed": ..., "cases": [...]} as indented UTF-8 JSON."""
    # Everything needed to judge the run later without paying for it again.
    cases = [
        {
            "name": result.name,
            "passed": result.passed,
            "error": result.error,
            "usage": usage_from_stderr(result.stderr),
            "checks": [asdict(check) for check in result.checks],  # json cannot write a Check
            "digest": result.digest,
            "stderr": result.stderr.splitlines(),  # one line per row: easier to read
        }
        for result in results
    ]
    data = {
        "date": datetime.now().isoformat(timespec="seconds"),  # "2026-12-29T14:05:12"
        "passed": all(result.passed for result in results),
        "cases": cases,
    }
    # Built before the file is opened, so a failure leaves no empty file blocking the name.
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    # "x" fails if the file exists: an earlier paid run is never replaced (main picks a free
    # name with results_path; this is the safety net).
    with path.open("x", encoding="utf-8") as f:
        f.write(text)


def results_path(results_dir: Path, day: date) -> Path:
    """results_dir/<day>.json, or <day>-2.json, -3 ... if that is taken."""
    path = results_dir / f"{day.isoformat()}.json"
    n = 2
    while path.exists():
        path = results_dir / f"{day.isoformat()}-{n}.json"
        n += 1
    return path


def main(
    argv: list[str] | None = None, run=run_cli, cases_dir: Path = CASES, results_dir: Path = RESULTS
) -> int:
    """Parse the options, run the cases, print and save the result; returns the exit code.

    run, cases_dir and results_dir are for tests: a fake run and tmp_path folders.
    """
    parser = argparse.ArgumentParser(
        prog="run_eval.py",
        description="Run the eval cases against the real API (costs money) and grade them.",
    )
    parser.add_argument(
        "cases", nargs="*", metavar="CASE", help="run only these cases (default: all)"
    )
    parser.add_argument(
        "--check", action="store_true", help="list the cases and their args; no API call"
    )
    options = parser.parse_args(argv)  # argv None: argparse reads sys.argv[1:]

    # Every setup problem stops here, before anything is sent.
    try:
        cases = find_cases(cases_dir)
    except ValueError as e:
        print(f"evals: {e}", file=sys.stderr)
        return 2

    if options.cases:  # a typo must stop the run, not turn it into an empty "pass"
        known = {case.name for case in cases}
        unknown = [name for name in options.cases if name not in known]
        if unknown:
            print(f"evals: unknown case(s): {', '.join(unknown)}", file=sys.stderr)
            return 2
        cases = [case for case in cases if case.name in options.cases]  # keeps sorted order

    if options.check:  # returns before any run: no API call
        for case in cases:
            print(f"{case.name}  {' '.join(case.expected['args']) or '(no args)'}")
        return 0

    results = []
    for case in cases:
        # Progress on stderr, result blocks on stdout; flush=True shows each one at once,
        # even through a pipe (make eval | tee run.txt).
        print(f"running {case.name} ...", file=sys.stderr, flush=True)
        result = run_case(case, run)
        print(format_result(result), end="", flush=True)
        results.append(result)

    path = results_path(results_dir, date.today())
    write_results(results, path)
    passed = sum(result.passed for result in results)  # True counts as 1
    print(f"results: {path}", file=sys.stderr)
    print(f"{passed} of {len(results)} cases passed", file=sys.stderr)
    # A case that could not run counts as failed; failed soft checks do not.
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
