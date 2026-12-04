# Test fixtures

Rules for every log file in this directory:

- Only logs from an emulator (e.g. the AAOS emulator) or written by hand. Never logs from a
  real phone, a car, a test bench or anything work-related.
- Review each file manually before committing: no accounts, serial numbers, IMEI, Wi-Fi names,
  real IP or MAC addresses, company package names.
- A file meant to test redaction must contain only made-up values, e.g. `user@example.com`,
  `192.0.2.10` (documentation range), `00:00:5e:00:53:01`.
