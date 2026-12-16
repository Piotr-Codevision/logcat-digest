"""Unit tests for rules.py and filters.py.

Tests marked `todo` cover functions that are not implemented yet and are skipped; remove the
marker when you start on one. The sample log is hand-written with made-up values
(see tests/fixtures/README.md). Unit tests never call the API.
"""

from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from logcat_digest import filters, rules
from logcat_digest.parser import parse_lines

todo = pytest.mark.skip(reason="not implemented yet")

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


@pytest.mark.parametrize("name", ["crash", "anr"])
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


@todo
def test_default_level_drops_info_and_debug_noise(records):
    # TODO: with min_level="W" lines 1-4, 10 and 16 are gone and line 5 is kept. Line 14 (D)
    #   is kept too, because it lies inside the always_keep ANR block.
    ...


@todo
def test_crash_survives_a_narrow_tag_and_high_level_filter(records):
    # TODO: run_filter(records, min_level="F", tags=("Nothing",)): lines 6-9 are still there.
    ...


@todo
def test_anr_block_is_kept_whole_even_with_level_error(records):
    # TODO: DESIGN.md acceptance criterion 6, on the sample log: with min_level="E", lines 11-15
    #   are all kept, including the D line 14 inside the block.
    ...


@todo
def test_overlapping_blocks_keep_each_line_once(records):
    # TODO: blocks are not merged; filter_records uses sets of line numbers. Add a rule on
    #   "PID: 400" (line 7) with after=3, so its block (lines 7-10) overlaps the crash block
    #   (6-9). Run with min_level="V" and BUILTIN_RULES + that rule: every line_no appears once,
    #   and the KeptRecord of lines 7-9 has rules == ("crash", "my-rule"), sorted by name.
    ...


@todo
def test_rule_labels_list_each_rule_once(records):
    # TODO: a rule on "heartbeat" with after=1, min_level="V": lines 2, 3 and 4 each trigger,
    #   so blocks 2-3, 3-4 and 4-5 overlap, and lines 3 and 4 are each in two blocks of the
    #   same rule. Expect lines 2-4 as one KeptRecord with repeat_count == 3 and
    #   rules == ("my-rule",). Without a set per line, line 2 would get ("my-rule",) and
    #   lines 3-4 ("my-rule", "my-rule"): different labels, so they would not even collapse.
    ...


@todo
def test_original_line_numbers_are_preserved(records):
    # TODO: every KeptRecord.record.line_no equals the line number in SAMPLE_LOG.
    ...


@todo
def test_repeated_lines_are_collapsed_with_a_counter(records):
    # TODO: through the whole stage: min_level="D": lines 2-4 become one KeptRecord with
    #   record.line_no == 2, repeat_count == 3 and last_line_no == 4.
    ...


@todo
def test_since_and_until_select_a_time_window(records):
    # TODO: min_level="V", since=10:00:04, until=10:00:06: lines 5-9 from the window (`until`
    #   is exclusive, so line 10 at 10:00:06 is out), plus the always_keep ANR block 11-15,
    #   which is outside the window but kept anyway. min_level="V" so the level filter does not
    #   hide which lines the window selected.
    ...


@todo
def test_rule_block_bypasses_level_and_tag_but_not_the_time_window(records):
    # TODO: a rule without always_keep on "disconnected" (line 5) with before=3: block 2-5.
    #   (a) Default level "W" and tags=("Nothing",): lines 2-5 are kept. The D lines 2-4 of tag
    #   "Noise" pass only because every block bypasses level and tag.
    #   (b) Add since=10:00:03, until=10:00:05: only lines 4-5 of the block are left (2-3 are
    #   before the window). The always_keep blocks 6-9 and 11-15 stay, outside the window.
    ...


@todo
def test_stats_report_every_rule_including_zero_hits(records):
    # TODO: acceptance criterion 8: BUILTIN_RULES plus a user rule for "Bluetooth":
    #   rule_hits == {"crash": 1, "anr": 1, "my-rule": 0} (plus any later built-in rule
    #   with 0), and rule_lines has the same keys: {"crash": 4, "anr": 5, "my-rule": 0}.
    ...


@todo
def test_stats_count_a_hit_even_when_the_window_drops_its_lines(records):
    # TODO: a rule without always_keep on "disconnected" (line 5, 10:00:04), since=at(6): the
    #   rule fired, so rule_hits["my-rule"] == 1, but its block is before the window, so
    #   rule_lines["my-rule"] == 0. That is how a user sees "fired, but out of the window".
    ...


@todo
def test_stats_count_lines_before_and_after(records):
    # TODO: stats count physical lines (a record plus its continuation lines).
    #   (a) A hand-built log: a crash record "E AndroidRuntime: FATAL EXCEPTION: main" with two
    #   continuation lines ("\tat A", "\tat B"), then one "D Noise: x" record. lines_before
    #   == 4 (2 records). Default level W drops the D record: lines_after == 3.
    #   (b) SAMPLE_LOG with min_level="V": lines_before == 16; lines 2-4 collapse into one
    #   record of one line, so lines_after == 14: a collapsed record counts once.
    ...


@todo
def test_empty_input_gives_empty_result():
    # TODO: filter_records([], BUILTIN_RULES, FilterOptions()): no records, lines_before ==
    #   lines_after == 0, and rule_hits / rule_lines still list every built-in rule with 0.
    ...


# --- on the real eval case --------------------------------------------------------------

EVAL_CASE = Path(__file__).parent.parent / "evals" / "cases" / "simulator_medium_phone_api_37.txt"


@pytest.fixture(scope="module")
def eval_records():
    # A fixed year: the capture has none, and the result must not depend on today's date.
    lines = EVAL_CASE.read_text(encoding="utf-8").splitlines(keepends=True)
    return parse_lines(lines, year=2026)


def test_eval_case_anr_block_ends_at_the_end_of_the_report(eval_records):
    # The ANR report is lines 479-511 (33 records). The same-thread "Killing ...: bg anr"
    # line 537 comes after 25 unrelated lines, a gap over FOLLOW_MAX_GAP, so it is outside.
    blocks = filters.find_blocks(eval_records, rules.BUILTIN_RULES)
    anr = only_block(blocks, "anr")
    assert (anr.first_line, anr.last_line) == (479, 511)


@todo
def test_eval_case_anr_is_kept_whole_at_level_error(eval_records):
    # Acceptance criterion 6: level E and a tag filter that excludes ActivityManager would drop
    # most of the ANR report; the built-in `anr` rule (always_keep) must keep all of it, lines
    # 479-511, with their original line numbers.
    result = run_filter(eval_records, min_level="E", tags=("AndroidRuntime",))

    kept = {k.record.line_no for k in result.records}
    assert set(range(479, 512)) <= kept
