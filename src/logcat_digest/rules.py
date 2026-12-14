"""Rule model for filtering: what counts as interesting and how much context to keep.

Rules are pure data. Matching and block extraction live in filters.py.
See docs/DESIGN.md, section "Rule-based filtering".

This module must stay pure (no I/O, no printing, no import of llm/anthropic): it is meant to be
reused by another project.
"""

import re
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Literal

from logcat_digest.utils import is_blank

RuleKind = Literal["match", "repeat"]

# Log levels from least to most severe, as in logcat.
LEVELS = ("V", "D", "I", "W", "E", "F")


@dataclass(frozen=True)
class Match:
    """What selects the trigger line of a rule.

    At least one of tag/message must be set; a set one must not be blank. All fields that are
    set must match (AND). Validated by Rule, so errors can name the rule.
    """

    tag: str | None = None
    message: str | None = None
    # One flag for both fields: True = `tag` and `message` are both regular expressions.
    # False (default) = `tag` is an exact match, `message` a substring.
    # With regex=True the tag uses `re.fullmatch` (whole tag, so "Activity" does not match
    # "ActivityManager"; write "Activity.*" for that) and the message uses `re.search`
    # (anywhere in the message, like the substring mode).
    regex: bool = False
    # Severity gate for the trigger line only: the rule fires on a line only if its level is at
    # least this (via filters.level_at_least). None = any level. Example: message "ANR in"
    # with min_level "E" fires on "E ActivityManager: ANR in com.example" but not on an app's
    # "D MyTest: simulating ANR in background". It does not filter the block's context lines
    # and is unrelated to FilterOptions.min_level (the global --level filter).
    min_level: str | None = None


@dataclass(frozen=True)
class Context:
    """How much of the log around the trigger line belongs to the block."""

    before: int = 0
    after: int = 0
    # TODO: decide the unit of before/after: records (simplest, since continuation lines travel
    #   with their record) or raw lines including continuations? Write the choice down here.
    # Also keep the following records with the same pid/tid/tag as the trigger (stack frames,
    # ANR report lines), even beyond `after`. In the eval case every ANR report line is its own
    # record with the trigger's pid/tid/tag (680/2659 ActivityManager), so `follow` alone cuts it.
    # TODO: decide whether `after` is a cap on `follow` or an addition to it, and whether
    #   `follow` may skip interleaved lines from other pids (see the test at
    #   test_follow_attaches_same_thread_lines_across_other_pids).
    follow: bool = False


@dataclass(frozen=True)
class Rule:
    """One filtering rule. Validated when built: a mistake raises ValueError naming the rule,
    because a typo must never mean "matches nothing" (see DESIGN.md)."""

    name: str
    match: Match
    kind: RuleKind = "match"
    context: Context = field(default_factory=Context)
    # Block is kept whole regardless of level / tag / time filters.
    always_keep: bool = False
    # Only for kind == "repeat": fires when the trigger occurs at least `min_count` times
    # within `within`.
    min_count: int | None = None
    within: timedelta | None = None

    def __post_init__(self) -> None:
        if is_blank(self.name):
            raise ValueError("Rule name cannot be empty")

        if is_blank(self.match.tag):
            raise ValueError(f"Rule: {self.name}: Empty tag is not allowed")

        if is_blank(self.match.message):
            raise ValueError(f"Rule: {self.name}: Empty message is not allowed")

        if not self.match.tag and not self.match.message:
            raise ValueError(f"Rule: {self.name}: Either tag or message must be specified")

        if self.kind == "repeat":
            if self.min_count is None or self.min_count < 2:
                raise ValueError(f"Rule: {self.name}: kind {self.kind} requires min_count >= 2")
            if self.within is None or self.within <= timedelta(0):
                raise ValueError(f"Rule: {self.name}: kind {self.kind} requires within > 0")
        elif self.kind == "match":
            if self.min_count is not None or self.within is not None:
                raise ValueError(
                    f"Rule: {self.name}: kind {self.kind} must not set min_count / within"
                )
        else:
            raise ValueError(f"Rule: {self.name}: unknown kind: {self.kind}")

        if self.context.before < 0 or self.context.after < 0:
            raise ValueError(f"Rule: {self.name}: context before / after must not be negative")

        # Compiled here only to fail early on a bad pattern.
        # TODO: decide where compiled patterns live for matching (a frozen dataclass cannot
        #   assign fields): an lru_cache-wrapped compile helper in filters.py is the simplest.
        if self.match.regex:
            if self.match.tag is not None:
                try:
                    re.compile(self.match.tag)
                except re.error as e:
                    raise ValueError(
                        f"Rule: {self.name}: invalid regex {self.match.tag!r}: {e}"
                    ) from e
            if self.match.message is not None:
                try:
                    re.compile(self.match.message)
                except re.error as e:
                    raise ValueError(
                        f"Rule: {self.name}: invalid regex {self.match.message!r}: {e}"
                    ) from e

        if self.match.min_level is not None and self.match.min_level not in LEVELS:
            raise ValueError(f"Rule: {self.name}: unknown min_level: {self.match.min_level}")


# Built-in rules. The critical ones are on by default and `always_keep` (see DESIGN.md).
BUILTIN_RULES: tuple[Rule, ...] = (
    Rule(
        name="crash",
        match=Match(tag="AndroidRuntime", message="FATAL EXCEPTION", min_level="E"),
        # TODO: confirm on an emulator app crash that the trigger is "E AndroidRuntime" (the tag
        #   is now required, so a different tag would silently miss crashes). Then check if
        #   `follow` cuts the whole trace, so `after` can be a safety cap instead of a guess (40).
        context=Context(after=40, follow=True),
        always_keep=True,
    ),
    Rule(
        name="anr",
        match=Match(tag="ActivityManager", message="ANR in", min_level="E"),
        # In evals/cases/ the trigger is "E ActivityManager: ANR in ..." followed by 32 lines with
        # the same pid/tid/tag and level E. The line before it, "I ActivityManager: Done
        # dumping", has the same pid/tid, so `before` must stay 0.
        # tag and min_level stop an app line mentioning "ANR in" from opening a 60-line
        # always_keep block.
        # TODO: once Context decides that `after` caps `follow`, 60 leaves headroom over 33.
        context=Context(after=60, follow=True),
        always_keep=True,
    ),
    # TODO: tombstone rule (native crash). Find the markers in a real emulator tombstone
    #   (e.g. "*** *** ***", "Fatal signal") and write the rule with always_keep=True.
    # TODO: boot-loop rule: kind="repeat" on the line that marks a system server start, with
    #   min_count/within. Do not guess the tag/message: take them from a real emulator boot log
    #   first (see DESIGN.md, open questions).
)
