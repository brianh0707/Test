"""Local web server behind the desktop window. Listens on 127.0.0.1 only.

Every /api request must carry the per-launch secret token in an X-Token header, so other
websites open in a browser cannot talk to it (a custom header forces a CORS preflight we never
approve).
"""
from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
import threading
import traceback
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from . import config, matters

WEB_DIR = Path(__file__).resolve().parent / "web"
MAX_UPLOAD = 50 * 1024 * 1024


def open_path(path: Path) -> None:
    """Open a file or folder with the computer's default app (Word for .docx)."""
    if sys.platform.startswith("win"):
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


class Job:
    """One instruction to the Managing Partner, running in a background thread."""

    def __init__(self, matter_id: str, instruction: str, firm_factory):
        self.id = uuid.uuid4().hex[:12]
        self.matter_id = matter_id
        self.events: list[str] = []
        self.pending: dict | None = None
        self.result: str | None = None
        self.error: str | None = None
        self.done = False
        self._decision = threading.Event()
        self._approved = False
        self.firm = firm_factory(matter_id, self.approve, self.events.append)
        threading.Thread(target=self._run, args=(instruction,), daemon=True).start()

    def _run(self, instruction: str) -> None:
        try:
            self.result = self.firm.instruct(instruction)
        except Exception as e:  # surface every failure in the window
            self.error = str(e) or e.__class__.__name__
            traceback.print_exc()
        finally:
            self.done = True

    def approve(self, question: str) -> bool:
        self._decision.clear()
        self.pending = {"id": uuid.uuid4().hex[:8], "text": question}
        self._decision.wait()
        self.pending = None
        return self._approved

    def decide(self, approved: bool) -> None:
        self._approved = approved
        self._decision.set()

    def state(self, since: int = 0) -> dict:
        return {"id": self.id, "events": self.events[since:], "event_count": len(self.events),
                "pending": self.pending, "done": self.done, "result": self.result, "error": self.error}


def _default_firm_factory(matter_id, approve, report):
    from .engine import Firm  # needs the anthropic SDK

    return Firm(matter_id, approve=approve, report=report)


class App:
    def __init__(self, firm_factory=_default_firm_factory, opener=open_path):
        self.token = secrets.token_urlsafe(24)
        self.jobs: dict[str, Job] = {}
        self.firm_factory = firm_factory
        self.opener = opener

    # ---------- routing ----------

    def handle(self, method: str, path: str, body: bytes, headers) -> tuple[int, object]:
        parts = [unquote(p) for p in path.strip("/").split("/")][1:]  # drop "api"
        data = json.loads(body or b"{}") if headers.get("Content-Type", "").startswith("application/json") else {}

        match (method, parts):
            case ("GET", ["matters"]):
                return 200, matters.list_matters()
            case ("POST", ["matters"]):
                if not data.get("name") or not data.get("client"):
                    return 400, {"error": "Matter name and client are required."}
                return 200, {"id": matters.create_matter(data["name"], data["client"], data.get("notes", ""))}
            case ("GET", ["matters", mid]):
                return 200, {"info": matters.matter_info(mid), "documents": matters.list_documents(mid),
                             "deadlines": matters.list_deadlines(mid), "log": matters.read_log(mid, 40)}
            case ("POST", ["matters", mid, "attach"]):
                return self._attach(mid, headers, body)
            case ("POST", ["matters", mid, "open"]):
                target = matters.matter_dir(mid) / "documents"
                if data.get("filename"):
                    target = target / Path(data["filename"]).name
                if not target.exists():
                    return 404, {"error": "File not found."}
                self.opener(target)
                return 200, {"ok": True}
            case ("POST", ["matters", mid, "deadlines", idx]):
                return 200, matters.update_deadline(mid, int(idx), data.get("status"), data.get("verified"))
            case ("POST", ["matters", mid, "ask"]):
                if not (data.get("instruction") or "").strip():
                    return 400, {"error": "Type an instruction first."}
                matters.matter_dir(mid)  # validates the id
                job = Job(mid, data["instruction"], self.firm_factory)
                self.jobs[job.id] = job
                return 200, {"job": job.id}
            case ("GET", ["jobs", jid]):
                return 200, self.jobs[jid].state()
            case ("POST", ["jobs", jid, "decide"]):
                self.jobs[jid].decide(bool(data.get("approved")))
                return 200, {"ok": True}
            case ("GET", ["docket"]):
                return 200, matters.docket(60)
            case ("GET", ["settings"]):
                return 200, {"model": config.MODEL, "has_key": bool(config.API_KEY or os.environ.get("ANTHROPIC_API_KEY")),
                             "data_folder": str(config.MATTERS_DIR.parent)}
            case ("POST", ["settings"]):
                if config.SETTINGS_FILE is None:
                    return 400, {"error": "Settings are only saved in the desktop app."}
                config.save_settings(api_key=(data.get("api_key") or "").strip() or None,
                                     model=(data.get("model") or "").strip() or None)
                return 200, {"ok": True}
            case ("POST", ["open-data-folder"]):
                self.opener(config.MATTERS_DIR.parent)
                return 200, {"ok": True}
        return 404, {"error": "Not found"}

    def _attach(self, mid: str, headers, body: bytes) -> tuple[int, object]:
        name = Path(unquote(headers.get("X-Filename", ""))).name
        if not name:
            return 400, {"error": "Missing filename."}
        tmp_dir = matters.matter_dir(mid) / ".uploads"
        tmp_dir.mkdir(exist_ok=True)
        tmp = tmp_dir / name
        tmp.write_bytes(body)
        try:
            client = None
            try:
                import anthropic

                client = anthropic.Anthropic(api_key=config.API_KEY) if config.API_KEY else anthropic.Anthropic()
            except Exception:
                pass  # no credentials: scanned PDFs attach without transcription
            return 200, {"added": matters.attach_file(mid, tmp, client=client)}
        finally:
            tmp.unlink(missing_ok=True)


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep the console quiet
            pass

        def _send(self, status: int, payload, content_type="application/json"):
            data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _dispatch(self, method: str):
            url = urlparse(self.path)
            if not url.path.startswith("/api/"):
                if method == "GET" and url.path in ("/", "/index.html"):
                    return self._send(200, (WEB_DIR / "index.html").read_bytes(), "text/html; charset=utf-8")
                return self._send(404, {"error": "Not found"})
            if not secrets.compare_digest(self.headers.get("X-Token", ""), app.token):
                return self._send(403, {"error": "Forbidden"})
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_UPLOAD:
                return self._send(413, {"error": "File too large (50 MB max)."})
            body = self.rfile.read(length) if length else b""
            try:
                status, payload = app.handle(method, url.path, body, self.headers)
            except (FileNotFoundError, KeyError):
                status, payload = 404, {"error": "Not found."}
            except ValueError as e:
                status, payload = 400, {"error": str(e)}
            except Exception as e:
                traceback.print_exc()
                status, payload = 500, {"error": str(e)}
            self._send(status, payload)

        def do_GET(self):
            self._dispatch("GET")

        def do_POST(self):
            self._dispatch("POST")

    return Handler


def start(app: App, port: int = 0) -> tuple[ThreadingHTTPServer, str]:
    """Start the server in a background thread. Returns (server, url-with-token)."""
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(app))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}/#token={app.token}"
