"""Versioned SQLite schema migrations."""

import sqlite3
from pathlib import Path

CURRENT_VERSION = 2
SCHEMA_V1 = """
CREATE TABLE tickets (
 ticket_id TEXT PRIMARY KEY, customer_id TEXT NOT NULL, created_at TEXT NOT NULL,
 updated_at TEXT NOT NULL, updated_at_order INTEGER NOT NULL, status TEXT NOT NULL,
 channel TEXT NOT NULL, text_redacted TEXT NOT NULL, text_hash TEXT NOT NULL
);
CREATE INDEX tickets_text_hash_idx ON tickets(text_hash);
CREATE INDEX tickets_status_idx ON tickets(status);
CREATE TABLE classifications (
 text_hash TEXT PRIMARY KEY, category TEXT NOT NULL, priority TEXT NOT NULL,
 sentiment TEXT NOT NULL, confidence REAL NOT NULL,
 needs_human INTEGER NOT NULL CHECK (needs_human IN (0, 1))
);
CREATE TABLE rejected (
 source_key TEXT NOT NULL, source_file TEXT NOT NULL, line_no INTEGER NOT NULL,
 reason TEXT NOT NULL, raw TEXT NOT NULL, PRIMARY KEY (source_key, line_no)
);
CREATE TABLE agent_decisions (
 ticket_id TEXT PRIMARY KEY, input_hash TEXT NOT NULL, action TEXT NOT NULL,
 refund_amount REAL NOT NULL, kb_article TEXT, reason TEXT NOT NULL
);
"""
MIGRATE_V1_TO_V2 = """
DROP INDEX tickets_text_hash_idx;
DROP INDEX tickets_status_idx;
ALTER TABLE tickets RENAME TO tickets_v1;
CREATE TABLE tickets (
 ticket_id TEXT PRIMARY KEY, customer_id TEXT NOT NULL, created_at TEXT NOT NULL,
 updated_at TEXT, updated_at_order INTEGER, status TEXT NOT NULL,
 channel TEXT NOT NULL, text_redacted TEXT NOT NULL, text_hash TEXT NOT NULL
);
INSERT INTO tickets
 SELECT ticket_id, customer_id, created_at, updated_at, updated_at_order, status,
        channel, text_redacted, text_hash
 FROM tickets_v1;
DROP TABLE tickets_v1;
CREATE INDEX tickets_text_hash_idx ON tickets(text_hash);
CREATE INDEX tickets_status_idx ON tickets(status);
"""


def migrate(connection: sqlite3.Connection) -> None:
    connection.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations "
        "(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
    )
    versions = {row[0] for row in connection.execute("SELECT version FROM schema_migrations")}
    if 1 not in versions:
        connection.executescript(
            "BEGIN IMMEDIATE;\n" + SCHEMA_V1
            + "\nINSERT INTO schema_migrations(version) VALUES (1);\nCOMMIT;"
        )
    versions = {row[0] for row in connection.execute("SELECT version FROM schema_migrations")}
    if 2 not in versions:
        connection.executescript(
            "BEGIN IMMEDIATE;\n" + MIGRATE_V1_TO_V2
            + "\nINSERT INTO schema_migrations(version) VALUES (2);\nCOMMIT;"
        )
    latest = connection.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]
    if latest != CURRENT_VERSION:
        raise RuntimeError("database schema version is not supported")


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute("PRAGMA busy_timeout=5000")
    migrate(connection)
    return connection
