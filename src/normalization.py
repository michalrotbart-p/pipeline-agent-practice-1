"""Normalize source timestamps to UTC."""

import re
from datetime import datetime, timezone

ISO_RE = re.compile(
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?"
)
SLASH_RE = re.compile(r"\d{4}/\d{2}/\d{2} \d{2}:\d{2}:\d{2}")


def parse_timestamp(value: str | int) -> datetime:
    if isinstance(value, bool):
        raise ValueError("boolean is not a timestamp")
    if isinstance(value, int):
        try:
            parsed = datetime.fromtimestamp(value, timezone.utc)
        except (OverflowError, OSError, ValueError) as exc:
            raise ValueError("Unix timestamp is out of range") from exc
    elif isinstance(value, str) and ISO_RE.fullmatch(value):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    elif isinstance(value, str) and SLASH_RE.fullmatch(value):
        parsed = datetime.strptime(value, "%Y/%m/%d %H:%M:%S").replace(
            tzinfo=timezone.utc
        )
    else:
        raise ValueError("unsupported timestamp format")
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)


def format_utc_timestamp(value: str | int) -> str:
    return parse_timestamp(value).strftime("%Y-%m-%dT%H:%M:%SZ")


def timestamp_order_key(value: datetime) -> int:
    elapsed = value.astimezone(timezone.utc) - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return (elapsed.days * 86400 + elapsed.seconds) * 1_000_000 + elapsed.microseconds
