"""Timestamp helpers. Every timestamp is YYYY-MM-DDTHH:MM:SS+06:00 (Dhaka time)."""
import re
from datetime import date, datetime

TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def parse_ts(value):
    """Return epoch seconds, or None if the value is not a valid timestamp."""
    if not isinstance(value, str) or not TS_RE.match(value):
        return None
    try:
        return int(datetime.fromisoformat(value).timestamp())
    except ValueError:
        return None


def valid_date(value):
    if not isinstance(value, str) or not DATE_RE.match(value):
        return False
    try:
        date.fromisoformat(value)
        return True
    except ValueError:
        return False


def dhaka_hour(ts: str) -> int:
    return int(ts[11:13])


def dhaka_hour_key(ts: str) -> str:
    """The Dhaka clock hour an event happened in, e.g. 2026-12-10T23."""
    return ts[:13]


def dhaka_date(ts: str) -> date:
    return date.fromisoformat(ts[:10])
