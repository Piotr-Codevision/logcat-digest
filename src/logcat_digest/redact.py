"""Best-effort redaction of sensitive data before text leaves the machine.

Masks values with a clear shape (e-mail, IPv4, IPv6, MAC, IMEI) or a clear label (the value
after `password=`, `token=`, `Bearer`, ...) in the message and continuation text of the kept
records. Each value becomes a numbered placeholder such as `<IPV4_1>`; the same value gets the
same placeholder in the whole input, so the model can still tell values apart. The header of a
line (timestamp, pid, tid, level, tag) and the line numbers are never changed.

See docs/DESIGN.md, section "Redaction", for the intended behaviour.

This module must stay pure (no I/O, no printing, no import of llm/anthropic): it is meant to be
reused by another project. Printing the redaction list (`--show-redacted`) belongs in cli.py.
"""

import re
from dataclasses import dataclass
from functools import partial

from logcat_digest.filters import KeptRecord

# Kinds in the order they are applied: most specific first, so a value that two patterns match
# (e.g. `token=192.0.2.10`) is masked once, by the first. The kind is the placeholder prefix.
KINDS = ("SECRET", "EMAIL", "MAC", "IPV6", "IPV4", "IMEI")

# What this module writes in place of a value: "<SECRET_1>", "<IPV4_12>". A value that already
# looks like this is never masked again.
PLACEHOLDER = re.compile(r"<[A-Z0-9]+_\d+>")

# SECRET: the VALUE after a known key; the key and the separator stay readable
# ("password=<SECRET_1>"). Case-insensitive.
# - Keys are whole parts of a name: no letter or digit right before ("auth" does not match
#   inside "oauth") or right after ("author=Jane" does not match: after "auth" comes "o", not a
#   separator). "_", "-" and "." count as separators, so "access_token=x" matches on "token".
# - Separator "=" or ":", with optional spaces. Only "bearer" takes a plain space ("Bearer xyz"):
#   for other keys a space is too risky ("token expired at 10:00" would mask "expired").
# - Value: in quotes, everything inside them, spaces included (ssid="Example Net"); without
#   quotes, everything up to whitespace, a quote, "," ";" or a closing bracket.
_SECRET_KEYS = (
    "password",
    "passwd",
    "token",
    "secret",
    "api_key",
    "apikey",
    "auth",
    "serial",
    "imei",
    "android_id",
    "ssid",
)
_SECRET = re.compile(
    r"(?<![A-Za-z0-9])"
    r"(?P<prefix>(?:" + "|".join(_SECRET_KEYS) + r")\s*[=:]\s*|bearer\s+)"
    r"(?:\"(?P<double>[^\"]*)\"|'(?P<single>[^']*)'|(?P<bare>[^\s\"',;)\]}]+))",
    re.IGNORECASE,
)

# One compiled pattern per kind, compiled once at import. A kind without a pattern is skipped.
PATTERNS: dict[str, re.Pattern[str]] = {
    "SECRET": _SECRET,
    # TODO: EMAIL: local@domain with at least one "." in the domain, so a Java object id
    #   ("com.example.Foo@7d4793a8") is not an e-mail.
    # TODO: MAC: exactly 6 hex pairs separated by ":" or "-". Decide: are 00:00:5e:00:53:01
    #   and 00-00-5E-00-53-01 the same value (one placeholder)? Then normalize before lookup.
    # TODO: IPV6 / IPV4: a loose regex finds candidates, then ipaddress.ip_address() (standard
    #   library) decides, in Redactor._replace. A rejected candidate ("10:00:05", "999.1.1.1",
    #   "android::hardware") is left unchanged.
    # TODO: IMEI: exactly 15 digits, with no digit right before or after (a 16-digit number is
    #   not an IMEI).
}


@dataclass(frozen=True)
class Redaction:
    """One masked value, for `--show-redacted`. Holds the original: never send or report it."""

    placeholder: str
    kind: str
    original: str
    # Line numbers where the value appeared, in increasing order, each once.
    line_numbers: tuple[int, ...]


@dataclass
class RedactResult:
    records: list[KeptRecord]
    redactions: list[Redaction]


class Redactor:
    """Masks values in text, remembering them so the same value keeps the same placeholder.

    One Redactor per input: the numbering starts at 1 for each kind and follows the order of
    first appearance.
    """

    def __init__(self) -> None:
        # (kind, original value) -> placeholder. The kind is part of the key: "192.0.2.10" as a
        # secret ("token=192.0.2.10") and as an address are two different placeholders.
        self._placeholders: dict[tuple[str, str], str] = {}
        # kind -> the last number used (absent = none yet), so each kind counts from 1.
        self._counts: dict[str, int] = {}
        # placeholder -> line numbers where its value appeared.
        self._lines: dict[str, set[int]] = {}

    def redact(self, text: str, line_no: int) -> str:
        """Return `text` with every recognized value replaced by its placeholder.

        `line_no` is recorded for each value found, for the redaction list.
        """
        for kind in KINDS:
            pattern = PATTERNS.get(kind)
            if pattern is None:
                continue
            # re.sub calls the function once per match and puts its return value in place of
            # the match. partial() fixes kind and line_no; re.sub adds the match.
            text = pattern.sub(partial(self._replace, kind, line_no), text)
        return text

    def _replace(self, kind: str, line_no: int, match: re.Match[str]) -> str:
        """The replacement for one match of `kind`'s pattern; the match itself = no change."""
        if kind == "SECRET":
            quote, value = _secret_value(match)
            if not value or PLACEHOLDER.fullmatch(value):
                return match.group(0)
            placeholder = self._placeholder_for(kind, value, line_no)
            return f"{match.group('prefix')}{quote}{placeholder}{quote}"

        # TODO: IPV4 / IPV6: return match.group(0) unchanged if ipaddress.ip_address() rejects
        #   it (it raises ValueError).
        return self._placeholder_for(kind, match.group(0), line_no)

    def _placeholder_for(self, kind: str, value: str, line_no: int) -> str:
        """The placeholder of `value`: the one it already has, or the next number of `kind`."""
        key = (kind, value)
        if key not in self._placeholders:
            self._counts[kind] = self._counts.get(kind, 0) + 1
            self._placeholders[key] = f"<{kind}_{self._counts[kind]}>"
        placeholder = self._placeholders[key]
        self._lines.setdefault(placeholder, set()).add(line_no)
        return placeholder

    def redactions(self) -> list[Redaction]:
        """Everything masked so far, sorted by kind (KINDS order) and then by number."""
        redactions = [
            Redaction(
                placeholder=placeholder,
                kind=kind,
                original=original,
                line_numbers=tuple(sorted(self._lines[placeholder])),
            )
            for (kind, original), placeholder in self._placeholders.items()
        ]
        # Within one kind, _placeholders holds values in number order (1, 2, ...), so a stable
        # sort by kind alone keeps <IPV4_9> before <IPV4_10>: no need to parse the numbers.
        return sorted(redactions, key=lambda redaction: KINDS.index(redaction.kind))


def _secret_value(match: re.Match[str]) -> tuple[str, str]:
    """The quote around a SECRET value ("" if none) and the value itself."""
    if match.group("double") is not None:
        return '"', match.group("double")
    if match.group("single") is not None:
        return "'", match.group("single")
    return "", match.group("bare")


def redact_records(kept: list[KeptRecord]) -> RedactResult:
    """Redacted copies of `kept`, in the same order, plus the list of what was masked.

    Only the message and the continuation text change. The input records are not modified:
    LogRecord is a mutable class and other code (e.g. the MCP server) may hold the same objects.
    """
    # TODO: one Redactor for the whole list. For each KeptRecord: redact the message (record's
    #   line_no) and each continuation line (its own line_no), build a new LogRecord with the
    #   same header fields and line numbers, then dataclasses.replace(kept_record, record=...).
    #   repeat_count, last_line_no and rules are kept as they are.
    raise NotImplementedError("TODO: redact_records")
