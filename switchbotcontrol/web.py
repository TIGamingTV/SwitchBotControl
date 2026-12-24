"""The web page and its JSON API. Requests are handled on small threads; the
work itself is handed to the engine's asyncio loop."""
import asyncio
import gzip
import hashlib
import ipaddress
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import __version__
from .engine import Busy
from .store import BLOCKS, MOVES, Invalid

PAGE = (Path(__file__).with_name("page.html")).read_bytes()
PAGE_GZ = gzip.compress(PAGE, 9)
PAGE_TAG = '"' + hashlib.sha1(PAGE).hexdigest()[:16] + '"'
LOCAL_SUFFIXES = (".local", ".lan", ".home", ".home.arpa", ".internal", ".fritz.box")


class Problem(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def allowed_hosts():
    return {h.strip().lower() for h in os.environ.get("SBC_ALLOWED_HOSTS", "").split(",") if h.strip()}


def is_local_host(header, extra=frozenset()):
    """Refuse outside domain names, so other websites can't reach the Bots
    through a visitor's browser (DNS rebinding)."""
    host = (header or "").strip().lower()
    host = host[1:].split("]")[0] if host.startswith("[") else host.rsplit(":", 1)[0] if host.count(":") == 1 else host
    if not host:
        return False
    if host in extra or "." not in host or host.endswith(LOCAL_SUFFIXES):
        return True
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def _find(items, data, what):
    key = data.get("id")
    if key is None and isinstance(data.get("name"), str):  # handy for scripts: {"name": "Light"}
        key = next((k for k, v in items.items() if v["name"].lower() == data["name"].strip().lower()), None)
    if key not in items:
        raise Invalid(f"No such {what}")
    return key


class Api:
    """Every method runs on the event loop."""

    def __init__(self, engine):
        self.engine = engine
        self.store = engine.store

    async def state(self, query):
        rev = query.get("rev", ["0"])[0]
        since = query.get("since", ["0"])[0]
        result = {"rev": self.store.rev,
                  "status": self.engine.status(int(since) if since.isdigit() else 0)}
        if rev != str(self.store.rev):
            result["config"] = self.store.public()
            result["blocks"] = BLOCKS
            result["moves"] = MOVES
        return result

    async def post(self, path, data):
        store, engine = self.store, self.engine
        kind, _, verb = path.removeprefix("/api/").partition("/")
        if path == "/api/scan":
            bots = await engine.scan()
            have = {b["address"] for b in store.config["bots"].values()}
            return {"bots": [{"address": a, "rssi": r, "added": a in have} for a, r in bots]}
        if kind not in ("bots", "actions", "workflows"):
            raise Problem("Not found", 404)
        items = store.config[kind]
        if verb == "save":
            key = store.put(kind, data)
            if kind == "workflows":
                engine.saved(key)
            return {"id": key, "message": "Saved"}
        if verb == "delete":
            key = _find(items, data, kind[:-1])
            store.delete(kind, key)
            if kind == "workflows":
                engine.deleted(key)
            return {"message": "Deleted"}
        if kind == "bots" and verb == "info":
            return {"info": await engine.bot_info(_find(items, data, "Bot"))}
        if kind == "actions" and verb == "run":
            key = _find(items, data, "action")
            await engine.run_action(key)
            return {"message": f"{items[key]['name']}: done"}
        if kind == "workflows" and verb == "run":
            key = _find(items, data, "workflow")
            started = engine.start(key, "run by hand")
            return {"message": "Started" if started else "Already running"}
        if kind == "workflows" and verb == "stop":
            return {"message": "Stopping" if engine.stop(_find(items, data, "workflow")) else "Not running"}
        raise Problem("Not found", 404)


def make_handler(api, loop):
    extra_hosts = allowed_hosts()

    def on_loop(coroutine):
        return asyncio.run_coroutine_threadsafe(coroutine, loop).result()

    async def as_json(coroutine):  # serialise on the loop, while nothing can change
        return json.dumps(await coroutine, separators=(",", ":")).encode()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"  # keep-alive: polling reuses one connection
        server_version = f"SwitchBotControl/{__version__}"
        sys_version = ""
        timeout = 60

        def reply(self, status, body, kind="application/json", headers=()):
            if isinstance(body, dict):
                body = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", f"{kind}; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache" if kind == "text/html" else "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            for name, value in headers:
                self.send_header(name, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def guard(self):
            if not is_local_host(self.headers.get("Host"), extra_hosts):
                raise Problem("Open this page by its IP address, or add the name to SBC_ALLOWED_HOSTS", 403)

        def do_GET(self):
            url = urlsplit(self.path)
            try:
                if url.path == "/api/health":  # for Docker; no Host check needed
                    return self.reply(200, {"ok": True, "version": __version__})
                self.guard()
                if url.path == "/":
                    if self.headers.get("If-None-Match") == PAGE_TAG:
                        return self.reply(304, b"", "text/html", [("ETag", PAGE_TAG)])
                    zipped = "gzip" in self.headers.get("Accept-Encoding", "")
                    headers = [("ETag", PAGE_TAG), ("Vary", "Accept-Encoding")]
                    if zipped:
                        headers.append(("Content-Encoding", "gzip"))
                    return self.reply(200, PAGE_GZ if zipped else PAGE, "text/html", headers)
                if url.path == "/api/state":
                    return self.reply(200, on_loop(as_json(api.state(parse_qs(url.query)))))
                raise Problem("Not found", 404)
            except Problem as err:
                self.reply(err.status, {"error": str(err)})

        do_HEAD = do_GET

        def do_POST(self):
            try:
                self.guard()
                # Browsers won't let other websites send JSON here without asking first
                if self.headers.get_content_type() != "application/json":
                    raise Problem("Send JSON (Content-Type: application/json)", 415)
                try:
                    length = int(self.headers.get("Content-Length", 0))
                    if not 0 <= length <= 100_000:
                        raise ValueError
                    data = json.loads(self.rfile.read(length) or b"{}")
                    if not isinstance(data, dict):
                        raise ValueError
                except ValueError:
                    raise Problem("Bad request") from None
                try:
                    body = on_loop(as_json(api.post(self.path, data)))
                except (Problem, Invalid):
                    raise
                except Busy as err:
                    raise Problem(str(err), 409) from None
                except Exception as err:  # noqa: BLE001 - Bluetooth fails in many ways
                    raise Problem(str(err) or "Bluetooth timed out", 502) from None
                self.reply(200, body)
            except Invalid as err:
                self.reply(400, {"error": str(err)})
            except Problem as err:
                self.reply(err.status, {"error": str(err)})

        def log_message(self, *args):
            pass

    return Handler


def make_server(engine, loop, bind, port):
    server = ThreadingHTTPServer((bind, port), make_handler(Api(engine), loop))
    server.daemon_threads = True
    return server
