import csv
import json
import sqlite3

import pytest

from src.agent import enforce_decision
from src.migrations import SCHEMA_V1, connect
from src.normalization import format_utc_timestamp
from src.pipeline import ingest_directory, run_pipeline
from src.reference import Customer
from src.validation import ValidationError, validate_ticket_record

BASE = {
    "ticket_id": "T0000001", "customer_id": "C00001",
    "created_at": "2026-10-01T00:00:00Z", "updated_at": 1790839208,
    "status": "open", "channel": "email", "text": "hello",
}


class FakeVendor:
    def __init__(self):
        self.classify_calls, self.chat_calls = [], 0

    def get_stats(self):
        return {"budget": 80000, "cost_used": 0}

    def classify(self, texts):
        self.classify_calls.append(list(texts))
        return [
            {"category": "dispute", "priority": "high", "sentiment": "negative",
             "confidence": 0.9, "needs_human": True}
            for _ in texts
        ]

    def chat(self, messages, _tools):
        self.chat_calls += 1
        serialized = json.dumps(messages)
        assert "person@example.com" not in serialized
        assert "+1-202-555-0134" not in serialized
        return {
            "role": "assistant",
            "content": json.dumps({
                "action": "refund", "refund_amount": 49, "kb_article": "KB-102",
                "reason": "Charge reviewed.",
            }),
        }


def ticket(ticket_id, updated_at, text, status="open"):
    return {
        **BASE, "ticket_id": ticket_id, "updated_at": updated_at,
        "created_at": "2026-10-01T05:00:00Z", "text": text, "status": status,
    }


@pytest.mark.parametrize(("value", "expected"), [
    ("2026-10-01T10:00:00+02:00", "2026-10-01T08:00:00Z"),
    ("2026/10/01 08:00:00", "2026-10-01T08:00:00Z"),
    (1790839208, "2026-10-01T07:20:08Z"),
    ("2026-10-01T08:00:00", "2026-10-01T08:00:00Z"),
])
def test_timestamp_formats_normalize_to_utc(value, expected):
    assert format_utc_timestamp(value) == expected


def test_schema_requires_ids_and_rejects_boolean_timestamps():
    assert validate_ticket_record(BASE).ticket_id == "T0000001"
    assert validate_ticket_record({**BASE, "updated_at": None}).updated_at is None
    with pytest.raises(ValidationError, match="customer_id"):
        validate_ticket_record({key: value for key, value in BASE.items() if key != "customer_id"})
    with pytest.raises(ValidationError, match="updated_at"):
        validate_ticket_record({**BASE, "updated_at": True})


def test_migration_allows_null_updated_at_and_preserves_existing_tickets(tmp_path):
    database = tmp_path / "pipeline.sqlite3"
    connection = sqlite3.connect(database)
    connection.execute(
        "CREATE TABLE schema_migrations "
        "(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
    )
    connection.executescript(SCHEMA_V1)
    connection.execute("INSERT INTO schema_migrations(version) VALUES (1)")
    connection.execute(
        "INSERT INTO tickets VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ("T0000001", "C00001", "2026-10-01T00:00:00Z",
         "2026-10-01T01:00:00Z", 1790816400000000, "open", "email", "text", "hash"),
    )
    connection.commit()
    connection.close()

    connection = connect(database)
    try:
        ticket_row = connection.execute(
            "SELECT updated_at, updated_at_order FROM tickets WHERE ticket_id = ?",
            ("T0000001",),
        ).fetchone()
        columns = {
            row["name"]: row["notnull"]
            for row in connection.execute("PRAGMA table_info(tickets)")
        }
        assert ticket_row["updated_at"] == "2026-10-01T01:00:00Z"
        assert columns["updated_at"] == columns["updated_at_order"] == 0
    finally:
        connection.close()


def test_refund_policy_routes_violations_to_human():
    customer = Customer("C00001", "pro", 49)
    def decision(amount, customer=customer):
        return enforce_decision({
            "action": "refund", "refund_amount": amount,
            "kb_article": "KB-102", "reason": "duplicate charge",
        }, customer)
    assert decision(49).action == "refund"
    assert decision(50).action == "human_review"
    assert decision(1, None).action == "human_review"


def test_pipeline_streams_reconciles_redacts_and_reruns_idempotently(tmp_path, monkeypatch):
    import src.pipeline as pipeline

    input_dir, refs = tmp_path / "input", tmp_path / "reference"
    input_dir.mkdir()
    refs.mkdir()
    text = "I was charged twice. Email person@example.com. Call me on +1-202-555-0134."
    records = [
        ticket("T0000001", "2026-10-01T06:00:00Z", "older text"),
        ticket("T0000001", "2026-10-01T10:00:00+02:00", text),
        ticket("T0000001", "2026-10-01T07:00:00Z", "stale text"),
        ticket("T0000002", "2026-10-01T10:00:00+02:00", text, "closed"),
        {key: value for key, value in ticket(
            "T0000003", "2026-10-01T06:00:00Z", "missing customer"
        ).items() if key != "customer_id"},
        {key: value for key, value in ticket(
            "T0000005", "2026-10-01T06:00:00Z", "missing ticket"
        ).items() if key != "ticket_id"},
        ticket("T0000004", "2026-10-01T06:00:00Z", "blank customer", "open")
        | {"customer_id": "   "},
        ticket("T0000006", "2026-10-01T06:00:00Z", "blank ticket")
        | {"ticket_id": "   "},
        ticket("T0000001", "N/A", "null timestamp version"),
        ticket("T0000007", "N/A", text, "closed"),
        ticket("T0000008", "2026-10-01T06:00:00Z", "invalid created timestamp")
        | {"created_at": "N/A"},
    ]
    source = input_dir / "tickets_2026-10-01.jsonl"
    source.write_text(
        "\n".join([*(json.dumps(row) for row in records), '{"ticket_id":']) + "\n",
        encoding="utf-8",
    )
    (refs / "customers.csv").write_text(
        "customer_id,name,email,tier,plan_price,country\n"
        "C00001,Customer 1,owner@example.com,pro,49,US\n", encoding="utf-8",
    )
    (refs / "kb.json").write_text("[]", encoding="utf-8")
    vendor = FakeVendor()
    monkeypatch.setattr(pipeline, "VendorClient", lambda _: vendor)
    args = (input_dir, refs, tmp_path / "state", tmp_path / "out")

    first = run_pipeline(*args)
    saved = {path.name: path.read_bytes() for path in args[3].iterdir()}
    second = run_pipeline(*args)

    assert first["records_rejected"] == 6
    assert (first["texts_classified"], first["agent_decisions"]) == (1, 1)
    assert (second["texts_classified"], second["agent_decisions"]) == (0, 0)
    assert (len(vendor.classify_calls), vendor.chat_calls) == (1, 1)
    assert saved == {path.name: path.read_bytes() for path in args[3].iterdir()}

    with (args[3] / "tickets.csv").open(newline="", encoding="utf-8") as file:
        tickets = list(csv.DictReader(file))
    assert len(tickets) == 3
    current = next(row for row in tickets if row["ticket_id"] == "T0000001")
    assert current["updated_at"] == "2026-10-01T08:00:00Z"
    no_updated_at = next(row for row in tickets if row["ticket_id"] == "T0000007")
    assert no_updated_at["updated_at"] == ""
    assert "[REDACTED_EMAIL]" in current["text_redacted"]
    assert "[REDACTED_PHONE]" in current["text_redacted"]
    assert "person@example.com" not in current["text_redacted"]
    assert "+1-202-555-0134" not in current["text_redacted"]
    escalations = (args[3] / "escalations.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(escalations) == 1 and json.loads(escalations[0])["action"] == "refund"
    with (args[3] / "rejected.csv").open(newline="", encoding="utf-8") as file:
        rejects = list(csv.DictReader(file))
    assert len(rejects) == 6
    assert {row["reason"] for row in rejects} >= {
        "invalid JSON", "missing required field(s): ticket_id", "ticket_id must not be blank",
        "invalid timestamp: unsupported timestamp format",
    }
    connection = connect(args[2] / "pipeline.sqlite3")
    try:
        stored = connection.execute(
            "SELECT updated_at, updated_at_order FROM tickets WHERE ticket_id = ?",
            ("T0000007",),
        ).fetchone()
        assert stored["updated_at"] is None and stored["updated_at_order"] is None
    finally:
        connection.close()


@pytest.mark.parametrize(("invalid_line", "error"), [
    (json.dumps({key: value for key, value in BASE.items() if key != "status"}),
     ValidationError),
])
def test_pipeline_stops_on_invalid_input_and_rolls_back_chunk(
    tmp_path, invalid_line, error
):
    input_dir, refs = tmp_path / "input", tmp_path / "reference"
    input_dir.mkdir()
    refs.mkdir()
    valid_line = json.dumps(ticket("T0000001", "2026-10-01T06:00:00Z", "valid"))
    (input_dir / "tickets.jsonl").write_text(
        f"{valid_line}\n{invalid_line}\n", encoding="utf-8"
    )
    (refs / "customers.csv").write_text(
        "customer_id,name,email,tier,plan_price,country\n"
        "C00001,Customer 1,owner@example.com,pro,49,US\n", encoding="utf-8",
    )
    (refs / "kb.json").write_text("[]", encoding="utf-8")

    with pytest.raises(error):
        run_pipeline(input_dir, refs, tmp_path / "state", tmp_path / "out")

    connection = connect(tmp_path / "state" / "pipeline.sqlite3")
    try:
        assert connection.execute("SELECT COUNT(*) FROM tickets").fetchone()[0] == 0
    finally:
        connection.close()
    assert not (tmp_path / "out" / "tickets.csv").exists()
