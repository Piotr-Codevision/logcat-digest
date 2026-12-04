# logcat-digest

Python CLI: logcat → local filter → redaction → Claude API summary. Layout: `src/logcat_digest/`
(one module per pipeline stage, see each module's docstring), tests in `tests/`, quality evals in
`evals/`.

## Commands

- Setup: `make venv` (creates `.venv`, installs with dev tools). Run tools from `.venv/bin/`.
- Check: `make check` — ruff + pytest. A change is done only when this passes.
- Format: `make format`.
- Evals: `make eval` — calls the real API and costs money. Never run without being asked.

## Rules

- The owner writes the core logic himself to learn the SDK. Explain, review and suggest; do not
  write whole modules unless asked explicitly.
- Unit tests never call the API. Mock the client; CI has no API key.
- The API key comes only from `ANTHROPIC_API_KEY`. Never write keys or `.env` contents to files,
  output or commits.
- Fixtures: emulator or hand-written logs only, made-up values only
  (see `tests/fixtures/README.md`). Never add logs from real devices or from work.
- Nothing leaves the machine before filtering and redaction; keep `--dry-run` free of API calls.
- Python ≥3.11, standard library first. The only runtime dependency is `anthropic`; ask before
  adding another.
- Do not commit or push unless asked.
