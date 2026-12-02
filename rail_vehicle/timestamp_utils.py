"""Consistent parsing helpers for ISO 8601 timestamps."""

from datetime import datetime, timedelta, timezone
import re


_SHORT_FRACTION = re.compile(
    r"([0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}:[0-9]{2})"
    r"\.([0-9]{1,5})([+-][0-9]{2}:[0-9]{2})?"
)


def parse_iso_timestamp(value: str) -> datetime:
    """Parse ISO 8601 timestamps with UTC and fractional seconds on Python 3.10."""
    if not isinstance(value, str):
        raise TypeError("timestamp must be an ISO 8601 string")
    normalized = value[:-1] + "+00:00" if value.endswith(("Z", "z")) else value
    try:
        return datetime.fromisoformat(normalized)
    except ValueError:
        # Older Python accepts only three or six digits in the seconds fraction.
        fraction = _SHORT_FRACTION.fullmatch(normalized)
        if fraction is None:
            raise
        seconds, digits, offset = fraction.groups()
        return datetime.fromisoformat(f"{seconds}.{digits.ljust(6, '0')}{offset or ''}")


def format_evidence_timestamp(value: datetime | str | None, *, preserve_fraction: bool = False) -> str:
    """Display a UTC instant alongside the fixed UTC+8 local clock."""
    if value is None or value == "":
        return "—"
    if isinstance(value, str):
        try:
            value = parse_iso_timestamp(value.removesuffix(" UTC"))
        except ValueError:
            return value
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    utc = value.astimezone(timezone.utc)
    local = utc.astimezone(timezone(timedelta(hours=8)))
    clock = "%H:%M:%S.%f" if preserve_fraction and utc.microsecond else "%H:%M:%S"
    return f"{utc:%Y-%m-%d} {utc.strftime(clock)} UTC（本地 {local.strftime(clock)} UTC+8）"
