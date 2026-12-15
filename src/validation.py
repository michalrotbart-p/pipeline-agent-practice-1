"""Validation for raw support-ticket records."""

from dataclasses import dataclass


@dataclass(frozen=True)
class TicketRecord:
    ticket_id: str
    customer_id: str
    created_at: str | int
    updated_at: str | int | None
    status: str
    channel: str
    text: str


class ValidationError(ValueError):
    """A record does not match the ticket input schema."""


def validate_ticket_record(value: object) -> TicketRecord:
    if not isinstance(value, dict):
        raise ValidationError("record must be a JSON object")

    required = ("ticket_id", "customer_id", "created_at", "updated_at", "status", "channel", "text")
    missing = [field for field in required if field not in value]
    if missing:
        raise ValidationError(f"missing required field(s): {', '.join(missing)}")

    for field in ("ticket_id", "customer_id", "status", "channel", "text"):
        item = value[field]
        if not isinstance(item, str):
            raise ValidationError(f"{field} must be a string")
        if field in ("ticket_id", "customer_id") and not item.strip():
            raise ValidationError(f"{field} must not be blank")
    for field in ("created_at", "updated_at"):
        item = value[field]
        if field == "updated_at" and item is None:
            continue
        if isinstance(item, bool) or not isinstance(item, (str, int)):
            allowed = "a string, integer, or null" if field == "updated_at" else "a string or integer"
            raise ValidationError(f"{field} must be {allowed}")
        if isinstance(item, str) and not item.strip():
            raise ValidationError(f"{field} must not be blank")

    return TicketRecord(*(value[field] for field in required))
