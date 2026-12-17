"""Claude API access: token estimate, the request on the configured model, reading actual usage
from the response. The API key comes only from ANTHROPIC_API_KEY.

`format_records` and `estimate_tokens` need neither the key nor the network: `--dry-run` uses
them to show exactly what would be sent (see docs/DESIGN.md, "Dry run output").
"""

from logcat_digest.filters import KeptRecord

# The fixed instructions sent with every request. Written in milestone 5; until then it is empty
# and the estimate counts only the log.
SYSTEM_PROMPT = ""


def format_records(kept: list[KeptRecord]) -> str:
    """The log part of the request: one line per physical line, each with its original number.

    Used by `--dry-run` and by the API call alike, so what the dry run shows is what is sent.
    """
    # TODO: (DESIGN.md, "Dry run output", point 2)
    #   - a record: f"{line_no}: {record}"; str(LogRecord) is the threadtime header plus the
    #     message, already redacted by redact_records;
    #   - a collapsed record (repeat_count > 1): f"{line_no}-{last_line_no} (×{repeat_count}): ..."
    #   - then each continuation line with its own number: f"{line_no}: {text}";
    #   - lines joined with "\n", one "\n" at the end; an empty list gives "".
    raise NotImplementedError


def estimate_tokens(text: str) -> int:
    """Offline estimate of the input tokens for `text`: no key, no network."""
    # TODO: characters / 4, rounded up (DESIGN.md, "Dry run output", point 5). The caller passes
    #   the system prompt and the payload together.
    raise NotImplementedError
