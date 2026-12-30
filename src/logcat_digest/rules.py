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

    At least one of tag/message must be set; a set one must not be blank. A tag must not have
    leading or trailing whitespace (the parser strips it from log tags, so such a tag could
    never match); a message may, as it is a substring. All fields that are set must match
    (AND). Validated by Rule, so errors can name the rule.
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

    # Number of records (not raw lines) to keep before / after the trigger. A record's
    # continuation lines always travel with it, so a block never cuts a record in half.
    before: int = 0
    after: int = 0
    # follow=False: the block ends exactly `after` records after the trigger.
    # follow=True: the block ends at the last record with the trigger's pid/tid/tag (stack
    # frames, ANR report lines) within the next `after` records. So `after` is a cap on
    # `follow`, not an addition to it: `follow` finds the real end, `after` stops a chatty
    # thread from swallowing the log. Up to filters.FOLLOW_MAX_GAP records in a row from other
    # pids/tids are skipped over (losing part of a crash is worse than keeping a few noise
    # lines); one more ends the block, because the burst of the trigger's thread is over.
    # A Block is a contiguous range, so skipped records end up inside it.
    # In the eval case every ANR report line is its own record with the trigger's pid/tid/tag
    # (680/2659 ActivityManager). Without the gap limit, `follow` would run on to line 537
    # ("Killing ...: bg anr", same thread, after 25 unrelated lines) and keep 59 records.
    follow: bool = False


@dataclass(frozen=True)
class Rule:
    """One filtering rule.

    Validated when built: a mistake raises ValueError naming the rule, because a typo must
    never mean "matches nothing" (see DESIGN.md).
    """

    name: str
    match: Match
    kind: RuleKind = "match"
    context: Context = field(default_factory=Context)
    # Every block bypasses the level and tag filters. always_keep also bypasses the time window
    # and protects the block from repeat collapsing (see DESIGN.md, "Behaviour", point 2).
    always_keep: bool = False
    # Only for kind == "repeat": fires when the trigger occurs at least `min_count` times
    # within `within`.
    min_count: int | None = None
    within: timedelta | None = None

    def __post_init__(self) -> None:
        if is_blank(self.name):
            raise ValueError("Rule name cannot be empty")

        if is_blank(self.match.tag):
            raise ValueError(f"Rule: {self.name}: tag must not be empty")

        # The parser strips whitespace around log tags, so "AndroidRuntime " could never match.
        if self.match.tag is not None and self.match.tag != self.match.tag.strip():
            raise ValueError(
                f"Rule: {self.name}: tag {self.match.tag!r} has leading or trailing whitespace"
            )

        if is_blank(self.match.message):
            raise ValueError(f"Rule: {self.name}: message must not be empty")

        # Blank values are rejected above, so only None ("not given") is left here.
        if self.match.tag is None and self.match.message is None:
            raise ValueError(f"Rule: {self.name}: either tag or message must be specified")

        if self.kind == "repeat":
            if self.min_count is None or self.min_count < 2:
                raise ValueError(f"Rule: {self.name}: kind 'repeat' requires min_count >= 2")
            if self.within is None or self.within <= timedelta(0):
                raise ValueError(f"Rule: {self.name}: kind 'repeat' requires within > 0")
        elif self.kind == "match":
            if self.min_count is not None or self.within is not None:
                raise ValueError(f"Rule: {self.name}: kind 'match' must not set min_count / within")
        else:
            raise ValueError(f"Rule: {self.name}: unknown kind {self.kind!r}")

        if self.context.before < 0 or self.context.after < 0:
            raise ValueError(f"Rule: {self.name}: context before / after must not be negative")

        # Compiled here only to fail early on a bad pattern. Matching (filters.py) passes the
        # pattern strings to re.fullmatch / re.search; re's built-in cache keeps them compiled.
        if self.match.regex:
            for field_name, pattern in (("tag", self.match.tag), ("message", self.match.message)):
                if pattern is None:
                    continue
                try:
                    re.compile(pattern)
                except re.error as e:
                    raise ValueError(
                        f"Rule: {self.name}: invalid {field_name} regex {pattern!r}: {e}"
                    ) from e

        if self.match.min_level is not None and self.match.min_level not in LEVELS:
            raise ValueError(
                f"Rule: {self.name}: unknown min_level {self.match.min_level!r}, "
                f"allowed: {', '.join(LEVELS)}"
            )


# Built-in rules. The critical ones are on by default and `always_keep` (see DESIGN.md).
BUILTIN_RULES: tuple[Rule, ...] = (
    Rule(
        name="crash",
        match=Match(tag="AndroidRuntime", message="FATAL EXCEPTION", min_level="E"),
        # In evals/cases/ (the app-crash case) the trigger is "E AndroidRuntime: FATAL
        # EXCEPTION: main", followed by the process line, the exception and 11 frames with the
        # same pid/tid/tag: `follow` keeps those 14 lines and stops there. The line before it,
        # "D AndroidRuntime: Shutting down VM", has the same pid/tid, so `before` stays 0.
        # The tag is required: a crash logged under another tag would be missed.
        # `after` caps `follow` (see Context): 40 leaves headroom over the 14 lines; a long trace
        # with several "Caused by" sections may need more.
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
        # `after` caps `follow` (see Context): 60 leaves headroom over the 33 lines. The gap
        # limit ends the block at line 511, before the unrelated lines up to line 537.
        context=Context(after=60, follow=True),
        always_keep=True,
    ),
    # Native crash: two rules, because the two parts are logged by different processes. In
    # evals/cases/ (the native-crash case) the crashed process logs "F libc: Fatal signal 11
    # (SIGSEGV) ... SI_USER from pid ..." (line 842); crash_dump64 then logs the report as
    # "F DEBUG" lines (848-876), with crash_dump64, tombstoned and logd lines in between. `follow`
    # cannot reach from one to the other (other pid), and a `before` count on the report would be
    # a guess from one capture: another device logs more or fewer lines in between, so it would
    # miss the libc line or pull in unrelated ones. Each rule finds its own line.
    Rule(
        name="tombstone",
        match=Match(tag="DEBUG", message="*** *** ***", min_level="F"),
        # The trigger is the report's first line, "F DEBUG: *** *** *** ...". The tag and
        # min_level stop an app's "I MyApp: *** *** ***" banner from opening an always_keep
        # block. Every report line has the trigger's pid/tid/tag (crash_dump64, DEBUG), the
        # empty "F DEBUG   :" lines too, so `follow` keeps the whole report and stops at its last
        # line (876). The line before it, "E DEBUG: failed to read process info", is the same
        # thread but adds nothing, so `before` stays 0. "E tombstoned: Tombstone written to"
        # (879) stays outside; at level E it passes the default level filter anyway.
        # `after` caps `follow` (see Context): the report is 28 records after the trigger; 100
        # leaves headroom for longer reports on real devices (more frames, "memory near"
        # sections) and for other processes' lines inside the report, which count too.
        context=Context(after=100, follow=True),
        always_keep=True,
    ),
    Rule(
        name="fatal_signal",
        match=Match(tag="libc", message="Fatal signal", min_level="F"),
        # One line, the default context: it names the signal and, for a signal sent from
        # outside, its sender ("SI_USER from pid ..."). The lines around it come from other
        # processes (adbd, crash_dump64), so context would only add noise that always_keep
        # would push past every filter. always_keep, so the line survives --tag and --since
        # like the report.
        always_keep=True,
    ),
    Rule(
        name="low_memory_kill",
        match=Match(tag="lowmemorykiller", message="Kill", min_level="I"),
        # In evals/cases/ (the low-memory case) lmkd logs each kill as one level-I line, e.g.
        # 2883: "I lowmemorykiller: Kill 'com.android.cellbroadcastreceiver' (2322), uid 10120,
        # oom_score_adj 975 to free 99412kB rss, ...; reason: low watermark is breached". The
        # default --level W drops it, so without this rule the model never sees the memory
        # pressure; a rule block bypasses the level and tag filters.
        # "Kill" (case-sensitive) matches both this format and the older "Killing '<process>'"
        # of earlier lmkd versions; lmkd's lowercase error messages ("kill(...) failed") do not
        # match. The tag keeps an app's line mentioning "Kill" out; min_level keeps out lmkd's
        # own D/V debug lines.
        # One line, the default context: it already names the process, pid, oom_score_adj,
        # freed memory and the reason. The lines that follow every kill, "I ActivityManager:
        # Process ... has died: cch" and "I Zygote: Process ... exited due to signal 9
        # (Killed)", come from other processes, so `follow` cannot reach them, and an `after`
        # count would be a guess from one capture.
        # Not always_keep: killing a cached background process (oom_score_adj 900+) is the
        # system working as designed, not a crash. The line still bypasses --level and --tag,
        # but stays inside --since/--until, so a window of 10:00-10:05 shows no kills from
        # 09:30 (the eval case selects such a window).
        always_keep=False,
    ),
    # Open (DESIGN.md, milestone 2): a boot-loop rule, kind="repeat" on the line that marks a
    #   system server start, with min_count/within. Do not guess the tag/message: take them from
    #   a real emulator boot log first (see DESIGN.md, open questions).
)
