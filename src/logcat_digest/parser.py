"""Parse logcat text (threadtime format) into records that keep their original line numbers."""

import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import datetime

# 12-04 15:49:11.969   680  1205 W system_server: AIBinder_linkToDeath is being called.
LOGCAT_PATTERN = re.compile(
    r"^(?P<month>\d{2})-(?P<day>\d{2})\s+"
    r"(?P<hour>\d{2}):(?P<minute>\d{2}):(?P<second>\d{2})\.(?P<ms>\d{3})\s+"
    r"(?P<pid>\d+)\s+"
    r"(?P<tid>\d+)\s+"
    r"(?P<level>[VDIWEF])\s+"
    r"(?P<tag>.*?)\s*:(\s|$)"
    r"(?P<message>.*)$"
)

ContinuationLine = tuple[int, str]


@dataclass(frozen=True)
class LogRecord:
    """One logcat record (a line with a header) and the lines without one attached to it.

    Frozen: a later stage that needs other values makes a new record with dataclasses.replace(),
    so no stage changes a record another stage still holds.
    """

    line_no: int
    timestamp: datetime
    pid: int
    tid: int
    level: str
    tag: str
    message: str
    continuation: tuple[ContinuationLine, ...] = ()

    def __str__(self) -> str:
        ts = self.timestamp.strftime("%m-%d %H:%M:%S.%f")[:-3]
        return f"{ts} {self.pid:5d} {self.tid:5d} {self.level} {self.tag}: {self.message}"


def parse_line(line_no: int, line: str, year: int):
    match = LOGCAT_PATTERN.match(line)
    if not match:
        return None

    return LogRecord(
        line_no=line_no,
        timestamp=datetime(
            year=year,
            month=int(match.group("month")),
            day=int(match.group("day")),
            hour=int(match.group("hour")),
            minute=int(match.group("minute")),
            second=int(match.group("second")),
            microsecond=int(match.group("ms")) * 1000,
        ),
        pid=int(match.group("pid")),
        tid=int(match.group("tid")),
        level=match.group("level"),
        tag=match.group("tag"),
        message=match.group("message"),
    )


def parse_lines(lines: Iterable[str], year: int | None = None) -> list[LogRecord]:
    resolved_year = year if year is not None else datetime.now().year
    records: list[LogRecord] = []

    for line_no, raw_line in enumerate(lines, start=1):
        text = raw_line.rstrip("\r\n")
        record = parse_line(line_no=line_no, line=text, year=resolved_year)

        if record is not None:
            records.append(record)
        elif records and text:
            # A line without a header belongs to the record above; records are frozen, so the
            # last one is replaced by a copy with the line added.
            last = records[-1]
            records[-1] = replace(last, continuation=last.continuation + ((line_no, text),))

    return records
