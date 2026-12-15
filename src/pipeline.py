"""Streaming ingestion, enrichment, agent processing, and output generation."""

import csv
import hashlib
import json
import math
import os
import sqlite3
from pathlib import Path
from typing import Any, Callable, Iterator, TextIO

from . import queries
from .agent import MAX_CHAT_STEPS, Decision, run_agent
from .migrations import connect
from .normalization import parse_timestamp, timestamp_order_key
from .privacy import redact_pii
from .reference import Customer, load_customers, load_knowledge_base
from .validation import TicketRecord, validate_ticket_record
from .vendor import VendorBudgetError, VendorClient, VendorError

INPUT_CHUNK_SIZE, CLASSIFY_BATCH_SIZE, CHAT_COST = 5000, 20, 5
TICKET_FIELDS = (
    "ticket_id", "customer_id", "created_at", "updated_at", "status",
    "category", "priority", "sentiment", "confidence", "text_redacted",
)


def _chunks(path: Path, size: int) -> Iterator[list[tuple[int, str]]]:
    """Yield numbered lines from a file in bounded-size chunks."""
    chunk = []
    with path.open(encoding="utf-8") as file:
        for line_no, line in enumerate(file, 1):
            chunk.append((line_no, line.rstrip("\r\n")))
            if len(chunk) == size:
                yield chunk
                chunk = []
    if chunk:
        yield chunk


def _normalize(record: TicketRecord) -> tuple[object, ...]:
    """Normalize a ticket and redact its text for storage."""
    created = parse_timestamp(record.created_at)
    updated = (
        None if record.updated_at is None or record.updated_at == "N/A"
        else parse_timestamp(record.updated_at)
    )
    text = redact_pii(record.text)
    return (
        record.ticket_id, record.customer_id, created.strftime("%Y-%m-%dT%H:%M:%SZ"),
        updated.strftime("%Y-%m-%dT%H:%M:%SZ") if updated is not None else None,
        timestamp_order_key(updated) if updated is not None else None,
        record.status, record.channel, text, hashlib.sha256(text.encode()).hexdigest(),
    )


def ingest_directory(
    connection: sqlite3.Connection, input_directory: Path, chunk_size: int = INPUT_CHUNK_SIZE
) -> tuple[int, int]:
    """Upsert valid tickets, rejecting unusable IDs or timestamps."""
    if chunk_size <= 0:
        raise ValueError("chunk_size must be greater than zero")
    if not input_directory.is_dir():
        raise FileNotFoundError(f"input directory does not exist: {input_directory}")
    files = sorted(input_directory.glob("*.jsonl"))
    if not files:
        raise ValueError(f"no .jsonl files found in {input_directory}")

    seen = rejected = 0
    for path in files:
        source_key = str(path.resolve())
        for chunk in _chunks(path, chunk_size):
            with connection:
                for line_no, raw in chunk:
                    seen += 1
                    try:
                        value = json.loads(raw)
                    except json.JSONDecodeError:
                        reason = "invalid JSON"
                    else:
                        customer_id = (
                            value.get("customer_id") if isinstance(value, dict) else None
                        )
                        if isinstance(value, dict) and "ticket_id" not in value:
                            reason = "missing required field(s): ticket_id"
                        elif isinstance(value, dict) and "customer_id" not in value:
                            reason = "missing required field(s): customer_id"
                        elif (
                            isinstance(value, dict)
                            and isinstance(value.get("ticket_id"), str)
                            and not value["ticket_id"].strip()
                        ):
                            reason = "ticket_id must not be blank"
                        elif isinstance(customer_id, str) and not customer_id.strip():
                            reason = "customer_id must not be blank"
                        else:
                            record = validate_ticket_record(value)
                            try:
                                normalized = _normalize(record)
                            except ValueError as exc:
                                reason = f"invalid timestamp: {exc}"
                            else:
                                connection.execute(queries.UPSERT_TICKET_SQL, normalized)
                                continue
                    connection.execute(
                        queries.INSERT_REJECTION_SQL,
                        (source_key, path.name, line_no, reason, raw),
                    )
                    rejected += 1
    return seen, rejected


def _classification(result: dict[str, Any]) -> tuple[object, ...]:
    """Validate vendor classification fields and prepare them for storage."""
    labels = (result.get("category"), result.get("priority"), result.get("sentiment"))
    confidence, needs_human = result.get("confidence"), result.get("needs_human")
    if not all(isinstance(value, str) and value for value in labels):
        raise VendorError("vendor classification contains invalid labels")
    if (
        isinstance(confidence, bool) or not isinstance(confidence, (int, float))
        or not math.isfinite(confidence) or not 0 <= confidence <= 1
    ):
        raise VendorError("vendor classification contains invalid confidence")
    if not isinstance(needs_human, bool):
        raise VendorError("vendor classification contains invalid needs_human value")
    return (*labels, float(confidence), int(needs_human))


def _remaining_budget(client: VendorClient) -> float:
    """Return the vendor's unused budget after validating its stats."""
    stats = client.get_stats()
    budget, used = stats.get("budget"), stats.get("cost_used")
    if (
        isinstance(budget, bool) or isinstance(used, bool)
        or not isinstance(budget, (int, float)) or not isinstance(used, (int, float))
        or not math.isfinite(budget) or not math.isfinite(used) or budget < used
    ):
        raise VendorError("vendor stats do not contain valid budget values")
    return float(budget - used)


def classify_missing_texts(
    connection: sqlite3.Connection, client: VendorClient
) -> int:
    """Classify and store unique ticket texts that have no cached result."""
    count = connection.execute(queries.COUNT_MISSING_CLASSIFICATIONS_SQL).fetchone()[0]
    if not count:
        return 0
    remaining = _remaining_budget(client)
    if count > remaining:
        raise VendorBudgetError(
            f"classifying {count} unique texts exceeds {remaining:g} budget units"
        )

    classified, last_hash = 0, ""
    while rows := connection.execute(
        queries.SELECT_MISSING_CLASSIFICATIONS_SQL, (last_hash, CLASSIFY_BATCH_SIZE)
    ).fetchall():
        results = [_classification(result) for result in client.classify(
            [row["text_redacted"] for row in rows]
        )]
        with connection:
            connection.executemany(
                queries.INSERT_CLASSIFICATION_SQL,
                [(row["text_hash"], *result) for row, result in zip(rows, results)],
            )
        last_hash, classified = rows[-1]["text_hash"], classified + len(rows)
    return classified


def _agent_hash(row: sqlite3.Row, customer: Customer | None) -> str:
    """Hash the inputs that determine whether an agent decision is still current."""
    customer_data = (
        {"tier": customer.tier, "plan_price": str(customer.plan_price)}
        if customer else None
    )
    payload = json.dumps(
        [row["ticket_id"], row["customer_id"], row["text_hash"], customer_data],
        separators=(",", ":"), sort_keys=True,
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def _stored_agent_hash(connection: sqlite3.Connection, ticket_id: str) -> str | None:
    """Return the saved input hash for a ticket's agent decision, if any."""
    row = connection.execute(queries.SELECT_AGENT_DECISION_SQL, (ticket_id,)).fetchone()
    return row["input_hash"] if row else None


def _pending_agents(
    connection: sqlite3.Connection, customers: dict[str, Customer]
) -> Iterator[sqlite3.Row]:
    """Yield eligible tickets whose agent decision inputs have changed."""
    for row in connection.execute(queries.SELECT_AGENT_CANDIDATES_SQL):
        if _stored_agent_hash(connection, row["ticket_id"]) != _agent_hash(
            row, customers.get(row["customer_id"])
        ):
            yield row


def run_pending_agents(
    connection: sqlite3.Connection,
    client: VendorClient,
    customers: dict[str, Customer],
    articles: list[dict[str, object]],
) -> int:
    """Run and persist agent decisions for pending human-review tickets."""
    pending_count = sum(1 for _ in _pending_agents(connection, customers))
    if pending_count:
        required = pending_count * MAX_CHAT_STEPS * CHAT_COST
        remaining = _remaining_budget(client)
        if required > remaining:
            raise VendorBudgetError(
                f"agent may need {required} budget units, but {remaining:g} remain"
            )

    processed = 0
    for row in _pending_agents(connection, customers):
        customer_id = row["customer_id"]
        customer = customers.get(customer_id)
        input_hash = _agent_hash(row, customer)
        decision = run_agent(
            client, row["ticket_id"], customer_id, row["text_redacted"],
            customer, customers, articles,
        )
        with connection:
            connection.execute(
                queries.UPSERT_AGENT_DECISION_SQL,
                (
                    row["ticket_id"], input_hash, decision.action,
                    decision.refund_amount, decision.kb_article, decision.reason,
                ),
            )
        processed += 1
    return processed


def _write_file_atomically(path: Path, write: Callable[[TextIO], None]) -> None:
    """Write through a temporary file and replace the destination on success."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    try:
        with temporary.open("w", newline="", encoding="utf-8") as file:
            write(file)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _write_csv(
    path: Path, fields: tuple[str, ...], rows: Iterator[sqlite3.Row]
) -> None:
    """Write a CSV header and rows using an atomic file replacement."""
    def write(file: TextIO) -> None:
        """Serialize the CSV header and supplied rows to an open file."""
        output = csv.writer(file)
        output.writerow(fields)
        output.writerows(tuple(row[field] for field in fields) for row in rows)

    _write_file_atomically(path, write)


def write_outputs(
    connection: sqlite3.Connection,
    output_directory: Path,
    customers: dict[str, Customer],
) -> None:
    """Generate ticket, summary, rejection, and escalation output files."""
    outputs = (
        ("tickets.csv", TICKET_FIELDS, queries.SELECT_CURRENT_TICKETS_SQL),
        ("daily_summary.csv", ("date", "category", "tickets", "urgent_tickets"),
         queries.SELECT_DAILY_SUMMARY_SQL),
        ("rejected.csv", ("source_file", "line_no", "reason", "raw"),
         queries.SELECT_REJECTIONS_SQL),
    )
    for filename, fields, sql in outputs:
        _write_csv(output_directory / filename, fields, iter(connection.execute(sql)))

    def write_escalations(file: TextIO) -> None:
        """Serialize current agent decisions as JSON Lines."""
        for row in connection.execute(queries.SELECT_ESCALATION_CANDIDATES_SQL):
            if row["input_hash"] != _agent_hash(row, customers.get(row["customer_id"])):
                continue
            item = {key: row[key] for key in (
                "ticket_id", "action", "refund_amount", "kb_article", "reason"
            )}
            file.write(json.dumps(item, allow_nan=False) + "\n")

    _write_file_atomically(output_directory / "escalations.jsonl", write_escalations)


def run_pipeline(
    input_directory: Path,
    reference_directory: Path = Path("data/reference"),
    state_directory: Path = Path("state"),
    output_directory: Path = Path("out"),
    vendor_url: str = "http://127.0.0.1:8099",
) -> dict[str, int]:
    """Run the full ticket pipeline and return per-stage counts."""
    customers = load_customers(reference_directory / "customers.csv")
    articles = load_knowledge_base(reference_directory / "kb.json")
    connection = connect(state_directory / "pipeline.sqlite3")
    try:
        seen, rejected = ingest_directory(connection, input_directory)
        client = VendorClient(vendor_url)
        classified = classify_missing_texts(connection, client)
        decisions = run_pending_agents(connection, client, customers, articles)
        write_outputs(connection, output_directory, customers)
        return {
            "records_seen": seen, "records_rejected": rejected,
            "texts_classified": classified, "agent_decisions": decisions,
        }
    finally:
        connection.close()
