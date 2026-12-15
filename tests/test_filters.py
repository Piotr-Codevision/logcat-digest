"""Unit tests for rules.py and filters.py.

Tests marked `todo` cover functions that are not implemented yet and are skipped; remove the
marker when you start on one. The sample log is hand-written with made-up values
(see tests/fixtures/README.md). Unit tests never call the API.
"""

from collections import Counter
from datetime import timedelta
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


def matching_lines(records, rule):
    """Helper: line numbers of the records that `rule` matches."""
    return {r.line_no for r in records if filters.rule_matches(rule, r)}


def run_filter(records, rule_set=None, **option_kwargs):
    """Helper: run filter_records with the built-in rules unless others are given."""
    options = filters.FilterOptions(**option_kwargs)
    return filters.filter_records(
        records, rules.BUILTIN_RULES if rule_set is None else rule_set, options
    )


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


def block_lines(records, block):
    """Helper: (first, last) line number of a block, both inclusive."""
    return records[block.start].line_no, records[block.end - 1].line_no


def test_crash_block_covers_the_whole_stack_trace(records):
    # The built-in crash rule: `follow` keeps the three frame lines after the trigger
    # (same pid/tid/tag) and stops there; nothing else in SAMPLE_LOG is from that thread.
    blocks = filters.find_blocks(records, rules.BUILTIN_RULES)

    crash = [b for b in blocks if b.rule == "crash"]
    assert len(crash) == 1
    assert block_lines(records, crash[0]) == (6, 9)
    assert crash[0].always_keep


@todo
def test_follow_attaches_same_thread_lines_across_other_pids(records):
    # TODO: the ANR block spans lines 11-15: `follow` skips over the other-pid line 14 (a gap
    #   of 1, within FOLLOW_MAX_GAP), so it is inside the block. Line 16 (other pid, no
    #   same-thread record after it) is not included.
    ...


@todo
def test_follow_stops_after_a_gap_longer_than_the_limit():
    # TODO: build a log by hand: a trigger, then FOLLOW_MAX_GAP other-pid records and one
    #   same-thread record (included: the gap is at the limit), then FOLLOW_MAX_GAP + 1
    #   other-pid records and another same-thread record (not included: the gap is over the
    #   limit). Use filters.FOLLOW_MAX_GAP, not the number 5, so the test follows the constant.
    #   Set `after` large enough that only the gap limit can end the block.
    ...


@todo
def test_rule_without_follow_ends_after_exactly_after_records(records):
    # TODO: a rule on the crash trigger (line 6) with after=2 and follow=False gives lines
    #   6-8: the window alone decides the end, whoever logged the lines.
    ...


@todo
def test_eval_case_anr_block_ends_at_the_end_of_the_report():
    # TODO: find_blocks on EVAL_CASE with the built-in rules: the anr block is lines 479-511
    #   (33 records). Not 537: that same-thread "Killing ...: bg anr" line comes after 25
    #   unrelated lines, a gap over FOLLOW_MAX_GAP.
    ...


@todo
def test_overlapping_blocks_are_merged():
    # TODO: two Block objects that overlap or touch become one; always_keep is kept.
    ...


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
def test_original_line_numbers_are_preserved(records):
    # TODO: every KeptRecord.record.line_no equals the line number in SAMPLE_LOG.
    ...


@todo
def test_repeated_lines_are_collapsed_with_a_counter(records):
    # TODO: min_level="D": lines 2-4 become one record with repeat_count == 3, line_no == 2.
    ...


@todo
def test_repeats_inside_a_protected_block_are_not_collapsed():
    # TODO: build records with a repeated line inside a crash block; all copies are kept.
    ...


@todo
def test_since_and_until_select_a_time_window(records):
    # TODO: min_level="V", since=10:00:04, until=10:00:06: lines 5-10 if `until` is inclusive,
    #   5-9 if not (decide). min_level="V" is needed: the default "W" would also drop line 10.
    ...


@todo
def test_stats_report_every_rule_including_zero_hits(records):
    # TODO: acceptance criterion 8: result.stats.rule_hits has all builtin rule names; a rule
    #   that did not fire (e.g. a user rule for "Bluetooth") has the value 0.
    ...


@todo
def test_stats_count_lines_before_and_after(records):
    # TODO: lines_before == number of input lines you decided to count; lines_after matches
    #   len(result.records) when nothing was collapsed.
    ...


@todo
def test_window_mode_still_keeps_critical_blocks(records):
    # TODO: window_mode=True with a window that contains the crash: lines 6-9 are in the result,
    #   plus the other lines of the window that pass the level filter.
    ...


@todo
def test_empty_input_gives_empty_result():
    # TODO: filter_records([], BUILTIN_RULES, FilterOptions()) has no records and zero stats.
    ...


# --- on the real eval case --------------------------------------------------------------

EVAL_CASE = Path(__file__).parent.parent / "evals" / "cases" / "simulator_medium_phone_api_37.txt"


@todo
def test_eval_case_anr_is_kept_whole_at_level_error():
    # TODO: acceptance criterion 6 on the emulator capture: parse EVAL_CASE (UTF-8), filter with
    #   min_level="E" and a narrow tag; the whole `ANR in com.android.vending` block (lines
    #   479-511, 33 lines) is in the result, line numbers unchanged.
    ...
