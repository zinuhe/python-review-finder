import json
from collections.abc import Callable
from datetime import date
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr

from app.decodo import REQUEST_TIMEOUT, DecodoClient, DecodoUsage
from app.errors import SourceError

KEY = "super-secret-key-123"
OK = {"results": [{"content": "<html>page</html>", "status_code": 200}]}
FAILED = {"status": "failed", "status_code": 613, "message": "not scraped", "task_id": "1"}


def _usage(tmp_path: Path, cap: int = 10, today: date = date(2026, 12, 9)) -> DecodoUsage:
    return DecodoUsage(tmp_path / "usage.json", cap, today=lambda: today)


def _client(
    tmp_path: Path,
    handler: Callable[[httpx.Request], httpx.Response],
    key: str | None = KEY,
    cap: int = 10,
) -> tuple[DecodoClient, list[httpx.Request], DecodoUsage]:
    seen: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    usage = _usage(tmp_path, cap)
    http = httpx.AsyncClient(transport=httpx.MockTransport(wrapped))
    return DecodoClient(http, SecretStr(key) if key else None, usage, geo="Canada"), seen, usage


def test_usage_starts_empty(tmp_path: Path) -> None:
    status = _usage(tmp_path, cap=5).status()
    assert (status.month, status.billed, status.failed, status.cap) == ("2026-12", 0, 0, 5)
    assert status.remaining == 5


def test_usage_counts_billed_and_failed_apart_and_persists(tmp_path: Path) -> None:
    usage = _usage(tmp_path)
    usage.record(billed=True)
    usage.record(billed=True)
    usage.record(billed=False)
    status = _usage(tmp_path).status()  # a new instance reads the file
    assert (status.billed, status.failed, status.remaining) == (2, 1, 8)


def test_usage_counts_each_month_on_its_own(tmp_path: Path) -> None:
    _usage(tmp_path, today=date(2026, 11, 30)).record(billed=True)
    december = _usage(tmp_path, today=date(2026, 12, 1))
    assert december.status().billed == 0
    december.record(billed=True)
    assert _usage(tmp_path, today=date(2026, 11, 2)).status().billed == 1


def test_usage_ignores_a_corrupt_file(tmp_path: Path) -> None:
    (tmp_path / "usage.json").write_text("not json", encoding="utf-8")
    usage = _usage(tmp_path)
    assert usage.status().billed == 0
    usage.record(billed=True)
    assert json.loads((tmp_path / "usage.json").read_text(encoding="utf-8")) == {
        "2026-12": {"billed": 1, "failed": 0}
    }


async def test_render_returns_the_page_and_counts_it(tmp_path: Path) -> None:
    client, seen, usage = _client(tmp_path, lambda r: httpx.Response(200, json=OK))
    assert await client.render("https://www.reddit.com/search/?q=x") == "<html>page</html>"
    request = seen[0]
    assert request.method == "POST"
    assert str(request.url) == "https://data.decodo.com/v1/scrape"
    assert request.headers["Authorization"] == f"Bearer {KEY}"
    assert json.loads(request.content) == {
        "url": "https://www.reddit.com/search/?q=x",
        "headless": "html",
        "geo": "Canada",
    }
    assert request.extensions["timeout"]["read"] == REQUEST_TIMEOUT
    assert usage.status().billed == 1


async def test_render_failed_task_is_not_billed(tmp_path: Path) -> None:
    client, _, usage = _client(tmp_path, lambda r: httpx.Response(200, json=FAILED))
    with pytest.raises(SourceError, match="613"):
        await client.render("https://www.reddit.com/x")
    status = usage.status()
    assert (status.billed, status.failed) == (0, 1)


async def test_render_without_a_key_sends_nothing(tmp_path: Path) -> None:
    client, seen, usage = _client(tmp_path, lambda r: httpx.Response(200, json=OK), key=None)
    with pytest.raises(SourceError, match="REVIEW_FINDER_DECODO_KEY"):
        await client.render("https://www.reddit.com/x")
    assert seen == []
    assert usage.status().billed == 0


async def test_render_stops_at_the_monthly_cap(tmp_path: Path) -> None:
    client, seen, usage = _client(tmp_path, lambda r: httpx.Response(200, json=OK), cap=2)
    await client.render("https://www.reddit.com/a")
    await client.render("https://www.reddit.com/b")
    with pytest.raises(SourceError, match="cap of 2"):
        await client.render("https://www.reddit.com/c")
    assert len(seen) == 2
    assert usage.status().billed == 2


async def test_failed_tasks_do_not_use_up_the_cap(tmp_path: Path) -> None:
    client, seen, _ = _client(tmp_path, lambda r: httpx.Response(200, json=FAILED), cap=1)
    for _ in range(3):
        with pytest.raises(SourceError, match="613"):
            await client.render("https://www.reddit.com/x")
    assert len(seen) == 3


async def test_errors_never_contain_the_key(tmp_path: Path) -> None:
    def unauthorized(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "bad key"})

    client, _, _ = _client(tmp_path, unauthorized)
    with pytest.raises(SourceError) as error:
        await client.render("https://www.reddit.com/x")
    assert "401" in str(error.value)
    assert KEY not in str(error.value)

    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom", request=request)

    client, _, _ = _client(tmp_path, broken)
    with pytest.raises(SourceError) as error:
        await client.render("https://www.reddit.com/x")
    assert KEY not in str(error.value)


async def test_render_rejects_a_reply_that_is_not_json(tmp_path: Path) -> None:
    client, _, usage = _client(tmp_path, lambda r: httpx.Response(200, text="<html>"))
    with pytest.raises(SourceError):
        await client.render("https://www.reddit.com/x")
    assert usage.status().billed == 0
