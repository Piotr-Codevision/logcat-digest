# Evals

Checks of digest quality against the real API, based on section 2 ("Prompt evaluation") of the
Building with the Claude API course. The design, the grading rules and the first recorded run
are in "Evals" in [`docs/DESIGN.md`](../docs/DESIGN.md).

- `cases/<name>.txt`: a log (same rules as `tests/fixtures/README.md`: emulator or hand-written,
  made-up values only).
- `cases/<name>.expected.json`: what a good digest of that log contains: `notes` (the analysis
  behind it), `args` (CLI options), and matches for the issues that must, must not, should and
  should not be there. A log without this file is skipped.
- `grade.py`: grades a digest by code. Hard checks decide PASS or FAIL; soft checks are only
  reported.
- `run_eval.py`: runs each case with `python -m logcat_digest <log> --json <args>`, prints the
  grade and writes `results/<date>.json`.
- `results/`: one file per run, never overwritten.
- `capture/`: PowerShell scripts that made the high-CPU, low-memory and clean cases on the
  emulator.

```sh
.venv/bin/python evals/run_eval.py --check   # list the cases; no API call
make eval                                    # run every case (costs money)
.venv/bin/python evals/run_eval.py <case>    # run only the named cases
```

Evals cost money and never run in CI. Unit tests (`tests/test_eval_grade.py`,
`tests/test_eval_run.py`) cover both scripts without the API.

## Adding a case

1. Capture the log on an emulator (never a real or work device) and save it as
   `cases/<name>.txt` (UTF-8, LF).
2. Read the log and write down what happened in `notes`, with line numbers.
3. Run `logcat-digest cases/<name>.txt --dry-run` to see what is sent and the token estimate;
   put the options it needs into `args`.
4. Write the matches: the problems that must be found (with `lines_any`), what must not be
   reported, and soft expectations.
5. Check the file for free with `run_eval.py --check`, then run the case.
