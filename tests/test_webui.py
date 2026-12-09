import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import pytest

from app import webui
from app.config import RedditProvider, Settings

KEY = "web-secret-key"


def test_build_command_passes_the_link_as_one_argument_and_the_options() -> None:
    out = Path("/tmp/x/report.md")
    command = webui.build_command(
        "https://shop.example/p?a=1&b=2", RedditProvider.DECODO, True, out
    )
    assert command[1:] == [
        "-m",
        "app.cli",
        "run",
        "https://shop.example/p?a=1&b=2",
        "--reddit-provider",
        "decodo",
        "--video-provider",
        "off",
        "--out",
        str(out),
        "--no-cache",
    ]


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "ftp://x.example/p",
        "javascript:alert(1)",
        "--no-cache",
        "file:///etc/passwd",
        "shop.example",
    ],
)
def test_build_command_refuses_links_that_are_not_http(bad: str) -> None:
    with pytest.raises(ValueError, match="http"):
        webui.build_command(bad, RedditProvider.NATIVE, False, Path("/tmp/r.md"))


class FakeProcess:
    """Stands in for the run: writes the report next to --out and exits with ``code``."""

    commands: list[list[str]] = []
    code = 0

    def __init__(self, command: list[str], **_: Any) -> None:
        FakeProcess.commands.append(command)
        out = Path(command[command.index("--out") + 1])
        out.with_suffix(".html").write_text("<p>fake report</p>", encoding="utf-8")

    def poll(self) -> int:
        return FakeProcess.code


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[str]:
    FakeProcess.commands = []
    FakeProcess.code = 0
    monkeypatch.setattr("app.webui.subprocess.Popen", FakeProcess)
    store = webui.JobStore(Settings(data_dir=tmp_path))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
    port = httpd.server_address[1]
    httpd.RequestHandlerClass = webui.make_handler(store, port)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{port}"
    httpd.shutdown()
    httpd.server_close()


def test_the_form_page_lists_the_options(server: str) -> None:
    page = httpx.get(server + "/")
    assert page.status_code == 200
    assert 'name="url"' in page.text
    assert '<option value="native">' in page.text
    assert '<option value="decodo">' in page.text
    assert 'name="video"' in page.text
    assert '<option value="api">' in page.text
    assert 'name="no_cache"' in page.text


def test_posting_a_link_starts_a_run_and_redirects_to_its_page(server: str) -> None:
    reply = httpx.post(
        server + "/run",
        data={"url": "https://shop.example/p", "provider": "decodo", "no_cache": "1"},
        follow_redirects=False,
    )
    assert reply.status_code == 303
    command = FakeProcess.commands[0]
    assert command[command.index("--reddit-provider") + 1] == "decodo"
    assert "--no-cache" in command
    assert "https://shop.example/p" in command
    job = httpx.get(server + reply.headers["Location"])
    assert job.status_code == 200
    assert "Listo." in job.text
    link = [part for part in job.text.split('"') if part.startswith("/report/")][0]
    report = httpx.get(server + link)
    assert report.status_code == 200
    assert report.text == "<p>fake report</p>"


def test_a_failed_run_shows_the_failure_and_no_report_link(server: str) -> None:
    FakeProcess.code = 1
    reply = httpx.post(
        server + "/run", data={"url": "https://shop.example/p"}, follow_redirects=False
    )
    job = httpx.get(server + reply.headers["Location"])
    assert "Falló" in job.text


def test_a_bad_link_is_refused_with_a_message_and_starts_nothing(server: str) -> None:
    reply = httpx.post(server + "/run", data={"url": "file:///etc/passwd"}, follow_redirects=False)
    assert reply.status_code == 400
    assert "http" in reply.text
    assert FakeProcess.commands == []


def test_an_unknown_provider_is_refused(server: str) -> None:
    reply = httpx.post(
        server + "/run",
        data={"url": "https://shop.example/p", "provider": "x"},
        follow_redirects=False,
    )
    assert reply.status_code == 400
    assert FakeProcess.commands == []


def test_requests_with_another_host_are_refused(server: str) -> None:
    assert httpx.get(server + "/", headers={"Host": "evil.example"}).status_code == 403
    reply = httpx.post(
        server + "/run",
        data={"url": "https://shop.example/p"},
        headers={"Host": "evil.example"},
        follow_redirects=False,
    )
    assert reply.status_code == 403
    assert FakeProcess.commands == []


def test_posts_from_another_origin_are_refused(server: str) -> None:
    reply = httpx.post(
        server + "/run",
        data={"url": "https://shop.example/p"},
        headers={"Origin": "https://evil.example"},
        follow_redirects=False,
    )
    assert reply.status_code == 403
    assert FakeProcess.commands == []


def test_job_ids_that_are_not_ids_find_nothing(server: str) -> None:
    assert httpx.get(server + "/job/..%2f..%2fetc").status_code == 404
    assert httpx.get(server + "/report/" + "0" * 32).status_code == 404


def test_the_page_never_shows_the_decodo_key(server: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REVIEW_FINDER_DECODO_KEY", KEY)
    reply = httpx.post(
        server + "/run", data={"url": "https://shop.example/p"}, follow_redirects=False
    )
    pages = [httpx.get(server + "/").text, httpx.get(server + reply.headers["Location"]).text]
    assert all(KEY not in page for page in pages)


def test_build_command_passes_the_video_provider() -> None:
    from app.config import VideoProvider

    command = webui.build_command(
        "https://shop.example/p", RedditProvider.NATIVE, False, Path("/tmp/r.md"), VideoProvider.API
    )
    assert command[command.index("--video-provider") + 1] == "api"


def test_posting_the_video_choice_reaches_the_command(server: str) -> None:
    reply = httpx.post(
        server + "/run",
        data={"url": "https://shop.example/p", "video": "decodo"},
        follow_redirects=False,
    )
    assert reply.status_code == 303
    command = FakeProcess.commands[0]
    assert command[command.index("--video-provider") + 1] == "decodo"


def test_an_unknown_video_provider_is_refused(server: str) -> None:
    reply = httpx.post(
        server + "/run",
        data={"url": "https://shop.example/p", "video": "x"},
        follow_redirects=False,
    )
    assert reply.status_code == 400
    assert FakeProcess.commands == []
