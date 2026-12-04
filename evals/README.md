# Evals

Checks of summary quality against the real API, based on section 2 ("Prompt evaluation") of the
Building with the Claude API course.

- `cases/<name>.txt` — a log (same rules as `tests/fixtures/README.md`).
- `cases/<name>.expected.json` — the findings a good summary must contain, e.g. the crashing tag
  and the line number of `FATAL EXCEPTION`.
- `run_eval.py` — runs every case and grades the result with code (no model-based grading at
  first).

Evals cost money and are never run in CI. Run them by hand: `make eval`.
