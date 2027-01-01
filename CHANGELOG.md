# Changelog

Versions follow [semantic versioning](https://semver.org/). Before 1.0, options, output and
the Python modules may change between minor versions.

## Unreleased

- Two more test logs in `tests/fixtures/`: an app crash and an ANR.
- `parser.LogRecord` is a frozen dataclass: records can no longer be changed after parsing,
  later stages make new ones with `dataclasses.replace()`. Records with the same values now
  compare equal.

## 0.1.0 (2026-12-31)

The first tagged release: the whole pipeline works and is tested, from a logcat file or stdin
to a digest on stdout.

### What it does

- **Parse** the `threadtime` format, keeping original line numbers; stack frames stay with
  their record.
- **Filter locally:** level (default `W`), `--tag`, `--since`/`--until`; identical consecutive
  lines collapsed with a counter. Built-in rules keep Java crashes, ANRs and native crashes
  (tombstone, fatal signal) whole whatever the filters say, and low-memory kills whatever the
  level. Every rule's hit count is printed, zeros included.
- **Redact** e-mail, IPv4/IPv6 and MAC addresses, IMEIs and labelled secrets (`password=`,
  `token=`, `Authorization: Bearer` …) into numbered placeholders before anything is sent;
  `--show-redacted` lists them on stderr only.
- **Check the budget** offline (`--max-tokens-in`, default 20,000; exit 3 when over), with
  `--dry-run` showing exactly what would be sent, without an API key.
- **Summarize** with the Claude API (`claude-haiku-5-5` by default): a short summary, up to 8
  issues with severity, kind and cited line numbers, and hypotheses kept apart. Markdown by
  default, JSON with `--json`; token usage after every call.
- **Evals** (`make eval`): seven emulator cases (ANR, native service crash, app crash, native
  app crash, high CPU, low memory, a clean log) graded by code, with recorded runs in
  `evals/results/`.

### Not done yet

- Only 2 test logs in `tests/fixtures/`; the first version asks for 3 to 5.
- The filter removes less than 80% of the lines on 3 of the 7 eval cases with the default
  options (the target in the design).
- No test yet that a time window keeps the same critical blocks as the rules alone.
- No chunking for long logs, no configuration file, no rules for restart loops, boot loops or
  slow UI.
- Known model gaps, measured in the evals: the clean case passes 2 of 3 runs (minor noise still
  listed), a missing service and its waiting client are sometimes two issues, and CPU load is
  rarely named as a cause.
