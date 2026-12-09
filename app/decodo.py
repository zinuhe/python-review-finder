"""Decodo Web Data API client, with a local count of the requests it bills.

The API key is only read from settings (``REVIEW_FINDER_DECODO_KEY`` or ``.env``) and is never
logged or put in an error message. Decodo bills a request when it returns a page; a failed task
(for example code 613) is not billed, so only pages count against the monthly cap. The local
count is an estimate: the Decodo dashboard is the authority, and the API has no endpoint for the
requests left.
"""

import json
import os
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import httpx
from pydantic import SecretStr

from app.errors import SourceError
from app.http import describe_http_error

DECODO_URL = "https://data.decodo.com/v1"
# A rendered page takes 15 to 25 seconds; the shared 20 s client timeout is too short.
REQUEST_TIMEOUT = 120.0
SOURCE = "decodo"


@dataclass(frozen=True)
class UsageStatus:
    month: str
    billed: int
    failed: int
    cap: int

    @property
    def remaining(self) -> int:
        return max(0, self.cap - self.billed)


class DecodoUsage:
    """Requests per month in a JSON file: ``{"2026-12": {"billed": 6, "failed": 3}}``."""

    def __init__(self, path: Path, cap: int, today: Callable[[], date] = date.today) -> None:
        self._path = path
        self._cap = cap
        self._today = today

    def _month(self) -> str:
        return self._today().strftime("%Y-%m")

    def _read(self) -> dict[str, dict[str, int]]:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except OSError, ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    def status(self) -> UsageStatus:
        month = self._month()
        entry = self._read().get(month, {})
        return UsageStatus(
            month=month,
            billed=int(entry.get("billed", 0)),
            failed=int(entry.get("failed", 0)),
            cap=self._cap,
        )

    def record(self, billed: bool) -> None:
        data = self._read()
        entry = data.setdefault(self._month(), {"billed": 0, "failed": 0})
        field = "billed" if billed else "failed"
        entry[field] = int(entry.get(field, 0)) + 1
        self._path.parent.mkdir(parents=True, exist_ok=True)
        handle, temp = tempfile.mkstemp(dir=self._path.parent, suffix=".tmp")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as file:
                json.dump(data, file, indent=2)
            os.replace(temp, self._path)
        except OSError:
            Path(temp).unlink(missing_ok=True)
            raise


class DecodoClient:
    def __init__(
        self,
        client: httpx.AsyncClient,
        key: SecretStr | None,
        usage: DecodoUsage,
        base_url: str = DECODO_URL,
        geo: str = "Canada",
    ) -> None:
        self._client = client
        self._key = key
        self._usage = usage
        self._base_url = base_url
        self._geo = geo

    async def render(self, url: str) -> str:
        """The page at ``url`` as rendered HTML (JavaScript run, from ``geo``).

        Raises ``SourceError`` when there is no key, the monthly cap is reached, the request
        fails or Decodo cannot scrape the page.
        """
        if self._key is None:
            raise SourceError(SOURCE, "no key: set REVIEW_FINDER_DECODO_KEY (see .env.example)")
        status = self._usage.status()
        if status.billed >= status.cap:
            raise SourceError(
                SOURCE, f"monthly cap of {status.cap} requests reached ({status.month})"
            )
        body = {"url": url, "headless": "html", "geo": self._geo}
        headers = {"Authorization": f"Bearer {self._key.get_secret_value()}"}
        try:
            response = await self._client.post(
                f"{self._base_url}/scrape", json=body, headers=headers, timeout=REQUEST_TIMEOUT
            )
            response.raise_for_status()
            data = response.json()
        except httpx.HTTPStatusError as error:
            raise SourceError(SOURCE, describe_http_error(error)) from error
        except (httpx.HTTPError, ValueError) as error:
            raise SourceError(SOURCE, f"could not scrape {url}: {type(error).__name__}") from error
        html = _content(data)
        if html is None:
            self._usage.record(billed=False)
            code = data.get("status_code") if isinstance(data, dict) else None
            raise SourceError(SOURCE, f"could not scrape {url} (task failed, code {code})")
        self._usage.record(billed=True)
        return html


def _content(data: object) -> str | None:
    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(results, list) or not results or not isinstance(results[0], dict):
        return None
    content = results[0].get("content")
    return content if isinstance(content, str) else None
