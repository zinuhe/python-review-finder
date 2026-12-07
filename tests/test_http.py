from datetime import UTC, datetime, timedelta, timezone
from email.utils import format_datetime

import httpx
import pytest
from typer.testing import CliRunner

from app import cli
from app.errors import ProductNotFound
from app.http import describe_http_error
from app.product import ProductIdentifier

URL = "https://shop.example/products/widget"
runner = CliRunner()


def _error(status: int, headers: dict[str, str] | None = None) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", URL)
    response = httpx.Response(status, headers=headers, request=request)
    return httpx.HTTPStatusError("boom", request=request, response=response)


def test_429_with_retry_after_seconds_rounds_up_to_minutes() -> None:
    message = describe_http_error(_error(429, {"Retry-After": "90"}))
    assert message == "shop.example is rate-limiting requests; try again in 2 minutes"


def test_429_with_small_retry_after_is_at_least_one_minute() -> None:
    message = describe_http_error(_error(429, {"Retry-After": "5"}))
    assert message == "shop.example is rate-limiting requests; try again in 1 minute"


def test_429_with_http_date() -> None:
    when = datetime.now(UTC) + timedelta(minutes=10, seconds=30)
    message = describe_http_error(_error(429, {"Retry-After": format_datetime(when, usegmt=True)}))
    assert message.startswith("shop.example is rate-limiting requests; try again in ")
    assert message.endswith(" minutes")
    assert "in 11 minutes" in message


def test_429_with_past_http_date_says_one_minute() -> None:
    when = datetime.now(UTC) - timedelta(minutes=5)
    message = describe_http_error(_error(429, {"Retry-After": format_datetime(when, usegmt=True)}))
    assert message.endswith("try again in 1 minute")


@pytest.mark.parametrize("headers", [None, {"Retry-After": "soon"}, {"Retry-After": ""}])
def test_429_without_usable_retry_after(headers: dict[str, str] | None) -> None:
    message = describe_http_error(_error(429, headers))
    assert message == "shop.example is rate-limiting requests; try again later"


def test_other_status_is_short_without_mdn_link() -> None:
    message = describe_http_error(_error(500))
    assert message == "HTTP 500 from shop.example"
    assert "mozilla" not in message


def _identifier(status: int, headers: dict[str, str] | None = None) -> ProductIdentifier:
    transport = httpx.MockTransport(lambda r: httpx.Response(status, headers=headers))
    return ProductIdentifier(httpx.AsyncClient(transport=transport))


async def test_product_page_429_message_is_friendly() -> None:
    with pytest.raises(ProductNotFound) as error:
        await _identifier(429, {"Retry-After": "120"}).identify(URL)
    text = str(error.value)
    assert "rate-limiting requests; try again in 2 minutes" in text
    assert "mozilla" not in text.lower()


async def test_product_page_500_message_is_short() -> None:
    with pytest.raises(ProductNotFound) as error:
        await _identifier(500).identify(URL)
    assert "HTTP 500 from shop.example" in str(error.value)
    assert "mozilla" not in str(error.value).lower()


async def test_429_is_never_retried() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(429)

    identifier = ProductIdentifier(httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    with pytest.raises(ProductNotFound):
        await identifier.identify(URL)
    assert len(calls) == 1


def test_cli_identify_429_shows_friendly_message(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "build_identifier", lambda client, session=None: _identifier(429))
    result = runner.invoke(cli.app, ["identify", URL])
    assert result.exit_code == 1
    assert "shop.example is rate-limiting requests; try again later" in result.output
    assert "mozilla" not in result.output.lower()
    assert "Traceback" not in result.output


@pytest.mark.parametrize(
    "value", ["-5", "9" * 300, "1" * 400, "9" * 5000, "86401", "not a date", "Wed, 99 Foo 2026"]
)
def test_429_with_unusable_or_absurd_retry_after_says_later(value: str) -> None:
    message = describe_http_error(_error(429, {"Retry-After": value}))
    assert message == "shop.example is rate-limiting requests; try again later"


def test_429_with_one_day_retry_after_is_still_reported() -> None:
    assert describe_http_error(_error(429, {"Retry-After": "86400"})).endswith("in 1440 minutes")


def test_429_with_non_utc_http_date() -> None:
    when = (datetime.now(UTC) + timedelta(minutes=30, seconds=30)).astimezone(
        timezone(timedelta(hours=5, minutes=30))
    )
    message = describe_http_error(_error(429, {"Retry-After": format_datetime(when)}))
    assert message.endswith("try again in 31 minutes")


def test_missing_host_falls_back_to_fixed_phrase() -> None:
    request = httpx.Request("GET", "http:///path?token=secret")
    response = httpx.Response(500, request=request)
    error = httpx.HTTPStatusError("boom", request=request, response=response)
    message = describe_http_error(error)
    assert message == "HTTP 500 from the server"


async def test_product_error_message_has_no_query_string() -> None:
    with pytest.raises(ProductNotFound) as error:
        await _identifier(429).identify(URL + "?utm_source=x&token=secret#frag")
    assert "utm_source" not in str(error.value)
    assert "secret" not in str(error.value)
    assert URL in str(error.value)
