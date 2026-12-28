"""Unit tests for evals/grade.py. No API: digests are hand-written dicts.

pytest finds evals/grade.py through `pythonpath = ["evals"]` in pyproject.toml.
"""

import copy
import json
from pathlib import Path

import pytest

import grade
from grade import Check
from logcat_digest import cli

CASES = Path(__file__).parents[1] / "evals" / "cases"

CASE_1 = CASES / "simulator_medium_phone_api_37.expected.json"
CASE_2 = CASES / "simulator_medium_phone_api_37_2_native_crash.expected.json"

# The digest of the real run on 2026-12-26 (simulator_medium_phone_api_37, default options),
# as --json would print it; descriptions and hypotheses shortened. It should pass every hard
# check of that case; the case's should_not_find (CPU lines of the ANR report as a separate
# issue) should flag issue 2.
RUN_2026_12_26 = {
    "version": 1,
    "summary": "The log captures an ANR in com.android.vending, triggered by a SIM_STATE_CHANGED "
    "broadcast that its receiver did not finish handling in time.",
    "issues": [
        {
            "severity": "critical",
            "kind": "anr",
            "component": "com.android.vending",
            "count": 1,
            "line_numbers": [479, 480, 481],
            "description": "ActivityManager reported an ANR in com.android.vending (PID 2233).",
        },
        {
            "severity": "major",
            "kind": "other",
            "component": "system (kernel CPU and memory pressure)",
            "count": 1,
            "line_numbers": [490, 499, 500],
            "description": "CPU pressure was high (some avg10 64%).",
        },
        {
            "severity": "major",
            "kind": "error",
            "component": "system_server",
            "count": 8,
            "line_numbers": [159, 222],
            "description": "system_server repeatedly failed to resolve resource IDs.",
        },
        {
            "severity": "minor",
            "kind": "error",
            "component": "ConsumerBase (launcher ImageReader)",
            "count": 4,
            "line_numbers": [6, 79, 181, 449],
            "description": "Launcher ImageReader consumers were abandoned repeatedly.",
        },
    ],
    "hypotheses": [
        {
            "statement": "The vending ANR likely stems from the heavy system CPU load.",
            "line_numbers": [3, 479, 490],
        },
        {
            "statement": "A slow GMS binder transaction suggests system-wide load.",
            "line_numbers": [297],
        },
    ],
}


def run(**changes):
    """A deep copy of RUN_2026_12_26 with top-level keys replaced, so tests never share state."""
    digest = copy.deepcopy(RUN_2026_12_26)
    digest.update(changes)
    return digest


def issue(lines, kind="error", severity="major", component="c", description="d"):
    return {
        "severity": severity,
        "kind": kind,
        "component": component,
        "count": 1,
        "line_numbers": lines,
        "description": description,
    }


def by_name(checks, prefix):
    """The one check whose name starts with prefix."""
    found = [c for c in checks if c.name.startswith(prefix)]
    assert len(found) == 1, [c.name for c in checks]
    return found[0]


def write(tmp_path, data):
    path = tmp_path / "case.expected.json"
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return path


# load_expected


@pytest.mark.parametrize("path", [CASE_1, CASE_2], ids=["case-1", "case-2"])
def test_load_expected_reads_the_case_files_unchanged(path):
    assert grade.load_expected(path) == json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("data", "message"),
    [
        pytest.param("{", "not valid JSON", id="broken-json"),
        pytest.param([], "expected a JSON object, got list", id="not-an-object"),
        pytest.param({}, "missing key 'args'", id="no-args"),
        pytest.param({"args": [], "must_finds": []}, "unknown key(s): must_finds", id="top-key"),
        pytest.param(
            {"args": [], "must_find": {"name": "x"}},
            "must_find: expected a list, got dict",
            id="list-not-list",
        ),
        pytest.param(
            {"args": [], "must_find": ["x"]},
            "must_find[0]: expected an object, got str",
            id="match-not-object",
        ),
        pytest.param(
            {"args": [], "must_find": [{"lines": [1]}]},
            "must_find[0]: unknown key(s): lines",
            id="match-key",
        ),
        pytest.param(
            {"args": [], "must_find": [{"in": "any"}]},
            'must_find[0]: "in" is allowed only in should_find',
            id="in-in-must-find",
        ),
        pytest.param(
            {"args": [], "first_issue": {"in": "any"}},
            'first_issue: "in" is allowed only in should_find',
            id="in-in-first-issue",
        ),
        pytest.param(
            {"args": [], "should_not_find": [{"in": "any"}]},
            'should_not_find[0]: "in" is allowed only in should_find',
            id="in-in-should-not-find",
        ),
        pytest.param(
            {"args": [], "should_find": [{"in": "summary"}]},
            'should_find[0]: "in" must be one of issues, hypotheses, any',
            id="in-bad-value",
        ),
        pytest.param(
            {"args": [], "should_find": [{"in": "hypotheses", "kinds": ["anr"]}]},
            'should_find[0]: "kinds" and "severity" do not apply to hypotheses',
            id="kinds-for-hypotheses",
        ),
        pytest.param(
            {"args": [], "must_find": [{"mentions": [""]}]},
            "must_find[0]: mentions must be a list of non-empty strings",
            id="empty-word",
        ),
        pytest.param(
            {"args": [], "must_find": [{"mentions": "cpu"}]},
            "must_find[0]: mentions must be a list of non-empty strings",
            id="mentions-not-list",
        ),
    ],
)
def test_load_expected_rejects_a_bad_file_and_names_the_problem(tmp_path, data, message):
    path = write(tmp_path, data)
    with pytest.raises(ValueError) as error:
        grade.load_expected(path)
    assert str(error.value).startswith(f"{path}: ")
    assert message in str(error.value)


def test_load_expected_accepts_in_any_with_kinds(tmp_path):
    # With "any" the match can still fit an issue, so kinds is allowed.
    data = {"args": [], "should_find": [{"in": "any", "kinds": ["anr"]}]}
    assert grade.load_expected(write(tmp_path, data)) == data


def test_load_expected_names_a_missing_file(tmp_path):
    path = tmp_path / "missing.json"
    with pytest.raises(ValueError, match="cannot read"):
        grade.load_expected(path)


# mentions_any / issue_matches / hypothesis_matches / find


@pytest.mark.parametrize(
    ("text", "words", "expected"),
    [
        pytest.param("ANR in com.android.VENDING", ["vending"], True, id="ignores-case"),
        pytest.param("abc", ["x", "b"], True, id="any-word"),
        pytest.param("abc", [], False, id="no-words"),
        pytest.param("", ["a"], False, id="empty-text"),
        pytest.param("Straße", ["STRASSE"], True, id="casefold"),
    ],
)
def test_mentions_any(text, words, expected):
    assert grade.mentions_any(text, words) is expected


ANR = issue(
    [479, 490],
    kind="anr",
    severity="critical",
    component="ActivityManager",
    description="ANR in com.android.vending",
)


@pytest.mark.parametrize(
    ("want", "expected"),
    [
        pytest.param({}, True, id="empty-matches-anything"),
        pytest.param({"kinds": ["anr", "crash"]}, True, id="kinds-fit"),
        pytest.param({"kinds": ["crash"]}, False, id="kinds-miss"),
        pytest.param({"kinds": []}, False, id="kinds-empty"),
        pytest.param({"severity": "critical"}, True, id="severity-fit"),
        pytest.param({"severity": "major"}, False, id="severity-miss"),
        pytest.param({"mentions": ["VENDING"]}, True, id="mentions-description"),
        pytest.param({"mentions": ["activitymanager"]}, True, id="mentions-component"),
        pytest.param({"mentions": ["nfc"]}, False, id="mentions-miss"),
        # The space between component and description: no match across the join.
        pytest.param({"mentions": ["managerANR"]}, False, id="mentions-not-across-join"),
        pytest.param({"lines_any": [481, 490]}, True, id="lines-fit"),
        pytest.param({"lines_any": [481]}, False, id="lines-miss"),
        pytest.param({"lines_any": []}, False, id="lines-empty"),
        pytest.param({"name": "x", "in": "any"}, True, id="name-and-in-ignored"),
        pytest.param(
            {"kinds": ["anr"], "severity": "critical", "lines_any": [479]}, True, id="all-fit"
        ),
        pytest.param(
            {"kinds": ["anr"], "severity": "major", "lines_any": [479]}, False, id="one-misses"
        ),
    ],
)
def test_issue_matches(want, expected):
    assert grade.issue_matches(ANR, want) is expected


CPU = {"statement": "High CPU from Vending may have caused the ANR", "line_numbers": [490, 499]}
GUESS = {"statement": "A guess", "line_numbers": []}


@pytest.mark.parametrize(
    ("hypothesis", "want", "expected"),
    [
        pytest.param(CPU, {}, True, id="empty-matches-anything"),
        pytest.param(CPU, {"mentions": ["cpu"]}, True, id="mentions-fit"),
        pytest.param(CPU, {"mentions": ["nfc"]}, False, id="mentions-miss"),
        pytest.param(CPU, {"lines_any": [499, 507]}, True, id="lines-fit"),
        pytest.param(CPU, {"lines_any": [507]}, False, id="lines-miss"),
        pytest.param(CPU, {"kinds": ["anr"]}, False, id="kinds-never"),
        pytest.param(CPU, {"severity": "critical"}, False, id="severity-never"),
        pytest.param(GUESS, {"lines_any": [490]}, False, id="no-evidence-lines"),
        pytest.param(GUESS, {"mentions": ["guess"]}, True, id="no-evidence-mentions"),
    ],
)
def test_hypothesis_matches(hypothesis, want, expected):
    assert grade.hypothesis_matches(hypothesis, want) is expected


FIND_DIGEST = {"summary": "s", "issues": [ANR], "hypotheses": [CPU]}


@pytest.mark.parametrize(
    ("want", "expected"),
    [
        pytest.param({"mentions": ["vending"]}, True, id="issues-by-default"),
        pytest.param({"mentions": ["cpu"]}, False, id="not-hypotheses-by-default"),
        pytest.param({"in": "issues", "mentions": ["cpu"]}, False, id="issues"),
        pytest.param({"in": "hypotheses", "mentions": ["cpu"]}, True, id="hypotheses"),
        pytest.param({"in": "hypotheses", "mentions": ["anr in"]}, False, id="not-issues"),
        pytest.param({"in": "any", "mentions": ["cpu"]}, True, id="any-hypothesis"),
        pytest.param({"in": "any", "kinds": ["anr"]}, True, id="any-issue"),
        pytest.param({"in": "any", "mentions": ["nfc"]}, False, id="any-miss"),
    ],
)
def test_find(want, expected):
    assert grade.find(FIND_DIGEST, want) is expected


def test_find_in_an_empty_digest_matches_nothing():
    assert grade.find({"summary": "", "issues": [], "hypotheses": []}, {"in": "any"}) is False


# soft_checks


@pytest.mark.parametrize(
    ("lines", "passed", "detail"),
    [
        pytest.param([[479, 480, 481], [490, 499, 500]], True, "", id="no-overlap"),
        pytest.param([[479, 480], [480, 490]], False, "issue 2 repeats line(s) 480", id="one"),
        pytest.param([[1, 2], [3], [2, 1, 9]], False, "issue 3 repeats line(s) 1, 2", id="sorted"),
        pytest.param([[], []], True, "", id="no-evidence"),
        pytest.param([], True, "", id="no-issues"),
    ],
)
def test_soft_checks_duplicate_evidence(lines, passed, detail):
    digest = run(issues=[issue(n) for n in lines])
    check = by_name(grade.soft_checks(digest), "duplicate evidence")
    assert (check.passed, check.detail, check.hard) == (passed, detail, False)


def test_soft_checks_duplicate_evidence_misses_a_repeated_block():
    # The known limit: issue 2 of the 2026-12-26 run restates the ANR report with other lines.
    assert by_name(grade.soft_checks(RUN_2026_12_26), "duplicate evidence").passed


@pytest.mark.parametrize(
    ("kinds", "passed", "detail"),
    [
        pytest.param([("anr", "critical"), ("other", "major")], True, "", id="right"),
        pytest.param([("crash", "major")], False, "issue 1: crash is major", id="crash"),
        pytest.param(
            [("error", "critical"), ("anr", "minor"), ("crash", "major")],
            False,
            "issue 2: anr is minor; issue 3: crash is major",
            id="two",
        ),
        # Only one direction: an error may be critical (lost data, a HAL crash as "other").
        pytest.param([("error", "critical")], True, "", id="critical-error"),
        pytest.param([], True, "", id="no-issues"),
    ],
)
def test_soft_checks_severity_per_kind(kinds, passed, detail):
    digest = run(issues=[issue([n], kind=k, severity=s) for n, (k, s) in enumerate(kinds)])
    check = by_name(grade.soft_checks(digest), "severity per kind")
    assert (check.passed, check.detail, check.hard) == (passed, detail, False)


# grade / passed


def test_grade_of_the_2026_12_26_run_against_case_1():
    checks = grade.grade(RUN_2026_12_26, grade.load_expected(CASE_1), "")
    assert [(c.name.split(":")[0], c.hard, c.passed) for c in checks] == [
        ("max_issues", True, True),
        ("summary_mentions", True, True),
        ("first_issue", True, True),
        ("must_find", True, True),
        ("must_not_find", True, True),
        ("cited lines were sent", True, True),
        ("should_find", False, True),
        ("should_not_find", False, False),
        ("duplicate evidence", False, True),
        ("severity per kind", False, True),
    ]
    # The failed should_not_find is the known gap (issue 2); it is soft, so the run passes.
    assert by_name(checks, "should_not_find").detail == "matched by issue(s) 2"
    assert all(c.detail == "" for c in checks if c.passed)
    assert grade.passed(checks)


def test_grade_without_the_anr_fails_first_issue_and_must_find():
    checks = grade.grade(run(issues=RUN_2026_12_26["issues"][1:]), grade.load_expected(CASE_1), "")
    assert by_name(checks, "first_issue").detail == (
        "first issue is other/major in system (kernel CPU and memory pressure)"
    )
    assert by_name(checks, "must_find").detail == "no issue matches"
    assert not grade.passed(checks)


def test_grade_of_an_anr_citing_the_wrong_lines_fails_must_find():
    digest = run()
    digest["issues"][0]["line_numbers"] = [490]
    checks = grade.grade(digest, grade.load_expected(CASE_1), "")
    assert (by_name(checks, "must_find").passed, by_name(checks, "must_find").detail) == (
        False,
        "no issue matches",
    )
    # first_issue has no lines_any in case 1: kind, severity and "vending" still fit.
    assert by_name(checks, "first_issue").passed
    assert not grade.passed(checks)


def test_grade_of_exactly_max_issues_passes():
    digest = run(issues=RUN_2026_12_26["issues"] + [issue([600 + n]) for n in range(4)])
    assert by_name(grade.grade(digest, grade.load_expected(CASE_1), ""), "max_issues").passed


def test_grade_of_too_many_issues_fails_max_issues():
    digest = run(issues=RUN_2026_12_26["issues"] + [issue([600 + n]) for n in range(5)])
    check = by_name(grade.grade(digest, grade.load_expected(CASE_1), ""), "max_issues")
    assert (check.passed, check.detail) == (False, "9 issues, at most 8")


def test_grade_of_a_crash_issue_fails_must_not_find():
    digest = run()
    digest["issues"][2]["kind"] = "crash"
    digest["issues"][3]["kind"] = "crash"
    check = by_name(grade.grade(digest, grade.load_expected(CASE_1), ""), "must_not_find")
    assert (check.passed, check.detail) == (False, "matched by issue(s) 3, 4")


def test_grade_of_a_summary_without_the_words_fails_summary_mentions():
    expected = {"args": [], "summary_mentions": ["nfc", "sensors"]}
    check = by_name(grade.grade(RUN_2026_12_26, expected, ""), "summary_mentions")
    assert (check.passed, check.detail) == (False, "the summary mentions none of: nfc, sensors")


@pytest.mark.parametrize(
    ("stderr", "passed", "detail"),
    [
        pytest.param("usage\n", True, "", id="clean"),
        pytest.param("", True, "", id="empty"),
        pytest.param(
            f"usage\n{cli.UNSENT_WARNING}: 512\n",
            False,
            "cites line(s) that were not sent: 512",
            id="warning",
        ),
        pytest.param(
            f"{cli.UNSENT_WARNING}: 512, 530",
            False,
            "cites line(s) that were not sent: 512, 530",
            id="no-final-newline",
        ),
        pytest.param(f"note: {cli.UNSENT_WARNING}: 1", True, "", id="not-the-cli-line"),
    ],
)
def test_grade_checks_the_unsent_lines_warning(stderr, passed, detail):
    checks = grade.grade(RUN_2026_12_26, {"args": []}, stderr)
    check = by_name(checks, "cited lines were sent")
    assert (check.passed, check.detail, check.hard) == (passed, detail, True)
    assert grade.passed(checks) is passed


def test_grade_uses_the_cli_warning_text():
    # One source: a reworded warning in cli.py cannot make the check always pass.
    assert grade.UNSENT_WARNING is cli.UNSENT_WARNING


def test_grade_of_an_empty_digest_fails_cleanly():
    checks = grade.grade(run(issues=[], hypotheses=[]), grade.load_expected(CASE_1), "")
    assert by_name(checks, "first_issue").detail == "no issues"
    assert by_name(checks, "must_find").detail == "no issue matches"
    assert by_name(checks, "must_not_find").passed
    assert by_name(checks, "should_find").detail == "nothing matches in hypotheses"
    assert not grade.passed(checks)


def test_grade_with_only_args_has_only_the_checks_made_on_every_run():
    checks = grade.grade(RUN_2026_12_26, {"args": []}, "")
    assert [c.name for c in checks] == [
        "cited lines were sent",
        "duplicate evidence",
        "severity per kind",
    ]


def test_grade_names_a_match_without_a_name_by_its_place():
    expected = {
        "args": [],
        "first_issue": {"kinds": ["anr"]},
        "must_find": [{"kinds": ["anr"]}],
        "should_find": [{"kinds": ["crash"]}, {"in": "any", "mentions": ["cpu"]}],
    }
    names = [c.name for c in grade.grade(RUN_2026_12_26, expected, "")]
    assert names[:4] == ["first_issue", "must_find[0]", "cited lines were sent", "should_find[0]"]
    assert names[4] == "should_find[1]"


def test_grade_of_case_2_against_the_case_1_run_fails():
    # The grader tells the two cases apart.
    checks = grade.grade(RUN_2026_12_26, grade.load_expected(CASE_2), "")
    assert by_name(checks, "must_not_find").detail == "matched by issue(s) 1"
    assert [c.passed for c in checks if c.name.startswith("must_find")] == [False, False]
    assert by_name(checks, "should_find").detail == "nothing matches in issues or hypotheses"
    assert not grade.passed(checks)


@pytest.mark.parametrize(
    ("checks", "expected"),
    [
        pytest.param([], True, id="none"),
        pytest.param([Check("s", False, hard=False)], True, id="soft-failed"),
        pytest.param(
            [Check("h", True, hard=True), Check("s", False, hard=False)], True, id="mixed"
        ),
        pytest.param([Check("h", True, hard=True), Check("h", False, hard=True)], False, id="hard"),
    ],
)
def test_passed_looks_only_at_hard_checks(checks, expected):
    assert grade.passed(checks) is expected
