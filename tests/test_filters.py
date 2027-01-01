"""Unit tests for rules.py and filters.py.

The sample log is hand-written with made-up values (see tests/fixtures/README.md). Unit tests
never call the API.
"""

from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from logcat_digest import filters, rules
from logcat_digest.parser import LogRecord, parse_lines

# Line numbers (1-based) are noted below; tests refer to them.
SAMPLE_LOG = """\
12-04 10:00:00.000   100   100 I init: boot completed
12-04 10:00:01.000   200   210 D Noise: heartbeat
12-04 10:00:02.000   200   210 D Noise: heartbeat
12-04 10:00:03.000   200   210 D Noise: heartbeat
12-04 10:00:04.000   300   300 W WifiService: disconnected from example-network
12-04 10:00:05.000   400   400 E AndroidRuntime: FATAL EXCEPTION: main
12-04 10:00:05.000   400   400 E AndroidRuntime: Process: com.example.app, PID: 400
12-04 10:00:05.000   400   400 E AndroidRuntime: java.lang.IllegalStateException: example
12-04 10:00:05.000   400   400 E AndroidRuntime: \tat com.example.app.Main.run(Main.java:10)
12-04 10:00:06.000   200   210 I Noise: unrelated info line
12-04 10:00:07.000   680  2659 E ActivityManager: ANR in com.example.slow
12-04 10:00:07.000   680  2659 E ActivityManager: PID: 500
12-04 10:00:07.000   680  2659 E ActivityManager: Reason: executing service com.example/.Svc
12-04 10:00:07.001   200   210 D Noise: heartbeat
12-04 10:00:07.002   680  2659 E ActivityManager: Load: 1.0 / 1.0 / 1.0
12-04 10:00:08.000   200   210 D Noise: heartbeat
"""
#  1      info line, below the default level W
#  2-4    the same debug line three times (repeat collapsing)
#  5      warning from another tag (passes level W, not E)
#  6-9    crash block (always kept)
# 10      unrelated info line
# 11-13   ANR block, same pid/tid/tag
# 14      other pid in the middle of the ANR block (a gap of 1: `follow` skips it, so it is inside)
# 15      last line of the ANR block
# 16      noise after the blocks


@pytest.fixture
def records():
    # A fixed year: threadtime has none, and a test must not depend on today's date.
    return parse_lines(SAMPLE_LOG.splitlines(keepends=True), year=2024)


def only_block(blocks, rule_name):
    """Helper: the single block of `rule_name`; fails if there is not exactly one."""
    found = [b for b in blocks if b.rule == rule_name]
    assert len(found) == 1, f"expected one {rule_name!r} block, got {len(found)}"
    return found[0]


def matching_lines(records, rule):
    """Helper: line numbers of the records that `rule` matches."""
    return {r.line_no for r in records if filters.rule_matches(rule, r)}


def run_filter(records, rule_set=None, **option_kwargs):
    """Helper: run filter_records with the built-in rules unless others are given."""
    options = filters.FilterOptions(**option_kwargs)
    return filters.filter_records(
        records, rules.BUILTIN_RULES if rule_set is None else rule_set, options
    )


def at(second):
    """Helper: a SAMPLE_LOG timestamp, 12-04 10:00:<second> in the fixture's year."""
    return datetime(2024, 12, 4, 10, 0, second)


def collapse_summary(kept):
    """Helper: (line_no, repeat_count, last_line_no) of each KeptRecord, in order."""
    return [(k.record.line_no, k.repeat_count, k.last_line_no) for k in kept]


def kept_lines(result):
    """Helper: line numbers of the records in a FilterResult, in order."""
    return [k.record.line_no for k in result.records]


# --- rules.py ---------------------------------------------------------------------------

# Rule validation, in the order of the checks in Rule.__post_init__, each check's rejected
# cases first, then its accepted ones. A rejected rule must fail when it is built, and the error
# must name the rule ("my-rule"), so a user with 20 rules knows which one is broken. The
# blank-name case cannot name it, so it checks the reason.


@pytest.mark.parametrize("name", ["", "   ", "\t"])
def test_blank_rule_name_is_rejected(name):
    with pytest.raises(ValueError, match="name cannot be empty"):
        rules.Rule(name=name, match=rules.Match(tag="tag", message="message"))


@pytest.mark.parametrize(
    ("tag", "message"),
    [(None, None), ("", None), (None, ""), ("", ""), ("", "x"), ("X", ""), (" ", "x"), ("X", " ")],
)
def test_rule_without_or_empty_tag_and_message_is_rejected(tag, message):
    with pytest.raises(ValueError, match="my-rule"):
        rules.Rule(
            name="my-rule",
            match=rules.Match(tag=tag, message=message),
        )


@pytest.mark.parametrize("tag", ["AndroidRuntime ", " AndroidRuntime", "\tAndroidRuntime\n"])
@pytest.mark.parametrize("regex", [False, True], ids=["plain", "regex"])
def test_rule_with_whitespace_around_tag_is_rejected(tag, regex):
    # The parser strips whitespace around log tags, so such a tag could never match.
    with pytest.raises(ValueError, match="my-rule.*whitespace"):
        rules.Rule(name="my-rule", match=rules.Match(tag=tag, message="x", regex=regex))


def test_rule_with_whitespace_around_message_is_accepted():
    # Must not raise: a message is a substring, so "ANR in " (with a trailing space) is valid.
    rules.Rule(name="my-rule", match=rules.Match(message=" ANR in "))


def test_rule_with_unknown_kind_is_rejected():
    with pytest.raises(ValueError, match="my-rule"):
        rules.Rule(name="my-rule", match=rules.Match(tag="tag", message="message"), kind="other")


@pytest.mark.parametrize(
    ("min_count", "within"),
    [
        (None, timedelta(minutes=10)),
        (3, None),
        (1, timedelta(minutes=10)),
        (3, timedelta(0)),
    ],
)
def test_repeat_rule_requires_min_count_and_within(min_count, within):
    with pytest.raises(ValueError, match="my-rule"):
        rules.Rule(
            name="my-rule",
            match=rules.Match(message="x"),
            kind="repeat",
            min_count=min_count,
            within=within,
        )


@pytest.mark.parametrize(
    ("min_count", "within"), [(3, None), (None, timedelta(minutes=10)), (3, timedelta(minutes=10))]
)
def test_match_rule_with_min_count_or_within_is_rejected(min_count, within):
    with pytest.raises(ValueError, match="my-rule"):
        rules.Rule(
            name="my-rule",
            match=rules.Match(message="x"),
            kind="match",
            min_count=min_count,
            within=within,
        )


@pytest.mark.parametrize(
    ("before", "after"),
    [(-1, 10), (10, -1), (-1, -1)],
)
def test_rule_with_context_before_or_after_negative_is_rejected(before, after):
    with pytest.raises(ValueError, match="my-rule"):
        rules.Rule(
            name="my-rule",
            match=rules.Match(tag="tag", message="message"),
            context=rules.Context(before=before, after=after),
        )


@pytest.mark.parametrize(("tag", "message"), [("[", "x"), ("x", "[")])
def test_match_rule_with_invalid_regex_is_rejected(tag, message):
    with pytest.raises(ValueError, match="my-rule"):
        rules.Rule(
            name="my-rule",
            match=rules.Match(tag=tag, message=message, regex=True),
        )


@pytest.mark.parametrize(
    ("tag", "message"), [(r"ActivityManager", r"ANR in \S+"), (r"Activity.*", r"\S+")]
)
def test_match_rule_with_valid_regex_is_accepted(tag, message):
    rule = rules.Rule(
        name="my-rule",
        match=rules.Match(tag=tag, message=message, regex=True),
    )
    assert rule.match.tag == tag
    assert rule.match.message == message
    assert rule.match.regex


@pytest.mark.parametrize("min_level", ["X", "e", "", " "])
def test_match_rule_with_invalid_min_level_is_rejected(min_level):
    with pytest.raises(ValueError, match="my-rule"):
        rules.Rule(
            name="my-rule",
            match=rules.Match(tag="tag", message="message", min_level=min_level),
        )


def test_plain_match_rule_is_accepted():
    # Must not raise; `kind` is left at its default ("match").
    rules.Rule(name="my-rule", match=rules.Match(tag="tag", message="message"))


def test_plain_repeat_rule_is_accepted():
    # Must not raise; min_count=2 is the lowest value the check allows.
    rules.Rule(
        name="my-rule",
        match=rules.Match(tag="tag", message="message"),
        kind="repeat",
        min_count=2,
        within=timedelta(minutes=10),
    )


# Built-in rules.


def test_builtin_rule_names_are_unique():
    names = [r.name for r in rules.BUILTIN_RULES]
    duplicates = [name for name, count in Counter(names).items() if count > 1]
    assert duplicates == []


@pytest.mark.parametrize("name", ["crash", "anr", "tombstone", "fatal_signal"])
def test_critical_builtin_rules_are_always_keep(name):
    by_name = {r.name: r for r in rules.BUILTIN_RULES}
    assert name in by_name, f"built-in rule {name!r} is missing"
    assert by_name[name].always_keep


# --- level_at_least -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("level", "minimum", "expected"),
    [("E", "W", True), ("W", "W", True), ("I", "W", False), ("V", "F", False), ("F", "V", True)],
)
def test_level_at_least(level, minimum, expected):
    assert filters.level_at_least(level, minimum) == expected


@pytest.mark.parametrize(
    ("level", "minimum"), [("", "W"), ("X", "W"), ("W", "X"), ("VD", "W"), ("e", "W")]
)
def test_level_at_least_rejects_unknown_levels(level, minimum):
    with pytest.raises(ValueError):
        filters.level_at_least(level, minimum)


# --- rule_matches -----------------------------------------------------------------------
# Each test checks one matching rule from rules.Match and compares the set of matching line
# numbers, so a failure reads "{5, 9} != {5}" and the SAMPLE_LOG notes say what line 9 is.


def test_rule_matches_message_substring(records):
    # "disconnected" is only part of line 5's message, so a match proves substring, not
    # equality. Message-only rule: the built-in rules also check tag and level.
    rule = rules.Rule(name="my-rule", match=rules.Match(message="disconnected"))

    assert matching_lines(records, rule) == {5}


@pytest.mark.parametrize(
    ("tag", "message", "expected"),
    [
        ("ActivityManager", "ANR in", {11}),
        ("AndroidRuntime", "ANR in", set()),
        ("ActivityManager", "FATAL EXCEPTION", set()),
    ],
    ids=["both-match", "tag-differs", "message-differs"],
)
def test_rule_matches_requires_all_given_fields(records, tag, message, expected):
    # Each field alone matches some record, so an empty result can only mean AND.
    rule = rules.Rule(name="my-rule", match=rules.Match(tag=tag, message=message))

    assert matching_lines(records, rule) == expected


@pytest.mark.parametrize(
    ("min_level", "expected"),
    [("W", set()), ("D", {2, 3, 4, 14, 16})],
    ids=["below-min-level", "at-min-level"],
)
def test_rule_matches_respects_min_level(records, min_level, expected):
    # The heartbeat lines are all D: the same rule matches all of them or none, depending
    # only on min_level. The "D" case stops a rule_matches that rejects everything.
    rule = rules.Rule(name="my-rule", match=rules.Match(message="heartbeat", min_level=min_level))

    assert matching_lines(records, rule) == expected


@pytest.mark.parametrize(
    ("tag", "message", "expected"),
    [
        ("Activity", None, set()),
        ("Activity.*", "ANR in", {11}),
        (None, r"PID: \d+", {7, 12}),
    ],
    ids=["tag-fullmatch", "tag-pattern", "message-search"],
)
def test_rule_matches_regex(records, tag, message, expected):
    # Tag uses fullmatch: "Activity" must not match "ActivityManager".
    # Message uses search: line 7 has "PID: 400" in the middle of its message.
    rule = rules.Rule(name="my-rule", match=rules.Match(tag=tag, message=message, regex=True))

    assert matching_lines(records, rule) == expected


def test_rule_matches_ignores_continuation_lines():
    # SAMPLE_LOG has no continuation lines, so this test builds its own input: the trigger
    # text appears only on a line the parser attaches to the previous record.
    log = [
        "12-04 10:00:00.000   400   400 E AndroidRuntime: Process died\n",
        "FATAL EXCEPTION on a continuation line\n",
    ]
    records = parse_lines(log, year=2024)
    assert records[0].continuation, "setup: the second line must be a continuation line"
    rule = rules.Rule(name="my-rule", match=rules.Match(message="FATAL EXCEPTION"))

    assert matching_lines(records, rule) == set()


# --- blocks -----------------------------------------------------------------------------


def test_crash_block_covers_the_whole_stack_trace(records):
    # The built-in crash rule: `follow` keeps the three frame lines after the trigger
    # (same pid/tid/tag) and stops there; nothing else in SAMPLE_LOG is from that thread.
    blocks = filters.find_blocks(records, rules.BUILTIN_RULES)
    crash = only_block(blocks, "crash")
    assert (crash.first_line, crash.last_line) == (6, 9)
    assert crash.always_keep


# A native crash in the shape of the eval case (DESIGN.md, "Rules for native service crashes
# ..."), made-up values: the crashed process acme_svc (pid 4101), crash_dump64 (pid 4150).
TOMBSTONE_LOG = """\
12-04 11:00:00.000  4101  4101 F libc    : Fatal signal 11 (SIGSEGV), code 1 (SEGV_MAPERR), tid 4101
12-04 11:00:00.020  4150  4150 I crash_dump64: performing dump of process 4101
12-04 11:00:00.030  4150  4150 F DEBUG   : *** *** *** *** *** *** *** *** *** *** *** ***
12-04 11:00:00.030  4150  4150 F DEBUG   : Cmdline: /vendor/bin/acme_svc
12-04 11:00:00.030  4150  4150 F DEBUG   : pid: 4101, tid: 4101, name: acme_svc  >>> acme_svc <<<
12-04 11:00:00.030  4150  4150 F DEBUG   : signal 11 (SIGSEGV), code 1 (SEGV_MAPERR), fault addr 0x0
12-04 11:00:00.030  4150  4150 F DEBUG   :
12-04 11:00:00.031   300   300 W WifiService: disconnected from example-network
12-04 11:00:00.032  4150  4150 F DEBUG   : backtrace:
12-04 11:00:00.032  4150  4150 F DEBUG   :     #00 pc 0000000000001234  /vendor/bin/acme_svc (main)
12-04 11:00:00.040   390   390 E tombstoned: Tombstone written to: tombstone_00
12-04 11:00:01.000   200   210 D Noise: heartbeat
"""
#  1      the crashed process's libc line: the `fatal_signal` block, exactly this line
#  2      crash_dump64 starts, other tag: before the report, not in any block
#  3      "F DEBUG: *** ..." trigger: the `tombstone` block starts here
#  4-6    report lines, same pid/tid/tag
#  7      an empty report line (written without the trailing space, which ruff rejects; the
#         parser reads both the same way): inside the block
#  8      another pid in the middle of the report (a gap of 1, within FOLLOW_MAX_GAP): inside
#  9-10   the backtrace: line 10 is the last line of the `tombstone` block
# 11      "Tombstone written to", another pid: after the report, outside
# 12      noise after the blocks


@pytest.fixture
def tombstone_records():
    # A fixed year: threadtime has none, and a test must not depend on today's date.
    return parse_lines(TOMBSTONE_LOG.splitlines(keepends=True), year=2024)


def test_tombstone_block_covers_the_whole_report(tombstone_records):
    # `follow` keeps the report from the "***" trigger (3) to the last DEBUG line (10): the
    # empty line 7 and the other-pid line 8 are inside, "Tombstone written to" (11) is not.
    # The libc line (1) comes from the crashed process, so it is a block of its own.
    blocks = filters.find_blocks(tombstone_records, rules.BUILTIN_RULES)
    tombstone = only_block(blocks, "tombstone")
    assert (tombstone.first_line, tombstone.last_line) == (3, 10)
    assert tombstone.always_keep

    fatal_signal = only_block(blocks, "fatal_signal")
    assert (fatal_signal.first_line, fatal_signal.last_line) == (1, 1)
    assert fatal_signal.always_keep


@pytest.mark.parametrize(
    ("rule_name", "line", "expected"),
    [
        ("tombstone", "12-04 11:00:00.030  4150  4150 F DEBUG   : *** *** ***", {1}),
        ("tombstone", "12-04 11:00:00.030  4150  4150 F MyApp   : *** *** ***", set()),
        ("tombstone", "12-04 11:00:00.030  4150  4150 I DEBUG   : *** *** ***", set()),
        ("fatal_signal", "12-04 11:00:00.000  4101  4101 F libc    : Fatal signal 11", {1}),
        ("fatal_signal", "12-04 11:00:00.000  4101  4101 F MyApp   : Fatal signal 11", set()),
        ("fatal_signal", "12-04 11:00:00.000  4101  4101 W libc    : Fatal signal 11", set()),
    ],
)
def test_native_crash_rules_ignore_lines_from_other_tags_and_levels(rule_name, line, expected):
    # Both rules are always_keep, so a banner or a test message with the same text must not
    # open a block: the tag and min_level "F" decide. Each rejected case changes one of them;
    # the accepted case shows the test can fail.
    rule = {r.name: r for r in rules.BUILTIN_RULES}[rule_name]
    records = parse_lines([line + "\n"], year=2024)
    assert matching_lines(records, rule) == expected


def test_native_crash_survives_a_narrow_tag_and_high_level_filter(tombstone_records):
    # Like test_crash_survives_a_narrow_tag_and_high_level_filter for a Java crash: a tag that
    # matches nothing drops every unprotected line. Left are the libc line (1) and the whole
    # report (3-10), including the other-tag line 8 inside it; 2, 11 and 12 are dropped.
    result = run_filter(tombstone_records, min_level="E", tags=("Nothing",))

    assert kept_lines(result) == [1, 3, 4, 5, 6, 7, 8, 9, 10]


# Low-memory kills (rule low_memory_kill).

# Lmkd kills in the shape of the low-memory eval case, made-up values. The kill lines are
# shortened (the real ones go on with "to free ...kB rss, ...; reason: ..."), so they fit
# ruff's line length; the rule matches only the tag, "Kill" and the level.
LOW_MEMORY_LOG = """\
12-04 12:00:00.000   300   300 W WifiService: disconnected from example-network
12-04 12:00:01.000   318   318 I lowmemorykiller: Kill 'com.example.a' (4201), oom_score_adj 975
12-04 12:00:01.100   733   750 I ActivityManager: Process com.example.a (pid 4201) has died: cch
12-04 12:00:01.100   488   488 I Zygote  : Process 4201 exited due to signal 9 (Killed)
12-04 12:00:05.000   318   318 I lowmemorykiller: Kill 'com.example.b' (4230), oom_score_adj 950
12-04 12:00:06.000   318   318 D lowmemorykiller: Kill candidate com.example.c (4240)
"""
#  1      noise, level W: passes the default level filter on its own
#  2      lmkd kill, level I: a `low_memory_kill` block, exactly this line
#  3      ActivityManager "has died" for the same process, other tag: no block
#  4      Zygote "exited ... (Killed)", other tag, contains "Kill": no block
#  5      a second lmkd kill, 4 s later: a second one-line block
#  6      lmkd debug line containing "Kill", level D: below min_level "I", no block


@pytest.fixture
def low_memory_records():
    # A fixed year: threadtime has none, and a test must not depend on today's date.
    return parse_lines(LOW_MEMORY_LOG.splitlines(keepends=True), year=2024)


def test_low_memory_kill_blocks_are_the_kill_lines_alone(low_memory_records):
    # Each kill (2, 5) is a block of its own, one line long: the "has died" (3) and Zygote (4)
    # lines have other tags, and the debug line (6) is below min_level "I". The whole list is
    # compared, so an extra block fails too. Not always_keep: the blocks respect the time window.
    blocks = filters.find_blocks(low_memory_records, rules.BUILTIN_RULES)
    kills = [b for b in blocks if b.rule == "low_memory_kill"]
    assert [(b.first_line, b.last_line) for b in kills] == [(2, 2), (5, 5)]
    assert not any(b.always_keep for b in kills)


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("12-04 12:00:01.000   318   318 I lowmemorykiller: Kill 'com.example.a' (4201)", {1}),
        ("12-04 12:00:01.000   318   318 I ActivityManager: Kill 'com.example.a' (4201)", set()),
        ("12-04 12:00:01.000   318   318 D lowmemorykiller: Kill 'com.example.a' (4201)", set()),
        (
            "12-04 12:00:01.100   488   488 I Zygote  : "
            "Process 4201 exited due to signal 9 (Killed)",
            set(),
        ),
    ],
)
def test_low_memory_kill_ignores_lines_from_other_tags_and_levels(line, expected):
    # The block bypasses --level and --tag, so a line the rule matches by mistake is sent even
    # when the user filtered it out. The tag and min_level "I" decide: the second case changes
    # only the tag, the third only the level, and the accepted first case shows the test can
    # fail. The last case is the realistic false match: Zygote logs it after every kill, and
    # "Killed" contains "Kill".
    rule = {r.name: r for r in rules.BUILTIN_RULES}["low_memory_kill"]
    records = parse_lines([line + "\n"], year=2024)
    assert matching_lines(records, rule) == expected


def test_low_memory_kill_survives_the_default_level_but_not_the_time_window(low_memory_records):
    # Default options (built-in rules, level W): the kills 2 and 5 are level I but kept by the
    # rule; the "has died" (3) and Zygote (4) lines, level I without a rule, and the debug line
    # (6) are dropped. Line 1 is W noise and passes on its own.
    result = run_filter(low_memory_records)
    assert kept_lines(result) == [1, 2, 5]

    # A window from 12:00:02 drops line 1 and the first kill (12:00:01): the rule is not
    # always_keep, so its block stays inside --since/--until. With always_keep, line 2 would stay.
    result = run_filter(low_memory_records, since=datetime(2024, 12, 4, 12, 0, 2))
    assert kept_lines(result) == [5]


def test_follow_attaches_same_thread_lines_across_other_pids(records):
    # `follow` skips the other-pid line 14 (a gap of 1, within FOLLOW_MAX_GAP), so it is
    # inside the block. Line 16 comes after the last same-thread record, so it is not.
    blocks = filters.find_blocks(records, rules.BUILTIN_RULES)
    anr = only_block(blocks, "anr")
    assert (anr.first_line, anr.last_line) == (11, 15)


def test_follow_stops_after_a_gap_longer_than_the_limit():
    # The line after a gap of exactly FOLLOW_MAX_GAP (line gap + 2) is inside the block; the
    # line after a gap of FOLLOW_MAX_GAP + 1 is not. `after` is large so only the gap ends it.
    gap = filters.FOLLOW_MAX_GAP
    same = "12-04 10:00:00.000   100   100 E Trig: {}\n"
    other = "12-04 10:00:00.000   200   200 I Other: noise\n"
    log = (
        [same.format("START")]
        + [other] * gap
        + [same.format("after a gap at the limit")]
        + [other] * (gap + 1)
        + [same.format("after a gap over the limit")]
    )
    records = parse_lines(log, year=2024)
    rule = rules.Rule(
        name="my-rule",
        match=rules.Match(message="START"),
        context=rules.Context(after=100, follow=True),
    )

    blocks = filters.find_blocks(records, (rule,))
    block = only_block(blocks, "my-rule")
    assert (block.first_line, block.last_line) == (1, gap + 2)


def test_rule_without_follow_ends_after_exactly_after_records(records):
    # Without `follow` the window alone sets the block, whoever logged the lines. Trigger on
    # line 6: before=1 starts it at line 5, after=5 ends it at line 11. Lines 10 and 11 are
    # from other threads; with `follow` the block would end at line 9.
    rule = rules.Rule(
        name="my-rule",
        match=rules.Match(message="FATAL EXCEPTION"),
        context=rules.Context(before=1, after=5),
    )

    block = only_block(filters.find_blocks(records, (rule,)), "my-rule")
    assert (block.first_line, block.last_line) == (5, 11)


# --- apply_basic_filters ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("option_kwargs", "expected"),
    [
        # Level.
        ({}, {5, 6, 7, 8, 9, 11, 12, 13, 15}),
        ({"min_level": "V"}, set(range(1, 17))),
        ({"min_level": "E"}, {6, 7, 8, 9, 11, 12, 13, 15}),
        # Tags: exact match, any of the given tags.
        ({"min_level": "V", "tags": ("Noise",)}, {2, 3, 4, 10, 14, 16}),
        ({"min_level": "V", "tags": ("WifiService", "AndroidRuntime")}, {5, 6, 7, 8, 9}),
        ({"min_level": "V", "tags": ("Nois",)}, set()),
        # Time window: half-open. Line 5 is at exactly `since`, line 10 at exactly `until`.
        ({"min_level": "V", "since": at(4), "until": at(6)}, {5, 6, 7, 8, 9}),
        ({"min_level": "V", "since": at(7)}, {11, 12, 13, 14, 15, 16}),
        ({"min_level": "V", "until": at(1)}, {1}),
        # All filters must pass: the Noise lines are below E.
        ({"min_level": "E", "tags": ("ActivityManager", "Noise")}, {11, 12, 13, 15}),
    ],
    ids=[
        "default-level-W",
        "level-V",
        "level-E",
        "tag",
        "tags-several",
        "tag-is-exact",
        "time-window",
        "since-only",
        "until-only",
        "all-combined",
    ],
)
def test_apply_basic_filters_with_options(records, option_kwargs, expected):
    # Options not in `option_kwargs` keep their FilterOptions defaults.
    options = filters.FilterOptions(**option_kwargs)

    kept = filters.apply_basic_filters(records, options, keep=set())
    # A sorted list, not a set: the records must also stay in their original order.
    assert [r.line_no for r in kept] == sorted(expected)


def test_apply_basic_filters_keeps_records_in_keep(records):
    # Options that drop every record, so only `keep` can explain what is left. `keep` holds
    # line numbers, the same identity as Block.first_line/last_line.
    options = filters.FilterOptions(min_level="F", tags=("Nothing",))

    kept = filters.apply_basic_filters(records, options, keep={2, 3})
    assert [r.line_no for r in kept] == [2, 3]


# --- collapse_repeats -------------------------------------------------------------------


def test_collapse_repeats_counts_a_run(records):
    # Lines 2-4 are the same heartbeat: one record, ×3. Lines 14 and 16 are the same heartbeat
    # too, but line 15 is between them, so they stay apart.
    kept = [filters.KeptRecord(r) for r in records]

    collapsed = filters.collapse_repeats(kept, protected=set())
    assert collapse_summary(collapsed) == (
        [(1, 1, None), (2, 3, 4)] + [(n, 1, None) for n in range(5, 17)]
    )


FIRST = "12-04 10:00:00.000   100   100 D Tag: hello\n"


@pytest.mark.parametrize(
    ("second", "expected"),
    [
        ("12-04 10:00:01.000   100   100 D Tag: hello\n", [(1, 2, 2)]),
        ("12-04 10:00:00.000   100   101 D Tag: hello\n", [(1, 2, 2)]),
        ("12-04 10:00:00.000   101   100 D Tag: hello\n", [(1, 1, None), (2, 1, None)]),
        ("12-04 10:00:00.000   100   100 D Other: hello\n", [(1, 1, None), (2, 1, None)]),
        ("12-04 10:00:00.000   100   100 I Tag: hello\n", [(1, 1, None), (2, 1, None)]),
        ("12-04 10:00:00.000   100   100 D Tag: hello!\n", [(1, 1, None), (2, 1, None)]),
    ],
    ids=[
        "only-timestamp-differs",
        "only-tid-differs",
        "pid-differs",
        "tag-differs",
        "level-differs",
        "message-differs",
    ],
)
def test_collapse_repeats_keeps_records_that_differ_apart(second, expected):
    # Two records that differ only in the timestamp or the tid (a thread pool) are collapsed;
    # any other difference keeps them apart. A different pid is a process restart.
    records = parse_lines([FIRST, second], year=2024)

    collapsed = filters.collapse_repeats([filters.KeptRecord(r) for r in records], protected=set())
    assert collapse_summary(collapsed) == expected


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        ([FIRST, "\tat A\n", FIRST, "\tat B\n"], [(1, 1, None), (3, 1, None)]),
        ([FIRST, "\tat A\n", FIRST, "\tat A\n"], [(1, 2, 3)]),
    ],
    ids=["different-text", "same-text"],
)
def test_collapse_repeats_compares_continuation_text_only(lines, expected):
    # Continuation lines are (line_no, text) pairs. Only the text is compared: the line numbers
    # always differ, so comparing whole pairs would never collapse "same-text".
    records = parse_lines(lines, year=2024)

    collapsed = filters.collapse_repeats([filters.KeptRecord(r) for r in records], protected=set())
    assert collapse_summary(collapsed) == expected


def test_collapse_repeats_keeps_records_with_different_rules_apart():
    # The same line, once selected by a rule and once not: collapsing would lose the label.
    first, second = parse_lines([FIRST, FIRST], year=2024)
    kept = [filters.KeptRecord(first, rules=("my-rule",)), filters.KeptRecord(second)]

    collapsed = filters.collapse_repeats(kept, protected=set())
    assert collapse_summary(collapsed) == [(1, 1, None), (2, 1, None)]


def test_collapse_repeats_never_collapses_protected_records(records):
    # Lines 2-4 are the same heartbeat, but line 3 is protected: it is not collapsed and it ends
    # the run, so lines 2 and 4 stay apart too.
    kept = [filters.KeptRecord(r) for r in records[1:4]]

    collapsed = filters.collapse_repeats(kept, protected={3})
    assert collapse_summary(collapsed) == [(2, 1, None), (3, 1, None), (4, 1, None)]


# --- filter_records ---------------------------------------------------------------------


def test_default_level_drops_info_and_debug_noise(records):
    # The default level W drops lines 1-4, 10 and 16 (I and D). Line 14 (D) is kept: it is
    # inside the always_keep ANR block.
    result = run_filter(records)

    assert kept_lines(result) == [5, 6, 7, 8, 9, 11, 12, 13, 14, 15]


def test_crash_survives_a_narrow_tag_and_high_level_filter(records):
    # Level F and a tag that matches nothing drop every line that is not protected: only the
    # always_keep blocks are left, the crash (6-9) and the ANR (11-15).
    result = run_filter(records, min_level="F", tags=("Nothing",))

    assert kept_lines(result) == [6, 7, 8, 9, 11, 12, 13, 14, 15]


def test_anr_block_is_kept_whole_even_with_level_error(records):
    # Acceptance criterion 6, on the sample log. At level E the ANR lines pass by themselves,
    # except the D line 14 from another process: it is kept only because the block is protected,
    # so the report stays whole (11-15). Line 5 (W) is dropped.
    result = run_filter(records, min_level="E")

    assert kept_lines(result) == [6, 7, 8, 9, 11, 12, 13, 14, 15]


def test_overlapping_blocks_keep_each_line_once(records):
    # Blocks are not merged: filter_records keeps a set of line numbers and a set of rule
    # names per line. A rule on "PID: 400" (line 7) with after=3 gives the block 7-10, which
    # overlaps the crash block 6-9. Each line is kept once and lists every rule that selected
    # it. Lines 3-4 are missing only because they are collapsed into line 2.
    rule = rules.Rule(
        name="my-rule", match=rules.Match(message="PID: 400"), context=rules.Context(after=3)
    )
    result = run_filter(records, min_level="V", rule_set=rules.BUILTIN_RULES + (rule,))

    assert kept_lines(result) == [1, 2, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16]
    labels = {k.record.line_no: k.rules for k in result.records}
    assert labels[6] == ("crash",)
    assert [labels[line] for line in (7, 8, 9)] == [("crash", "my-rule")] * 3
    assert labels[10] == ("my-rule",)


def test_rule_labels_list_each_rule_once(records):
    # A rule on "heartbeat" with after=1 triggers on lines 2, 3 and 4, so its blocks 2-3, 3-4
    # and 4-5 overlap: lines 3 and 4 are each in two blocks of the same rule. A set per line
    # lists the rule once. With a list, lines 3-4 would get ("my-rule", "my-rule") and line 2
    # ("my-rule",): different labels, so the three heartbeats would not even collapse.
    rule = rules.Rule(
        name="my-rule", match=rules.Match(message="heartbeat"), context=rules.Context(after=1)
    )
    result = run_filter(records, min_level="V", rule_set=rules.BUILTIN_RULES + (rule,))

    kept = {k.record.line_no: k for k in result.records}
    assert (kept[2].repeat_count, kept[2].last_line_no, kept[2].rules) == (3, 4, ("my-rule",))


def test_original_line_numbers_are_preserved(records):
    # Filtering drops lines but never renumbers: each kept record keeps its line number from
    # SAMPLE_LOG, so the report can point back to the original log. Level E drops lines 1-5,
    # 10 and 16, leaving gaps.
    result = run_filter(records, min_level="E")

    assert kept_lines(result) == [6, 7, 8, 9, 11, 12, 13, 14, 15]
    sample_lines = SAMPLE_LOG.splitlines()
    for kept in result.records:
        assert kept.record.message in sample_lines[kept.record.line_no - 1]


def test_repeated_lines_are_collapsed_with_a_counter(records):
    # Through the whole stage: at level D the three heartbeats 2-4 become one KeptRecord that
    # starts at line 2, counts 3 and ends at line 4.
    result = run_filter(records, min_level="D")

    assert collapse_summary(result.records)[:3] == [(1, 1, None), (2, 3, 4), (5, 1, None)]


def test_since_and_until_select_a_time_window(records):
    # Level V, so only the window decides. 10:00:04-10:00:06 selects lines 5-9; `until` is
    # exclusive, so line 10 at 10:00:06 is out. The always_keep ANR block 11-15 lies after the
    # window but is kept anyway.
    result = run_filter(records, min_level="V", since=at(4), until=at(6))

    assert kept_lines(result) == [5, 6, 7, 8, 9, 11, 12, 13, 14, 15]


def test_rule_block_bypasses_level_and_tag(records):
    # A rule without always_keep on "disconnected" (line 5) with before=3: block 2-5. Level W
    # and a tag that matches nothing would drop lines 2-5; they pass because every block
    # bypasses level and tag. Collapsing still applies to the block: the identical heartbeats
    # 2-4 become one record.
    rule = rules.Rule(
        name="my-rule", match=rules.Match(message="disconnected"), context=rules.Context(before=3)
    )
    result = run_filter(records, rule_set=rules.BUILTIN_RULES + (rule,), tags=("Nothing",))

    assert kept_lines(result) == [2, 5, 6, 7, 8, 9, 11, 12, 13, 14, 15]
    assert collapse_summary(result.records)[0] == (2, 3, 4)


def test_rule_block_does_not_bypass_the_time_window(records):
    # The same block 2-5 with the window 10:00:03-10:00:05: lines 2-3 are before it, so only
    # 4-5 are left. Only always_keep blocks bypass the window: the crash (6-9) and the ANR
    # (11-15) stay, outside it.
    rule = rules.Rule(
        name="my-rule", match=rules.Match(message="disconnected"), context=rules.Context(before=3)
    )
    result = run_filter(
        records,
        rule_set=rules.BUILTIN_RULES + (rule,),
        tags=("Nothing",),
        since=at(3),
        until=at(5),
    )

    assert kept_lines(result) == [4, 5, 6, 7, 8, 9, 11, 12, 13, 14, 15]


def test_stats_report_every_rule_including_zero_hits(records):
    # Acceptance criterion 8: a rule that never fires is still listed, with 0. Built from
    # BUILTIN_RULES, so a later built-in rule (with 0 hits here) does not break the test.
    rule = rules.Rule(name="my-rule", match=rules.Match(message="Bluetooth"))
    result = run_filter(records, rule_set=rules.BUILTIN_RULES + (rule,))

    zeros = {builtin.name: 0 for builtin in rules.BUILTIN_RULES} | {"my-rule": 0}
    assert result.stats.rule_hits == zeros | {"crash": 1, "anr": 1}
    assert result.stats.rule_lines == zeros | {"crash": 4, "anr": 5}


def test_stats_count_a_hit_even_when_the_window_drops_its_lines(records):
    # The rule fires on line 5 (10:00:04), before the window: one hit, but no lines kept. That
    # is how a user sees "fired, but out of the window".
    rule = rules.Rule(name="my-rule", match=rules.Match(message="disconnected"))
    result = run_filter(records, rule_set=(rule,), since=at(6))

    assert result.stats.rule_hits == {"my-rule": 1}
    assert result.stats.rule_lines == {"my-rule": 0}


def test_stats_count_continuation_lines():
    # Stats count physical lines: a record plus its continuation lines. SAMPLE_LOG has no
    # continuation lines, so this test builds its own input: a crash of 3 lines and a D record.
    # Level W drops the D record.
    log = [
        "12-04 10:00:00.000   400   400 E AndroidRuntime: FATAL EXCEPTION: main\n",
        "\tat A\n",
        "\tat B\n",
        "12-04 10:00:01.000   200   210 D Noise: x\n",
    ]
    records = parse_lines(log, year=2024)
    assert len(records) == 2, "setup: the two 'at' lines must be continuation lines"
    result = run_filter(records)

    assert (result.stats.lines_before, result.stats.lines_after) == (4, 3)


def test_stats_count_a_collapsed_record_once(records):
    # Level V keeps all 16 lines, but the heartbeats 2-4 collapse into one record of one line,
    # so 14 lines are left.
    result = run_filter(records, min_level="V")

    assert (result.stats.lines_before, result.stats.lines_after) == (16, 14)


def test_empty_input_gives_empty_result():
    # No records: no output, zero lines, and every rule is still listed with 0.
    result = filters.filter_records([], rules.BUILTIN_RULES, filters.FilterOptions())

    zeros = {rule.name: 0 for rule in rules.BUILTIN_RULES}
    assert result.records == []
    assert (result.stats.lines_before, result.stats.lines_after) == (0, 0)
    assert result.stats.rule_hits == zeros
    assert result.stats.rule_lines == zeros


# --- on the real eval case --------------------------------------------------------------

EVAL_CASE = Path(__file__).parent.parent / "evals" / "cases" / "simulator_medium_phone_api_37.txt"


def _records_by_path(path: Path) -> list[LogRecord]:
    # A fixed year: the capture has none, and the result must not depend on today's date.
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    return parse_lines(lines, year=2026)


@pytest.fixture(scope="module")
def eval_records():
    return _records_by_path(EVAL_CASE)


def test_eval_case_anr_block_ends_at_the_end_of_the_report(eval_records):
    # The ANR report is lines 479-511 (33 records). The same-thread "Killing ...: bg anr"
    # line 537 comes after 25 unrelated lines, a gap over FOLLOW_MAX_GAP, so it is outside.
    blocks = filters.find_blocks(eval_records, rules.BUILTIN_RULES)
    anr = only_block(blocks, "anr")
    assert (anr.first_line, anr.last_line) == (479, 511)


def test_eval_case_anr_is_kept_whole_at_level_error(eval_records):
    # Acceptance criterion 6: level E and a tag filter that excludes ActivityManager would drop
    # most of the ANR report; the built-in `anr` rule (always_keep) must keep all of it, lines
    # 479-511, with their original line numbers.
    result = run_filter(eval_records, min_level="E", tags=("AndroidRuntime",))

    kept = {k.record.line_no for k in result.records}
    assert set(range(479, 512)) <= kept


NATIVE_CRASH_CASE = (
    Path(__file__).parent.parent
    / "evals"
    / "cases"
    / "simulator_medium_phone_api_37_2_native_crash.txt"
)


def test_eval_case_native_crash_is_kept_by_both_rules():
    # The emulator capture (kill -SEGV on the sensors HAL): line 842 is the crashed process's
    # "F libc: Fatal signal", 848-876 the crash_dump64 report from "*** *** ***" to the end of
    # the backtrace. No DEBUG line of that thread follows, so `follow` ends the block at 876.
    # The stats are the numbers the CLI prints on its "rules:" line with --level E --dry-run.
    records = _records_by_path(NATIVE_CRASH_CASE)

    blocks = filters.find_blocks(records, rules.BUILTIN_RULES)
    tombstone = only_block(blocks, "tombstone")
    assert (tombstone.first_line, tombstone.last_line) == (848, 876)
    fatal_signal = only_block(blocks, "fatal_signal")
    assert (fatal_signal.first_line, fatal_signal.last_line) == (842, 842)

    result = run_filter(records, min_level="E")
    native_rules = ("tombstone", "fatal_signal")
    # One entry per rule, not the whole dict: a later built-in rule must not break this test.
    stats = result.stats
    native = {name: (stats.rule_hits[name], stats.rule_lines[name]) for name in native_rules}
    assert native == {"tombstone": (1, 29), "fatal_signal": (1, 1)}


LOW_MEMORY_CASE = (
    Path(__file__).parent.parent
    / "evals"
    / "cases"
    / "simulator_medium_phone_api_37_6_low_memory.txt"
)


def test_eval_case_low_memory_kills_are_kept_in_the_window():
    # The emulator capture (RAM filled with a tmpfs until lmkd kills): four level-I kill lines,
    # each its own one-line block. With the default level W and the window the eval case uses,
    # all four reach the model; without the rule none would. The stats are the numbers the CLI
    # prints on its "rules:" line; they count every block even when the window drops its lines,
    # so the kept-lines check is what tests the window.
    records = _records_by_path(LOW_MEMORY_CASE)

    blocks = filters.find_blocks(records, rules.BUILTIN_RULES)
    low_memory_kills = [b for b in blocks if b.rule == "low_memory_kill"]
    assert [(b.first_line, b.last_line) for b in low_memory_kills] == [
        (2883, 2883),
        (2910, 2910),
        (3270, 3270),
        (3580, 3580),
    ]

    since = datetime(2026, 12, 30, 19, 49, 36, 500000)
    # The CLI's --until "12-30 19:49:43" includes that second, so it ends at 19:49:44.
    until = datetime(2026, 12, 30, 19, 49, 44)
    result = run_filter(records, since=since, until=until)
    assert {2883, 2910, 3270, 3580} <= set(kept_lines(result))
    stats = result.stats
    assert (stats.rule_hits["low_memory_kill"], stats.rule_lines["low_memory_kill"]) == (4, 4)


# --- tests/fixtures/clean.log ----------------------------------------------------------------

# 78 lines from the clean eval case's quiet minute: routine system chatter, mostly D/I, 3 E and
# 3 W lines, no stack frames. Rules for the file: tests/fixtures/README.md; where it comes from:
# DESIGN.md, "Test data".
CLEAN_LOG = Path(__file__).parent / "fixtures" / "clean.log"


@pytest.fixture(scope="module")
def clean_records():
    return _records_by_path(CLEAN_LOG)


def test_clean_log_parses_one_record_per_line(clean_records):
    # A real capture with no stack frames: a parser regression that joins or skips lines shows
    # up as missing line numbers or as continuation lines attached to a record.
    line_count = len(CLEAN_LOG.read_text(encoding="utf-8").splitlines())
    assert [r.line_no for r in clean_records] == list(range(1, line_count + 1))
    assert [r.line_no for r in clean_records if r.continuation] == []


def test_clean_log_does_not_fire_any_rule(clean_records):
    # A normal log must not look like a crash, ANR, tombstone or kill. The expected stats are
    # built from the rules, so a new built-in rule is covered without editing the test.
    blocks = filters.find_blocks(clean_records, rules.BUILTIN_RULES)
    assert blocks == []

    result = run_filter(clean_records)
    assert result.stats.rule_hits == {rule.name: 0 for rule in rules.BUILTIN_RULES}


def test_clean_log_default_filter_keeps_exactly_its_warnings_and_errors(clean_records):
    # With no rule block, the default level W decides alone: every W/E/F line is kept, in order,
    # and nothing else. The expected list is computed from the records (today lines 5, 17, 57-59
    # and 64), so the test states the rule instead of a list typed in.
    expected = [r.line_no for r in clean_records if filters.level_at_least(r.level, "W")]
    assert kept_lines(run_filter(clean_records)) == expected


# --- tests/fixtures/crash.log and anr.log ------------------------------------------------------

# Two slices of emulator eval cases. Rules for the files: tests/fixtures/README.md.
# crash.log: lines 2560-2600 of the app-crash case (case 3). The FATAL EXCEPTION block is lines
#   10-23, each frame a record of its own (AndroidRuntime prints a header on every line).
# anr.log: lines 470-520 of the ANR case (case 1). The ANR report is lines 10-42.
CRASH_LOG = Path(__file__).parent / "fixtures" / "crash.log"
ANR_LOG = Path(__file__).parent / "fixtures" / "anr.log"


@pytest.fixture(scope="module")
def crash_records():
    return _records_by_path(CRASH_LOG)


@pytest.fixture(scope="module")
def anr_records():
    return _records_by_path(ANR_LOG)


def test_crash_log_buffer_marker_is_a_continuation_line(crash_records):
    # logcat's buffer markers ("--------- beginning of crash") have no header, so they are not
    # records: the parser attaches line 9 to the record before it, line 8 (DESIGN.md open
    # questions, orphan lines). The file has 41 lines, so 40 records.
    by_line = {r.line_no: r for r in crash_records}
    assert len(crash_records) == 40
    assert 9 not in by_line
    assert by_line[8].continuation == ((9, "--------- beginning of crash"),)


def test_crash_log_keeps_the_crash_block_past_level_and_tag_filters(crash_records):
    # Acceptance criterion 6 on a real capture: --level E drops line 8 (D) and every other line
    # (I/W), and the tag filter names only "resolv", not AndroidRuntime. The crash rule still
    # keeps the FATAL EXCEPTION block, lines 10-23, and nothing else.
    result = run_filter(crash_records, min_level="E", tags=("resolv",))
    assert kept_lines(result) == list(range(10, 24))
    assert result.stats.rule_hits["crash"] == 1


def test_anr_log_keeps_the_anr_block_past_level_and_tag_filters(anr_records):
    # Acceptance criterion 6 on a real capture: the tag filter names only TelephonyProvider, not
    # ActivityManager, and --level E drops every D/I/W line. The ANR rule still keeps the ANR
    # report, lines 10-42; outside it, the basic filters decide alone: line 45 is the only
    # TelephonyProvider E line, and line 1 (ActivityManager, I) stays out.
    result = run_filter(anr_records, min_level="E", tags=("TelephonyProvider",))
    assert kept_lines(result) == [*range(10, 43), 45]
    assert result.stats.rule_hits["anr"] == 1
