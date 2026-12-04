# logcat-digest

Command-line tool that filters Android logcat locally, redacts sensitive data and asks the
Claude API (the cheapest model by default) for a short summary: what happened, what is most
serious, and where to look in the log.

> **Status: early development.** The interface is defined; the pipeline is not implemented yet.

## Planned usage

```sh
adb logcat -d | logcat-digest              # summary of warnings and errors
logcat-digest crash.txt --level E          # errors and fatals only
logcat-digest crash.txt --dry-run          # see what would be sent and the token estimate
logcat-digest crash.txt --json             # structured result for scripts
```

## How it works

1. **Parse** the logcat `threadtime` format, keeping original line numbers.
2. **Filter locally**: level, tag, time window; repeated lines are collapsed into one with a
   counter; crash blocks (`FATAL EXCEPTION`, `ANR in`, stack traces, tombstones) are always
   kept whole.
3. **Redact** e-mails, IP and MAC addresses, serial numbers, tokens and keys.
4. **Summarize** with the Claude API: a short overview, issues ordered by severity with line
   numbers, and hypotheses clearly marked as hypotheses.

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

Set your API key in the shell (or in `.env`, see `.env.example`):

```sh
export ANTHROPIC_API_KEY=...
```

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

## Limitations

- Only the `threadtime` logcat format is supported.
- Very long logs are not split into chunks yet.

## License

MIT, see [LICENSE](LICENSE).
