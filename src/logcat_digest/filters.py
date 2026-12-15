"""Local filtering before anything is sent.

Applies rules and options to parsed records: level, tags, time window, rule-selected blocks with
their context, collapsing repeated lines. Blocks of `always_keep` rules (crash, ANR, tombstone)
are always kept whole. Original line numbers are never changed.

See docs/DESIGN.md, section "Rule-based filtering", for the intended behaviour.

This module must stay pure (no I/O, no printing, no import of llm/anthropic): it is meant to be
reused by another project. Reading files, parsing CLI arguments and printing belong in cli.py.
"""

import re
from dataclasses import dataclass, field
from datetime import datetime

from logcat_digest.parser import LogRecord
from logcat_digest.rules import LEVELS, Rule

# `follow` skips at most this many records in a row from other threads (see rules.Context).
# A starting value: tune it on emulator captures.
FOLLOW_MAX_GAP = 5


@dataclass(frozen=True)
class FilterOptions:
    min_level: str = "W"
    tags: tuple[str, ...] = ()
    # The time window is half-open: since <= timestamp < until (like range()); None = no bound.
    # TODO: `since`/`until` are datetimes built by the caller. threadtime has no year, so the
    #   year comes from the same value that was given to parse_lines(); document that here once
    #   you know how cli.py passes it.
    since: datetime | None = None
    until: datetime | None = None
    # TODO: decide how window mode is switched on (flag, or implied by since/until with no rule
    #   hits wanted); see DESIGN.md, open questions.
    window_mode: bool = False


@dataclass(frozen=True)
class KeptRecord:
    """A record that survived filtering."""

    record: LogRecord
    # Number of identical consecutive lines this one stands for (1 = not collapsed).
    # TODO: decide whether the count lives here or as a new field on LogRecord; redact.py and
    #   the prompt builder will need it either way.
    repeat_count: int = 1
    # Names of the rules that selected this record (empty = passed the basic filters only).
    rules: tuple[str, ...] = ()


@dataclass(frozen=True)
class Block:
    """A run of records selected by one rule: trigger plus context."""

    rule: str
    # Indices into the record list; `end` is exclusive.
    start: int
    end: int
    always_keep: bool = False


@dataclass
class FilterStats:
    lines_before: int = 0
    lines_after: int = 0
    # Hits per rule name, including rules that never fired (0), so a broken rule is visible.
    rule_hits: dict[str, int] = field(default_factory=dict)
    # TODO: also lines contributed per rule, if the report needs it.


@dataclass
class FilterResult:
    records: list[KeptRecord]
    stats: FilterStats


def level_at_least(level: str, minimum: str) -> bool:
    """True if `level` is at least as severe as `minimum` (order: V D I W E F)."""
    if level not in LEVELS:
        raise ValueError(f"Unrecognized level: {level}. Allowed values: {LEVELS}")

    if minimum not in LEVELS:
        raise ValueError(f"Unrecognized minimum: {minimum}. Allowed values: {LEVELS}")

    return LEVELS.index(level) >= LEVELS.index(minimum)


def rule_matches(rule: Rule, record: LogRecord) -> bool:
    """True if `record` is a trigger line of `rule` (tag, message and min_level).

    Only the record's own message is matched, never its continuation lines: a trigger is the
    line that starts an event, and the lines that follow belong to its block (Context), not to
    new triggers. Matching them too would make one crash fire its rule several times.
    """
    tag = rule.match.tag
    if tag is not None:
        tag_ok = re.fullmatch(tag, record.tag) if rule.match.regex else tag == record.tag
        if not tag_ok:
            return False

    message = rule.match.message
    if message is not None:
        if rule.match.regex:
            message_ok = re.search(message, record.message)
        else:
            message_ok = message in record.message

        if not message_ok:
            return False

    min_level = rule.match.min_level
    return min_level is None or level_at_least(record.level, min_level)


def _same_thread(a: LogRecord, b: LogRecord) -> bool:
    """True if both records come from the same pid, tid and tag."""
    return (a.pid, a.tid, a.tag) == (b.pid, b.tid, b.tag)


def _follow_end(records: list[LogRecord], trigger: int, window_end: int) -> int:
    """End index (exclusive) of a `follow` block: just past the last record from the trigger's
    thread before `window_end`. Up to FOLLOW_MAX_GAP records in a row from other threads are
    skipped; one more ends the scan."""
    end = trigger + 1
    gap = 0
    for index in range(trigger + 1, window_end):
        if _same_thread(records[index], records[trigger]):
            end = index + 1
            gap = 0
        else:
            gap += 1
            if gap > FOLLOW_MAX_GAP:
                break
    return end


def find_blocks(records: list[LogRecord], rules: tuple[Rule, ...]) -> list[Block]:
    """Blocks for all rules of kind "match": trigger record plus context (see rules.Context).

    `before`/`after` count records. With `follow`, the block ends at the last record from the
    trigger's thread, capped by `after` and by the gap limit (FOLLOW_MAX_GAP).
    Blocks may overlap and are not merged: filter_records turns them into sets of record
    indices, so a record inside several blocks is still kept once (see DESIGN.md, "Behaviour").
    """
    blocks: list[Block] = []

    for index, record in enumerate(records):
        for rule in rules:
            if rule.kind != "match" or not rule_matches(rule, record):
                continue

            start = max(0, index - rule.context.before)
            window_end = min(len(records), index + 1 + rule.context.after)
            end = _follow_end(records, index, window_end) if rule.context.follow else window_end

            blocks.append(Block(rule=rule.name, start=start, end=end, always_keep=rule.always_keep))

    return blocks


def find_repeat_blocks(records: list[LogRecord], rules: tuple[Rule, ...]) -> list[Block]:
    """Blocks for rules of kind "repeat" (e.g. boot loop): >= min_count triggers within `within`."""
    # TODO: sliding window over the trigger records of each repeat rule, using timestamps.
    # TODO: what is the block? Probably from the first to the last trigger of the burst (plus
    #   context). Decide, and decide what a burst of 10 hits counts as: 1 hit or 10?
    # TODO: logs can cross midnight and have no year; make sure the time arithmetic works for
    #   a log that crosses a day boundary.
    raise NotImplementedError("TODO: find_repeat_blocks")


def apply_basic_filters(
    records: list[LogRecord], options: FilterOptions, keep: set[int]
) -> list[LogRecord]:
    """Level, tag and time filters. Records whose index is in `keep` bypass all of them.

    `keep` is built by filter_records: always_keep blocks, plus the other blocks' records that
    are inside the time window (see DESIGN.md, "Behaviour", point 2).
    """
    # TODO: min_level, tags (exact match; empty tuple = all), since/until (half-open, see
    #   FilterOptions). Put the time check in a small helper, e.g. _in_time_window(record,
    #   options): filter_records needs it too, to build `keep`.
    raise NotImplementedError("TODO: apply_basic_filters")


def collapse_repeats(records: list[LogRecord], protected: set[int]) -> list[KeptRecord]:
    """Collapse consecutive identical lines into one with a counter."""
    # TODO: "identical" = same tag, level and message (not the timestamp or pid?). Decide.
    #   Normalizing numbers/hex is an open design question; start with exact duplicates.
    # TODO: never collapse inside protected (always_keep) blocks.
    # TODO: the collapsed record keeps the line number of the FIRST occurrence; consider whether
    #   the last line number should also be kept (for "lines 120-340").
    raise NotImplementedError("TODO: collapse_repeats")


def filter_records(
    records: list[LogRecord],
    rules: tuple[Rule, ...],
    options: FilterOptions,
) -> FilterResult:
    """Run the whole local filtering stage.

    Order (see DESIGN.md, "Behaviour"):
    """
    # TODO: 1. blocks = find_blocks(...) + find_repeat_blocks(...). Blocks are not merged:
    #          steps 2 and 5 work on index sets, where overlapping blocks need no extra care.
    # TODO: 2. from the blocks, build two lookups over record indices:
    #          - protected: set of indices inside always_keep blocks;
    #          - selected_by: index -> names of the rules whose blocks contain it
    #            (for KeptRecord.rules; a record in two blocks gets both names).
    # TODO: 3. keep = protected | {i in selected_by whose record is inside the time window}:
    #          every block bypasses level and tag, only always_keep bypasses the time window.
    #          Apply the basic filters with that `keep`. In window mode, apply only the time
    #          window and the level filter, then keep everything that is left.
    # TODO: 4. collapse_repeats, never inside protected blocks.
    # TODO: 5. fill FilterStats: lines_before = len(records) (count continuation lines too?
    #          decide), lines_after, and rule_hits for EVERY rule, zero included. One block is
    #          one hit; count from the blocks, not from the kept records.
    # TODO: 6. the output must keep the original order and original line numbers.
    raise NotImplementedError("TODO: filter_records")
