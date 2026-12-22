"""Schema of the structured result: summary, issues ordered by severity, hypotheses.

The contract shared by llm.py (the JSON schema sent to the API and the parsing of the answer),
report.py and the evals. Standard library only. See docs/DESIGN.md, "Result schema".
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields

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


# --- The JSON schema sent to the API (DESIGN.md, "Result schema", point 7) ---
# Only basic keywords: limits such as count >= 1 are checked in digest_from_dict, lengths are
# asked for in the prompt.


def _object(properties: dict) -> dict:
    """An object schema with every property required and nothing else allowed."""
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


_TEXT = {"type": "string"}
_LINE_NUMBERS = {"type": "array", "items": {"type": "integer"}}

# The properties are listed in the order of the dataclass fields (a test checks it).
_ISSUE_SCHEMA = _object(
    {
        "severity": {"type": "string", "enum": list(SEVERITIES)},
        "kind": {"type": "string", "enum": list(ISSUE_KINDS)},
        "component": _TEXT,
        "count": {"type": "integer"},
        "line_numbers": _LINE_NUMBERS,
        "description": _TEXT,
    }
)

_HYPOTHESIS_SCHEMA = _object({"statement": _TEXT, "line_numbers": _LINE_NUMBERS})

DIGEST_JSON_SCHEMA = _object(
    {
        "summary": _TEXT,
        "issues": {"type": "array", "items": _ISSUE_SCHEMA},
        "hypotheses": {"type": "array", "items": _HYPOTHESIS_SCHEMA},
    }
)


# --- Checking the model's answer (DESIGN.md, "Result schema", point 8) ---
# Every helper gets the path of the value it checks ("issues[2]"), so an error names the field.


def _fields(obj: object, cls: type, path: str) -> None:
    """Check that obj is a dict with exactly the fields of the dataclass cls."""
    if not isinstance(obj, dict):
        raise ValueError(f"{path}: expected an object, got {type(obj).__name__}")
    names = [field.name for field in fields(cls)]
    # In field order, so the first error is always the same one.
    for name in names:
        if name not in obj:
            raise ValueError(f"{path}: missing {name!r}")
    for name in obj:
        if name not in names:
            raise ValueError(f"{path}: unknown field {name!r}")


def _text(value: object, path: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{path}: expected a string, got {type(value).__name__}")
    return value


def _list(value: object, path: str) -> list:
    if not isinstance(value, list):
        raise ValueError(f"{path}: expected a list, got {type(value).__name__}")
    return value


def _positive_int(value: object, path: str) -> int:
    """An int >= 1: a count or a line number (lines are numbered from 1)."""
    # bool is a kind of int in Python (True == 1), so it must be rejected by name.
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{path}: expected an integer >= 1, got {value!r}")
    return value


def _choice(value: object, choices: tuple[str, ...], path: str) -> str:
    if value not in choices:
        raise ValueError(f"{path}: {value!r} not in {choices}")
    return value


def _line_numbers(value: object, path: str) -> tuple[int, ...]:
    numbers = _list(value, path)
    return tuple(_positive_int(n, f"{path}[{i}]") for i, n in enumerate(numbers))


def _issue(obj: object, path: str) -> Issue:
    _fields(obj, Issue, path)
    return Issue(
        severity=_choice(obj["severity"], SEVERITIES, f"{path}.severity"),
        kind=_choice(obj["kind"], ISSUE_KINDS, f"{path}.kind"),
        component=_text(obj["component"], f"{path}.component"),
        count=_positive_int(obj["count"], f"{path}.count"),
        line_numbers=_line_numbers(obj["line_numbers"], f"{path}.line_numbers"),
        description=_text(obj["description"], f"{path}.description"),
    )


def _hypothesis(obj: object, path: str) -> Hypothesis:
    _fields(obj, Hypothesis, path)
    return Hypothesis(
        statement=_text(obj["statement"], f"{path}.statement"),
        line_numbers=_line_numbers(obj["line_numbers"], f"{path}.line_numbers"),
    )


def digest_from_dict(data: object) -> Digest:
    """Check the model's parsed JSON and build a Digest; issues come out sorted by severity.

    Raises ValueError with the path of the first bad field, e.g.
    "issues[2].severity: 'high' not in ('critical', 'major', 'minor')". The indexes in a path
    are the model's own order, before sorting.
    """
    _fields(data, Digest, "digest")
    issues = [_issue(obj, f"issues[{i}]") for i, obj in enumerate(_list(data["issues"], "issues"))]
    hypotheses = [
        _hypothesis(obj, f"hypotheses[{i}]")
        for i, obj in enumerate(_list(data["hypotheses"], "hypotheses"))
    ]
    # sorted() is stable: issues of the same severity keep the model's order.
    issues = sorted(issues, key=lambda issue: SEVERITIES.index(issue.severity))
    return Digest(
        summary=_text(data["summary"], "summary"),
        issues=tuple(issues),
        hypotheses=tuple(hypotheses),
    )


def _json_dict(pairs: list[tuple[str, object]]) -> dict:
    """dict_factory for asdict(): like dict(), but tuples become lists, as in JSON."""
    return {key: list(value) if isinstance(value, tuple) else value for key, value in pairs}


def digest_to_dict(digest: Digest) -> dict:
    """The --json form: {"version": JSON_VERSION, "summary": ..., "issues": [...], ...}.

    digest_from_dict() reads it back (without the version) into an equal Digest.
    """
    data = asdict(digest, dict_factory=_json_dict)
    return {"version": JSON_VERSION, **data}
