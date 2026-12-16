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

from dataclasses import dataclass

from logcat_digest.filters import KeptRecord

# Kinds in the order they are applied: most specific first, so a value that two patterns match
# (e.g. `token=192.0.2.10`) is masked once, by the first. The kind is the placeholder prefix.
KINDS = ("SECRET", "EMAIL", "MAC", "IPV6", "IPV4", "IMEI")

# TODO: one compiled pattern per kind, in a dict keyed by kind (compiled once, at import).
#   - SECRET: the VALUE after a known key; the key stays readable ("password=<SECRET_1>").
#     Keys, case-insensitive: password, passwd, token, secret, api_key / apikey, auth, bearer,
#     serial, imei, android_id, ssid. Separators "=", ":" or a space ("Bearer xyz").
#     Decide: where does a value end (whitespace, ",", ";", a closing quote)? A quoted value
#     (ssid="Example Net") is masked inside the quotes, spaces included.
#     "Authorization: Bearer xyz" must mask xyz, not the word "Bearer".
#   - EMAIL: local@domain with at least one "." in the domain, so a Java object id
#     ("com.example.Foo@7d4793a8") is not an e-mail.
#   - MAC: exactly 6 hex pairs separated by ":" or "-".
#   - IPV6 / IPV4: a loose regex finds candidates, then ipaddress.ip_address() (standard library)
#     decides. A candidate it rejects ("10:00:05", "999.1.1.1", "android::hardware") is left
#     unchanged.
#   - IMEI: exactly 15 digits, with word boundaries (a 16-digit number is not an IMEI).
#   Placeholders contain "<", ">" and "_": make sure no later pattern matches them again.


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
        # TODO: the state: original value -> placeholder (per kind, or the kind in the key),
        #   a counter per kind for the next number, and placeholder -> set of line numbers.
        ...

    def redact(self, text: str, line_no: int) -> str:
        """Return `text` with every recognized value replaced by its placeholder.

        `line_no` is recorded for each value found, for the redaction list.
        """
        # TODO: apply the patterns in KINDS order. re.sub() with a function as the replacement
        #   lets you look up or create the placeholder for each match. For IPv4/IPv6 the
        #   function returns the match unchanged when ipaddress rejects it.
        raise NotImplementedError("TODO: Redactor.redact")

    def redactions(self) -> list[Redaction]:
        """Everything masked so far, sorted by kind (KINDS order) and then by number."""
        # TODO: sort by the number as an int, so <IPV4_10> comes after <IPV4_9>.
        raise NotImplementedError("TODO: Redactor.redactions")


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
