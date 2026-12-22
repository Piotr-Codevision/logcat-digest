"""Unit tests for schema.py. No API: the model's answer is a hand-written dict."""

import dataclasses
import json
import re

import pytest

from logcat_digest import schema
from logcat_digest.schema import DIGEST_JSON_SCHEMA, Digest, Hypothesis, Issue


@pytest.fixture
def answer():
    """A valid answer as the model would return it (made-up values), issues not yet sorted."""
    return {
        "summary": "The app crashed once after repeated network errors.",
        "issues": [
            {
                "severity": "minor",
                "kind": "warning",
                "component": "Acme",
                "count": 3,
                "line_numbers": [2, 3, 4],
                "description": "Slow response warnings.",
            },
            {
                "severity": "critical",
                "kind": "crash",
                "component": "AndroidRuntime",
                "count": 1,
                "line_numbers": [5],
                "description": "IllegalStateException in the main thread.",
            },
        ],
        "hypotheses": [
            {"statement": "The crash follows the timeouts.", "line_numbers": [2, 5]},
        ],
    }


# --- DIGEST_JSON_SCHEMA ---


# The schema parts as the API sees them, next to the dataclass each one must match.
ISSUE_SCHEMA = DIGEST_JSON_SCHEMA["properties"]["issues"]["items"]
HYPOTHESIS_SCHEMA = DIGEST_JSON_SCHEMA["properties"]["hypotheses"]["items"]
SCHEMA_PARTS = [
    pytest.param(DIGEST_JSON_SCHEMA, Digest, id="digest"),
    pytest.param(ISSUE_SCHEMA, Issue, id="issue"),
    pytest.param(HYPOTHESIS_SCHEMA, Hypothesis, id="hypothesis"),
]


@pytest.mark.parametrize(("part", "cls"), SCHEMA_PARTS)
def test_schema_requires_exactly_the_dataclass_fields(part, cls):
    # A field added to the dataclass but not to the schema (or the other way round) fails here.
    names = [field.name for field in dataclasses.fields(cls)]
    assert list(part["properties"]) == names
    assert part["required"] == names
    assert part["additionalProperties"] is False


def test_schema_enums_come_from_the_constants():
    assert ISSUE_SCHEMA["properties"]["severity"]["enum"] == list(schema.SEVERITIES)
    assert ISSUE_SCHEMA["properties"]["kind"]["enum"] == list(schema.ISSUE_KINDS)


def test_schema_has_only_json_types():
    # The schema is sent as JSON: no tuples or other Python-only values inside.
    assert json.loads(json.dumps(DIGEST_JSON_SCHEMA)) == DIGEST_JSON_SCHEMA


# --- digest_from_dict ---


def test_digest_from_dict_builds_the_dataclasses(answer):
    digest = schema.digest_from_dict(answer)

    assert isinstance(digest, Digest)
    assert digest.summary == answer["summary"]
    assert digest.issues[0] == Issue(
        severity="critical",
        kind="crash",
        component="AndroidRuntime",
        count=1,
        line_numbers=(5,),
        description="IllegalStateException in the main thread.",
    )
    assert digest.hypotheses == (
        Hypothesis(statement="The crash follows the timeouts.", line_numbers=(2, 5)),
    )


def test_digest_from_dict_sorts_issues_by_severity(answer):
    # The fixture has "minor" before "critical".
    digest = schema.digest_from_dict(answer)
    assert [issue.severity for issue in digest.issues] == ["critical", "minor"]


def test_digest_from_dict_keeps_the_order_within_a_severity(answer):
    # Same severity: the model's order stays (sorted() is stable). The input is reversed, so it
    # is not alphabetical: an accidental sort by component would fail here too.
    for issue in answer["issues"]:
        issue["severity"] = "major"
    answer["issues"].reverse()

    digest = schema.digest_from_dict(answer)
    assert [issue.component for issue in digest.issues] == ["AndroidRuntime", "Acme"]


def test_digest_from_dict_accepts_a_clean_log():
    clean = {"summary": "Nothing unusual.", "issues": [], "hypotheses": []}
    digest = schema.digest_from_dict(clean)
    assert digest == Digest(summary="Nothing unusual.", issues=(), hypotheses=())


def first_issue(answer):
    """Helper: the issue the model listed first ("minor", "Acme")."""
    return answer["issues"][0]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        pytest.param(lambda a: a.pop("summary"), "digest: missing 'summary'", id="no-summary"),
        pytest.param(lambda a: a.update(extra=1), "digest: unknown field 'extra'", id="extra"),
        pytest.param(lambda a: a.update(summary=None), "summary: expected a string", id="null"),
        pytest.param(lambda a: a.update(issues={}), "issues: expected a list", id="not-a-list"),
        pytest.param(
            lambda a: first_issue(a).update(severity="high"),
            "issues[0].severity: 'high' not in ('critical', 'major', 'minor')",
            id="severity",
        ),
        pytest.param(
            lambda a: a["issues"][1].update(kind="bug"), "issues[1].kind: 'bug'", id="kind"
        ),
        pytest.param(
            lambda a: first_issue(a).update(count=0),
            "issues[0].count: expected an integer >= 1, got 0",
            id="count-zero",
        ),
        pytest.param(
            # True == 1 in Python: without the explicit bool check this would pass.
            lambda a: first_issue(a).update(count=True),
            "issues[0].count: expected an integer >= 1, got True",
            id="count-bool",
        ),
        pytest.param(
            lambda a: a["issues"][1].update(line_numbers=["5"]),
            "issues[1].line_numbers[0]: expected an integer >= 1, got '5'",
            id="line-as-text",
        ),
        pytest.param(
            lambda a: a["issues"].append("crash"),
            "issues[2]: expected an object, got str",
            id="issue-not-an-object",
        ),
        pytest.param(
            lambda a: a["hypotheses"][0].pop("statement"),
            "hypotheses[0]: missing 'statement'",
            id="no-statement",
        ),
    ],
)
def test_digest_from_dict_rejects_bad_answers(answer, change, message):
    change(answer)
    with pytest.raises(ValueError, match=f"^{re.escape(message)}"):
        schema.digest_from_dict(answer)


# --- digest_to_dict ---


def test_digest_to_dict_starts_with_the_version(answer):
    d = schema.digest_to_dict(schema.digest_from_dict(answer))
    assert list(d)[0] == "version"
    assert d["version"] == schema.JSON_VERSION


def test_digest_to_dict_uses_only_json_types(answer):
    d = schema.digest_to_dict(schema.digest_from_dict(answer))
    # json.dumps would write tuples as lists anyway; the dict itself must already be plain JSON.
    assert json.loads(json.dumps(d)) == d
    assert d["issues"][0]["severity"] == "critical"  # sorted, as in the Digest


def test_digest_round_trip(answer):
    digest = schema.digest_from_dict(answer)
    d = schema.digest_to_dict(digest)
    d.pop("version")
    assert schema.digest_from_dict(d) == digest
