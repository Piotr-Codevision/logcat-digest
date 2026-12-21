"""Schema of the structured result: summary, issues ordered by severity, hypotheses.

The contract shared by llm.py (the JSON schema sent to the API and the parsing of the answer),
report.py and the evals. Standard library only. See docs/DESIGN.md, "Result schema".
"""

from __future__ import annotations

from dataclasses import dataclass

# Most severe first: also the order of the issues in a Digest.
SEVERITIES = ("critical", "major", "minor")
# Named ISSUE_KINDS, not KINDS: redact.KINDS is the redaction kinds.
ISSUE_KINDS = ("crash", "anr", "error", "warning", "other")
# The version of the --json output. Readers reject a version they do not know.
JSON_VERSION = 1


@dataclass(frozen=True)
class Issue:
    severity: str  # one of SEVERITIES
    kind: str  # one of ISSUE_KINDS
    component: str  # tag or package, e.g. "AndroidRuntime"
    count: int  # occurrences, at least 1
    line_numbers: tuple[int, ...]  # first line of each piece of evidence
    description: str


@dataclass(frozen=True)
class Hypothesis:
    statement: str
    line_numbers: tuple[int, ...]  # may be empty: a guess without evidence in the log


@dataclass(frozen=True)
class Digest:
    summary: str
    issues: tuple[Issue, ...]  # sorted by severity (digest_from_dict does it)
    hypotheses: tuple[Hypothesis, ...]


# TODO: DIGEST_JSON_SCHEMA, the JSON schema sent to the API (DESIGN.md, "Result schema", point 7):
#   1. Write a small helper first: _object(properties: dict) -> dict that returns
#      {"type": "object", "properties": properties, "required": list(properties),
#       "additionalProperties": False}. Every field is required, so `required` is just the keys.
#   2. A list of ints: {"type": "array", "items": {"type": "integer"}}. Write it once as
#      _LINE_NUMBERS and reuse it in both Issue and Hypothesis.
#   3. ISSUE_SCHEMA = _object({...}) with the six Issue fields: strings are {"type": "string"},
#      count is {"type": "integer"}, severity is {"type": "string", "enum": list(SEVERITIES)},
#      kind the same with ISSUE_KINDS.
#   4. HYPOTHESIS_SCHEMA = _object({"statement": ..., "line_numbers": _LINE_NUMBERS}).
#   5. DIGEST_JSON_SCHEMA = _object({"summary": ..., "issues": {"type": "array", "items":
#      ISSUE_SCHEMA}, "hypotheses": {... HYPOTHESIS_SCHEMA}}).
#   Only basic keywords: no "minimum" or "maxLength" (checked in code / asked in the prompt).
DIGEST_JSON_SCHEMA: dict = {}


def digest_from_dict(data: dict) -> Digest:
    """Check the model's parsed JSON and build a Digest; issues come out sorted by severity.

    Raises ValueError with the path of the first bad field, e.g.
    "issues[2].severity: 'high' not in ('critical', 'major', 'minor')".
    """
    # TODO:
    #   1. Write a helper _fields(obj, names: tuple[str, ...], path: str) -> None: obj must be a
    #      dict whose keys are exactly `names`. Missing key -> ValueError(f"{path}: missing
    #      {name!r}"); extra key -> ValueError(f"{path}: unknown field {name!r}").
    #      The names come from the dataclass: tuple(f.name for f in dataclasses.fields(Issue)).
    #   2. Small type checks, each raising ValueError with the path: _text(value, path) (a str),
    #      _line_numbers(value, path) (a list of ints, returned as a tuple). Careful:
    #      isinstance(True, int) is True in Python; reject bools explicitly.
    #   3. _issue(obj, path) -> Issue: _fields, then severity in SEVERITIES, kind in ISSUE_KINDS,
    #      count an int >= 1, the rest with the helpers. path is e.g. "issues[2]".
    #   4. _hypothesis(obj, path) -> Hypothesis, the same way.
    #   5. Here: _fields(data, ..., "digest"); issues = [_issue(o, f"issues[{i}]") for i, o in
    #      enumerate(data["issues"])] (check it is a list first); the same for hypotheses.
    #   6. Sort: sorted(issues, key=lambda issue: SEVERITIES.index(issue.severity)). sorted() is
    #      stable, so the model's order stays within one severity.
    #   7. Return Digest(summary, tuple(issues), tuple(hypotheses)).
    raise NotImplementedError


def digest_to_dict(digest: Digest) -> dict:
    """The --json form: {"version": JSON_VERSION, "summary": ..., "issues": [...], ...}.

    digest_from_dict() reads it back (without the version) into an equal Digest.
    """
    # TODO:
    #   1. dataclasses.asdict(digest) turns the nested dataclasses into dicts, but keeps tuples
    #      as tuples. JSON has only lists; json.dumps writes tuples as lists anyway, but the
    #      round-trip test compares dicts, so be consistent: convert line_numbers, issues and
    #      hypotheses to lists (asdict(digest, dict_factory=...) or by hand).
    #   2. Return {"version": JSON_VERSION, **the digest dict}: version first, so it is the first
    #      key in the JSON.
    raise NotImplementedError
