"""Unit tests for redact.py.

The fixture is hand-written with made-up values only (reserved documentation ranges,
example.com; see tests/fixtures/README.md). Unit tests never call the API.
"""

from pathlib import Path

import pytest

from logcat_digest import redact
from logcat_digest.filters import KeptRecord
from logcat_digest.parser import parse_lines

FIXTURE = Path(__file__).parent / "fixtures" / "redaction.log"

# Every made-up sensitive value in the fixture: none of them may survive redact_records.
# Lines: 1-2 e-mail, 3-4 and 13 IPv4, 5 IPv6, 6 MAC, 7-10 key-value secrets, 11 bare IMEI.
# Lines 15-17 hold only look-alikes that must stay unchanged.
FAKE_VALUES = (
    "user@example.com",
    "192.0.2.10",
    "198.51.100.7",
    "2001:db8::1",
    "fe80::1",
    "00:00:5e:00:53:01",
    "00-00-5E-00-53-02",
    "Example Net",
    "abc123.def456",
    "hunter2",
    "000000000000001",
    "EXAMPLE0SERIAL",
    "000000000000002",
)


@pytest.fixture
def kept_records():
    # A fixed year: threadtime has none, and a test must not depend on today's date.
    lines = FIXTURE.read_text(encoding="utf-8").splitlines(keepends=True)
    return [KeptRecord(record) for record in parse_lines(lines, year=2024)]


def header_fields(record):
    """Helper: everything redaction must not change, the line numbers and the header fields."""
    continuation_line_nos = tuple(line_no for line_no, _ in record.continuation)
    return (
        record.line_no,
        record.timestamp,
        record.pid,
        record.tid,
        record.level,
        record.tag,
        continuation_line_nos,
    )


# --- Redactor.redact --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # SECRET
        pytest.param("password=hunter2", "password=<SECRET_1>", id="secret-key-value"),
        pytest.param("access_token=x;", "access_token=<SECRET_1>;", id="secret-key-part"),
        pytest.param('ssid="Example Net"', 'ssid="<SECRET_1>"', id="secret-quoted"),
        pytest.param(
            "Authorization: Bearer abc123.def456",
            "Authorization: Bearer <SECRET_1>",
            id="secret-bearer",
        ),
        pytest.param(
            "auth: Bearer abc123.def456",
            "auth: Bearer <SECRET_1>",
            id="secret-key-then-bearer",
        ),
        pytest.param(
            "Authorization: Basic dXNlcjpwdw==",
            "Authorization: Basic <SECRET_1>",
            id="secret-basic",
        ),
        pytest.param('{"password": "a b"}', '{"password": "<SECRET_1>"}', id="secret-json-key"),
        pytest.param("authToken=abc", "authToken=<SECRET_1>", id="secret-camelcase-key"),
        pytest.param(r'secret="a\"b"', 'secret="<SECRET_1>"', id="secret-escaped-quote"),
        pytest.param(
            "http://bob:pw@example.com",
            "http://<SECRET_1>@example.com",
            id="secret-url-credentials",
        ),
        pytest.param('token="unterminated', 'token="<SECRET_1>', id="secret-unterminated-quote"),
        pytest.param(
            'token="abc password="hunter2"',
            'token="<SECRET_1> password="<SECRET_2>"',
            id="secret-unterminated-before-next-key",
        ),
        pytest.param(
            "https://u:p@example.com/?token=t",
            "https://<SECRET_1>@example.com/?token=<SECRET_2>",
            id="secret-url-credentials-and-query",
        ),
        # EMAIL
        pytest.param("mail user@example.com", "mail <EMAIL_1>", id="email"),
        pytest.param(
            "mail john.doe+x@example.co.uk.", "mail <EMAIL_1>.", id="email-plus-trailing-dot"
        ),
        pytest.param("o'brien@example.ie", "<EMAIL_1>", id="email-apostrophe"),
        pytest.param("zoë@bücher.example", "<EMAIL_1>", id="email-unicode"),
        pytest.param("user@xn--bcher-kva.example", "<EMAIL_1>", id="email-punycode"),
        # MAC
        pytest.param("mac 00:00:5e:00:53:01", "mac <MAC_1>", id="mac-colons"),
        pytest.param("peer 00-00-5E-00-53-02", "peer <MAC_1>", id="mac-dashes-uppercase"),
        pytest.param("MAC:00:00:5e:00:53:01.", "MAC:<MAC_1>.", id="mac-after-colon"),
        pytest.param("bssid 00:00:5e:00:53:01: up", "bssid <MAC_1>: up", id="mac-trailing-colon"),
        # IPV6
        pytest.param("via 2001:db8::1", "via <IPV6_1>", id="ipv6"),
        pytest.param("fe80::1%wlan0.", "<IPV6_1>.", id="ipv6-zone-id"),
        pytest.param("[2001:db8::1]:443", "[<IPV6_1>]:443", id="ipv6-bracket-port"),
        pytest.param("net 2001:db8::/32", "net <IPV6_1>/32", id="ipv6-prefix-length"),
        pytest.param("::ffff:192.0.2.1", "<IPV6_1>", id="ipv6-mapped-ipv4"),
        pytest.param("addr:fe80::1", "addr:<IPV6_1>", id="ipv6-after-colon"),
        pytest.param("fe80::1: timeout", "<IPV6_1>: timeout", id="ipv6-trailing-colon"),
        # The last six groups look like a MAC: still one IPv6 (IPV6 runs before MAC).
        pytest.param("2001:db8:aa:bb:cc:dd:ee:ff", "<IPV6_1>", id="ipv6-two-digit-groups"),
        pytest.param("fe80::aa:bb:cc:dd:ee:ff", "<IPV6_1>", id="ipv6-compressed-two-digit-groups"),
        # IPV4
        pytest.param("to 192.0.2.10", "to <IPV4_1>", id="ipv4"),
        pytest.param("ip 192.0.2.10:8080.", "ip <IPV4_1>:8080.", id="ipv4-port-trailing-dot"),
        pytest.param("192.168.001.001", "<IPV4_1>", id="ipv4-leading-zeros"),
        # IMEI
        pytest.param("modem 000000000000002", "modem <IMEI_1>", id="imei"),
        pytest.param("id 000000000000002.", "id <IMEI_1>.", id="imei-trailing-dot"),
    ],
)
def test_redact_masks_each_kind(text, expected):
    # A fresh Redactor per row, so every placeholder is number 1 of its kind. Redacting the
    # result again must change nothing: no placeholder may match a pattern.
    redactor = redact.Redactor()

    redacted = redactor.redact(text, line_no=1)
    assert redacted == expected
    assert redactor.redact(redacted, line_no=2) == redacted


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("app version 1.2.3", id="app-version"),
        pytest.param("Android 14", id="android-version"),
        pytest.param("v1.2.3.4", id="prefixed-version"),
        pytest.param("1.2.3.4.5", id="five-part-version"),
        pytest.param("next run at 10:00:05", id="time"),
        pytest.param("\tat com.example.app.Net.connect(Net.java:42)", id="stack-frame"),
        pytest.param("build 0x7f12ab34", id="hex-number"),
        pytest.param("object com.example.Foo@7d4793a8", id="java-object-id"),
        pytest.param("camera.provider@2.4-impl.so", id="hal-name"),
        pytest.param("pkg@1.2.3", id="at-version"),
        pytest.param("a@localhost", id="email-without-dot"),
        pytest.param("logo@2x.png", id="resource-name"),
        pytest.param("android::hardware::IBinder", id="cpp-namespace"),
        pytest.param("std::cafe", id="cpp-hex-like-name"),
        pytest.param(" :: ", id="double-colon-alone"),
        pytest.param("00:11:22:33:44", id="mac-five-pairs"),
        pytest.param("00:11:22:33:44:55:66", id="mac-seven-pairs"),
        pytest.param("00:00-5e:00:53:01", id="mac-mixed-separators"),
        pytest.param("aa:bb:cc:dd:ee:ff:00:11:22", id="long-hex-list"),
        pytest.param("id 1234567890123456", id="sixteen-digits"),
        pytest.param("0.123456789012345", id="fifteen-decimals"),
        pytest.param("999.1.1.1", id="invalid-ipv4"),
        pytest.param("package com.example.app", id="package"),
        pytest.param("author=Jane", id="key-prefix-author"),
        pytest.param("oauth=1", id="key-suffix-oauth"),
        pytest.param("token expired at 10:00", id="key-followed-by-space"),
        pytest.param("falling back to basic mode", id="scheme-word-basic"),
        pytest.param("bearer token missing", id="scheme-word-bearer"),
        pytest.param('password=""', id="empty-quoted-value"),
        pytest.param("errorCallbackToken=null", id="null-value"),
        pytest.param("OAuth=x", id="key-after-uppercase"),
        pytest.param("0.0.0.0", id="unspecified-ipv4"),
    ],
)
def test_redact_leaves_lookalikes_unchanged(text):
    # Values that look like a masked kind but are not private. Each row guards against one false
    # positive: masking them would hide useful context (versions, times, stack frames) from the
    # model. Keys are whole parts of a name, so "auth" matches neither "author" nor "oauth".
    redactor = redact.Redactor()

    assert redactor.redact(text, line_no=1) == text
    assert redactor.redactions() == []


def test_same_value_gets_the_same_placeholder():
    # One Redactor remembers each value, so a value seen again keeps its placeholder: the model
    # can still tell "the same server" from "another server".
    redactor = redact.Redactor()

    assert redactor.redact("connected to 192.0.2.10", line_no=3) == "connected to <IPV4_1>"
    assert redactor.redact("lost route to 192.0.2.10", line_no=4) == "lost route to <IPV4_1>"


def test_numbers_count_per_kind_in_order_of_first_appearance():
    # Each kind has its own counter starting at 1: an e-mail between two IPs is <EMAIL_1>, and
    # the second IP is <IPV4_2>, not <IPV4_3>.
    redactor = redact.Redactor()

    assert redactor.redact("to 192.0.2.10", line_no=1) == "to <IPV4_1>"
    assert redactor.redact("mail user@example.com", line_no=2) == "mail <EMAIL_1>"
    assert redactor.redact("via 198.51.100.7", line_no=3) == "via <IPV4_2>"


def test_first_kind_in_kinds_order_wins():
    # "token=192.0.2.10" matches both SECRET and IPV4. SECRET comes first in KINDS, so the value
    # is masked once, as a secret, and no IPV4 placeholder is created.
    redactor = redact.Redactor()

    assert redactor.redact("token=192.0.2.10", line_no=1) == "token=<SECRET_1>"
    assert [redaction.kind for redaction in redactor.redactions()] == ["SECRET"]


def test_placeholders_are_not_masked_again():
    # A placeholder must never match a later pattern; "password=<SECRET_1>" is the risky case,
    # since the key is still there. One value of every kind, so each placeholder meets every
    # pattern. Redacting the result again (on another line) changes nothing and adds nothing.
    redactor = redact.Redactor()
    text = (
        "password=hunter2 user@example.com 00:00:5e:00:53:01 2001:db8::1 192.0.2.10 000000000000002"
    )
    redacted = redactor.redact(text, line_no=1)
    assert redacted == "password=<SECRET_1> <EMAIL_1> <MAC_1> <IPV6_1> <IPV4_1> <IMEI_1>"
    before = redactor.redactions()

    assert redactor.redact(redacted, line_no=2) == redacted
    assert redactor.redactions() == before


@pytest.mark.parametrize(
    ("first", "second", "placeholder"),
    [
        pytest.param("A@Example.com", "a@example.com", "<EMAIL_1>", id="email-case"),
        pytest.param("00:00:5e:00:53:01", "00-00-5E-00-53-01", "<MAC_1>", id="mac-style"),
        pytest.param("2001:DB8:0:0:0:0:0:1", "2001:db8::1", "<IPV6_1>", id="ipv6-long-short"),
        pytest.param("192.168.001.001", "192.168.1.1", "<IPV4_1>", id="ipv4-leading-zeros"),
    ],
)
def test_one_value_written_two_ways_gets_one_placeholder(first, second, placeholder):
    # The same address written two ways is one value: the model must see one host, not two.
    # Placeholders are looked up by a normalized value; the redaction list keeps the first
    # original as it appeared.
    redactor = redact.Redactor()

    assert redactor.redact(first, line_no=1) == placeholder
    assert redactor.redact(second, line_no=2) == placeholder
    [redaction] = redactor.redactions()
    assert (redaction.original, redaction.line_numbers) == (first, (1, 2))


# Known limits, accepted for now (see DESIGN.md, "Redaction"). Each row asserts the IDEAL result
# and is expected to fail; strict=True turns an unexpected pass into a failure, so a change that
# lifts a limit is noticed and the row moves to the tests above.


@pytest.mark.xfail(strict=True, reason="known limit: the value leaks")
@pytest.mark.parametrize(
    ("text", "leaked"),
    [
        pytest.param("password=ab,cd", "cd", id="comma-ends-an-unquoted-value"),
        pytest.param("IMEISV 0000000000000001", "0000000000000001", id="imeisv-16-digits"),
        pytest.param("0000.5e00.5301", "0000.5e00.5301", id="mac-dotted-quads"),
        pytest.param("Bearer abc123.def456", "abc123.def456", id="bearer-without-key"),
    ],
)
def test_known_limit_leaks(text, leaked):
    assert leaked not in redact.Redactor().redact(text, line_no=1)


@pytest.mark.xfail(strict=True, reason="known limit: a look-alike is masked")
@pytest.mark.parametrize(
    "text",
    [
        pytest.param("version 1.2.3.4", id="four-part-version-is-valid-ipv4"),
        pytest.param("dead::beef", id="hex-only-cpp-name-is-valid-ipv6"),
    ],
)
def test_known_limit_false_positives(text):
    assert redact.Redactor().redact(text, line_no=1) == text


# --- Redactor.redactions ----------------------------------------------------------------


def test_redactions_list_each_value_with_its_lines():
    # One value seen on lines 4, 3 and 4 again: one entry, line numbers sorted, each once.
    redactor = redact.Redactor()

    redactor.redact("lost route to 192.0.2.10", line_no=4)
    redactor.redact("connected to 192.0.2.10", line_no=3)
    redactor.redact("lost route to 192.0.2.10", line_no=4)

    assert redactor.redactions() == [
        redact.Redaction(
            placeholder="<IPV4_1>", kind="IPV4", original="192.0.2.10", line_numbers=(3, 4)
        )
    ]


def test_redactions_sort_numbers_as_numbers():
    # Ten values: <IPV4_10> comes after <IPV4_9>, not after <IPV4_1> as in a text sort.
    redactor = redact.Redactor()
    for number in range(1, 11):
        redactor.redact(f"connected to 192.0.2.{number}", line_no=number)

    placeholders = [redaction.placeholder for redaction in redactor.redactions()]

    assert placeholders == [f"<IPV4_{number}>" for number in range(1, 11)]


# --- redact_records ---------------------------------------------------------------------


def test_redact_records_leaves_no_fake_value(kept_records):
    # The local half of acceptance criterion 5 (the payload test comes with llm.py).
    result = redact.redact_records(kept_records)

    texts = {}  # line number -> text, for every message and continuation line
    for kept_record in result.records:
        texts[kept_record.record.line_no] = kept_record.record.message
        texts.update(kept_record.record.continuation)

    leaks = {
        line_no: text
        for line_no, text in texts.items()
        if any(fake in text for fake in FAKE_VALUES)
    }
    assert leaks == {}


def test_redact_records_masks_continuation_lines(kept_records):
    # Line 13 is a continuation line of record 12. Its address is the one on line 3, so it
    # gets the same placeholder: one Redactor serves the whole list.
    result = redact.redact_records(kept_records)

    [crash] = [kept for kept in result.records if kept.record.line_no == 12]
    assert crash.record.continuation[0] == (
        13,
        "java.lang.IllegalStateException: cannot reach <IPV4_2>",
    )


def test_redact_records_keeps_line_numbers_and_header(kept_records):
    result = redact.redact_records(kept_records)

    assert [header_fields(kept.record) for kept in result.records] == [
        header_fields(kept.record) for kept in kept_records
    ]
    # Lines 15-17 hold only look-alikes: their text does not change either.
    assert [kept.record.message for kept in result.records[-3:]] == [
        kept.record.message for kept in kept_records[-3:]
    ]


def test_redact_records_does_not_modify_the_input(kept_records):
    # Other code (e.g. the MCP server) may hold the same records: they must keep their text.
    before = [(kept.record.message, kept.record.continuation) for kept in kept_records]

    result = redact.redact_records(kept_records)

    assert [(kept.record.message, kept.record.continuation) for kept in kept_records] == before
    for redacted, original in zip(result.records, kept_records, strict=True):
        assert redacted is not original
        assert redacted.record is not original.record


def test_redact_records_keeps_repeat_count_and_rules():
    # A collapsed record selected by a rule: only the record's text changes.
    line = "12-04 11:00:00.000  1000  1000 I AccountManager: signed in as user@example.com\n"
    [record] = parse_lines([line], year=2024)
    kept = KeptRecord(record, repeat_count=3, last_line_no=4, rules=("my-rule",))

    [redacted] = redact.redact_records([kept]).records

    assert (redacted.repeat_count, redacted.last_line_no, redacted.rules) == (3, 4, ("my-rule",))
    assert redacted.record.message == "signed in as <EMAIL_1>"


def test_redact_records_on_empty_input():
    result = redact.redact_records([])

    assert (result.records, result.redactions) == ([], [])
