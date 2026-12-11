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

RuleKind = Literal["match", "repeat"]

# Log levels from least to most severe, as in logcat.
LEVELS = ("V", "D", "I", "W", "E", "F")


@dataclass(frozen=True)
class Match:
    """What selects the trigger line of a rule. At least one of tag/message must be set."""

    tag: str | None = None
    message: str | None = None
    # TODO: decide how `regex` applies: one flag for both fields (as here), or one per field?
    #       Plain substring is the default; regex is opt-in (see DESIGN.md, open questions).
    regex: bool = False
    # TODO: minimum level of the trigger line (e.g. "E"), None = any level.
    min_level: str | None = None


@dataclass(frozen=True)
class Context:
    """How much of the log around the trigger line belongs to the block."""

    before: int = 0
    after: int = 0
    # TODO: decide the unit of before/after: records, or raw lines including continuations?
    # Also keep following lines with the same pid/tid/tag after the trigger (stack frames,
    # ANR report lines), even beyond `after`? Check on the ANR in evals/cases/.
    follow: bool = False


@dataclass(frozen=True)
class Rule:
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
        if len(self.name) == 0:
            raise ValueError("Rule name cannot be empty")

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

        # TODO: with regex=True, compile the patterns here once so that a bad pattern fails at
        #   load time, not in the middle of a run. (A frozen dataclass cannot assign fields;
        #   decide where the compiled patterns live, e.g. a cache in filters.py.)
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
        match=Match(message="FATAL EXCEPTION"),
        # TODO: tune `after` on a real crash; a long trace may need more than 40 lines.
        context=Context(after=40, follow=True),
        always_keep=True,
    ),
    Rule(
        name="anr",
        match=Match(message="ANR in"),
        # TODO: the ANR in evals/cases/ is ~33 lines, all from one pid/tid/tag. Check that
        #   `follow` alone cuts it cleanly, then pick `after` (60 is a guess).
        context=Context(after=60, follow=True),
        always_keep=True,
    ),
    # TODO: tombstone rule (native crash). Find the markers in a real emulator tombstone
    #   (e.g. "*** *** ***", "Fatal signal") and write the rule with always_keep=True.
    # TODO: boot-loop rule: kind="repeat" on the line that marks a system server start, with
    #   min_count/within. Do not guess the tag/message: take them from a real emulator boot log
    #   first (see DESIGN.md, open questions).
)
