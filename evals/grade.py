"""Grade a digest against a case's expected findings, by code only (no model-based grading).

The input is the digest as `logcat-digest --json` prints it (a dict, see schema.digest_to_dict)
and the stderr of the same run (for the "lines that were not sent" warning). Wording is never
compared: only kind, severity, cited lines and a few words in the component, description,
statement or summary.

Hard checks decide PASS or FAIL. Soft checks are only reported: they measure the known quality
gaps (DESIGN.md, milestone 7) without failing a run.

Format of cases/<name>.expected.json (every key except "args" is optional):

    notes            list of str, the evidence for people; ignored by the grader
    args             list of str, extra CLI options for this case, e.g. ["--level", "E"]
    max_issues       int, at most this many issues (hard)
    summary_mentions list of str, the summary contains at least one of them (hard)
    first_issue      a match: the first issue matches it (hard)
    must_find        list of matches: each one matches at least one issue (hard)
    must_not_find    list of matches: none matches any issue (hard)
    should_find      list of matches: each one matches (soft); "in" picks where to look
    should_not_find  list of matches: none matches any issue (soft), e.g. a known gap of one case

A match (every key optional; a missing key matches anything):

    name       str, shown in the result
    kinds      list of str, the issue's kind is one of them (issues only)
    severity   str, the issue's severity is this one (issues only)
    mentions   list of str, at least one is found, ignoring case, in the component and
               description (issue) or in the statement (hypothesis)
    lines_any  list of int, at least one of them is in the cited line_numbers
    in         "issues" (default), "hypotheses" or "any"; only in should_find
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

# The start of the stderr line the CLI prints for cited lines that were not sent; its absence
# is a hard check. Imported, not copied, so a reworded message cannot make the check always pass.
from logcat_digest.cli import UNSENT_WARNING

# Top-level keys of an expected file, and keys of a match. Anything else is a typo: fail early.
EXPECTED_KEYS = frozenset(
    {
        "notes",
        "args",
        "max_issues",
        "summary_mentions",
        "first_issue",
        "must_find",
        "must_not_find",
        "should_find",
        "should_not_find",
    }
)

# Top-level keys whose value is a list of matches (first_issue is a single match).
MATCH_LISTS = frozenset({"must_find", "must_not_find", "should_find", "should_not_find"})

MATCH_KEYS = frozenset({"name", "kinds", "severity", "mentions", "lines_any", "in"})
WHERE = ("issues", "hypotheses", "any")
CRITICAL_KINDS = ("crash", "anr")  # the prompt makes these critical


@dataclass(frozen=True)
class Check:
    name: str  # e.g. "must_find: ANR in com.android.vending"
    passed: bool
    hard: bool  # False: soft, reported only
    detail: str = ""  # why it failed, e.g. "no issue cites any of 479, 480, 481"


def _check_match(path, where: str, match, allow_in: bool) -> None:
    """Fail with a ValueError if one match has a wrong type, an unknown key or a bad "in"."""
    if not isinstance(match, dict):
        raise ValueError(f"{path}: {where}: expected an object, got {type(match).__name__}")
    unknown = sorted(match.keys() - MATCH_KEYS)
    if unknown:
        raise ValueError(f"{path}: {where}: unknown key(s): {', '.join(unknown)}")
    # An empty or blank word is "in" every text: the check would always pass.
    words = match.get("mentions", [])
    if not isinstance(words, list) or not all(isinstance(w, str) and w.strip() for w in words):
        raise ValueError(f"{path}: {where}: mentions must be a list of non-empty strings")
    if "in" in match:
        if not allow_in:
            raise ValueError(f'{path}: {where}: "in" is allowed only in should_find')
        if match["in"] not in WHERE:
            raise ValueError(f'{path}: {where}: "in" must be one of {", ".join(WHERE)}')
        # It could never match (hypothesis_matches); with "any" it can still match an issue.
        if match["in"] == "hypotheses" and ("kinds" in match or "severity" in match):
            raise ValueError(f'{path}: {where}: "kinds" and "severity" do not apply to hypotheses')


def load_expected(path) -> dict:
    """Read and check an expected file and return it unchanged.

    An unknown key or a wrong type fails with the file and key named.
    """
    # Every problem is a ValueError with the file named, so run_eval.py catches one type.
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise ValueError(f"{path}: cannot read: {e}") from e
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"{path}: not valid JSON: {e}") from e
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a JSON object, got {type(data).__name__}")
    if "args" not in data:
        raise ValueError(f"{path}: missing key 'args' (use [] for the default options)")

    # A typo such as "must_finds" would silently skip a check: fail instead. Sorted, so the
    # message is the same on every run.
    unknown = sorted(data.keys() - EXPECTED_KEYS)
    if unknown:
        raise ValueError(f"{path}: unknown key(s): {', '.join(unknown)}")

    # Every match: only MATCH_KEYS; "in" only in should_find. Sorted, so the order is stable.
    if "first_issue" in data:
        _check_match(path, "first_issue", data["first_issue"], allow_in=False)
    for key in sorted(MATCH_LISTS & data.keys()):
        if not isinstance(data[key], list):
            raise ValueError(f"{path}: {key}: expected a list, got {type(data[key]).__name__}")
        for i, match in enumerate(data[key]):
            _check_match(path, f"{key}[{i}]", match, allow_in=(key == "should_find"))

    return data


def mentions_any(text: str, words: list[str]) -> bool:
    """True if any word is in text, ignoring case. An empty list matches nothing."""
    text = text.casefold()
    return any(word.casefold() in text for word in words)


def issue_matches(issue: dict, want: dict) -> bool:
    """True if the issue satisfies every key of the match that is present.

    A missing key matches anything; "name" and "in" are not about the issue and are ignored.
    """
    if "kinds" in want and issue["kind"] not in want["kinds"]:
        return False

    if "severity" in want and issue["severity"] != want["severity"]:
        return False

    # The space keeps a word from matching across the join, e.g. "Nfc" + "Service died".
    text = issue["component"] + " " + issue["description"]
    if "mentions" in want and not mentions_any(text, want["mentions"]):
        return False

    # The last check is the result: no "lines_any", or at least one of them is cited.
    return "lines_any" not in want or any(n in issue["line_numbers"] for n in want["lines_any"])


def hypothesis_matches(hypothesis: dict, want: dict) -> bool:
    """Like issue_matches, for a hypothesis: only "mentions" (statement) and "lines_any".

    A match with "kinds" or "severity" never matches a hypothesis: a hypothesis has neither.
    """
    if "kinds" in want or "severity" in want:
        return False

    if "mentions" in want and not mentions_any(hypothesis["statement"], want["mentions"]):
        return False

    cited = hypothesis["line_numbers"]  # may be empty: then "lines_any" never matches
    return "lines_any" not in want or any(n in cited for n in want["lines_any"])


def find(digest: dict, want: dict) -> bool:
    """True if any issue or hypothesis matches, as the match's "in" says (default: issues)."""
    where = want.get("in", "issues")  # "any": issues first, then hypotheses
    if where in ("issues", "any") and any(issue_matches(i, want) for i in digest["issues"]):
        return True
    return where in ("hypotheses", "any") and any(
        hypothesis_matches(h, want) for h in digest["hypotheses"]
    )


def soft_checks(digest: dict) -> list[Check]:
    """The known quality gaps, as checks that never fail a run: always the same two checks."""
    # Later, if cheap: count > len(line_numbers) * something? Only once the evals show a need.

    # Duplicate evidence: an issue that cites a line an earlier issue already cited. It misses an
    # issue that repeats a block with other lines (the 2026-12-26 run, issue 2): the digest does
    # not know the blocks, so that case is a should_not_find in the expected file.
    seen = set()
    dups = []
    for number, issue in enumerate(digest["issues"], start=1):
        shared = sorted(seen & set(issue["line_numbers"]))
        if shared:
            dups.append(f"issue {number} repeats line(s) {', '.join(map(str, shared))}")
        seen |= set(issue["line_numbers"])

    # Severity per kind: the prompt makes a crash or an ANR critical.
    wrong = []
    for number, issue in enumerate(digest["issues"], start=1):
        if issue["kind"] in CRITICAL_KINDS and issue["severity"] != "critical":
            wrong.append(f"issue {number}: {issue['kind']} is {issue['severity']}")

    return [
        Check("duplicate evidence", passed=not dups, hard=False, detail="; ".join(dups)),
        Check("severity per kind", passed=not wrong, hard=False, detail="; ".join(wrong)),
    ]


def _check_name(key: str, want: dict, i: int | None = None) -> str:
    """ "must_find: <name>", or without a name the place in the file, e.g. "must_find[0]"."""
    if "name" in want:
        return f"{key}: {want['name']}"
    return key if i is None else f"{key}[{i}]"


def _matching_issues(digest: dict, want: dict) -> list[int]:
    """The numbers (from 1, as in the report) of the issues the match fits.

    For must_not_find and should_not_find: they have no "in" (load_expected), so only issues.
    """
    return [n for n, issue in enumerate(digest["issues"], start=1) if issue_matches(issue, want)]


def grade(digest: dict, expected: dict, stderr: str) -> list[Check]:
    """All checks for one run, hard ones first, always in the same order.

    A key missing from the expected file adds no check (it is not a passed one).
    """
    checks: list[Check] = []

    if "max_issues" in expected:
        count = len(digest["issues"])
        limit = expected["max_issues"]
        ok = count <= limit
        detail = "" if ok else f"{count} issues, at most {limit}"
        checks.append(Check("max_issues", ok, hard=True, detail=detail))

    if "summary_mentions" in expected:
        words = expected["summary_mentions"]
        ok = mentions_any(digest["summary"], words)
        detail = "" if ok else f"the summary mentions none of: {', '.join(words)}"
        checks.append(Check("summary_mentions", ok, hard=True, detail=detail))

    if "first_issue" in expected:
        want = expected["first_issue"]
        name = _check_name("first_issue", want)
        # No issues is a failed check, not an error: the model found nothing.
        if not digest["issues"]:
            checks.append(Check(name, False, hard=True, detail="no issues"))
        else:
            first = digest["issues"][0]
            ok = issue_matches(first, want)
            detail = (
                ""
                if ok
                else f"first issue is {first['kind']}/{first['severity']} in {first['component']}"
            )
            checks.append(Check(name, ok, hard=True, detail=detail))

    for i, want in enumerate(expected.get("must_find", [])):
        ok = find(digest, want)
        detail = "" if ok else "no issue matches"
        checks.append(Check(_check_name("must_find", want, i), ok, hard=True, detail=detail))

    for i, want in enumerate(expected.get("must_not_find", [])):
        hits = _matching_issues(digest, want)
        ok = not hits
        detail = "" if ok else f"matched by issue(s) {', '.join(map(str, hits))}"
        checks.append(Check(_check_name("must_not_find", want, i), ok, hard=True, detail=detail))

    # Always checked: a cited line that was not sent is made-up evidence.
    unsent = [line for line in stderr.splitlines() if line.startswith(UNSENT_WARNING)]
    ok = not unsent
    detail = ""
    if not ok:
        numbers = unsent[0][len(UNSENT_WARNING) :].lstrip(": ")
        detail = f"cites line(s) that were not sent: {numbers}"
    checks.append(Check("cited lines were sent", ok, hard=True, detail=detail))

    # Soft from here on: reported, never deciding the result.
    for i, want in enumerate(expected.get("should_find", [])):
        ok = find(digest, want)
        where = want.get("in", "issues")
        where = "issues or hypotheses" if where == "any" else where
        detail = "" if ok else f"nothing matches in {where}"
        checks.append(Check(_check_name("should_find", want, i), ok, hard=False, detail=detail))

    for i, want in enumerate(expected.get("should_not_find", [])):
        hits = _matching_issues(digest, want)
        ok = not hits
        detail = "" if ok else f"matched by issue(s) {', '.join(map(str, hits))}"
        checks.append(Check(_check_name("should_not_find", want, i), ok, hard=False, detail=detail))

    checks.extend(soft_checks(digest))
    return checks


def passed(checks: list[Check]) -> bool:
    """True if every hard check passed; soft checks never decide. No hard checks: True."""
    return all(c.passed for c in checks if c.hard)
