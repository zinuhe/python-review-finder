import math
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import httpx

_MAX_MINUTES = 24 * 60


def _retry_after_minutes(value: str | None) -> int | None:
    """Minutes to wait (rounded up, at least 1) from a Retry-After seconds or HTTP-date value."""
    text = (value or "").strip()
    if not text:
        return None
    if text.isascii() and text.isdigit():
        if len(text) > 9:  # far beyond a day; also avoids huge-int conversion
            return None
        seconds: float = int(text)
    else:
        try:
            when = parsedate_to_datetime(text)
        except TypeError, ValueError:
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        seconds = (when - datetime.now(UTC)).total_seconds()
    minutes = max(1, math.ceil(seconds / 60))
    return minutes if minutes <= _MAX_MINUTES else None


def describe_http_error(error: httpx.HTTPStatusError) -> str:
    """Short, human-readable text for an HTTP error status (no httpx boilerplate).

    Only reports: callers must never retry a 429 automatically or change headers to avoid it.
    """
    response = error.response
    host = urlsplit(str(error.request.url)).hostname or "the server"
    if response.status_code == 429:
        minutes = _retry_after_minutes(response.headers.get("Retry-After"))
        if minutes is None:
            return f"{host} is rate-limiting requests; try again later"
        unit = "minute" if minutes == 1 else "minutes"
        return f"{host} is rate-limiting requests; try again in {minutes} {unit}"
    return f"HTTP {response.status_code} from {host}"
