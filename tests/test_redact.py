"""Unit tests for redact.py.

Tests marked `todo` cover functions that are not implemented yet and are skipped; remove the
marker when you start on one. The fixture is hand-written with made-up values only (reserved
documentation ranges, example.com; see tests/fixtures/README.md). Unit tests never call the API.
"""

from pathlib import Path

import pytest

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


@todo
def test_redact_masks_each_kind():
    # TODO: parametrize (text, expected) with ids, one row per kind, each with a fresh Redactor:
    #   "mail user@example.com"     -> "mail <EMAIL_1>"
    #   "to 192.0.2.10"             -> "to <IPV4_1>"
    #   "via 2001:db8::1"           -> "via <IPV6_1>"
    #   "mac 00:00:5e:00:53:01"     -> "mac <MAC_1>"   (and a row with "-" separators)
    #   "password=hunter2"          -> "password=<SECRET_1>"
    #   "Authorization: Bearer abc" -> "Authorization: Bearer <SECRET_1>"
    #   'ssid="Example Net"'        -> 'ssid="<SECRET_1>"'
    #   "modem 000000000000002"     -> "modem <IMEI_1>"
    ...


@todo
def test_redact_leaves_lookalikes_unchanged():
    # TODO: parametrize text with ids; redact(text) == text and redactions() is empty:
    #   "app version 1.2.3", "Android 14", "next run at 10:00:05", "(Net.java:42)",
    #   "build 0x7f12ab34", "object com.example.Foo@7d4793a8", "android::hardware::IBinder",
    #   "id 1234567890123456" (16 digits: not an IMEI), "999.1.1.1" (not a valid IPv4),
    #   "package com.example.app".
    ...


@todo
def test_same_value_gets_the_same_placeholder():
    # TODO: one Redactor, two calls with "192.0.2.10" on lines 3 and 4: both give <IPV4_1>.
    ...


@todo
def test_numbers_count_per_kind_in_order_of_first_appearance():
    # TODO: one Redactor: "192.0.2.10" -> <IPV4_1>, "user@example.com" -> <EMAIL_1> (each kind
    #   starts at 1), "198.51.100.7" -> <IPV4_2>.
    ...


@todo
def test_first_kind_in_kinds_order_wins():
    # TODO: "token=192.0.2.10" -> "token=<SECRET_1>": the key-value pattern runs before IPv4,
    #   so the value is masked once, as a secret, and no <IPV4_n> is created.
    ...


@todo
def test_placeholders_are_not_masked_again():
    # TODO: with one Redactor, redact the redacted text again: the result is the same and
    #   redactions() has not grown. Use a text with every kind, so each placeholder is checked
    #   against every later pattern.
    ...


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
