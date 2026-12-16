"""Unit tests for redact.py.

Tests marked `todo` cover functions that are not implemented yet and are skipped; remove the
marker when you start on one. The fixture is hand-written with made-up values only (reserved
documentation ranges, example.com; see tests/fixtures/README.md). Unit tests never call the API.
"""

from pathlib import Path

import pytest

from logcat_digest import redact
from logcat_digest.filters import KeptRecord
from logcat_digest.parser import parse_lines

todo = pytest.mark.skip(reason="not implemented yet")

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


# --- Redactor.redact --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param("mail user@example.com", "mail <EMAIL_1>", id="email"),
        pytest.param("to 192.0.2.10", "to <IPV4_1>", id="ipv4"),
        pytest.param("via 2001:db8::1", "via <IPV6_1>", id="ipv6"),
        pytest.param("mac 00:00:5e:00:53:01", "mac <MAC_1>", id="mac-colons"),
        pytest.param("peer 00-00-5E-00-53-02", "peer <MAC_1>", id="mac-dashes-uppercase"),
        pytest.param("password=hunter2", "password=<SECRET_1>", id="secret-key-value"),
        pytest.param(
            "Authorization: Bearer abc123.def456",
            "Authorization: Bearer <SECRET_1>",
            id="secret-bearer",
        ),
        pytest.param('ssid="Example Net"', 'ssid="<SECRET_1>"', id="secret-quoted"),
        pytest.param("modem 000000000000002", "modem <IMEI_1>", id="imei"),
    ],
)
def test_redact_masks_each_kind(text, expected):
    # A fresh Redactor per row, so every placeholder is number 1 of its kind.
    redactor = redact.Redactor()

    assert redactor.redact(text, line_no=1) == expected


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("app version 1.2.3", id="app-version"),
        pytest.param("Android 14", id="android-version"),
        pytest.param("next run at 10:00:05", id="time"),
        pytest.param("\tat com.example.app.Net.connect(Net.java:42)", id="stack-frame"),
        pytest.param("build 0x7f12ab34", id="hex-number"),
        pytest.param("object com.example.Foo@7d4793a8", id="java-object-id"),
        pytest.param("android::hardware::IBinder", id="cpp-namespace"),
        pytest.param("00:11:22:33:44", id="mac-five-pairs"),
        pytest.param("id 1234567890123456", id="sixteen-digits"),
        pytest.param("999.1.1.1", id="invalid-ipv4"),
        pytest.param("package com.example.app", id="package"),
        pytest.param("author=Jane", id="key-prefix-author"),
    ],
)
def test_redact_leaves_lookalikes_unchanged(text):
    # Values that look like a masked kind but are not private. Each row guards against one false
    # positive: masking them would hide useful context (versions, times, stack frames) from the
    # model. Keys are whole words, so "auth" does not match "author".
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


# --- Redactor.redactions ----------------------------------------------------------------


@todo
def test_redactions_list_each_value_with_its_lines():
    # TODO: "192.0.2.10" on lines 4, 3 and 4 again -> one Redaction("<IPV4_1>", "IPV4",
    #   "192.0.2.10", (3, 4)): line numbers sorted, each once.
    ...


@todo
def test_redactions_sort_numbers_as_numbers():
    # TODO: ten different IPv4 values (192.0.2.1 to 192.0.2.10): the placeholders come out
    #   <IPV4_1> ... <IPV4_9>, <IPV4_10>, not <IPV4_1>, <IPV4_10>, <IPV4_2>.
    ...


# --- redact_records ---------------------------------------------------------------------


@todo
def test_redact_records_leaves_no_fake_value(kept_records):
    # TODO: no value of FAKE_VALUES appears in any message or continuation text of the result.
    #   This is the local half of acceptance criterion 5 (the payload test comes with llm.py).
    ...


@todo
def test_redact_records_masks_continuation_lines(kept_records):
    # TODO: line 13 (a continuation line of record 12) becomes "... cannot reach <IPV4_2>":
    #   the same placeholder as 198.51.100.7 on line 3.
    ...


@todo
def test_redact_records_keeps_line_numbers_and_header(kept_records):
    # TODO: same number of records; line_no, timestamp, pid, tid, level and tag unchanged; the
    #   continuation line numbers unchanged. Lines 15-17 (look-alikes only) are unchanged.
    ...


@todo
def test_redact_records_does_not_modify_the_input(kept_records):
    # TODO: keep the original messages before the call; afterwards kept_records still has
    #   them, and the result's records are different objects.
    ...


@todo
def test_redact_records_keeps_repeat_count_and_rules():
    # TODO: a KeptRecord with repeat_count=3, last_line_no=4 and rules=("my-rule",) keeps all
    #   three after redaction; only the record's text changes.
    ...


@todo
def test_redact_records_on_empty_input():
    # TODO: redact_records([]) gives no records and no redactions.
    ...
