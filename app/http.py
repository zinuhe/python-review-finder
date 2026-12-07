import math
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import httpx

_MAX_MINUTES = 24 * 60

# Who we are, said plainly: never pretend to be a browser.
USER_AGENT = "python-review-finder/0.1 (personal research tool)"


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


def describe_status(url: str, status: int, retry_after: str | None = None) -> str:
    """Short, human-readable text for an HTTP error status of ``url``.

    Only reports: callers must never retry a 429 automatically or change headers to avoid it.
    """
    host = urlsplit(url).hostname or "the server"
    if status == 429:
        minutes = _retry_after_minutes(retry_after)
        if minutes is None:
            return f"{host} is rate-limiting requests; try again later"
        unit = "minute" if minutes == 1 else "minutes"
        return f"{host} is rate-limiting requests; try again in {minutes} {unit}"
    return f"HTTP {status} from {host}"


def describe_http_error(error: httpx.HTTPStatusError) -> str:
    """``describe_status`` for an httpx error (no httpx boilerplate)."""
    response = error.response
    return describe_status(
        str(error.request.url), response.status_code, response.headers.get("Retry-After")
    )
