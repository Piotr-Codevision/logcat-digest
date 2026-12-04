# logcat-digest — design overview

Short description of planned functionality, intended as input for backlog planning.
Implementation is done by the owner; Claude is used for brainstorming, review and design alignment.

## Purpose

A CLI that turns a long Android logcat into a short, trustworthy digest: what happened, what is
most serious, and where to look in the original log. Filtering and redaction happen locally;
only the reduced, redacted text is sent to the Claude API, on the cheapest model by default.

## Pipeline

```
input (file | stdin)
  -> parser   : text -> LogRecord[] (with original line numbers)
  -> filters  : LogRecord[] -> reduced LogRecord[] (+ collapsed-repeat counts, critical blocks kept)
  -> redact   : text -> redacted text + list of what was masked
  -> llm      : token estimate -> budget check -> API call -> Digest + usage
  -> report   : Digest -> Markdown (or JSON via --json)
```

`--dry-run` stops after the token estimate and never calls the API.

## Modules in `src/logcat_digest/`

| File | Responsibility | Main input → output |
|---|---|---|
| `cli.py` | Argument parsing and orchestration of the pipeline; exit codes; user-facing messages and the budget prompt. No business logic. | argv → exit code |
| `parser.py` | Parse the `threadtime` format into records. Keep unparsable lines (e.g. `--------- beginning of main`, stack-trace continuations) attached to the previous record, never silently drop them. | text lines → `LogRecord(line_no, timestamp, pid, tid, level, tag, message)` |
| `filters.py` | Level / tag / time-window filters; collapsing repeated lines into one with a counter; detection of critical blocks (`FATAL EXCEPTION`, `ANR in`, stack traces, tombstones), which are always kept whole regardless of filters. Reports line counts before/after. | records + options → reduced records + stats |
| `redact.py` | Best-effort masking of e-mails, IPv4/IPv6, MAC addresses, serial numbers, tokens/keys. Deterministic placeholders (e.g. `<IP_1>`) so the model can still tell values apart. Returns what was masked for `--show-redacted`. | text → redacted text + redaction list |
| `llm.py` | Everything that talks to the API: model selection (`--model`, `LOGCAT_DIGEST_MODEL`, default cheapest), input token estimate, the request with the system prompt, structured output, reading actual usage. API key only from `ANTHROPIC_API_KEY`. | redacted text → `Digest` + usage |
| `schema.py` | The result contract shared by `llm.py`, `report.py` and evals: `Digest(summary, issues[], hypotheses[])`; each issue has severity, kind (crash / ANR / error / warning), component or tag, count, line numbers, short description. | — |
| `report.py` | Render a `Digest` as terminal Markdown, plus a footer with line reduction and token usage. JSON output is a direct dump of the schema. | `Digest` + stats → text |

## CLI behaviour

- Options: `--level` (default `W`), `--tag` (repeatable), `--since`, `--max-tokens-in` (default 20 000),
  `--model`, `--json`, `--dry-run`, `--show-redacted`, `--version`.
- Before any API call: lines before/after filtering and the token estimate are shown.
- Estimate above `--max-tokens-in`: stop and ask (interactive) or fail (non-interactive), never send silently.
- Proposed exit codes: `0` success, `1` runtime/API error, `2` usage error, `3` token budget exceeded.

## Non-functional requirements

- Python ≥ 3.11, standard library first; the only runtime dependency is `anthropic`.
- Unit tests never call the API (mock the client); CI runs without an API key.
- Fixtures: emulator or hand-written logs with made-up values only (`tests/fixtures/README.md`).
- Nothing leaves the machine before filtering and redaction.

## Suggested milestones (for the backlog)

1. **Parser** with tests on emulator logs, including continuation lines.
2. **Filters**: level/tag/time, repeat collapsing, critical-block preservation; line-reduction stats.
3. **Dry run end to end**: CLI wiring, offline token estimate, no API.
4. **Redaction** with a dedicated fixture of fake sensitive values and `--show-redacted`.
5. **LLM call** with structured output into `schema.Digest`, usage reporting, budget check.
6. **Report** (Markdown and JSON).
7. **Evals**: 5–10 cases with expected findings, graded by code (`make eval`).
8. Later: chunking (map-reduce) for long logs, Claude Code skill wrapper.

## MVP acceptance criteria

1. A log with an app crash yields a digest that lists the crash first, with the correct line number.
2. Filtering removes at least 80% of lines on typical logs (measured, not assumed).
3. `--dry-run` makes no API call and works without an API key.
4. Actual token usage is printed after every API call.
5. No fake e-mail, IP or key from the redaction fixture appears in the request payload (tested).

## Open design questions (for brainstorming)

- Token estimate in `--dry-run` without a key: offline heuristic (characters / ~4) vs the API's
  token-counting endpoint when a key is available — accuracy vs "no network in dry run".
- Repeat collapsing: exact duplicates only, or normalized (numbers/hex masked) near-duplicates?
- Structured output: forced tool call with a JSON schema vs JSON-in-prompt with validation.
- Line numbers after collapsing and redaction: how to keep them stable and verifiable.
- Serial-number and token patterns: how aggressive before false positives make logs unreadable.
