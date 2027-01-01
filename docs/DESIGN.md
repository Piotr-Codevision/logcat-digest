# logcat-digest — design overview

What the tool does, how and why, plus the plan for what is still open. Implementation is done by
the owner; Claude is used for brainstorming, review and design alignment.

## Purpose

A CLI that turns a long Android logcat into a short, trustworthy digest: what happened, what is
most serious, and where to look in the original log. Filtering and redaction happen locally;
only the reduced, redacted text is sent to the Claude API, on the cheapest model by default.

## Design assumptions

**Workflow, not agent.** The code is in control: a fixed pipeline (parse → filter → redact → one
API call → report) in which Claude is a single step. The model never chooses tools or decides what
happens next. This is deliberate: it keeps cost predictable and the behaviour testable.

**Local first.** Everything that can be done without a model is done locally: level, tag and time
filters; collapsing repeated lines with a counter; keeping crash blocks (`FATAL EXCEPTION`,
`ANR in`, stack traces, tombstones) whole; keeping the original line numbers.

**Rules are data, block extraction is code.** What counts as "interesting" differs between users
and devices, so it is expressed as rules (what to match, how much context to keep) and can be
extended. How a multi-line block is cut out of the log stays in code. See "Rule-based filtering".

**Honest output.** Issues are ordered by severity and carry line numbers from the original log.
Anything that is a guess is labelled as a hypothesis, separate from what the log shows.

**Privacy.** Only filtered and redacted text leaves the machine. Redaction is best effort and is
documented as such. Test data, fixtures and eval cases come from an emulator or are hand-written
with made-up values; logs from real devices are used only where the owner's organisation allows it
and never committed.

**Cost control.** Cheapest model by default; `--dry-run` shows what would be sent and the token
estimate without calling the API; `--max-tokens-in` is a hard limit. Prompt caching is added only
if the system prompt exceeds the minimum cacheable length of the chosen model (check the current
documentation first; a too-short prompt is not cached and the flag would do nothing).

**Reusable local modules.** `parser`, `filters` and `redact` are meant to be reused by a separate
project, a read-only `adb` MCP server, so that its logcat tool returns the same reduced, redacted
output without calling the Claude API (the model summarising that output is the one in Claude
Code, so there is no second API cost). See "Constraints from reuse" below.

## Scope

In scope for the first version:

- `threadtime` format only, from a file or stdin (`adb logcat -d | logcat-digest`).
- Terminal Markdown output and `--json`.
- `--dry-run`, `--show-redacted`, `--max-tokens-in`, `--level`, `--tag`, `--since`, `--until`,
  `--model`.
- Rule-based filtering with built-in rules (crash, ANR, tombstone, boot loop) defined in code, and
  summarizing a time span when nothing in particular is suspected (a time window without a tag
  filter, see "Summarizing a time span"; no separate mode).
- Unit tests without the API; evals against the real API run deliberately via `make eval`.

Planned right after the first version (see milestones), not part of it:

- Loading extra rules and filter settings from a configuration file (`--config`).
- Keyword redaction: user-given vendor, product and customer names replaced by aliases (see
  "Redaction", "Keyword redaction").

Out of scope for now:

- Other logcat formats (`brief`, `long`, `-v year`, `-v uid`, binary buffers).
- Splitting very long logs into chunks (map-reduce); candidate for later.
- Streaming (`adb logcat` without `-d`), a daemon or a UI.
- Any write access to a device.

## Pipeline

```
input (file | stdin)
  -> parser   : text -> LogRecord[] (with original line numbers)
  -> filters  : LogRecord[] + rules + options -> reduced LogRecord[] (+ collapsed-repeat counts,
                critical blocks kept, per-rule hit counts)
  -> redact   : kept records -> redacted copies (message and continuation text only, line
                numbers unchanged) + list of what was masked
  -> llm      : token estimate -> budget check -> API call -> Digest + usage
  -> report   : Digest -> Markdown (or JSON via --json)
```

`--dry-run` runs everything up to and including redaction and the token estimate, shows exactly
what would be sent, and never calls the API (see "Dry run output").

## Modules in `src/logcat_digest/`

| File | Responsibility | Main input → output |
|---|---|---|
| `cli.py` | Argument parsing and orchestration of the pipeline; exit codes; user-facing messages. No business logic. | argv → exit code |
| `parser.py` | Parse the `threadtime` format into records. Keep unparsable lines (e.g. `--------- beginning of main`, stack-trace continuations) attached to the previous record, never silently drop them. | text lines → `LogRecord(line_no, timestamp, pid, tid, level, tag, message, continuation)`, a frozen dataclass |
| `rules.py` | The `Rule` data model and the built-in rules (crash, ANR, tombstone, boot loop). Pure data plus small helpers; no matching logic. | — |
| `filters.py` | Applies rules and options: level / tag / time-window filters; collapsing repeated lines into one with a counter; extraction of matched blocks with their context; critical blocks (`FATAL EXCEPTION`, `ANR in`, stack traces, tombstones) are always kept whole regardless of filters. Reports line counts before/after and hits per rule. | records + rules + options → reduced records + stats |
| `config.py` | _Planned after the first version._ Loads and validates a configuration file into rules and filter options; clear errors naming the offending rule. | file → rules + options |
| `redact.py` | Best-effort masking of e-mails, IPv4/IPv6, MAC addresses, IMEI, and labelled secrets (tokens, keys, passwords, serials, SSIDs). Deterministic placeholders (e.g. `<IPV4_1>`) so the model can still tell values apart. Returns what was masked for `--show-redacted`. See "Redaction". | kept records → redacted copies + redaction list |
| `llm.py` | Everything that talks to the API: model selection (`--model`, `LOGCAT_DIGEST_MODEL`, default cheapest), input token estimate, formatting the kept records into the text that is sent (shared with `--dry-run`, see "Dry run output"), the request with the system prompt, structured output, reading actual usage. API key only from `ANTHROPIC_API_KEY`; formatting and the estimate need neither the key nor the network. | redacted records → payload text → `Digest` + usage |
| `schema.py` | The result contract shared by `llm.py`, `report.py` and evals: `Digest(summary, issues, hypotheses)`, the JSON schema sent to the API, and the checks that turn the model's JSON into a `Digest`. See "Result schema". | model JSON ↔ `Digest` |
| `report.py` | Render a `Digest` as Markdown: title, summary, numbered issues (severity, kind, component, count, cited lines, then the description), hypotheses with their lines. The model's text is put on one line, so a line break cannot break the layout. The line reduction and token usage are not part of it: the CLI prints them to stderr, so stdout stays the report alone. JSON output is `schema.digest_to_dict`. | `Digest` → text |

## CLI behaviour

- Options: `--level` (default `W`), `--tag` (repeatable), `--since`, `--until`,
  `--max-tokens-in` (default 20 000), `--model`, `--json`, `--dry-run`, `--show-redacted`,
  `--version`. Planned with the configuration file: `--config PATH`.
- Time arguments use the log's own format, `MM-DD HH:MM:SS`, so a range can be copied from the
  log. Milliseconds are optional (`12-04 15:49:59.759` is accepted as copied); help and error
  messages show the short form. The value has a space, so it is quoted:
  `--since "12-04 15:49:00"`.
  - `--until` includes the time given, to the end of its precision: `--until "12-04 15:49:59"`
    keeps `15:49:59.759`, so copying the timestamp of the last wanted line keeps that line. The
    CLI adds 1 s (1 ms when milliseconds are given) and passes the result to the half-open filter
    (see "Behaviour", point 2). Consecutive windows: `--until 10:29:59`, then `--since 10:30:00`.
  - Year: `threadtime` has none. The CLI uses the same year as the parser, so the arguments and
    the records always compare. A log crossing New Year is not supported in v1 (see the open
    questions).
  - The format is checked by an argparse `type=` function before any work, with the format in
    the message (`--since: expected MM-DD HH:MM:SS, got '12/04 10:15'`). argparse gives that
    function only the text, not the year, so `main()` converts the values to datetimes once the
    year is decided (`cli.parse_time`). `since` must be before `until`.
- Mode: there is one. Everything that passes `--level`, `--tag` and the time window is sent,
  plus the blocks the rules select (see "Behaviour", point 2). Summarizing a time span is the same
  filter with a time window and no `--tag` (see "Summarizing a time span"). Everything goes
  through redaction and the token budget.
- Input: a file or stdin, read as bytes and decoded by the BOM: UTF-8 (with or without a BOM)
  or UTF-16 LE/BE, which is what PowerShell's `>` writes; broken bytes become `\ufffd`. Lines
  are split only on `\n`, so a form feed or `\u2028` inside a message does not shift the line
  numbers. Input without a single logcat record (empty, another format, UTF-16 without a BOM)
  stops with exit code `1` and an error, in every mode: a digest of nothing is never wanted,
  and a real run would pay for it.
- Before any API call: lines before/after filtering and the token estimate are shown.
- Estimate above `--max-tokens-in`: stop with exit code `3` and nothing sent, in every mode;
  never send silently. There is no interactive "send anyway?" question: the log usually arrives
  on stdin (`adb logcat -d | logcat-digest`), so there is no keyboard to answer, and a script
  must never wait for one. Raising `--max-tokens-in` is the explicit "yes". The dry run and the
  real run stop at the same point (see "Dry run output", points 5 and 6).
- Output of a real run: the report as Markdown on stdout, or with `--json` the digest as JSON
  (see "Result schema", point 9). Only the result goes to stdout, so `> digest.md` saves the
  report alone; the summary, the usage line and warnings go to stderr in both formats.
  Example (shortened, from the eval case):

  ```
  # Log digest

  The log captures an ANR in com.android.vending, triggered by a SIM_STATE_CHANGED broadcast ...

  ## Issues (8)

  1. **critical** · anr · `com.android.vending` · ×1 · lines 479, 480, 481
     ActivityManager reported an ANR in com.android.vending (PID 2233) because ...

  ## Hypotheses

  - The vending ANR likely stems from the heavy system CPU load, ... (lines 3, 479, 490)
  ```

  No issues: `No issues found.`; no hypotheses: the section is left out. A hypothesis without
  lines shows `(no evidence in the log)`. The numbers are listed as the model gave them (the
  first line of each piece of evidence); ranges are an idea for later (see "Potential
  enhancements").
- Exit codes: `0` success, `1` runtime/API error, `2` usage error, `3` token budget
  exceeded (also in `--dry-run`).
- `cli.py` imports `anthropic` only right before the API call: the import takes about 3 s, so a
  dry run, `--help` and every error before the call start at once.

### Dry run output

`--dry-run` shows what would be sent, makes no API call and needs no API key or network.

1. **What is shown:** the log part of the request (the user message), in full and exactly as it
   would be sent. The system prompt is fixed text: it is counted in the token estimate, not
   printed.
2. **Line format of the payload** (also the model's input format): one function in `llm.py`,
   `format_records`, builds it for both `--dry-run` and the API call, so the two cannot drift.
   - A record: `<line_no>: <line>`; the line is the `threadtime` header unchanged plus the
     redacted message.
   - A continuation line has its own number: `13: java.lang.IllegalStateException: ...`.
   - A collapsed record: `<first>-<last> (×<count>): <first record's line>`, e.g.
     `2-4 (×3): 12-04 10:00:01.000   200   210 D Noise: heartbeat`; `last` is
     `KeptRecord.last_line_no`, its continuation lines follow with their own numbers.
   - Rule names are not in the payload (they are in the stats); dropped lines show as jumps in
     the numbers.
3. **Streams:** stdout gets the payload and nothing else (`--dry-run > payload.txt` saves exactly
   what would be sent). stderr gets the summary and the `--show-redacted` list, so originals never
   end up in a saved payload.
4. **Summary** (stderr): a "nothing was sent" line; physical lines before → after with the
   reduction in percent; every rule with its hits and lines, zero included; redaction counts per
   kind (`--show-redacted` adds the full list); the token estimate against `--max-tokens-in` and
   the model name. Example:

   ```
   dry run:  nothing was sent
   lines:    611 -> 74 (-88%)
   rules:    crash 0 hits; anr 1 hit, 31 lines
   redacted: 1 secret, 1 e-mail, 2 IPv4
   tokens:   ~2,150 of 20,000 (estimate; model <model id>)
   ```
5. **Token estimate:** offline only (characters / 2, system prompt included), always marked `~`
   and "estimate". A real run uses the same estimate for its budget check: no token-counting
   call, which would need the key and the network before anything is decided, and cost an extra
   request. The dry run and the real run therefore stop at the same point. The actual usage
   printed after the call shows how far off the estimate was; if it is often too low, the
   factor is changed, not the method.
   - **Factor:** 2 characters per token (`llm.CHARS_PER_TOKEN`), not the usual 4 for English
     text: logcat splits into short tokens (timestamps, PIDs, hex values, package names), about
     2.0 characters per token on the eval cases. The JSON schema and the API's structured-output
     instructions add a few hundred tokens that the estimate does not count. Measured against
     the actual usage (run of 2026-12-30): 1.1% too high on the ANR case, 4.2% too low on the
     native-crash case, 8.7% too low on the app-crash case (`evals/results/`). The more of the
     input is long Java frames and URLs, the lower the estimate.
6. **Over budget:** everything is still printed, plus two lines; exit code `3`, like a real run:

   ```
   over budget: ~24,800 > 20,000
   to reduce it: narrow --since/--until, raise --level, add --tag, or raise --max-tokens-in
   ```
7. **`--dry-run --json`:** a usage error in v1 (exit code `2`, "not supported yet"); the JSON
   output is the digest's format, a dry-run JSON shape can be added later.

## Rule-based filtering

### Principle

Configuration says **what to look for**; code decides **how a block is cut out**. Matching a
phrase is not enough for the cases that matter: a crash, an ANR or a tombstone spans many lines
(the ANR in the first eval case runs for about 30 lines), and a boot loop is a count of events
over time, not a phrase.

### Rule model (version 1, in code)

A `Rule` is a small immutable dataclass:

| Field | Meaning |
|---|---|
| `name` | Short identifier used in stats and in the digest (`crash`, `anr`, ...). Unique. |
| `kind` | `match` (default) or `repeat`. |
| `match` | What selects the trigger line: optional `tag` (exact or regex), optional `message` (substring or regex), optional minimum `level`. At least one of tag/message is required. |
| `context` | Records (not raw lines) to keep `before` and `after` the trigger, and whether to follow the same `pid`/`tid`/`tag` after it (`follow`), so stack-trace frames and report lines stay attached. A record's continuation lines always stay with it. See "Behaviour", point 7. |
| `min_count`, `within` | Only for `repeat`: the rule fires when the trigger occurs at least `min_count` times within the `within` time span (e.g. 3 times in 10 minutes). |
| `always_keep` | The matched block is kept whole regardless of level, tag and time filters, and repeats inside it are never collapsed. Without it, a block still bypasses level and tag but stays inside the time window (see "Behaviour", point 2). True for the built-in crash, ANR, tombstone and fatal_signal rules; false for low_memory_kill. |

Built-in rules, shipped in `rules.py`:

- `crash`: `FATAL EXCEPTION`, with its process line, exception and all frames.
- `anr`: `ANR in`, with the report that follows it.
- `tombstone`: the native crash report (`F DEBUG`, from `*** *** ***` to the end of the
  backtrace).
- `fatal_signal`: the `F libc: Fatal signal` line that comes before the report.
- `low_memory_kill`: lmkd's `I lowmemorykiller: Kill '<process>' …` line, one line per kill.
  Level I, so without the rule the default `--level W` drops it and the model never sees the
  memory pressure. Not `always_keep`: killing a cached background process is the system working
  as designed, so the line stays inside `--since`/`--until`.
- `boot-loop`: `repeat` rule on the system server start line; thresholds are a starting point to
  be tuned on real emulator logs.

### Behaviour

1. Rules produce **blocks**: a trigger line plus its context. Blocks may overlap and are not
   merged: the filter turns them into sets of line numbers (one set of protected records from
   `always_keep` blocks, and for each record the rules that selected it), so a record inside
   several blocks is kept once and lists every rule. A block is stored as its first and last
   line number: outside block extraction, a record is identified by its line number, which is
   unique and survives filtering (a list position does not). This holds for one input (a file
   or stdin); reading several files at once would need (file, line number). A block's last line
   number is the first line of its last record; the report adds that record's continuation
   lines to show the real end. Merged ranges ("lines 479-511") are a
   matter for the report, and are built there when it needs them.
2. Level, tag and time filters (`--level`, `--tag`, `--since`, `--until`) apply to records
   outside blocks. A rule means "I want these lines", so the records of **every** block bypass
   the level and tag filters; otherwise a rule's context (mostly `I`/`D` lines) would be
   dropped at the default level `W`, and a rule could fire without showing anything. The time
   window still applies to them. Blocks of `always_keep` rules bypass the time window too: a
   crash is never lost.
   The time window is half-open: `since <= time < until`, like `range()`. Consecutive windows
   (10:00–10:30, 10:30–11:00) then neither overlap nor leave a hole. `--until` on the command
   line includes the second given; the CLI converts it to this exclusive bound (see "CLI
   behaviour"), so the filter stays simple.
3. Repeat collapsing runs after block selection and filtering, on records that are next to each
   other in the filtered list. Records are identical when everything but the timestamp, the tid
   and the line numbers is equal: pid, tag, level, message, the text of continuation lines, and the
   rules that selected them. A different pid is not collapsed: it shows a process restart. The
   tid is ignored: apps and `system_server` log the same message from changing pool threads
   (binder, executors), and keeping them apart blocked a quarter of the collapses in the first
   eval case (12 instead of 16).
   The collapsed record keeps the first record, a count, and the last line number ("lines 2-4,
   ×3"). It never collapses inside an `always_keep` block; a protected record ends a run.
4. Every kept line keeps its original line number. The stats count physical lines (a record
   plus its continuation lines), as the user sees them in the file: lines before and after
   filtering, where a collapsed record counts its own lines once. Per rule, every rule
   included: how many times it fired (one block = one hit, also when the time window later
   drops the block's lines) and how many lines it contributed to the result. A record's rule
   labels list each rule once, sorted by name.
5. The built-in critical rules are on by default. Turning one off is explicit and visible in the
   output header, so a digest cannot silently miss crashes.
6. Rule order does not matter: matching is a union, not a first-match-wins chain.
7. Block end: without `follow`, a block ends exactly `after` records after the trigger. With
   `follow`, it ends at the last record with the trigger's `pid`/`tid`/`tag` within the next
   `after` records: `follow` finds the real end, and `after` is a cap that stops a chatty thread
   from swallowing the log (not an addition to it). Up to a small number of records in a row
   from other threads (the gap limit, a constant in `filters.py`, 5 to start with) are skipped
   over and stay inside the block, because a block is a contiguous range; losing part of a
   crash is worse than keeping a few noise lines. A longer gap ends the block: the burst of
   the trigger's thread is over. Without it, the ANR in the first eval case ran on to an
   unrelated line of the same thread 25 lines later (59 records instead of 33).

### Summarizing a time span

For "summarize 10:00–10:30" without a suspected phrase: give `--since`/`--until` and no `--tag`.
The normal filter then keeps the window at `--level`, collapses repeats and sends everything that
is left; built-in rules still mark their blocks (`always_keep`), so a crash in the window is never
lost. There is no separate mode or flag: it is a way of using the options, not a feature. The
default level stays `W`; a summary of a span usually wants the informational lines too:

```
logcat-digest log.txt --since "12-04 10:00:00" --until "12-04 10:30:00" --level I
```

A window has no upper bound on size, so the token budget is the safeguard: above
`--max-tokens-in` the run stops, says how many tokens are needed and which options would reduce
them (see "Dry run output", point 6). It does not truncate silently, and chunking is out of
scope. A `--window` flag is added only if evals show the same option set typed again and again.

### Configuration file (after the first version)

Same data as the `Rule` model, plus filter defaults. Sketch (the format is not final, see open
questions, and the tags and messages are illustrative, not verified against real logs):

```json
{
  "version": 1,
  "rules": [
    {"name": "wifi-drops", "match": {"tag": "WifiService", "message": "disconnected"},
     "context": {"before": 5, "after": 20}},
    {"name": "boot-loop", "kind": "repeat",
     "match": {"tag": "system_server", "message": "Entered the Android system server"},
     "min_count": 3, "within": "10m"}
  ],
  "filter": {"level": "W", "tags": ["ActivityManager"]}
}
```

- **Merge, don't replace:** user rules are added to the built-ins; a rule with the same `name`
  overrides the built-in one. Removing a built-in is an explicit `"disable": ["anr"]`.
- **Precedence:** command-line flags override the file, the file overrides the built-in defaults.
- **Version field from day one.** An unknown `version` is an error, not a guess.
- **Validation at load:** unknown keys, a missing `match`, invalid regex or a bad `within` stop the
  run with an error that names the rule. A typo must never mean "matches nothing".
- **Regex safety:** patterns are compiled once at load; plain substrings are the default and regex
  is opt-in. Rules come from the user's own file, so this is about mistakes, not attackers, but a
  pattern that backtracks catastrophically still hangs the tool. Keep patterns simple and test
  them against the eval case.
- **Privacy is unchanged:** rules only select lines. Redaction runs on everything that is sent,
  and `--dry-run` shows the result of both.

## Redaction

Best effort: it can miss a value, but it is predictable and tested, including values that must
NOT be masked.

1. **What is redacted:** the message and the continuation text of the kept records, after
   filtering. The header (timestamp, pid, tid, level, tag) is never private and is left alone, so
   a pattern cannot mistake `10:00:05` for an address. Line numbers never change. Input records
   are not modified; `redact_records` returns copies (another project may hold the same objects).
   Collapsing happens before redaction, on the original text: lines with different IPs are
   different lines.
2. **What is masked in version 1:**
   - values with a clear shape: e-mail (a "." in the domain, so `com.example.Foo@7d4793a8` is not
     one), IPv4 and IPv6 (a loose regex finds candidates, `ipaddress.ip_address()` decides), MAC
     (6 hex pairs, `:` or `-`), IMEI (exactly 15 digits);
   - values with a clear label (SECRET): the value after `password`, `passwd`, `token`,
     `secret`, `api_key`/`apikey`, `authorization`, `auth`, `serial`, `imei`, `android_id`, `ssid`
     (case-insensitive). The key stays readable: `password=<SECRET_1>`.
     - Separator `=` or `:` with optional spaces or tabs on one line; a key may be quoted, as in
       JSON (`{"password": "a b"}`).
     - Keys are whole parts of a name: `auth` does not match `author` or `oauth`;
       `access_token` matches on `token`; in CamelCase a key starts at an uppercase letter after
       a lowercase one (`authToken`, `accessToken` match on `Token`).
     - Authorization schemes `Bearer` and `Basic` take a plain space, and only after a key:
       `Authorization: Bearer xyz` masks `xyz`, not the word `Bearer`. Without a key they are
       ordinary words (`basic mode`, `bearer token missing`) and nothing is masked. No key takes
       a plain space (`token expired` must not mask `expired`).
     - Quoted values are masked inside the quotes, spaces and escaped quotes (`\"`) included.
       An unquoted value ends at whitespace, a quote, `,`, `;` or a closing bracket. An opening
       quote without a closing one is masked to the end of the word (`token="<SECRET_1>`). A
       quoted value never runs past a space and the next `key=`: then its closing quote counts
       as missing, so the next secret is still found (`token="abc password="x"` masks both). An
       empty value and `null` hide nothing and stay (`errorCallbackToken=null`).
     - URL credentials: `http://bob:pw@example.com` becomes `http://<SECRET_1>@example.com`
       (user name and password together).
   - IPv4 with leading zeros (`192.168.001.001`): `ipaddress` rejects it, so it is checked again
     without the zeros and masked as the same address as `192.168.1.1`.
   - Not masked although valid: the unspecified address, `::` and `0.0.0.0` (never private;
     `::` is also a separator in logs). Not e-mails: names whose "TLD" is a common file
     extension (`logo@2x.png`).
   - **Normalized values:** the same value written two ways gets one placeholder. E-mail:
     lowercase. MAC: lowercase with `:`. IPv4 and IPv6: `str(ipaddress.ip_address(...))`, so
     `2001:DB8:0:0:0:0:0:1` and `2001:db8::1` are one address. The redaction list keeps the first
     original as it appeared.
   - **Known limits, accepted** (tested as expected failures, see point 7):
     - masked although not private: a four-part version (`1.2.3.4`, a valid IPv4), C++
       names made only of hex letters (`dead::beef`, a valid IPv6), and a 15-digit number that
       is not an IMEI (a module version in the native-crash eval case);
     - not masked: the rest of an unquoted value after a comma (`password=ab,cd` keeps `cd`;
       a trade-off for `password=x, user=y`); a 16-digit IMEISV after a space (matching 16
       digits would mask ordinary ids); Cisco-style MACs (`0000.5e00.5301`, rare in Android);
       `Bearer xyz` with no key before it (the scheme alone is an ordinary word).
   - Not masked: bare hex or random-looking strings (stack-trace addresses, build hashes), phone
     numbers. See the open questions.
3. **Placeholders:** `<KIND_N>` with KIND one of `SECRET`, `EMAIL`, `IPV6`, `MAC`, `IPV4`, `IMEI`.
   Numbered per kind in order of first appearance; the same value gets the same placeholder in
   the whole input, after normalization (point 2). One `Redactor` per input holds that state; it
   is still pure (no I/O, same input gives the same output).
4. **Order:** the kinds above, in that order: most specific first. A value two patterns match
   (`token=192.0.2.10`) is masked once, by the first (`token=<SECRET_1>`). Placeholders are never
   masked again. IPV6 runs before MAC: in `2001:db8:aa:bb:cc:dd:ee:ff` the last six groups look
   like a MAC, but the whole is one IPv6 (`ipaddress` never accepts a MAC: 6 groups, no `::`).
5. **`--show-redacted`:** prints, locally only, each placeholder with its kind, original value and
   line numbers, so the user can check for false positives. The originals are never in the JSON
   report or in anything sent to the API. Without the flag only counts per kind are shown
   (`redacted: 3 IPv4, 1 e-mail`).
6. **Place in the pipeline:** `filter_records` → `redact_records` → rendering. Repeat counts,
   rule labels and `last_line_no` are carried over unchanged.
7. **Tests:** `tests/fixtures/redaction.log` (hand-written, reserved documentation values only):
   one test per kind, the same value → the same placeholder, per-kind numbering, order, no
   double masking, continuation lines, unchanged line numbers and input, and look-alikes that
   must stay unchanged (versions, times, `Main.java:42`, `0x7f12ab34`, Java object ids, HAL
   names, `android::hardware`, 16-digit ids, `999.1.1.1`). Every masked row is redacted twice:
   the second pass must change nothing. Known limits are rows marked
   `xfail(strict=True)` that assert the ideal result, so a change that lifts a limit is noticed.
   Acceptance criterion 5 is checked in two halves: no fixture value in the redacted records,
   and none in the dry-run payload or the whole API request.

### Keyword redaction (planned, after the first version)

Not part of the MVP. Logs from real projects name vendors, products and
customers in tags, messages, package names and paths (`vehicle-hal-<vendor>`,
`com.android.<vendor>.calendar`). No pattern can know these names; only the user can. The user
gives keywords, grouped under an alias, and every match becomes that alias.

- **Data, not code:** `Redactor` takes the keywords as plain data, so it stays pure and the MCP
  server can pass its own list:
  `Keyword(alias="VENDOR_1", words=("acme", "acmecorp"), substring=False)`. Validated like
  `Rule`: alias not empty and not containing one of its words; no word in two groups.
- **Several words, one alias:** one vendor appears under several names; grouping them shows the
  model one vendor. The alias is written like the other placeholders: `<VENDOR_1>`.
- **Matching:** case-insensitive; by default a keyword must not have a letter or digit right
  before or after it (`vehicle-hal-acme`, `com.acme.x` match, `acmedia` does not). Per group,
  `substring: true` also matches inside CamelCase names (`AcmeCalendarService`); opt-in because
  it is riskier. Possibly a warning for keywords shorter than 3-4 characters.
- **Also the tag:** an exception to point 1. Keywords run on the tag, the message and the
  continuation text; the pattern kinds still run on message and continuation only.
- **Runs last:** `SECRET → EMAIL → IPV6 → MAC → IPV4 → IMEI → KEYWORD`. If keywords ran first,
  `john@acme.com` would become `john@<VENDOR_1>.com`, the e-mail pattern would no longer match,
  and `john` would leak. Run last, the whole address is already `<EMAIL_1>`.
- **The list is itself sensitive:** it names the vendors. It never lives in this repository: a
  config file outside it (e.g. `~/.config/logcat-digest/config.json`, or `--config`) or
  `--redact-keyword word=ALIAS` (repeatable). Tests, fixtures and docs use made-up names only
  (`acme`). Fail closed: a configured list that cannot be read or is invalid stops the run; the
  log is never sent without it.
- **Steps:** `Keyword` and the `KEYWORD` kind in `redact.py`; `--redact-keyword` in the CLI,
  with hits shown by `--dry-run` and `--show-redacted`; the `"redact"` section of the
  configuration file (milestone 8):
  `{"redact": {"keywords": [{"alias": "VENDOR_1", "words": ["acme", "acmecorp"]}]}}`.

## Result schema

`schema.py` holds the contract between the model, the report and the evals. It follows "Honest
output" (see "Design assumptions"): facts with line numbers, guesses kept apart.

1. **Shape:**
   - `Digest`: `summary` (required, a few sentences), `issues`, `hypotheses`. Zero issues is
     valid (a clean log). At most 8 issues (`llm.MAX_ISSUES`), the most severe first, routine
     warnings and errors left out: asked for in the prompt, not enforced, so an answer with
     more is still shown. Without the limit a real run returned 26 issues, mostly routine
     noise, with the one that mattered (an ANR) buried among them.
   - `Issue`: `severity`, `kind`, `component` (tag or package), `count` (occurrences, at least
     1), `line_numbers`, `description` (short).
   - `Hypothesis`: `statement` and `line_numbers`. An empty list marks a guess without evidence in
     the log; a guess that cites lines can be checked.
   - Frozen dataclasses with tuples, like `redact.Redaction`.
2. **Severity:** `critical`, `major`, `minor`: impact, not the log level (one `W` line can matter
   more than many `E` lines). Three levels keep the model's labels consistent between runs.
3. **Kind:** `crash`, `anr`, `error`, `warning`, `other`. The prompt defines `crash`: a process
   killed by an uncaught exception or a fatal signal (a tombstone); a process that exits on its
   own or is stopped by the system is `error` (see "What counts as a crash"). `other` covers what
   fits none (a boot loop), so the model is never forced into a wrong label.
4. **Order:** code sorts the issues by severity (stable: the model's order stays within a
   severity), so "ordered by severity" always holds and is tested.
5. **Line numbers:** ints, the first line of each piece of evidence, as the model sees them in the
   payload (`479: ...`). Ranges are built by the report. `llm.py` checks them against the lines
   that were actually sent, so a made-up number is caught.
6. **Constants:** `SEVERITIES` (most severe first, also the sort order) and `ISSUE_KINDS` are
   tuples, like `rules.LEVELS`. The JSON schema's `enum` lists are built from them, so the two
   cannot drift.
7. **Structured output:** the API gets `DIGEST_JSON_SCHEMA` in
   `output_config={"format": {"type": "json_schema", "schema": ...}}` and returns JSON that
   matches it. Forced tool calls are not used (newer models reject them). The SDK's `parse()`
   helper needs Pydantic models; the standard library is enough here, so no new dependency. The
   schema uses only basic keywords (`type`, `properties`, `required`, `enum`, `items`,
   `additionalProperties: false`); limits such as `count >= 1` are checked in code and lengths
   are asked for in the prompt.
8. **Validation:** `digest_from_dict()` checks the parsed JSON again, so the parser can be tested
   with hand-written dicts and a broken answer fails with a clear message that names the field
   (`issues[2].severity: 'high' not in (...)`), never deep inside the report.
9. **JSON output:** `digest_to_dict()` gives the `--json` form: `"version": 1` plus the digest.
   The version is added by code, never asked from the model. An unknown version is an error for
   readers, as for the configuration file.

## Evals

`evals/` checks the quality of the digest against the real API. Unit tests check that the code
works; evals check that the answer is right. They cost money, so they never run in tests or CI:
`make eval` by hand.

### Layout

- `cases/<name>.txt`: a log (same rules as `tests/fixtures/README.md`).
- `cases/<name>.expected.json`: what a good digest of that log contains. A log without an
  expected file is skipped (not graded yet).
- `grade.py`: grades one digest against one expected file, by code.
- `run_eval.py`: runs every case through the real CLI, grades it, prints and saves the result.
- `results/<YYYY-MM-DD>.json`: one file per run (`-2`, `-3` for later runs on the same day).
- `capture/`: PowerShell scripts that made the high-CPU, low-memory and clean cases on the
  emulator (`high_cpu.ps1`, `low_memory.ps1`, `clean.ps1`; run with
  `-OutFile <path>\cap.txt`). Commands for the device carry no inner double quotes, because
  Windows PowerShell 5.1 drops them.

### Expected file

| Key | Meaning |
|---|---|
| `notes` | The log analysis behind the expectations, for people; not graded. |
| `args` | CLI options for the case, e.g. `["--level", "E"]`; `[]` for the defaults. |
| `max_issues` | At most this many issues. |
| `summary_mentions` | The summary contains at least one of these words. |
| `first_issue` | A match for the first (most important) issue. |
| `must_find` / `must_not_find` | Matches that some issue must / no issue may satisfy. |
| `should_find` / `should_not_find` | The same, reported only (see "Grading"). |

A match describes one issue as a filter; every key it has must hold:

- `kinds` (the issue's kind is one of them) and `severity` (equal);
- `mentions`: at least one of the words appears in the component and description (the
  statement, for a hypothesis), case ignored;
- `lines_any`: the issue cites at least one of these lines;
- `in` (`should_find` only): search `issues` (default), `hypotheses` or `any`;
- `name`: a label for the output.

`grade.load_expected` rejects unknown keys and wrong values with the file and the field named, so
a typo cannot make a check pass silently.

### Grading

By code only, no model as a judge: the same digest always gets the same grade, grading costs
nothing, and it is unit-tested. It checks facts (kind, severity, cited lines, key words), not
wording.

- **Hard checks** decide PASS or FAIL: `max_issues`, `summary_mentions`, `first_issue`,
  `must_find`, `must_not_find`, and "cited lines were sent": the CLI's warning about a line
  number that was not sent must not be on stderr (`cli.UNSENT_WARNING`, imported, not copied).
- **Soft checks** are reported, never decide: `should_find`, `should_not_find` (what a better
  answer would have or avoid), duplicate evidence (two issues citing the same line), and
  severity per kind (a `crash` or `anr` must be `critical`, as the prompt says).

### Runner

1. `find_cases` checks every case before anything is sent: a missing log, a bad expected file or
   bad `args` stops the run with exit 2.
2. Each case runs `python -m logcat_digest <log> --json <args>` in a subprocess, with the same
   Python and a 300 s timeout. stdout is the digest; stderr (summary, usage, warnings) is kept.
   A timeout, a non-zero exit or stdout that is not a JSON object is an error for that case,
   not a crash of the run.
3. One block per case is printed as it finishes: `PASS`, `FAIL` or `ERROR`, then `ok`, `FAIL`
   or `soft` per check with its detail. A failed soft check never shows as `FAIL`.
4. `results/<date>.json` gets everything needed to judge the run later without paying again:
   per case the checks, the digest, the stderr lines, and the usage (tokens and model, read from
   the CLI's usage line). An existing file is never overwritten.
5. Exit codes: `0` every case passed, `1` a case failed or could not run, `2` a usage or setup
   error. Case names run only those cases; `--check` lists the cases and their args with no API
   call.

Safety:

- `args` may not contain `--show-redacted` (stderr is saved, and that list holds the original
  values), `--json` (added by the runner) or `--dry-run`.
- Tests give the runner a fake `run` function, so they start no subprocess and call no API. One
  test starts the real CLI, on a log that does not exist and without a key.

### First recorded run (2026-12-29)

`evals/results/2026-12-29.json`, model `claude-haiku-5-5`, both cases passed:

| Case | Hard | Soft | Tokens in / out |
|---|---|---|---|
| `simulator_medium_phone_api_37` (ANR) | 7/7 | 3/3 | 17,532 / 2,793 |
| `simulator_medium_phone_api_37_2_native_crash` (`--level E`) | 7/7 | 1/3 | 8,778 / 2,383 |

- Soft failures, both real model gaps: the native crash was described as a code fault although
  line 842 (cited) says `SI_USER from pid 6080`, a signal sent from outside; the NFC restart loop
  (the process exits to recover) was labelled `crash` with severity `major`.
- Not graded, seen in the digests: case 1 filled all 8 issue slots, 6 with routine noise, and
  rated the launcher resource errors `major` (the notes say minor at most).
- Pipeline, not model: case 2 shows `crash 0 hits`. The native crash reached the model only
  because `--level E` keeps `F` lines. The `tombstone` and `fatal_signal` rules (milestone 2)
  now mark it; the recorded runs above were made before them.

### Errors that follow from another issue (2026-12-30)

The app-crash case (`simulator_medium_phone_api_37_3_app_crash`, `--level E`) showed the
fallout of the dead process (codec teardown, `DEAD_OBJECT`, dead binder replies) listed as 2–3
issues of their own, some `major`, while a hypothesis called the same lines side effects. The
prompt's `issues` paragraph got one sentence: "Errors that follow from another issue (a process
dying, its resources being torn down) belong to that issue: mention them in its description,
not as issues of their own." (+46 input tokens.)

Two runs with the sentence, `evals/results/2026-12-30.json` and `2026-12-30-2.json`, passed
all three cases (all hard checks). Per case, run 1 / run 2:

| Case | Issues | Soft failures | Tokens in / out |
|---|---|---|---|
| ANR | 7 / 8 | 0 / 0 | 17,578 / 2,112, 2,811 |
| native crash | 7 / 5 | 1 / 2 | 8,824 / 2,293, 2,677 |
| app crash | 5 / 6 | 0 / 0 | 9,481 / 3,571, 3,115 |

Before the sentence: 8 issues each for the ANR and the native crash (first recorded run, 1 and 2
soft failures), and 6–7 issues for the app crash with the fallout as 2–3 of them (two runs).
A third run with the sentence (not kept) gave the same picture: 8, 5 and 3 issues.

- App crash, the target: no run listed the fallout as an issue of its own. The crash issue's
  description names it, and a hypothesis calls those lines a consequence of the process death.
  The freed slots went partly to minor noise (satellite, Wi-Fi DTIM, a missing recents folder).
- The NFC restart loop stayed an issue of its own in every run of the two cases that have it,
  so the sentence does not merge unrelated problems.
- Native crash, not fixed: the sensors HAL's follow-up (`ISensors` not found after the crash)
  is a separate issue in both runs, `major` in run 2, and `init`'s 36 "Could not find …INfc"
  lines are an issue apart from the `libnfc_nci` loop they belong to. Run 2 labelled the NFC loop
  `crash/major` again (severity per kind).
- Not graded, seen in most runs: a hypothesis cites the missing `hals.conf` (line 907) as a
  possible cause of the earlier crash (842); case 1 rates the launcher resource errors `major`,
  and run 2 lists slow `Looper` dispatches, which the prompt asks to leave out.
- `SI_USER` in case 2 was missed in all four runs so far.

### What counts as a crash (2026-12-30)

The first run with the `tombstone` and `fatal_signal` rules (`2026-12-30-3.json`, all cases)
showed them in the native case's stderr (`tombstone 1 hit, 29 lines; fatal_signal 1 hit, 1
lines`) with the input unchanged, but the case failed its hard `first_issue` check: the NFC
restart loop was labelled `crash/critical` and put first, ahead of the real crash. Three more
runs of that case (`-4` to `-6`) passed, one of them with the loop as `crash/major` again. Over
the eight runs of the case so far, the loop was a `crash` in 4 and a hard check failed in 1: the
model had no definition of `crash`, and `libnfc_nci` exiting "to recover" reads like one.

The prompt's `issues` paragraph got a definition: "Kind "crash" is a process killed by an
uncaught exception or a fatal signal such as SIGSEGV or SIGABRT; a process that exits on its
own, for example to recover after a timeout, or is stopped by the system, is kind "error"."
(+79 input tokens.) Runs with it: `-7` to `-9` (native case only) and `-10` (all cases).

| | Before (8 runs) | After (4 runs) |
|---|---|---|
| Native case passed (hard checks) | 7 | 4 |
| NFC loop labelled `crash` | 4 | 0 |
| Severity per kind (soft) failed | 3 | 0 |

- Native case: the crash is first and `critical`, the NFC loop `error/major`, in every run.
- App crash (`-10`): `libnfc_nci` "exited on its own" is `error/major`, the app's crash first;
  ANR (`-10`): the same issues as before. Both passed. One run each, so a change there would show
  only over more runs.
- Not fixed: `init`'s 36 "Could not find …INfc" lines stay an issue apart from the NFC loop, and
  the `ISensors` follow-up after the crash a separate issue, in every run.
- `SI_USER` is still missed, 12 of 12 runs. With the definition, the crash descriptions say
  "killed by SIGSEGV", and the word `kill` in the check's `mentions` matched that (Known limit
  1), so `-7` to `-10` were first graded as found. `kill` was removed from the list; the saved
  results, graded again offline, show it missed in all of them and no other check changed.

### Emulator cases 4–6 (2026-12-30)

Three more emulator captures, so the cases cover more than crashes:

| Case | `args` | What it tests |
|---|---|---|
| `…_4_native_app_crash` | `[]` | `kill -ABRT` on Settings: a native crash in an app, with its tombstone, crash dialog and fallout. Trimmed to 1,228 records so the defaults fit the budget (~17,100 tokens). |
| `…_5_high_cpu` | `--since 12-30 19:32:07 --until 12-30 19:32:11` | 40 s of busy processes (two per core): no crash, only slow operations. The window keeps 4 s of the load. |
| `…_6_low_memory` | `--since 12-30 19:49:36.5 --until 12-30 19:49:43` | A tmpfs fills RAM until lmkd kills four cached apps (lines 2883, 2910, 3270, 3580). |

- The app must be on screen for `kill -ABRT`: the cached app freezer keeps any signal but
  SIGKILL pending while an app is in the background.
- lmkd logs a kill at level I, so the default filter dropped all four; the `low_memory_kill`
  rule (see "Rule-based filtering") keeps them.
- Expected files: case 4 checks `SI_USER`, the fallout and the NFC loop as `crash` softly; case 5
  has a hard `first_issue` (a slowness issue, not `crash` or `anr`) and a soft CPU hypothesis;
  case 6 has no `first_issue` (the order is reported, not graded) and a hard memory issue citing
  the kill lines. Severity is soft in both 5 and 6. Case 2's `first_issue` and crash match now
  accept kind `crash` only (it was `crash` or `other`).

Three runs of all six cases, `evals/results/2026-12-30-11.json` to `-13.json`, model
`claude-haiku-5-5`, about $0.016 per run. Every hard check passed in every run, except one:
in `-12` case 5's first issue said "missed frames", which no word of its list matched (Known
limit 1). `frame` was added; graded again offline, `-11` and `-12` pass.

| Case | Issues | Main issue first | NFC loop split in two | Tokens in |
|---|---|---|---|---|
| ANR | 7 / 7 / 8 | 3/3 | – | 17,657 |
| native crash | 5 / 3 / 6 | 3/3 | 2/3 | 8,903 |
| app crash | 3 / 2 / 2 | 3/3 | 0/3 | 9,560 |
| native app crash | 6 / 4 / 2 | 3/3 | 2/3 | 17,485 |
| high CPU | 7 / 8 / 8 | 3/3 | – | 17,809 |
| low memory | 6 / 7 / 7 | 1/3 | 3/3 | 13,879 |

- The offline estimate was within −2.5 % and +3.9 % of the input tokens.
- Low memory: all four kills reached the model and were merged into one issue citing all four
  lines, in every run. That issue was 3rd, 1st and 4th; the summary opened with the NFC loop in
  every run, and two runs guessed that memory pressure caused the loop, which the log does not
  support. Severity `critical` once, `minor` otherwise.
- Native app crash: the crash is first and `critical` in every run; the fallout was an issue of
  its own once. `SI_USER` was named once ("from pid 8747"), so 1 in 17 runs of the two native
  cases. The summary opened with the NFC loop in every run (2 of 3 in case 2).
- High CPU: the slowness is first in every run, but no hypothesis names CPU load; they blame lock
  contention or the app freezer. The load itself never appears in the log, and the clearest
  signs of it (`Choreographer: Skipped N frames`, HWUI `Davey!`) are level I, so the default
  filter drops them: a candidate for a rule.
- The NFC loop was labelled `crash` in none of the 9 runs that check it.

### Summary order, system kills, signals from outside (2026-12-31)

The runs of the six cases (see "Emulator cases 4–6") showed four gaps. Each got a sentence in
the prompt, without case names:

- The summary opened with a lesser issue although a crash was issue 1: the `summary` line now
  says "the first sentence is about the first issue, if there is one", and `issues` asks for
  "the most severe first", the order `digest_from_dict` sorts them in.
- A tombstone's `SI_USER` was almost never named: "A tombstone whose signal came from another
  process (code SI_USER, "from pid N") is still a crash; its description says the signal was
  sent from outside."
- lmkd's kills were rated `critical` once: the sentence on processes the system stops (kind
  `error`) now adds that, when it stops one as designed, such as a cached background app killed
  to free memory, the issue is `minor` unless the log shows an effect on the user. It names
  SIGKILL, so a kill by the system is not read as a crash.
- A missing service and the process that keeps failing to reach it were two issues: the
  dependent-errors sentence lists "clients failing to reach a service that is down".

A review of the whole prompt (by a subagent) moved the `SI_USER` sentence out of the crash
definition, where it could have been read as "a signal from outside is not a crash", and put
the kind and severity of system kills in one sentence. +125 input tokens per case (the offline
estimate said +205).

Three runs with these sentences, `evals/results/2026-12-31.json` to `-3.json`, passed every
hard check in all six cases:

| | Before (`2026-12-30-11` to `-13`) | After (`2026-12-31` to `-3`) |
|---|---|---|
| Summary opens with issue 1, native app crash | 0/3 | 3/3 |
| Summary opens with issue 1, all digests | – | 18/18 |
| `SI_USER` named, native cases | 1/6 | 6/6 |
| Memory kills `critical` | 1/3 | 0/3 |
| NFC loop split in two, cases 2 / 4 / 6 | 2/3, 2/3, 3/3 | 0/3, 3/3, 2/3 |
| Fallout as an issue: case 4 / case 3 (soft) | 1/3, 0/3 | 0/3, 1/3 |
| CPU hypothesis, case 5 (soft) | 0/3 | 0/3 |

- The NFC split is fixed only where the lookups are a side note: in case 2 `init`'s lines join
  the loop issue in every run. In cases 4 and 6 the model reads the `init`/`servicemanager`
  lines as the root cause ("the HAL never starts") and the exiting process as its effect, and
  keeps two issues, once saying that one "likely drives" the other.
- Two of 18 summaries copied the prompt ("The first issue is …"). The summary line was changed
  to "the most severe issue" and run twice (`-4`, `-5`): the copying stayed ("The most severe
  issue is …", 3 of 12), and the high-CPU case, which has no crash, opened with "No crash or ANR
  appears in this excerpt." in both runs. That wording was dropped; the prompt is the one of
  `2026-12-31` to `-3`.
- Not fixed: the `ISensors` follow-up in case 2 stays a separate issue (`SensorsMultiHal`,
  line 907), and no hypothesis in case 5 names CPU load.

### A clean log (2026-12-31)

Case 7, `simulator_medium_phone_api_37_7_clean`, checks that a normal log is called normal: no
crash, no ANR, no `critical` or `major` issue, at most 4 issues, and a summary that says nothing
is wrong. It was made with `evals/capture/clean.ps1`: Settings, a swipe, Home, the clock app,
Home, then a minute without input; it runs with `--since 12-31 14:27:56` (from the clock launch,
235 lines sent, ~17.7k tokens). What is sent is routine only: launch jank (31 `FrameTracker`
missed frames, the longest 118 ms), a handled exception returned to a caller, skipped Wi-Fi
polls, satellite state, missing resources.

The NFC restart loop of cases 2–6 had to go first: the image runs no NFC HAL, so the persistent
NFC app restarts every few seconds. `pm disable` does not stop it (a persistent app is restarted
anyway, and the state resets at boot); `pm uninstall --user 0 com.google.android.nfc` does. The
script does that after boot, checks that no restart follows and puts the app back at the end.

Three prompt rounds, three runs each (case 7 alone in the first, all seven cases after):

| Runs | Prompt | Issues | `major` | Passed |
|---|---|---|---|---|
| `2026-12-31-6` to `-8` | as merged in "Summary order …" | 7 / 7 / 10 | 2/3 | 0/3 |
| `-9` to `-11` | "warnings and errors that a healthy system logs routinely" (handled exceptions, skipped polls, missing optional resources, short launch jank) are left out, "a log with only these is a log without problems"; the summary "says the log looks normal" when there is no issue | 5 / 8 / 6 | 0/3 | 0/3 |
| `-12` to `-14` | plus "A line whose effect the log does not show is not an issue, even at error level." | 0 / 4 / 5 | 0/3 | 2/3 |

- Before, the model listed every E line, rated launch jank or a handled exception `major` and
  never called the log normal: "Leave out routine warnings …" was read as warnings only, so
  the old sentence now names warnings and errors.
- In the second round every issue was `minor`, but the descriptions said "has no visible
  effect" and the lines were listed anyway; the third sentence makes that the reason to leave a
  line out. In `-12` the summary opens with "The log looks normal." and lists no issue.
- The other six cases lost nothing real: every crash, the ANR, the slowness, the memory kills
  and the NFC loop are still found, and they list fewer issues (ANR 8 → 5–7, low memory 5–7 →
  3–4). The app-crash fallout was not an issue of its own in any of the last three runs.
- `max_issues: 4` stays hard: a pass rate of 2/3 is the honest result, so `make eval` fails now
  and then. The remaining issues are minor noise (an abandoned ImageReader, a null surface, a
  missing recents folder).
- One hard failure elsewhere, in `-12`: a hypothesis in the native-crash case cited line 3, the
  `--------- beginning of kernel` header, which is not a record and was never sent. The CLI's
  warning and the check caught it; it is the first such failure in over 50 graded runs, in a
  hypothesis the change did not touch.
- +98 input tokens per case for the two rounds (+58, +40). "The first issue is …" still appears
  in about one summary in ten.

### Known limits

1. Word lists are brittle both ways: a correct answer in other words fails a `mentions` check,
   and a common word can match unrelated text (one word of the list is enough).
2. Whether an explanation is right is not judged: a wrong cause in a description or a weak
   hypothesis passes if kind, severity, a word and a line match.
3. Only what the expected file lists is checked: noise issues, or a wrong severity on an
   unlisted issue, pass.
4. Few runs per case (three for the current prompt): the model's answers vary, so a rare failure
   shows only over more runs. A pass rate over several runs is needed before trusting a prompt
   change.
5. Seven emulator cases only, so a prompt can be tuned to them.
6. Expected files take a careful read of the log, and their line numbers belong to that exact
   file.
7. The whole pipeline runs, so a failure can come from the filter or from the model; the
   `lines` and `rules` lines of the saved stderr help to tell which.
8. A match is checked for existence, not counted: "the kills in one issue" or "one issue per
   killed app" cannot be required.

## Non-functional requirements

- Python ≥ 3.11, standard library first; the only runtime dependency is `anthropic`.
- Unit tests never call the API (mock the client); CI runs without an API key.
- Fixtures: emulator or hand-written logs with made-up values only (`tests/fixtures/README.md`).
- Nothing leaves the machine before filtering and redaction.

### Constraints from reuse

Because another project will import the local modules:

- `parser`, `rules`, `filters` and `redact` are pure: text/records in, records/text out. No
  network, no environment variables, no printing, no reading files or stdin (that belongs in
  `cli.py`).
- They must not import `llm` (or `anthropic`) at module level, directly or indirectly.
- Their public functions and record types are treated as an API: renames and signature changes are
  deliberate, and tests cover the public surface.
- How the other project consumes them (installing this package from git, or a published package)
  is decided when it is needed, not now.

## Test data

- `tests/fixtures/`: 3–5 small logs (emulator or hand-written, made-up values only), used by unit
  tests, including one dedicated to redaction with fake sensitive values (`redaction.log`).
  `clean.log`: 78 lines of the clean capture's quiet minute (14:28:08–14:28:12), no rule fires.
  It keeps the emulator's own Wi-Fi name (`AndroidWifi`), virtual MAC addresses
  (`02:15:b2:00:00:0x`) and private IP (`10.0.2.16`): fixed, publicly known values of the
  emulator, not of a real network.
  `crash.log`: 41 lines of the app-crash case around its FATAL EXCEPTION block (lines 10-23);
  line 9 is the `beginning of crash` marker, a continuation line of line 8. `anr.log`: 51 lines
  of the ANR case around its ANR report (lines 10-42). Both test acceptance criterion 6 on a
  real capture.
- `evals/cases/`: logs for `make eval`, each with the findings the digest is expected to contain.
  `simulator_medium_phone_api_37.txt`: a trimmed emulator capture around an ANR.
  `simulator_medium_phone_api_37_2_native_crash.txt`: a native service crash (`kill -SEGV` on the
  sensors HAL) with its tombstone and the `init` restart lines; about 64k tokens after the
  default filter, so it needs `--level E` or a time window until repeated blocks are collapsed
  (see "Rules for native service crashes …" for how it was captured).
  `simulator_medium_phone_api_37_3_app_crash.txt`: an app crash (`FATAL EXCEPTION`) and the
  fallout of the dead process.
  `simulator_medium_phone_api_37_4_native_app_crash.txt`, `…_5_high_cpu.txt` and
  `…_6_low_memory.txt`: a native crash in an app, CPU load and lmkd kills (see "Emulator cases
  4–6"); public IP addresses in the last two were replaced with documentation addresses
  (`192.0.2.x`). `…_7_clean.txt`: normal use with no problem (see "A clean log"), public IP
  addresses replaced in the same way. Each case has its expected findings and CLI options in
  `<name>.expected.json` (see "Evals").
- All follow the rules in `tests/fixtures/README.md`; files are UTF-8 with LF line endings.

## Milestones and plan

| # | Milestone | Status |
|---|---|---|
| 1 | **Parser** with tests on emulator logs, including continuation lines. | Done. Open: orphan lines before the first record, `02-29` without a year, blank lines (see the open questions). |
| 2 | **Filters on a rule model**: `Rule` dataclass and built-in rules (crash, ANR, tombstone, boot loop) in `rules.py`; block extraction with context; level/tag/time (`--since`, `--until`); repeat collapsing; line-reduction and per-rule stats. | Done: rules, blocks, level/tag/time, collapsing and stats; the crash trigger confirmed on an emulator app crash (the whole 14-line trace kept); the native crash rules `tombstone` and `fatal_signal`, checked on the emulator capture (see "Rules for native service crashes …"); `low_memory_kill` for lmkd's kill lines, checked on the low-memory case. Open, needing emulator captures: `find_repeat_blocks` and the boot-loop rule (a `repeat` rule fails with `NotImplementedError` until then). Open: the `init` rule for native service crashes (candidate 1 there); a rule for slow UI (`Skipped N frames`, `Davey!`, both level I), seen in the high-CPU case. |
| 3 | **Redaction** with a dedicated fixture of fake sensitive values and `--show-redacted`. | Done: SECRET (labelled values, `Authorization` schemes, URL credentials), e-mail, MAC, IPv4/IPv6 (checked by `ipaddress`), IMEI; normalized values; `redact_records` returning copies and the redaction list; known limits tested as expected failures. |
| 4 | **Dry run end to end**: CLI wiring, `--since`/`--until` to datetimes, offline token estimate, no API. Needs redaction, because it must show what would actually be sent. | Done: payload on stdout, summary and `--show-redacted` on stderr; offline estimate with the over-budget exit 3; input decoded by the BOM; no records exits 1; tested without an API key. |
| 5 | **LLM call** with structured output into `schema.Digest`, usage reporting, budget check. | Done: structured output checked again in code, key only from `ANTHROPIC_API_KEY`, the same budget check as the dry run, usage after every call (also on an unusable answer), made-up line numbers as a warning, API and answer errors exit 1; tested with a fake client, acceptance criteria 3–5 included. |
| 6 | **Report** (Markdown and JSON). | Done: Markdown by default, JSON with `--json`, exact-output tests; usage and warnings on stderr. |
| 7 | **Evals**: 5–10 cases with expected findings, graded by code; one recorded run (`make eval`). | In progress. Done: grading by code with hard and soft checks, the runner, both tested without the API; three cases with expected findings (ANR, native crash, app crash); recorded runs on 2026-12-29 (two cases) and 2026-12-30 (two runs of all three, after the prompt change for dependent errors) passed every case; on 2026-12-30 also runs with the native crash rules and, after a definition of `crash` in the prompt, four runs of the native case (all passed) and one of the other two, see "Evals"; three more cases (a native crash in an app with the default options, high CPU, low memory) and three runs of all six, every hard check passed after one word-list fix (see "Emulator cases 4–6"); on 2026-12-31 a prompt change for summary order, system kills and signals sent from outside, three runs of all six passed (see "Summary order, system kills, signals from outside"); a clean log (case 7) and two more prompt sentences for it, after which it passed 2 of 3 runs (see "A clean log"). Open: more runs for a pass rate. |
| 8 | **Configuration file**: `config.py` loader and validation, merge with built-ins, `--config`, tests for the error messages. Cheap because milestone 2 already defines the `Rule` model. | After the first version |
| 8a | **Keyword redaction**: `Keyword` aliases in `redact.py`, `--redact-keyword`, the `"redact"` section of the configuration file (see "Keyword redaction"). | After the first version, with or right after milestone 8 |
| 9 | Later: chunking (map-reduce) for long logs, prompt caching if the prompt is long enough, Claude Code skill wrapper. | Not scheduled |

Redaction comes before the dry run, because a dry run that shows unredacted text would be
misleading. The configuration file is deliberately after the API
work: the rule model is built first so the loader is a small step later, and config parsing and
validation do not stand between the local modules and the MCP server that needs them.

### Schedule

The local modules come first, because the `adb` MCP server depends on them; the API work must
not take time away from the MCP server.

- **Done:** the local modules (parser, filters on the rule model, redaction), the dry run, the
  API call and the report; four logs in `tests/fixtures/` with tests (definition of done,
  point 2).
- **In progress:** the evals (milestone 7). The grading, the runner, seven cases (a clean log
  among them) and the recorded runs are done; more runs complete it.
- **Next:** the slow-UI rule; the `init` rule for native service crashes; the issues paragraph
  of the prompt split into short lines (grouping, severity, kind, description), measured on its
  own, and with it another try at the NFC split (see "Summary order, system kills, signals from
  outside"). Changes to the local modules stay limited to what the MCP server needs (a stable
  public surface).
- **After that:** the configuration file (milestone 8) and keyword redaction (8a).

## Definition of done (first version)

1. `adb logcat -d | logcat-digest` prints a digest, and `--json` prints the structured result.
2. 3–5 logs in `tests/fixtures/`; the redaction fixture contains only made-up values.
3. One `make eval` run against the real API, with the result saved in the repository.
4. `make check` passes and CI is green without an API key.

## MVP acceptance criteria

1. A log with an app crash yields a digest that lists the crash first, with the correct line number.
2. Filtering removes at least 80% of lines on typical logs (measured, not assumed).
3. `--dry-run` makes no API call and works without an API key.
4. Actual token usage is printed after every API call.
5. No fake e-mail, IP or key from the redaction fixture appears in the request payload (tested).
6. On the first eval case, the built-in `anr` rule keeps the whole ANR block (header through the
   end of the report) even with `--level E` and a narrow tag filter (tested).
7. A time window without a tag on the eval case returns the same critical blocks as a run with
   the rules alone, and stops with a clear message, not truncation, when the window exceeds
   `--max-tokens-in`.
8. A rule that fails to match is visible: the stats list every rule with its hit count, including
   zero.

## Potential enhancements (ideas, not planned)

Ideas worth keeping, with their known issues. None of them is in the milestones; each one needs a
decision here before it gets a milestone.

### Line ranges in the report

Show evidence as ranges ("lines 479-511") instead of first lines only.

- A `Digest` holds only the first line of each piece of evidence, as the model gives it. Ranges
  need the filter's blocks (or the collapsed records) next to the digest, so `format_digest`
  would take more than the `Digest`.
- `Block.last_line` and `KeptRecord.last_line_no` are the first line of the last record; its
  continuation lines must be added to show the real end (see "Behaviour", point 1).
- Open: map a cited line to the block that contains it, or only widen collapsed records
  (`2-4 (×3)`)? Is a range worth more to the reader than the list the model chose?

### Model-requested log lines (opt-in exploration)

**Idea.** Let the model ask for more log lines when it needs evidence: to confirm or reject a
hypothesis, or to fill a gap it can see. Example from the first eval case: the filter dropped the
`Killing … bg anr` (537) and `Completed ANR` (541) lines, and one hypothesis linked the ANR to
line 3 without any way to check it.

**Shape, if built.**

- Off by default: `--explore N` allows at most N tool rounds; `0` (the default) is today's
  single call.
- One tool, `get_log_lines`, with three modes: around a line (`line`, `before`, `after`), by tag
  (`tag`, `since`, `until`), by time (`since`, `until`).
- Limits enforced by the code, not by the prompt: at most 100 lines per call and a total token
  budget for all tool results. When the budget is used up, the tool answers "budget exhausted,
  answer now" instead of returning lines.
- Every result goes through the existing pipeline: parsed records, the same filter options, the
  **same** `Redactor` instance (so `<IPV4_1>` keeps its meaning across turns), `format_records`.
  The set of sent line numbers grows with each result, so the line-number check still works.
- The usage line reports the total for all turns and the number of rounds.
- Tests: a fake client that returns a scripted sequence (tool call, tool call, final answer),
  like `fake_api` today.
- Evals: the same cases with and without `--explore`, comparing grades and cost. The feature
  stays only if it measurably improves the digest.

**Issues.**

1. **Design principle.** It reverses "Workflow, not agent" (see "Design assumptions"): the model
   would decide what happens next. Building it means replacing that principle with "workflow by
   default, opt-in exploration", as a recorded decision.
2. **Privacy.** A second way for text to leave the machine: lines the user never saw in a dry
   run, chosen by the model, often from outside the filter, where unexpected secrets are more
   likely. Redaction is best effort, so more lines sent means more risk.
3. **Cost grows with every turn.** Each turn resends the whole conversation. With the eval case
   (~17.5k input tokens), 3 rounds cost about 4 × 17.5k ≈ 70k input tokens, even if each tool
   result is only 1,000 tokens. A per-call cap controls the small part; the budget must cover the
   total (roughly the estimate × (rounds + 1) plus all results). Prompt caching would then matter.
4. **`--dry-run` cannot show what will be sent.** The model chooses at run time. A dry run can
   only show the first payload, the tool definition and the worst-case budget. Keeping the
   feature off by default keeps the dry-run promise for normal runs.
5. **Less predictable runs.** Results vary more between runs, and they are harder to test and
   grade. Without the evals (milestone 7) there is no way to tell whether it helps.
6. **Overlap with the `adb` MCP server.** That server plus Claude Code is already an agent that
   can fetch more lines interactively. Possible split: logcat-digest makes a cheap, predictable
   one-shot digest; interactive investigation goes through the MCP server.

**Open points.**

- Cheaper alternative first: does extending the `anr` rule's block to `Killing … anr` and
  `Completed ANR` close the known gap without a tool? Only gaps that rules cannot predict justify
  the tool.
- Budget model: one flag for the total extra tokens, or separate caps (rounds, lines per call,
  tokens)? How the over-budget exit (3) works when the limit is reached in the middle of a run.
- Can structured output (`output_config`) and tools be used in the same request, or does the
  final answer need a separate call? Check the current API documentation before designing.
- Thinking blocks must be passed back unchanged between turns; check what this means for the
  default model.
- Forced tool choice is not available on current models, so the model decides on its own
  whether to call the tool. A guard against repeated or useless calls (the same range twice,
  an empty result) is needed.
- Which records the tool may return: only those that pass the level/tag/time options of the run,
  or any record of the log? The second is more useful and riskier.
- How the report shows that a hypothesis was checked with extra lines ("confirmed by lines …",
  "rejected").

### Rules for native service crashes, restart loops and shutdown

**Idea.** Built-in rules for what `init` logs when a native service dies, so a native crash is
covered like a Java crash (`crash`) and an ANR (`anr`). The idea comes from a log of a real
system, which is not stored here (see "Test data"). The sample below is hand-written with made-up
names, pids and times, and only shows the shape of the lines:

```
03-14 10:20:05.118     1     1 I init    : Service 'acme_vehiclesvc' (pid 4101) received SIGSEGV
03-14 10:20:05.118     1     1 I init    : Sending SIGKILL to service 'acme_vehiclesvc' (pid 4101) process group...
03-14 10:20:05.115  3200  3230 D AcmeHealth: onCrashDetected type=CRASH process=/vendor/bin/acme_vehiclesvc pid=4101
03-14 10:20:05.121     1     1 I init    : Untracked process (pid: 4150 name: (crash_dump64) ppid: 1 pgrp: 4149 state: Z) exited with status 0
03-14 10:20:05.122     1     1 I init    : starting service 'acme_vehiclesvc'...
03-14 10:20:05.136     1     1 I init    : ... started service 'acme_vehiclesvc' has pid 4155
03-14 10:22:41.300     1     1 I init    : Service 'acme_vehiclesvc' (pid 4390) received SIGTERM
03-14 10:22:41.300     1     1 I init    : Sending SIGKILL to service 'acme_vehiclesvc' (pid 4390) process group...
03-14 10:22:43.210     1     1 I init    : Calling /system/bin/vdc volume shutdown
03-14 10:22:43.250     1     1 I init    : Sending SIGKILL to service 'vold' (pid 470) process group...
```

**Emulator capture.** `evals/cases/simulator_medium_phone_api_37_2_native_crash.txt`: a
Google APIs image (API 37, `userdebug`), `adb root`, `kill -SEGV` on the sensors HAL
(`vendor.sensors-hal-multihal`, pid 506), captured with `-b main,system,crash,kernel`. What it
shows (line numbers in that file):

- The tombstone comes **first** in the file: `F libc: Fatal signal 11 (SIGSEGV), code 0
  (SI_USER from pid 6080, uid 0)` (842), the `F DEBUG` report from `*** *** ***` (848) to the
  backtrace (876), all with the pid/tid of `crash_dump64` (6084), then `E tombstoned: Tombstone
  written to: tombstone_00` (879).
- The `init` lines come **51 lines later**, though their timestamps are earlier (`.909` after
  `.918`): adb prints each buffer in chunks. `Service 'vendor.sensors-hal-multihal' (pid 506)
  received SIGSEGV` (893), `Sending SIGKILL …` (895), `starting service …` (900), `… started
  service … has pid 6092` (903). In the kernel buffer `init` has pid/tid 0/0, not 1/1.
- The framework side: `W SensorService: Sensors HAL died, attempting to reconnect`.
- Zombie lines (`crash_dump64`, the old process, `pbtombstone`) as expected.
- With only `crash` and `anr`: 0 hits, so nothing marks the crash. With the native crash rules
  (candidate 2): `tombstone` 1 hit (848–876, 29 lines) and `fatal_signal` 1 hit (842).

**Candidates.**

1. **`native_service_crash`** (now): tag `init`, message regex
   `Service '[^']+' \(pid \d+\) received SIG(SEGV|ABRT|BUS|FPE|ILL|SYS|TRAP)` with
   `regex=True`; `min_level=None`, because `init` logs it at level I (severity is not the log
   level); `always_keep=True`; `follow=False` with `after` 12. In the capture the restart line
   is exactly 10 records after the trigger; 12 leaves a margin. `follow` does not fit: `init`
   logs all the time and has pid/tid 0/0 in the kernel buffer. Wording confirmed on API 37.
2. **`tombstone` and `fatal_signal`** (done; tested on a hand-written log and on the capture).
   Two rules:
   - `tombstone`: tag `DEBUG`, message `*** *** ***`, `min_level="F"`; `follow=True`, because
     every report line has the pid/tid of `crash_dump64` and the tag `DEBUG`, so `follow` finds
     the end of the report (848–876 in the capture); `always_keep=True`.
   - `fatal_signal`: tag `libc`, message `Fatal signal`, `min_level="F"`, one line,
     `always_keep=True`. The line names the signal and its sender (`SI_USER from pid …`).

   Why two rules and not `before` on `tombstone`: the libc line is logged by the crashed
   process, 6 records before the report in the capture, with `crash_dump64` and `tombstoned`
   lines in between. A `before` count would be a guess from one capture; on another device it
   would miss the line or pull in unrelated ones. Each rule finds its own line, whatever lies
   between them. Both are needed because the tombstone comes before the `init` line, so
   candidate 1 never sees it.
3. **`service_restart_loop`** (later, `kind="repeat"`): the same trigger N times for the same
   service within T. In the sample the service has pid 4155 after the restart but pid 4390 at
   shutdown, so it crashed again in between. Needs `find_repeat_blocks`, like the boot-loop
   rule. The emulator capture has a free example of an app-level loop: the NFC process
   (`com.google.android.nfc`) dies about every 3 s (`E libnfc_nci: Exit current process to
   recover`, then `I ActivityManager: Process … has died`), 12 times, because the emulator has
   no NFC HAL. That loop goes through the framework, not `init`, so it needs a different
   trigger.
4. **`shutdown` marker** (later, not `always_keep`): `Calling /system/bin/vdc volume shutdown`
   marks the start of an orderly shutdown. Context for the model, not an issue by itself.
5. **Vendor crash monitors** (like `AcmeHealth` in the sample): not built-in. An example for the
   configuration file (milestone 8).

**Not rules.**

- `received SIGTERM` / `Sending SIGKILL` in general: during a shutdown `init` stops every service
  this way. A rule on them would turn every reboot into critical issues; only the crash signals
  in candidate 1 count.
- `Untracked process … state: Z … will not be reaped`: zombie cleanup, noise. It only confirms
  that `crash_dump64` ran, so a tombstone was probably written.
- `exited with status 255` of a oneshot service: ambiguous; at most a low-priority rule, never
  `always_keep`.

**Open points.**

- Capturing: a Google Play image refuses `adb root` (production build); use a Google APIs
  image. Capture with `adb logcat -d -b main,system,crash,kernel`: the `init` lines are in the
  kernel buffer, the tombstone in the crash buffer. A capture written by PowerShell's `>` is
  UTF-16 with CRLF; convert it to UTF-8 before storing it (see "Open design questions" for the
  CLI side).
- Wording across Android versions: older versions may log `killed by signal 11` instead of
  `received SIGSEGV` (not checked; only API 37 is confirmed). Confirm on another image before
  fixing the regex.
- One block or two: the tombstone and the `init` lines of the same crash are two blocks, far
  apart in the file. Fine for the model (it sees both, with line numbers), but should the
  digest link them (same pid, 506)?
- A signal sent with `kill` is visible: `SI_USER from pid …, uid …` is in the `F libc: Fatal
  signal` line and in the `F DEBUG` signal line, not only in the full tombstone. A real crash
  has a fault code (e.g. `SEGV_MAPERR`) instead. Should the prompt mention it, so the digest
  can say "the process was killed by a signal from pid …" instead of "it crashed"?
- Timestamps are not in order across buffers (see the capture). Check that the time filter and
  block extraction do not assume sorted times; a time window must still find the `init` lines
  that come after later timestamps.
- `after` 12 is from one capture with little activity. On a busy system other `init` lines
  may push the restart lines out of the block. A time-based end ("records within 1 s of the
  trigger") would fit better. Belongs to the open question on rule context and block ends.
- Budget: the capture is about 64k tokens after filtering, mostly 82 copies of the same
  `W AiAiFed` warning with its stack trace (820 lines). Collapsing catches only identical
  single lines, not repeated multi-line blocks. For the eval case, a time window or
  `--level E` keeps it under the budget until that is solved.

## Open design questions (for brainstorming)

- Token estimate in a real run: decided. The offline estimate, as in `--dry-run` (see "Dry run
  output", point 5).
- Repeat collapsing: exact duplicates only, or normalized (numbers/hex masked) near-duplicates?
- Structured output: decided. Structured outputs with a JSON schema, checked again in code (see
  "Result schema").
- Line numbers after collapsing and redaction: decided. Line numbers are the record identity and
  never change (see "Rule-based filtering" and "Redaction").
- Redaction after version 1: URL query values, file paths with user names, phone numbers, bare
  serials without a label. Each needs look-alike tests before it is added (see "Redaction").
  Candidates from the known limits: `imeisv`/`meid` as keys with a space separator when the
  value is all digits; Cisco-style MACs.
- Keyword redaction (planned, see "Keyword redaction"): a built-in `DEVICE` kind for build
  fingerprints (`brand/product/device:14/...`) and `ro.product.*` values, which reveal the
  vendor without naming it? A warning for short keywords? An opt-in, local-only `--unmask`
  that puts the original names back into the report for the user's own reading?
- Parser, still undecided: what happens to lines before the first record (separate list, or a
  record without a level); how to treat a date that does not exist in the assumed year (`02-29`).
- Is the system prompt long enough for prompt caching to apply on the cheapest model? Measure
  before adding any caching code.
- Eval grading: decided. By code, on kind, severity, cited lines and key words, with hard and
  soft checks (see "Evals"). Still open: a model as a second judge for what code cannot check
  (whether an explanation is right), and how many runs per case make a pass rate.
- Rule context: "N records before/after plus follow the same pid/tid/tag, capped by `after`,
  with a gap limit" (see "Behaviour", point 7) cuts the ANR and the app crash in the eval
  cases cleanly. Still open: is it enough for a tombstone and for a crash trace with several
  "Caused by" sections, or does a block need an explicit end marker per rule? Is 5 the right
  gap limit? Check on emulator captures.
- Boot-loop rule: which log line reliably marks a system server start on AAOS and on a phone
  emulator, and what thresholds avoid false positives? Check on real emulator logs first.
- Configuration format: JSON (no comments, but easy for other tools to write) or TOML (comments,
  in the standard library since Python 3.11)? Decide before milestone 8; the data model is the same.
- A log that crosses New Year (`12-31` → `01-01`): the parser gives both dates the same year,
  so January sorts before December and a time window across midnight is wrong. Possible fix:
  add a year when the month goes down. Not in v1.
- Substring vs regex in `match`: is plain substring plus an explicit `regex: true` enough?
- Input encoding: decided. The input is read as bytes and decoded by its BOM (UTF-8 with or
  without a BOM, UTF-16 LE/BE, as PowerShell's `>` writes it); broken bytes are replaced. Input
  with no records, including empty input and UTF-16 without a BOM, exits 1 before any call
  (see "CLI behaviour").
