"""Unit tests for schema.py. No API: the model's answer is a hand-written dict.

Tests marked `todo` cover functions that are not implemented yet and are skipped; remove the
marker when you start on one.
"""

import pytest

todo = pytest.mark.skip(reason="not implemented yet")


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


@todo
def test_schema_requires_exactly_the_dataclass_fields():
    # TODO: for each pair (schema part, dataclass) - (DIGEST_JSON_SCHEMA, Digest),
    #   (the issues "items", Issue), (the hypotheses "items", Hypothesis):
    #   assert part["required"] == [f.name for f in dataclasses.fields(cls)]
    #   assert part["additionalProperties"] is False
    #   This catches a field added to a dataclass but not to the schema, or the other way round.
    ...


@todo
def test_schema_enums_come_from_the_constants():
    # TODO: the issue schema's severity "enum" == list(schema.SEVERITIES), kind "enum" ==
    #   list(schema.ISSUE_KINDS).
    ...


# --- digest_from_dict ---


@todo
def test_digest_from_dict_builds_the_dataclasses(answer):
    # TODO: digest = schema.digest_from_dict(answer); check the types (Digest, Issue,
    #   Hypothesis), that line_numbers are tuples, and one full Issue with ==.
    ...


@todo
def test_digest_from_dict_sorts_issues_by_severity(answer):
    # TODO: the fixture has "minor" before "critical"; after parsing the severities are
    #   ["critical", "minor"].
    ...


@todo
def test_digest_from_dict_keeps_the_order_within_a_severity(answer):
    # TODO: make both issues "major" (answer["issues"][1]["severity"] = "major", the same for
    #   [0]); the components keep the input order: ["Acme", "AndroidRuntime"]. A non-stable
    #   sort, or a sort by another field, would fail here.
    ...


@todo
def test_digest_from_dict_accepts_a_clean_log():
    # TODO: {"summary": "Nothing unusual.", "issues": [], "hypotheses": []} -> a Digest with
    #   empty tuples.
    ...


@todo
@pytest.mark.parametrize(
    ("change", "message"),
    [
        # TODO: each row is a function that breaks the answer, and the start of the expected
        #   message. Suggested rows (pytest.param(..., id=...)):
        #   - missing summary:         del a["summary"]                -> "digest: missing"
        #   - unknown top-level field: a["extra"] = 1                  -> "digest: unknown field"
        #   - unknown severity:        issues[0]["severity"] = "high"  -> "issues[0].severity"
        #   - unknown kind:            issues[1]["kind"] = "bug"        -> "issues[1].kind"
        #   - count 0:                 issues[0]["count"] = 0           -> "issues[0].count"
        #   - line number not an int:  issues[1]["line_numbers"] = ["5"] -> "issues[1].line_numbers"
        #   - a bool as an int:        issues[0]["count"] = True        -> "issues[0].count"
        #   - issues not a list:       a["issues"] = {}                 -> "issues"
        #   - hypothesis field missing: del a["hypotheses"][0]["statement"] -> "hypotheses[0]"
        #   A helper per row keeps the table short, e.g. lambda a: a.pop("summary").
    ],
)
def test_digest_from_dict_rejects_bad_answers(answer, change, message):
    # TODO: change(answer); with pytest.raises(ValueError, match=f"^{re.escape(message)}"):
    #   schema.digest_from_dict(answer)
    ...


# --- digest_to_dict ---


@todo
def test_digest_to_dict_starts_with_the_version(answer):
    # TODO: d = schema.digest_to_dict(schema.digest_from_dict(answer));
    #   assert list(d)[0] == "version" and d["version"] == schema.JSON_VERSION
    ...


@todo
def test_digest_round_trip(answer):
    # TODO: digest = digest_from_dict(answer); d = digest_to_dict(digest); d.pop("version");
    #   assert digest_from_dict(d) == digest. Also json.dumps(d) must work (only JSON types).
    ...
