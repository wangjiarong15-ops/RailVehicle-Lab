"""Consistent parsing helpers for ISO 8601 timestamps."""

from datetime import datetime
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
