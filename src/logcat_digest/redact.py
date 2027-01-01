"""Best-effort redaction of sensitive data before text leaves the machine.

Masks values with a clear shape (e-mail, IPv4, IPv6, MAC, IMEI) or a clear label (the value
after `password=`, `token=`, `Authorization: Bearer`, ...) in the message and continuation text
of the kept records. Each value becomes a numbered placeholder such as `<IPV4_1>`; the same
value gets the same placeholder in the whole input, so the model can still tell values apart.
The header of a line (timestamp, pid, tid, level, tag) and the line numbers are never changed.

See docs/DESIGN.md, section "Redaction", for the intended behaviour.

This module must stay pure (no I/O, no printing, no import of llm/anthropic): it is meant to be
reused by another project. Printing the redaction list (`--show-redacted`) belongs in cli.py.
"""

import ipaddress
import re
from dataclasses import dataclass, replace
from functools import partial

from logcat_digest.filters import KeptRecord

# Kinds in the order they are applied: most specific first, so a value that two patterns match
# (e.g. `token=192.0.2.10`) is masked once, by the first. IPV6 runs before MAC: an address whose
# last six groups have two digits ("2001:db8:aa:bb:cc:dd:ee:ff") is one IPv6, not a prefix and a
# MAC; ipaddress never accepts a MAC (6 groups, no "::"). The kind is the placeholder prefix.
KINDS = ("SECRET", "EMAIL", "IPV6", "MAC", "IPV4", "IMEI")

# What this module writes in place of a value: "<SECRET_1>", "<IPV4_12>". A value that already
# looks like this is never masked again.
PLACEHOLDER = re.compile(r"<[A-Z0-9]+_\d+>")

# SECRET: the VALUE after a known key; the key and the separator stay readable
# ("password=<SECRET_1>"). Only keys and schemes are case-insensitive, via (?i:...): the guards
# around them must see the real case.
# - Keys are whole parts of a name: no letter or digit right before ("auth" does not match
#   inside "oauth") or right after ("author=Jane": after "auth" comes "o", not a separator).
#   "_", "-" and "." count as separators, so "access_token=x" matches on "token". In CamelCase a
#   key also starts at an uppercase letter after a lowercase one ("authToken" matches on "Token").
# - A key may be quoted, as in JSON ('{"password": "a b"}'). Separator "=" or ":", with optional
#   spaces or tabs, never a line break.
# - The schemes "Bearer" and "Basic" take a plain space, and only after a key: "Authorization:
#   Bearer xyz" masks "xyz", not "Bearer". Without a key they are ordinary words ("basic mode",
#   "bearer token missing"), so "Bearer xyz" alone is not masked (a known limit). No key takes a
#   plain space: "token expired at 10:00" must not mask "expired".
# - Value: in quotes, everything inside them, spaces and escaped quotes included; without quotes,
#   everything up to whitespace, a quote, "," ";" or a closing bracket. An opening quote without
#   a closing one does not hide the value: it is masked up to the end of the word. A quoted value
#   never runs past a space and the next "key=": its closing quote counts as missing, so the
#   next secret is still found ('token="abc password="x"' masks "abc" and "x"). An empty value
#   and "null" hide nothing and stay ("errorCallbackToken=null").
# - URL credentials: "http://bob:pw@example.com" -> "http://<SECRET_1>@example.com" (user and
#   password together). This branch has no prefix.
_SECRET_KEYS = (
    "password",
    "passwd",
    "token",
    "secret",
    "api_key",
    "apikey",
    "authorization",
    "auth",
    "serial",
    "imei",
    "android_id",
    "ssid",
)
_KEY_START = r"(?:(?<![A-Za-z0-9])|(?<=[a-z])(?=[A-Z]))"
_KEY = r"(?i:" + "|".join(_SECRET_KEYS) + r")"
_SCHEME = r"(?i:bearer|basic)[ \t]+"
# Inside quotes: the next character does not start " key=" (a space, then a key, maybe within a
# longer name like "authToken", then the separator).
_NO_NEXT_KEY = r"(?![ \t]+[\w-]*?" + _KEY + r"[\"']?[ \t]*[=:])"
_SECRET = re.compile(
    r"(?P<prefix>" + _KEY_START + _KEY + r"[\"']?[ \t]*[=:][ \t]*(?:" + _SCHEME + r")?)"
    r"(?:\"(?P<double>(?:" + _NO_NEXT_KEY + r"(?:[^\"\\]|\\.))*)\""
    r"|'(?P<single>(?:" + _NO_NEXT_KEY + r"(?:[^'\\]|\\.))*)'"
    r"|(?P<open>[\"'])?(?P<bare>[^\s\"',;)\]}]+))"
    r"|(?<=://)(?P<userinfo>[^\s/:@]+:[^\s/@]+)(?=@)"
)

# EMAIL: local@domain, with at least one "." in the domain and a TLD of letters, so a Java
# object id ("com.example.Foo@7d4793a8") and a HAL name ("IFoo@1.0::IFoo") are not e-mails.
# A "TLD" that is a common file extension is a resource name, not an e-mail ("logo@2x.png").
_FILE_EXTENSIONS = r"(?i:png|jpe?g|gif|webp|svg|bmp|ico|apk|dex|jar|xml|json|txt|log)"
_EMAIL = re.compile(
    r"(?<![\w.%+-])"
    r"[\w.%+-]+(?:'[\w.%+-]+)*"  # allows o'brien
    r"@(?![0-9]+\.[0-9]+(?:-|::))"  # not an Android HAL name (@2.4-impl.so)
    r"(?:[^\W_](?:[\w-]*[^\W_])?\.)+"
    r"(?!" + _FILE_EXTENSIONS + r"(?![\w-]))"
    r"(?:xn--[A-Za-z0-9-]+|[^\W\d_]{2,})"
    r"(?![\w-])"
)

# MAC: exactly 6 hex pairs with one separator throughout (":" or "-"), not part of a longer
# hex list.
_MAC = re.compile(
    r"(?<![0-9A-Za-z])"
    r"(?<!(?<![0-9A-Za-z])[0-9A-Fa-f]{2}[:-])"  # not the tail of a longer hex list
    r"[0-9A-Fa-f]{2}(?P<sep>[:-])(?:[0-9A-Fa-f]{2}(?P=sep)){4}[0-9A-Fa-f]{2}"
    r"(?![0-9A-Za-z])"
    r"(?!(?P=sep)[0-9A-Fa-f]{2}(?![0-9A-Za-z]))"  # nor its head
)

# Four dot-separated groups of 1-3 digits; shared by IPv4 and IPv4-in-IPv6 ("::ffff:192.0.2.1").
_DOTTED = r"(?:[0-9]{1,3}\.){3}[0-9]{1,3}"

# IPV6: loose on purpose, it only finds candidates (two or more ":" groups, optional zone id);
# Redactor._replace keeps those ipaddress accepts. "10:00:05" is a candidate, then rejected.
_IPV6 = re.compile(
    r"(?<![0-9A-Za-z])"
    r"(?:[0-9A-Fa-f]{0,4}:){2,}"
    r"(?:" + _DOTTED + r"|[0-9A-Fa-f]{1,4}|(?<=::))"
    r"(?![0-9A-Za-z])(?!\.[0-9])"
    r"(?:%[0-9A-Za-z_]+(?:[.-][0-9A-Za-z_]+)*)?"  # zone id, e.g. %wlan0
)

# IPV4: a dotted quad that is not part of a longer dotted number ("1.2.3.4.5" is a version);
# validated by ipaddress like IPV6, so "999.1.1.1" stays.
_IPV4 = re.compile(r"(?<![0-9A-Za-z])(?<![0-9]\.)" + _DOTTED + r"(?![0-9])(?!\.[0-9])")

# IMEI: exactly 15 digits, not inside a longer number, identifier or hash.
_IMEI = re.compile(r"(?<![0-9A-Za-z])(?<![0-9]\.)[0-9]{15}(?![0-9A-Za-z])(?!\.[0-9])")

# One compiled pattern per kind, compiled once at import. Every kind in KINDS must have one.
PATTERNS: dict[str, re.Pattern[str]] = {
    "SECRET": _SECRET,
    "EMAIL": _EMAIL,
    "MAC": _MAC,
    "IPV6": _IPV6,
    "IPV4": _IPV4,
    "IMEI": _IMEI,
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
        # (kind, normalized value) -> placeholder. The kind is part of the key: "192.0.2.10" as
        # a secret ("token=192.0.2.10") and as an address are two different placeholders.
        self._placeholders: dict[tuple[str, str], str] = {}
        # placeholder -> the value as first seen, for the redaction list.
        self._originals: dict[str, str] = {}
        # kind -> the last number used (absent = none yet), so each kind counts from 1.
        self._counts: dict[str, int] = {}
        # placeholder -> line numbers where its value appeared.
        self._lines: dict[str, set[int]] = {}

    def redact(self, text: str, line_no: int) -> str:
        """Return `text` with every recognized value replaced by its placeholder.

        `line_no` is recorded for each value found, for the redaction list.
        """
        for kind in KINDS:
            pattern = PATTERNS[kind]  # KeyError: a kind was added to KINDS without a pattern
            # re.sub calls the function once per match and puts its return value in place of
            # the match. partial() fixes kind and line_no; re.sub adds the match.
            text = pattern.sub(partial(self._replace, kind, line_no), text)
        return text

    def _replace(self, kind: str, line_no: int, match: re.Match[str]) -> str:
        """The replacement for one match of `kind`'s pattern; the match itself = no change."""
        if kind == "SECRET":
            opening, value, closing = _secret_value(match)
            if not value or value.lower() == "null" or PLACEHOLDER.fullmatch(value):
                return match.group(0)
            placeholder = self._placeholder_for(kind, value, line_no)
            prefix = match.group("prefix") or ""  # None for URL credentials
            return f"{prefix}{opening}{placeholder}{closing}"

        # The IPv4/IPv6 patterns only find candidates; ipaddress decides. A rejected candidate
        # ("10:00:05", "999.1.1.1") is not an address and stays unchanged. The unspecified
        # address ("::", "0.0.0.0") is never private, and "::" is also a separator in logs.
        if kind in ("IPV4", "IPV6"):
            address = _ip_address(kind, match.group(0))
            if address is None or address.is_unspecified:
                return match.group(0)

        return self._placeholder_for(kind, match.group(0), line_no)

    def _placeholder_for(self, kind: str, value: str, line_no: int) -> str:
        """The placeholder of `value`: the one it already has, or the next number of `kind`.

        Two spellings of one value ("A@Example.com", "a@example.com") share a placeholder;
        the redaction list shows the first spelling seen.
        """
        key = (kind, _normalized(kind, value))
        if key not in self._placeholders:
            self._counts[kind] = self._counts.get(kind, 0) + 1
            self._placeholders[key] = f"<{kind}_{self._counts[kind]}>"
            self._originals[self._placeholders[key]] = value
        placeholder = self._placeholders[key]
        self._lines.setdefault(placeholder, set()).add(line_no)
        return placeholder

    def redactions(self) -> list[Redaction]:
        """Everything masked so far, sorted by kind (KINDS order) and then by number."""
        redactions = [
            Redaction(
                placeholder=placeholder,
                kind=kind,
                original=self._originals[placeholder],
                line_numbers=tuple(sorted(self._lines[placeholder])),
            )
            for (kind, _), placeholder in self._placeholders.items()
        ]
        # Within one kind, _placeholders holds values in number order (1, 2, ...), so a stable
        # sort by kind alone keeps <IPV4_9> before <IPV4_10>: no need to parse the numbers.
        return sorted(redactions, key=lambda redaction: KINDS.index(redaction.kind))


def _secret_value(match: re.Match[str]) -> tuple[str, str, str]:
    """A SECRET value with the text kept around it: (opening quote, value, closing quote)."""
    if match.group("double") is not None:
        return '"', match.group("double"), '"'
    if match.group("single") is not None:
        return "'", match.group("single"), "'"
    if match.group("userinfo") is not None:
        return "", match.group("userinfo"), ""
    return match.group("open") or "", match.group("bare"), ""


def _ip_address(kind: str, value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """`value` as an address, or None if ipaddress rejects it.

    ipaddress rejects IPv4 with leading zeros ("192.168.001.001"); some logs print addresses
    that way, so an IPv4 candidate is tried again without them.
    """
    try:
        return ipaddress.ip_address(value)
    except ValueError:
        pass
    if kind == "IPV4":
        try:
            return ipaddress.ip_address(".".join(str(int(part)) for part in value.split(".")))
        except ValueError:
            pass
    return None


def _normalized(kind: str, value: str) -> str:
    """The form two spellings of one value share: the lookup key for its placeholder."""
    if kind == "EMAIL":
        return value.lower()
    if kind == "MAC":
        return value.lower().replace("-", ":")
    if kind in ("IPV4", "IPV6"):
        # Only called for addresses _replace accepted, so never "None". str() gives the
        # canonical form: "2001:DB8:0:0:0:0:0:1" -> "2001:db8::1",
        # "192.168.001.001" -> "192.168.1.1".
        return str(_ip_address(kind, value))
    return value  # SECRET (case matters), IMEI: as written


def redact_records(kept: list[KeptRecord]) -> RedactResult:
    """Redacted copies of `kept`, in the same order, plus the list of what was masked.

    Only the message and the continuation text change. The input records are not modified:
    LogRecord is a mutable class and other code (e.g. the MCP server) may hold the same objects.
    """
    redactor = Redactor()
    records = []
    for kept_record in kept:
        original = kept_record.record
        # replace(): a new record with the redacted text; the caller's record is not touched.
        record = replace(
            original,
            message=redactor.redact(original.message, original.line_no),
            continuation=tuple(
                (line_no, redactor.redact(text, line_no)) for line_no, text in original.continuation
            ),
        )
        # replace(): a new KeptRecord; repeat_count, last_line_no and rules stay as they are.
        records.append(replace(kept_record, record=record))
    return RedactResult(records=records, redactions=redactor.redactions())
