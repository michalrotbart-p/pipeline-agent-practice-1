# Pipeline notes

- Raw input files are never modified. Invalid JSON, invalid `created_at` values, and records with a missing or blank `ticket_id` or `customer_id` are excluded and recorded in `out/rejected.csv`. A null or `"N/A"` `updated_at` is stored as null and treated as older than any timestamped version; other schema errors stop the run.
- Input is streamed in 5,000-line chunks. SQLite stores only reconciled tickets, redacted ticket text, cached classifications, decisions, and rejects.
- Timestamp values support Unix seconds, ISO 8601 strings with or without offsets, and the generated slash format. Timezone-free strings are treated as UTC.
- Equal `updated_at` instants do not replace the first stored version; only strictly newer events win.
- Classification is cached by the SHA-256 hash of redacted text. Customer email is not loaded into agent tool results or sent to the vendor.
- SQLite is the local state store. Vendor and agent failures are surfaced so a rerun can continue from persisted state.
- With more time, I would add structured operational metrics and explicit coordination for concurrent pipeline runs.
