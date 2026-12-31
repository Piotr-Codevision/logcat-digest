"""Claude API access: token estimate, the request on the configured model, reading actual usage
from the response. The API key comes only from ANTHROPIC_API_KEY.

`format_records` and `estimate_tokens` need neither the key nor the network: `--dry-run` uses
them to show exactly what would be sent (see docs/DESIGN.md, "Dry run output").
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from math import ceil

from logcat_digest.filters import KeptRecord
from logcat_digest.schema import DIGEST_JSON_SCHEMA, Digest, digest_from_dict

# The fixed instructions sent with every request; the estimate counts them too. Plain prose, no
# shouting: current models follow calm instructions. The JSON shape itself is enforced by
# DIGEST_JSON_SCHEMA, so the prompt explains only what the schema cannot say: meaning, sources,
# lengths. Keep it short: it is sent (and paid for) with every request.

# The most issues the prompt asks for: keeps the digest focused, the answer cheaper and well
# below MAX_TOKENS_OUT. Asked for, not enforced: an answer with more is still shown.
MAX_ISSUES = 8

# Sentences added for gaps the evals found: summary order, system kills as designed, signals
# sent from outside, clients of a service that is down, routine errors of a healthy system
# (DESIGN.md, "Evals").
# An f-string, so the number comes from MAX_ISSUES. Any literal { or } in it must be doubled.
SYSTEM_PROMPT = f"""\
You analyze an excerpt of an Android logcat for a developer who wants to know what went wrong \
and why. The excerpt was filtered and redacted before it reached you.

Input format: one log line per line, starting with its line number in the original log, e.g. \
"479: 12-04 10:15:02.123  1500  1500 E Tag: message". A prefix like "2-4 (×3):" stands for 3 \
identical lines, the first at line 2 and the last at line 4. Lines without a timestamp are \
continuation lines, such as stack frames. Placeholders like <IPV4_1> or <SECRET_2> replace \
redacted values; the same placeholder means the same value. Lines between the numbers shown \
were filtered out, so do not assume what they contained.

Answer with:
- summary: 2 to 4 sentences on what happened; the first sentence is about the first issue, if \
there is one, otherwise it says the log looks normal.
- issues: at most {MAX_ISSUES} problems, the most severe first. Merge lines that show the same \
problem into one issue; count is how many times it occurs. Leave out warnings and errors that a \
healthy system logs routinely and that do not point to a failure, such as large parcels, \
configuration chatter, handled exceptions, skipped polls, missing optional resources, or slow \
operations and short launch jank with no visible effect; mention them in the summary only if \
they explain an issue. A line whose effect the log does not show is not an issue, even at error \
level. A log with only these is a log without problems: leave issues empty. \
Severity is the impact on the user or the system, not the log level: critical for crashes, ANRs \
and lost data, major for broken features, minor for the rest. Kind "crash" is a process killed \
by an uncaught exception or a fatal signal such as SIGSEGV or SIGABRT. A tombstone whose signal \
came from another process (code SI_USER, "from pid N") is still a crash; its description says \
the signal was sent from outside. A process that exits on its own (for example to recover after \
a timeout) or that the system stops, with a SIGKILL for example, is kind "error"; when the \
system stops it as designed, such as a cached background app killed to free memory, it is minor \
unless the log shows an effect on the user. Use kind "other" when no other kind fits. The \
description is one sentence. Errors that follow from another issue (a process dying, its \
resources being torn down, clients failing to reach a service that is down) belong to that \
issue: mention them in its description, not as issues of their own.
- hypotheses: likely causes or links between issues that the log suggests but does not prove.

line_numbers: only numbers that appear at the start of input lines, the first line of each \
piece of evidence. Use an empty list for a hypothesis with no supporting line. Never invent a \
line number, a component or an event that is not in the input.
"""

# The cheapest model; --model or the LOGCAT_DIGEST_MODEL environment variable overrides it.
DEFAULT_MODEL = "claude-haiku-5-5"
MODEL_ENV = "LOGCAT_DIGEST_MODEL"

# The most the model may write. On current models thinking is on by default and its tokens
# count against max_tokens too, so this leaves room above the JSON itself.
MAX_TOKENS_OUT = 8192


@dataclass(frozen=True)
class Usage:
    """Tokens one API call actually used, from response.usage (printed after every call)."""

    input_tokens: int
    output_tokens: int


class LlmError(Exception):
    """The API answered, but not with a usable digest: refusal, cut off, broken JSON.

    The message is for the user, e.g. "the answer was cut off (max_tokens)". `usage` is what
    the failed call still cost, so the CLI can print it (usage is shown after every API call).
    API failures (network, bad key, rate limit) stay anthropic.APIError; the CLI catches both.
    """

    def __init__(self, message: str, usage: Usage | None = None):
        super().__init__(message)
        self.usage = usage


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


# Logcat text splits into short tokens (timestamps, PIDs, hex, package names): measured about 2
# characters per token on the eval case, where English text has about 4. The JSON schema and the
# API's own structured-output instructions add a few hundred tokens that are not counted here.
CHARS_PER_TOKEN = 2


def estimate_tokens(text: str) -> int:
    """Offline estimate of the input tokens for `text`: no key, no network.

    Characters / CHARS_PER_TOKEN, rounded up (docs/DESIGN.md, "Dry run output", point 5). The
    caller passes the system prompt and the payload together.
    """
    return ceil(len(text) / CHARS_PER_TOKEN)


def select_model(cli_model: str | None, environ: Mapping[str, str]) -> str:
    """The model ID: --model, else LOGCAT_DIGEST_MODEL, else DEFAULT_MODEL.

    `environ` is passed in (the CLI gives os.environ) so tests need no monkeypatch. An empty
    value counts as not set, at both levels.
    """
    # `a or b` is b when a is None or "": both are "falsy".
    if cli_model:
        return cli_model
    return environ.get(MODEL_ENV) or DEFAULT_MODEL


def build_request(payload: str, model: str) -> dict:
    """The keyword arguments for client.messages.create(): pure data, no client, no network.

    Kept apart from the call so a test can check the request without mocking anything.
    """
    return {
        "model": model,
        "max_tokens": MAX_TOKENS_OUT,
        "system": SYSTEM_PROMPT,
        "messages": [{"role": "user", "content": payload}],
        "output_config": {"format": {"type": "json_schema", "schema": DIGEST_JSON_SCHEMA}},
    }


def read_response(response) -> tuple[Digest, Usage]:
    """Turn the API response into a Digest and the actual usage, or raise LlmError.

    `response` is the SDK's Message; tests pass a small fake with the same attributes.
    """
    usage = Usage(response.usage.input_tokens, response.usage.output_tokens)

    # The stop reason first: a refused or cut-off answer is not worth parsing.
    match response.stop_reason:
        case "end_turn":
            pass
        case "refusal":
            raise LlmError("the model declined to answer (refusal)", usage)
        case "max_tokens":
            raise LlmError("the answer was cut off (max_tokens)", usage)
        case other:
            raise LlmError(f"unexpected stop reason: {other!r}", usage)

    # Thinking blocks may come first; the JSON is in the text block.
    text = "\n".join(block.text for block in response.content if block.type == "text")
    if not text:
        raise LlmError("the answer has no text", usage)

    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        raise LlmError(f"the answer is not JSON: {error}", usage) from error
    try:
        digest = digest_from_dict(data)
    except ValueError as error:
        # The message keeps the path, e.g. "issues[0].severity: 'high' not in (...)".
        raise LlmError(f"the answer does not fit the schema: {error}", usage) from error

    return digest, usage


def summarize(client, payload: str, model: str) -> tuple[Digest, Usage]:
    """One API call: payload in, Digest and usage out. The only function that uses the network.

    `client` is an anthropic.Anthropic() made by the CLI; tests pass a fake client.
    """
    response = client.messages.create(**build_request(payload, model))
    return read_response(response)


def sent_line_numbers(kept: list[KeptRecord]) -> set[int]:
    """Every line number that appears in the payload, as format_records writes it."""
    # set(), not {}: an empty {} is a dict.
    line_numbers: set[int] = set()
    for kept_record in kept:
        record = kept_record.record
        line_numbers.add(record.line_no)
        # A collapsed record shows "first-last": both numbers, not the ones in between.
        if kept_record.last_line_no is not None:
            line_numbers.add(kept_record.last_line_no)
        # Continuation lines (stack frames) keep their own numbers, which the model may cite.
        for line_no, _text in record.continuation:
            line_numbers.add(line_no)
    return line_numbers


def unknown_line_numbers(digest: Digest, sent: set[int]) -> list[int]:
    """Line numbers the model cited that were never sent: made up, sorted, no duplicates.

    The CLI prints them as a warning; the digest is still shown (DESIGN.md, "Result schema",
    point 5).
    """
    cited: set[int] = set()
    for issue in digest.issues:
        cited.update(issue.line_numbers)
    for hypothesis in digest.hypotheses:
        cited.update(hypothesis.line_numbers)
    return sorted(cited - sent)
