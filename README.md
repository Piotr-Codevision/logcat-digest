# logcat-digest

Command-line tool that filters Android logcat locally, redacts sensitive data and asks the
Claude API (the cheapest model by default) for a short summary: what happened, what is most
serious, and where to look in the log.

> **Status: 0.1.0, the first tagged release; still before 1.0, so options and output may
> change.** Filtering, redaction, the dry run, the API call, the Markdown report and graded evals
> (seven emulator cases) work and are tested. See [CHANGELOG.md](CHANGELOG.md). Next: more test
> logs, then rules for slow UI and native service restarts.

## Usage

```sh
adb logcat -d | logcat-digest              # digest of warnings and errors, Markdown on stdout
adb logcat -d | logcat-digest --json       # the same digest as JSON
logcat-digest crash.txt > digest.md        # save the report; the summary and usage stay on screen
logcat-digest crash.txt --level E          # errors and fatals only
logcat-digest crash.txt --since "12-04 15:49:00" --until "12-04 15:50:00"   # a time window
logcat-digest crash.txt --dry-run          # what would be sent, and the token estimate; no API call
logcat-digest crash.txt --dry-run --show-redacted   # also list what was masked (stderr only)
```

stdout gets only the result: the payload in a dry run, the digest in a real run. The summary,
token usage, warnings and errors go to stderr. Exit codes: `0` ok, `1` runtime or API error,
`2` usage error, `3` over the token budget (nothing sent).

The input is a file or stdin in the `threadtime` format (the `adb logcat` default), UTF-8 or
UTF-16 with a BOM (what PowerShell's `>` writes). Input without a single logcat line stops with
exit code `1`. The model is `--model`, else `LOGCAT_DIGEST_MODEL`, else the cheapest model.

Example (shortened, from an emulator log):

```markdown
# Log digest

The log captures an ANR in com.android.vending, triggered by a SIM_STATE_CHANGED broadcast ...

## Issues (8)

1. **critical** · anr · `com.android.vending` · ×1 · lines 479, 480, 481
   ActivityManager reported an ANR in com.android.vending (PID 2233) because ...
2. **major** · error · `system_server` · ×8 · lines 159, 222
   system_server repeatedly failed to resolve resource IDs in package ID 7f ...

## Hypotheses

- The vending ANR likely stems from the heavy system CPU load, ... (lines 3, 479, 490)
```

Each issue shows severity, kind, component, how often it occurs and the lines to look at.
Hypotheses are the model's guesses; one without lines says `(no evidence in the log)`.

## How it works

1. **Parse** the logcat `threadtime` format, keeping original line numbers; lines without a
   header (stack frames) stay with the record above them.
2. **Filter locally**: level (default `W`), tag, time window; identical consecutive lines are
   collapsed into one with a counter. Java crashes (`FATAL EXCEPTION`), ANRs (`ANR in`) and
   native crashes (the tombstone report and its `Fatal signal` line) are kept as whole blocks
   whatever the filters say. Low-memory kills (lmkd's `Kill` line) are kept whatever the level,
   but only inside the time window.
3. **Redact** e-mails, IPv4/IPv6 and MAC addresses, IMEIs, and values after a label such as
   `password=`, `token=`, `serial=` or `Authorization: Bearer`. Each value becomes a numbered
   placeholder (`<EMAIL_1>`), the same value always the same one.
4. **Check the budget**: the input tokens are estimated offline; over `--max-tokens-in` the run
   stops and nothing is sent.
5. **Summarize** with the Claude API, one call with a fixed JSON schema: a short summary, up to
   8 issues ordered by severity with line numbers, and hypotheses clearly marked as hypotheses.
   Actual token usage is printed after every call, and a line number in the answer that was not
   sent is reported as a warning.
6. **Report** the result as Markdown, or as JSON with `--json`.

## Installation (development)

Requires Python 3.11 or newer.

```sh
git clone https://github.com/Piotr-Codevision/logcat-digest.git
cd logcat-digest
make venv                     # creates .venv and installs the package with dev tools
source .venv/bin/activate
logcat-digest --version
```

Without `make`:

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

Set your API key in the shell. The tool reads only the `ANTHROPIC_API_KEY` environment
variable; it does not read `.env` itself. If you keep the key in `.env` (see `.env.example`),
load it into the shell first:

```sh
export ANTHROPIC_API_KEY=...
# or: set -a; source .env; set +a
```

`--dry-run` needs no key.

## Privacy

Only the filtered and redacted text is sent to the Anthropic API. **Redaction is best effort,
not a guarantee**: patterns cannot catch every kind of sensitive data. Before using the tool on
a new kind of log, run it with `--dry-run --show-redacted` and check what would leave your
machine. Do not send logs you are not allowed to share, for example logs from your employer's
devices without permission.

## Costs

Every run that calls the API costs money. The tool estimates input tokens before sending, stops
when the estimate exceeds `--max-tokens-in`, and reports actual usage after each call. Unit
tests and CI never call the API; evals (`make eval`) do.

## Development

```sh
make check    # ruff + pytest, the same as CI
make format   # apply formatting
make eval     # quality evals against the real API (costs money)
```

Test logs follow the rules in [`tests/fixtures/README.md`](tests/fixtures/README.md).

## Evals

Evals check the quality of the digest against the real API: each case is a log with the
findings a good digest must contain, graded by code (kind, severity, cited lines, key words),
not by another model. They cost money and never run in CI.

```sh
.venv/bin/python evals/run_eval.py --check      # list the cases and their options; no API call
make eval                                       # run every case (needs ANTHROPIC_API_KEY)
.venv/bin/python evals/run_eval.py <case>       # run only the named cases
```

Each case prints `PASS`, `FAIL` or `ERROR`, then one line per check: `ok`, `FAIL` (a hard check,
it fails the case) or `soft` (reported only). Every run is saved to
`evals/results/<date>.json` with the digests, the checks and the token usage. Exit codes: `0`
all passed, `1` a case failed or could not run, `2` a setup error. See
[`evals/README.md`](evals/README.md) and "Evals" in [`docs/DESIGN.md`](docs/DESIGN.md).

## Limitations

- Only the `threadtime` logcat format is supported.
- Very long logs are not split into chunks yet; narrow them with `--level`, `--tag` or a time
  window when the budget is exceeded.
- Only identical consecutive lines are collapsed; a repeated multi-line warning still counts in
  full.
- No rules yet for native service restart loops (`init`), boot loops or slow UI.
- The report lists the first line of each piece of evidence, not line ranges.
- `--dry-run --json` is not supported yet.
- The model's answers can contain mistakes: check the cited lines before acting on them.

## License

MIT, see [LICENSE](LICENSE).
