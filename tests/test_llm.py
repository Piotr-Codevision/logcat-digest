"""Unit tests for llm.py.

Unit tests never call the API: the formatting and the estimate need no client at all, and the
call itself gets a fake client (SimpleNamespace objects with the attributes llm.py reads).
"""

import json
import re
from types import SimpleNamespace

import pytest

from logcat_digest import llm
from logcat_digest.filters import KeptRecord
from logcat_digest.parser import parse_lines
from logcat_digest.schema import DIGEST_JSON_SCHEMA, digest_from_dict

# Made-up lines for the format_records tests (see tests/fixtures/README.md).
#  1      a normal record
#  2-4    the same record three times (to collapse by hand in a test)
#  5      a crash record with two continuation lines, 6 and 7
SAMPLE_LOG = """\
12-04 11:00:00.000  1100  1100 I ConnectivityService: connected
12-04 11:00:01.000   200   210 D Noise: heartbeat
12-04 11:00:02.000   200   210 D Noise: heartbeat
12-04 11:00:03.000   200   210 D Noise: heartbeat
12-04 11:00:04.000  1500  1500 E AndroidRuntime: FATAL EXCEPTION: main
java.lang.IllegalStateException: example
\tat com.example.app.Net.connect(Net.java:42)
"""


@pytest.fixture
def records():
    # A fixed year: threadtime has none, and a test must not depend on today's date.
    # Index vs line number: records[0] is line 1, records[4] is line 5.
    return parse_lines(SAMPLE_LOG.splitlines(keepends=True), year=2024)


# --- format_records ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("index", "expected"),
    [
        pytest.param(
            0, "1: 12-04 11:00:00.000  1100  1100 I ConnectivityService: connected\n", id="line-1"
        ),
        pytest.param(2, "3: 12-04 11:00:02.000   200   210 D Noise: heartbeat\n", id="line-3"),
    ],
)
def test_format_records_prefixes_each_line_with_its_number(records, index, expected):
    assert llm.format_records([KeptRecord(records[index])]) == expected


def test_format_records_numbers_continuation_lines(records):
    # The crash on line 5 has two continuation lines (6, 7): each keeps its own number, and
    # the text is unchanged (line 7 keeps its tab).
    result = llm.format_records([KeptRecord(records[4])])
    assert result.splitlines() == [
        "5: 12-04 11:00:04.000  1500  1500 E AndroidRuntime: FATAL EXCEPTION: main",
        "6: java.lang.IllegalStateException: example",
        "7: \tat com.example.app.Net.connect(Net.java:42)",
    ]


def test_format_records_marks_a_collapsed_record(records):
    # Two identical records on lines 2 and 4 (filtering dropped line 3 between them): the range
    # comes from last_line_no, not from the count, so it is "2-4", not "2-3".
    kept = KeptRecord(records[1], repeat_count=2, last_line_no=4)

    assert llm.format_records([kept]) == (
        "2-4 (×2): 12-04 11:00:01.000   200   210 D Noise: heartbeat\n"
    )


def test_format_records_keeps_the_order_of_the_input(records):
    # Line 5 before line 1 on purpose: the output follows the input, it is not sorted, and
    # continuation lines stay with their own record. Comparing the numbers is enough.
    result = llm.format_records([KeptRecord(records[4]), KeptRecord(records[0])])

    assert [line.split(":")[0] for line in result.splitlines()] == ["5", "6", "7", "1"]


def test_format_records_on_empty_input():
    # Nothing kept: an empty payload, not a lone "\n".
    assert llm.format_records([]) == ""


# --- estimate_tokens --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param("", 0, id="empty"),
        pytest.param("ab", 1, id="exactly-two"),
        pytest.param("abc", 2, id="rounds-up"),
        pytest.param("abcd", 2, id="four-is-two"),
    ],
)
def test_estimate_tokens_is_characters_divided_by_two_rounded_up(text, expected):
    assert llm.CHARS_PER_TOKEN == 2  # the measured factor; a change must be deliberate
    assert llm.estimate_tokens(text) == expected


def test_system_prompt_states_the_issue_limit():
    # Only that the limit is in the prompt and matches the constant; how well the wording works
    # is for the evals.
    assert llm.MAX_ISSUES == 8
    assert f"at most {llm.MAX_ISSUES} problems" in llm.SYSTEM_PROMPT
    assert "{" not in llm.SYSTEM_PROMPT  # every f-string placeholder was filled


def test_system_prompt_folds_dependent_errors_into_their_issue():
    # The rule the app-crash eval case measures (DESIGN.md, "Evals"); its effect is for the
    # evals, this only catches an edit that drops it.
    assert "Errors that follow from another issue" in llm.SYSTEM_PROMPT
    assert "not as issues of their own" in llm.SYSTEM_PROMPT


def test_system_prompt_defines_the_crash_kind():
    # A process that exits on its own (the NFC restart loop in the native-crash eval case) was
    # labelled "crash" in half the runs; the definition is measured by the evals, this only
    # catches an edit that drops it. Short fragments, so a wording tweak does not break it.
    assert 'Kind "crash" is' in llm.SYSTEM_PROMPT
    assert 'is kind "error"' in llm.SYSTEM_PROMPT


def test_system_prompt_orders_the_summary_and_issues_by_severity():
    # The summary opened with a lesser issue although a crash was issue 1 (native app crash case,
    # 3 of 3 runs). Issues are "most severe first", matching the sort in digest_from_dict. "The
    # most severe issue" in the summary line was tried and dropped: copied into more summaries,
    # and a log without a crash opened with "No crash or ANR appears" (DESIGN.md, "Evals").
    assert "the first sentence is about the first issue" in llm.SYSTEM_PROMPT
    assert "the most severe first" in llm.SYSTEM_PROMPT


def test_system_prompt_keeps_a_signal_sent_from_outside_a_crash():
    # A tombstone's SI_USER ("from pid N") was named in 1 of 17 native-crash runs; the sentence
    # asks for it in the description and keeps the kind "crash".
    assert "SI_USER" in llm.SYSTEM_PROMPT
    assert "is still a crash" in llm.SYSTEM_PROMPT


def test_system_prompt_rates_system_kills_as_designed_minor():
    # lmkd killing cached background apps was rated critical once (low-memory case).
    assert "killed to free memory" in llm.SYSTEM_PROMPT
    assert "is minor unless" in llm.SYSTEM_PROMPT


def test_system_prompt_folds_clients_of_a_missing_service_into_its_issue():
    # The process that keeps exiting and the lookups of its missing service were two issues in
    # most runs of the cases that have them; part of the dependent-errors sentence above.
    assert "failing to reach a service" in llm.SYSTEM_PROMPT


def test_system_prompt_leaves_out_routine_errors_of_a_healthy_system():
    # The clean eval case listed every error line as an issue (7-10 issues, some major) and never
    # called the log normal; "routine warnings" was read as warnings only. With that fixed, it
    # still listed 5-8 minor issues whose descriptions said "no visible effect". Short fragments.
    assert "warnings and errors that a healthy system logs routinely" in llm.SYSTEM_PROMPT
    assert "log with only these is a log without problems" in llm.SYSTEM_PROMPT
    assert "it says the log looks normal" in llm.SYSTEM_PROMPT
    assert "whose effect the log does not show is not an issue" in llm.SYSTEM_PROMPT


# --- milestone 5: the API call ------------------------------------------------------------

# A valid answer as JSON text, made-up values (the same shape as the fixture in test_schema.py).
ANSWER_JSON = """{
  "summary": "The app crashed once.",
  "issues": [{"severity": "critical", "kind": "crash", "component": "AndroidRuntime",
              "count": 1, "line_numbers": [5], "description": "IllegalStateException."}],
  "hypotheses": [{"statement": "The crash follows the heartbeats.", "line_numbers": [2, 5]}]
}"""


def fake_response(text=ANSWER_JSON, stop_reason="end_turn", thinking_first=False):
    """What client.messages.create() returns, reduced to what read_response reads."""
    content = [SimpleNamespace(type="text", text=text)]
    if thinking_first:
        content.insert(0, SimpleNamespace(type="thinking", thinking=""))
    usage = SimpleNamespace(input_tokens=1200, output_tokens=300)
    return SimpleNamespace(stop_reason=stop_reason, content=content, usage=usage)


@pytest.mark.parametrize(
    ("cli_model", "environ", "expected"),
    [
        pytest.param("claude-x", {"LOGCAT_DIGEST_MODEL": "claude-y"}, "claude-x", id="flag-wins"),
        pytest.param(None, {"LOGCAT_DIGEST_MODEL": "claude-y"}, "claude-y", id="env"),
        pytest.param(None, {}, "DEFAULT", id="default"),
        pytest.param(None, {"LOGCAT_DIGEST_MODEL": ""}, "DEFAULT", id="empty-env"),
        pytest.param("", {"LOGCAT_DIGEST_MODEL": "claude-y"}, "claude-y", id="empty-flag"),
    ],
)
def test_select_model(cli_model, environ, expected):
    # "DEFAULT" stands for llm.DEFAULT_MODEL, so the test does not repeat the model ID.
    want = llm.DEFAULT_MODEL if expected == "DEFAULT" else expected
    assert llm.select_model(cli_model, environ) == want


def test_build_request_sends_the_payload_and_the_schema():
    r = llm.build_request("1: line\n", "claude-x")
    # Exactly these keys: an unknown one would fail only at run time, on a paid call.
    assert set(r) == {"model", "max_tokens", "system", "messages", "output_config"}
    assert r["model"] == "claude-x"
    assert r["max_tokens"] == llm.MAX_TOKENS_OUT
    assert r["system"] is llm.SYSTEM_PROMPT
    assert r["messages"] == [{"role": "user", "content": "1: line\n"}]
    # The same object test_schema.py checks, not a copy that could drift.
    assert r["output_config"] == {"format": {"type": "json_schema", "schema": DIGEST_JSON_SCHEMA}}
    assert r["output_config"]["format"]["schema"] is DIGEST_JSON_SCHEMA


USAGE = llm.Usage(input_tokens=1200, output_tokens=300)  # as in fake_response()


@pytest.mark.parametrize("thinking_first", [False, True], ids=["text-only", "thinking-first"])
def test_read_response_returns_the_digest_and_usage(thinking_first):
    digest, usage = llm.read_response(fake_response(thinking_first=thinking_first))
    assert digest.summary == "The app crashed once."
    assert digest.issues[0].component == "AndroidRuntime"
    assert usage == USAGE


@pytest.mark.parametrize(
    ("response", "message"),
    [
        pytest.param(fake_response(stop_reason="refusal"), "refusal", id="refusal"),
        pytest.param(fake_response(stop_reason="max_tokens"), "cut off", id="cut-off"),
        pytest.param(
            fake_response(stop_reason="model_context_window_exceeded"),
            "unexpected stop reason: 'model_context_window_exceeded'",
            id="other-stop",
        ),
        pytest.param(fake_response(text=""), "no text", id="no-text"),
        pytest.param(fake_response(text="not json"), "not JSON", id="not-json"),
        pytest.param(
            fake_response(text='{"summary": "x"}'),
            re.escape("does not fit the schema: digest: missing 'issues'"),
            id="bad-digest",
        ),
    ],
)
def test_read_response_rejects_an_unusable_answer(response, message):
    with pytest.raises(llm.LlmError, match=message) as caught:
        llm.read_response(response)
    # The call was paid for even though the answer is unusable: the usage goes with the error.
    assert caught.value.usage == USAGE


def test_read_response_keeps_the_original_error_as_the_cause():
    with pytest.raises(llm.LlmError) as caught:
        llm.read_response(fake_response(text="not json"))
    assert isinstance(caught.value.__cause__, json.JSONDecodeError)


def test_summarize_calls_the_client_once_with_the_request():
    # A fake client: only client.messages.create exists, and it records its keyword arguments.
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        return fake_response()

    client = SimpleNamespace(messages=SimpleNamespace(create=create))
    digest, usage = llm.summarize(client, "1: line\n", "claude-x")

    assert calls == [llm.build_request("1: line\n", "claude-x")]
    # The response went through read_response: a Digest and the usage, not the raw response.
    assert digest.summary == "The app crashed once."
    assert usage == USAGE


def test_summarize_lets_an_unusable_answer_through_to_the_caller():
    # No try/except in summarize: the CLI decides the exit code.
    client = SimpleNamespace(
        messages=SimpleNamespace(create=lambda **kwargs: fake_response(stop_reason="refusal"))
    )
    with pytest.raises(llm.LlmError, match="refusal"):
        llm.summarize(client, "1: line\n", "claude-x")


def test_sent_line_numbers_include_ranges_and_continuations(records):
    # Lines 2-4 collapsed by hand, as in test_format_records_marks_a_collapsed_record.
    kept = [
        KeptRecord(records[0]),
        KeptRecord(records[1], repeat_count=3, last_line_no=4),
        KeptRecord(records[4]),
    ]
    # 1; the range 2-4 shows 2 and 4, not 3; the crash at 5 with its frames 6 and 7.
    assert llm.sent_line_numbers(kept) == {1, 2, 4, 5, 6, 7}


def test_sent_line_numbers_match_the_payload(records):
    # Every "N:" or "N-M (×K):" prefix in format_records is a sent number, and nothing else is.
    kept = [KeptRecord(records[0]), KeptRecord(records[1], repeat_count=3, last_line_no=4)]
    kept += [KeptRecord(records[4])]
    shown = set()
    for line in llm.format_records(kept).splitlines():
        prefix = line.split(":", 1)[0].split(" ", 1)[0]  # "2-4 (×3)" -> "2-4"
        shown.update(int(number) for number in prefix.split("-"))
    assert llm.sent_line_numbers(kept) == shown


def test_sent_line_numbers_on_empty_input():
    assert llm.sent_line_numbers([]) == set()


@pytest.mark.parametrize(
    ("sent", "expected"),
    [
        pytest.param({1, 2, 5, 9}, [], id="all-sent"),
        pytest.param({1, 5}, [2], id="hypothesis-only"),
        # 5 is cited by the issue and by the hypothesis: reported once.
        pytest.param({2}, [5], id="cited-twice"),
        pytest.param(set(), [2, 5], id="none-sent-sorted"),
    ],
)
def test_unknown_line_numbers_finds_made_up_numbers(sent, expected):
    # ANSWER_JSON cites 5 in its issue and 2, 5 in its hypothesis.
    digest = digest_from_dict(json.loads(ANSWER_JSON))
    assert llm.unknown_line_numbers(digest, sent) == expected


def test_unknown_line_numbers_are_sorted():
    # Small numbers often come out of a set in order by chance; these do not (1000, 33, 7).
    hypothesis = {"statement": "A guess.", "line_numbers": [1000, 33, 7]}
    digest = digest_from_dict({"summary": "x", "issues": [], "hypotheses": [hypothesis]})
    assert llm.unknown_line_numbers(digest, set()) == [7, 33, 1000]


def test_unknown_line_numbers_on_a_clean_log():
    digest = digest_from_dict({"summary": "Nothing wrong.", "issues": [], "hypotheses": []})
    assert llm.unknown_line_numbers(digest, set()) == []
