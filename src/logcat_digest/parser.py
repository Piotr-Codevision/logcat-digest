"""Parse logcat text (threadtime format) into records that keep their original line numbers."""

import re
from collections.abc import Iterable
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


class LogRecord:
    line_no: int
    timestamp: datetime
    pid: int
    tid: int
    level: str
    tag: str
    message: str
    continuation: tuple[ContinuationLine, ...] = ()

    def __init__(self, line_no, timestamp, pid, tid, level, tag, message):
        self.line_no = line_no
        self.timestamp = timestamp
        self.pid = pid
        self.tid = tid
        self.level = level
        self.tag = tag
        self.message = message
        self.continuation = ()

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
            last = records[-1]
            last.continuation = last.continuation + ((line_no, text),)

    return records
