"""A small local web page to start a run: paste a product link, pick options, open the report.

Standard library only, listening on 127.0.0.1. Each run is a ``review-finder run`` subprocess
(started from the folder where ``review-finder web`` runs, so it finds ``.env``), with its log
and report under ``<data_dir>/web/<job id>/``. Requests whose Host is not this server are
refused, so a web page elsewhere cannot start runs through DNS rebinding. The Decodo key is
never read here: it only lives in the subprocess settings.
"""

import html
import re
import subprocess
import sys
import uuid
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from app.config import RedditProvider, Settings, VideoProvider, get_settings

_JOB_ID = re.compile(r"^[0-9a-f]{32}$")
_MAX_FORM_BYTES = 4096
_LOG_LINES = 30

_PAGE = """<!doctype html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>review-finder</title>
<style>
:root {{ color-scheme: light dark; font-family: system-ui, sans-serif; }}
body {{ max-width: 42rem; margin: 2rem auto; padding: 0 1rem; line-height: 1.5; }}
label {{ display: block; margin: 1rem 0 .25rem; font-weight: 600; }}
input[type=url], select {{ width: 100%; padding: .5rem; font: inherit; box-sizing: border-box; }}
.check {{ font-weight: 400; }}
button {{ margin-top: 1.25rem; padding: .6rem 1.2rem; font: inherit; cursor: pointer; }}
pre {{ padding: .75rem; overflow-x: auto; background: rgba(127,127,127,.15); }}
small {{ opacity: .75; }}
</style>{head}</head><body>{body}</body></html>"""


def render_page(body: str, head: str = "") -> str:
    return _PAGE.format(body=body, head=head)


def render_form(message: str = "") -> str:
    notice = f"<p><strong>{html.escape(message)}</strong></p>" if message else ""
    options = "".join(f'<option value="{p.value}">{p.value}</option>' for p in RedditProvider)
    video_options = "".join(f'<option value="{p.value}">{p.value}</option>' for p in VideoProvider)
    return render_page(
        f"""<h1>review-finder</h1>{notice}
<form method="post" action="/run">
<label for="url">Link del producto</label>
<input id="url" name="url" type="url" required placeholder="https://...">
<label for="provider">Reddit</label>
<select id="provider" name="provider">{options}</select>
<small>native: JSON público (hoy bloqueado). decodo: páginas renderizadas por Decodo,
cuenta contra tu plan gratis; <code>review-finder decodo-usage</code> muestra el conteo.</small>
<label for="video">Videos de YouTube</label>
<select id="video" name="video">{video_options}</select>
<small>off: sin videos. decodo: búsqueda por Decodo (cuenta contra tu plan).
api: API oficial de YouTube (cuota diaria; necesita REVIEW_FINDER_YOUTUBE_API_KEY).</small>
<label class="check"><input type="checkbox" name="no_cache" value="1"> Ignorar la caché</label>
<button type="submit">Generar reporte</button>
</form>"""
    )


def build_command(
    url: str,
    provider: RedditProvider,
    no_cache: bool,
    out: Path,
    video: VideoProvider = VideoProvider.OFF,
) -> list[str]:
    """The ``review-finder run`` command for the form values; raises ValueError on a bad link."""
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("El link debe empezar con http:// o https://")
    command = [
        sys.executable,
        "-m",
        "app.cli",
        "run",
        url.strip(),
        "--reddit-provider",
        provider.value,
        "--video-provider",
        video.value,
        "--out",
        str(out),
    ]
    if no_cache:
        command.append("--no-cache")
    return command


@dataclass
class Job:
    id: str
    url: str
    process: subprocess.Popen[bytes]
    directory: Path

    @property
    def log_path(self) -> Path:
        return self.directory / "run.log"

    @property
    def report_path(self) -> Path:
        return self.directory / "report.html"

    def status(self) -> str:
        code = self.process.poll()
        if code is None:
            return "running"
        if code == 0:
            return "done"
        return "warning" if code == 2 and self.report_path.exists() else "failed"


class JobStore:
    def __init__(self, settings: Settings) -> None:
        self._root = settings.data_dir / "web"
        self._jobs: dict[str, Job] = {}

    def start(
        self,
        url: str,
        provider: RedditProvider,
        no_cache: bool,
        video: VideoProvider = VideoProvider.OFF,
    ) -> Job:
        job_id = uuid.uuid4().hex
        directory = self._root / job_id
        directory.mkdir(parents=True)
        command = build_command(url, provider, no_cache, directory / "report.md", video)
        with (directory / "run.log").open("wb") as log:
            process = subprocess.Popen(  # noqa: S603 - argument list, no shell, checked link
                command, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT
            )
        job = Job(job_id, url.strip(), process, directory)
        self._jobs[job_id] = job
        return job

    def get(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id) if _JOB_ID.match(job_id) else None


def _log_tail(job: Job) -> str:
    try:
        lines = job.log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(lines[-_LOG_LINES:])


_STATUS_TEXT = {
    "running": "Trabajando… esta página se actualiza sola (tarda varios minutos).",
    "done": "Listo.",
    "warning": "Listo, pero no se pudo generar ningún resumen (¿Ollama está corriendo?).",
    "failed": "Falló. Revisa el registro.",
}


def render_job(job: Job) -> str:
    status = job.status()
    refresh = '<meta http-equiv="refresh" content="5">' if status == "running" else ""
    link = (
        f'<p><a href="/report/{job.id}">Abrir el reporte</a></p>'
        if status in ("done", "warning") and job.report_path.exists()
        else ""
    )
    return render_page(
        f"""<h1>review-finder</h1>
<p>{html.escape(job.url)}</p><p>{_STATUS_TEXT[status]}</p>{link}
<pre>{html.escape(_log_tail(job))}</pre><p><a href="/">Otro producto</a></p>""",
        head=refresh,
    )


def make_handler(store: JobStore, port: int) -> type[BaseHTTPRequestHandler]:
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, body: str, content_type: str = "text/html") -> None:
            data = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", f"{content_type}; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)

        def _host_ok(self) -> bool:
            if self.headers.get("Host", "") not in allowed_hosts:
                self._send(403, render_page("<p>Host no permitido.</p>"))
                return False
            return True

        def do_GET(self) -> None:
            if not self._host_ok():
                return
            path = urlsplit(self.path).path
            if path == "/":
                self._send(200, render_form())
            elif path.startswith("/job/") and (job := store.get(path.removeprefix("/job/"))):
                self._send(200, render_job(job))
            elif path.startswith("/report/") and (job := store.get(path.removeprefix("/report/"))):
                try:
                    self._send(200, job.report_path.read_text(encoding="utf-8"))
                except OSError:
                    self._send(404, render_page("<p>El reporte aún no existe.</p>"))
            else:
                self._send(404, render_page("<p>No encontrado.</p>"))

        def do_POST(self) -> None:
            if not self._host_ok():
                return
            origin = self.headers.get("Origin")
            if origin is not None and urlsplit(origin).netloc not in allowed_hosts:
                self._send(403, render_page("<p>Origen no permitido.</p>"))
                return
            if urlsplit(self.path).path != "/run":
                self._send(404, render_page("<p>No encontrado.</p>"))
                return
            length = int(self.headers.get("Content-Length") or 0)
            if length > _MAX_FORM_BYTES:
                self._send(413, render_page("<p>Formulario demasiado grande.</p>"))
                return
            form = parse_qs(self.rfile.read(length).decode("utf-8", errors="replace"))
            url = form.get("url", [""])[0]
            try:
                provider = RedditProvider(form.get("provider", ["native"])[0])
                video = VideoProvider(form.get("video", ["off"])[0])
                job = store.start(url, provider, no_cache="no_cache" in form, video=video)
            except ValueError as error:
                self._send(400, render_form(str(error)))
                return
            self.send_response(303)
            self.send_header("Location", f"/job/{job.id}")
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            return  # no access log: keep the terminal for the CLI messages

    return Handler


def serve(port: int) -> None:
    store = JobStore(get_settings())
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(store, port))
    try:
        server.serve_forever()
    finally:
        server.server_close()
