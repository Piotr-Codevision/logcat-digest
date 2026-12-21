"""Claude API access: token estimate, the request on the configured model, reading actual usage
from the response. The API key comes only from ANTHROPIC_API_KEY.

`format_records` and `estimate_tokens` need neither the key nor the network: `--dry-run` uses
them to show exactly what would be sent (see docs/DESIGN.md, "Dry run output").
"""

from math import ceil

from logcat_digest.filters import KeptRecord

# The fixed instructions sent with every request. Written in milestone 5; until then it is empty
# and the estimate counts only the log.
SYSTEM_PROMPT = ""


def format_records(kept: list[KeptRecord]) -> str:
    """The log part of the request: one line per physical line, each with its original number.

    Used by `--dry-run` and by the API call alike, so what the dry run shows is what is sent.
    Format (docs/DESIGN.md, "Dry run output", point 2):

        12: 12-04 11:00:11.000  1500  1500 E AndroidRuntime: FATAL EXCEPTION: main
        13: java.lang.IllegalStateException: cannot reach <IPV4_2>
        2-4 (×3): 12-04 10:00:01.000   200   210 D Noise: heartbeat

    Every line ends with "\\n"; an empty list gives "".
    """
    lines: list[str] = []
    for kept_record in kept:
        record = kept_record.record
        # A collapsed record shows the range it stands for: first-last (×count).
        if kept_record.repeat_count == 1:
            prefix = str(record.line_no)
        else:
            prefix = f"{record.line_no}-{kept_record.last_line_no} (×{kept_record.repeat_count})"

        # str(record) is the threadtime header plus the (redacted) message.
        lines.append(f"{prefix}: {record}")
        # Continuation lines (stack frames) keep their own line numbers.
        for line_no, text in record.continuation:
            lines.append(f"{line_no}: {text}")

    return "".join(line + "\n" for line in lines)


def estimate_tokens(text: str) -> int:
    """Offline estimate of the input tokens for `text`: no key, no network.

    Characters / 4, rounded up (docs/DESIGN.md, "Dry run output", point 5). The caller passes
    the system prompt and the payload together.
    """
    return ceil(len(text) / 4)
