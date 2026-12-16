"""Local filtering before anything is sent.

Applies rules and options to parsed records: level, tags, time window, rule-selected blocks with
their context, collapsing repeated lines. Blocks of `always_keep` rules (crash, ANR, tombstone)
are always kept whole. Original line numbers are never changed.

See docs/DESIGN.md, section "Rule-based filtering", for the intended behaviour.

This module must stay pure (no I/O, no printing, no import of llm/anthropic): it is meant to be
reused by another project. Reading files, parsing CLI arguments and printing belong in cli.py.
"""

import re
from dataclasses import dataclass, field, replace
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
    # There is no window-mode switch here: window mode is a CLI preset (a time window, no tags),
    # see DESIGN.md, "Window mode".


@dataclass(frozen=True)
class KeptRecord:
    """A record that survived filtering."""

    record: LogRecord
    # Number of identical consecutive records this one stands for (1 = not collapsed). `record`
    # is the first of them; `last_line_no` is the line number of the last one (its first line,
    # like Block.last_line), None if not collapsed.
    repeat_count: int = 1
    last_line_no: int | None = None
    # Names of the rules that selected this record (empty = passed the basic filters only).
    rules: tuple[str, ...] = ()


@dataclass(frozen=True)
class Block:
    """A run of records selected by one rule: trigger plus context.

    Records are identified by their line number everywhere outside find_blocks: it is unique,
    never changes, and survives filtering (a list index does not). This assumes one input (a
    file or stdin), where the parser numbers lines in increasing order; reading several files
    at once would need (file, line number) as the identity.
    """

    rule: str
    # Line numbers of the first and the last record, both inclusive. `last_line` is the FIRST
    # line of the last record: its continuation lines belong to the block too, but are not
    # counted here. To show the real end ("lines 6-12", not "lines 6-9"), the report adds the
    # last record's continuation lines.
    first_line: int
    last_line: int
    always_keep: bool = False


@dataclass
class FilterStats:
    # Physical lines (a record plus its continuation lines), as the user sees them in the file.
    # lines_after counts what is sent: a collapsed record counts its own lines once.
    lines_before: int = 0
    lines_after: int = 0
    # Per rule name, every rule included (0 if it never fired), so a broken rule is visible.
    # rule_hits: blocks found, also those later dropped by the time window ("fired").
    # rule_lines: physical lines of the kept records the rule selected ("contributed").
    rule_hits: dict[str, int] = field(default_factory=dict)
    rule_lines: dict[str, int] = field(default_factory=dict)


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
    """End index (exclusive) of a `follow` block.

    Just past the last record from the trigger's thread before `window_end`. Up to
    FOLLOW_MAX_GAP records in a row from other threads are skipped; one more ends the scan.
    """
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
    Blocks may overlap and are not merged: filter_records turns them into sets of line numbers,
    so a record inside several blocks is still kept once (see DESIGN.md, "Behaviour").
    List indices are used only inside this function, because `before`/`after` count records.
    """
    blocks: list[Block] = []

    for index, record in enumerate(records):
        for rule in rules:
            if rule.kind != "match" or not rule_matches(rule, record):
                continue

            start = max(0, index - rule.context.before)
            window_end = min(len(records), index + 1 + rule.context.after)
            end = _follow_end(records, index, window_end) if rule.context.follow else window_end

            blocks.append(
                Block(
                    rule=rule.name,
                    first_line=records[start].line_no,
                    last_line=records[end - 1].line_no,
                    always_keep=rule.always_keep,
                )
            )

    return blocks


def find_repeat_blocks(records: list[LogRecord], rules: tuple[Rule, ...]) -> list[Block]:
    """Blocks for rules of kind "repeat" (e.g. boot loop): >= min_count triggers within `within`."""
    # TODO: sliding window over the trigger records of each repeat rule, using timestamps.
    # TODO: what is the block? Probably from the first to the last trigger of the burst (plus
    #   context). Decide, and decide what a burst of 10 hits counts as: 1 hit or 10?
    # TODO: logs can cross midnight and have no year; make sure the time arithmetic works for
    #   a log that crosses a day boundary.
    raise NotImplementedError("TODO: find_repeat_blocks")


def _in_time_window(record: LogRecord, options: FilterOptions) -> bool:
    """True if since <= timestamp < until (half-open, see FilterOptions); None = no bound."""
    if options.since is not None and record.timestamp < options.since:
        return False
    return options.until is None or record.timestamp < options.until


def apply_basic_filters(
    records: list[LogRecord], options: FilterOptions, keep: set[int]
) -> list[LogRecord]:
    """Level, tag and time filters. Records whose line number is in `keep` bypass all of them.

    `keep` is built by filter_records: always_keep blocks, plus the other blocks' records that
    are inside the time window (see DESIGN.md, "Behaviour", point 2).
    """
    filtered_records: list[LogRecord] = []

    for record in records:
        if record.line_no in keep:
            filtered_records.append(record)
            continue

        if not level_at_least(record.level, options.min_level):
            continue

        # An empty `tags` means every tag.
        if options.tags and record.tag not in options.tags:
            continue

        if not _in_time_window(record, options):
            continue

        filtered_records.append(record)

    return filtered_records


def _collapse_key(kept_record: KeptRecord) -> tuple:
    """What must be equal for two records to collapse (see collapse_repeats).

    Everything but the timestamp, the tid and the line numbers. Continuation lines are
    (line_no, text) pairs, so only their text is taken.
    """
    record = kept_record.record
    return (
        record.pid,
        record.tag,
        record.level,
        record.message,
        tuple(text for _, text in record.continuation),
        kept_record.rules,
    )


def collapse_repeats(kept: list[KeptRecord], protected: set[int]) -> list[KeptRecord]:
    """Collapse consecutive identical records into one with a counter.

    "Consecutive" means next to each other in `kept`, the already filtered list. "Identical"
    means the same pid, tag, level, message, continuation text and rule labels; the timestamp,
    tid and line numbers may differ. A different pid is kept apart on purpose: it shows that a
    process was restarted. A different tid is not: apps and system_server log the same message
    from changing threads of a pool, which is not an event. Records whose line number is in
    `protected` (always_keep blocks) are never collapsed and end a run. See DESIGN.md,
    "Behaviour", point 3.
    """
    # TODO: exact duplicates only; masking numbers/hex is an open question in DESIGN.md.
    collapsed: list[KeptRecord] = []

    for item in kept:
        # collapsed[-1] is the first record of the current run: join it, or start a new run.
        if (
            collapsed
            and collapsed[-1].record.line_no not in protected
            and item.record.line_no not in protected
            and _collapse_key(collapsed[-1]) == _collapse_key(item)
        ):
            last = collapsed[-1]
            collapsed[-1] = replace(
                last, repeat_count=last.repeat_count + 1, last_line_no=item.record.line_no
            )
        else:
            collapsed.append(item)

    return collapsed


def filter_records(
    records: list[LogRecord],
    rules: tuple[Rule, ...],
    options: FilterOptions,
) -> FilterResult:
    """Run the whole local filtering stage (see DESIGN.md, "Behaviour")."""
    # TODO: 1. blocks = find_blocks(...), plus find_repeat_blocks(...) only if a rule has
    #          kind "repeat": until it is implemented, such a rule fails loudly instead of
    #          being ignored. Blocks are not merged: steps 2 and 3 work on sets of line
    #          numbers, where overlaps need no extra care.
    # TODO: 2. from the blocks, build two lookups keyed by line number. Do not test every record
    #          against every block (records x blocks steps: slow with a rule that fires often).
    #          Build position = {r.line_no: i for i, r in enumerate(records)} once; a block's
    #          records are then records[position[b.first_line] : position[b.last_line] + 1].
    #          - protected: set of line numbers inside always_keep blocks;
    #          - selected_by: line number -> set of names of the rules whose blocks contain it.
    #            A set, because two blocks of one rule can overlap; stored in KeptRecord.rules
    #            as tuple(sorted(names)), so equal sets give equal tuples (collapse key).
    # TODO: 3. keep = protected | {line numbers in selected_by whose record is inside the time
    #          window}: every block bypasses level and tag, only always_keep bypasses the time
    #          window. Apply the basic filters with that `keep`.
    # TODO: 4. wrap each filtered record: KeptRecord(record, rules=selected_by.get(...)), then
    #          collapse_repeats(kept, protected).
    # TODO: 5. fill FilterStats (see its comments), with a small helper
    #          _line_count(record) = 1 + len(record.continuation):
    #          - lines_before: sum over all input records; lines_after: over the kept ones;
    #          - rule_hits: one block = one hit, counted from all blocks; every rule, 0 included;
    #          - rule_lines: for each kept record, add its line count to each of its rules.
    # TODO: 6. the output must keep the original order and original line numbers.
    raise NotImplementedError("TODO: filter_records")
