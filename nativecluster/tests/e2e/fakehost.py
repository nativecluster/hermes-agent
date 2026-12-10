"""A NativeCluster host for Hermes's end-to-end tests: the host's socket, the
front that passes each request to the app with a signed ticket, the one
waiting line, and a model that answers as the test needs.

What it holds to, from NativeCluster's host (spec/hostapi.v1.md):

- every request the front passes on carries a ticket signed with the key the
  app got on its stdin, naming a fresh request id, the person and when it was
  issued (``Front.headers``);
- the line lets work wait in the people's lane (P) only for a request the
  front passed to the app, as the person it was for, while that request's
  turn lasts (``TURN_LIMIT``, the host's 20-minute turn: host/sched/ticket.go
  ``Admits``, host/host/line.go ``issuedRequests``); after that, work on it
  waits behind people (B). The line's clock is ``Clock``, which a test moves
  on, so a turn ends without anyone waiting twenty minutes;
- a model call runs on a grant the line gave, and the grant names the window
  the Mac that holds the model runs it at.

Everything is recorded: each wait (the lane it asked for and the lane the
line gave), each model call's body, each schedule.
"""

from __future__ import annotations

import json
import os
import secrets
import select
import socket
import socketserver
import threading
import time
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler
from typing import Any, Optional
from collections.abc import Callable

PERSON = "p_e2e0123456789abcdef0123456789ab"
MODEL = "qwen3.8:27b"
TURN_LIMIT = 20 * 60


class Clock:
    """The line's clock: now, moved on by the test (advance)."""

    def __init__(self) -> None:
        self._offset = 0.0
        self._lock = threading.Lock()

    def now(self) -> float:
        with self._lock:
            return time.time() + self._offset

    def advance(self, seconds: float) -> None:
        with self._lock:
            self._offset += seconds


class Reply:
    """One answer of the model: its words, streamed a piece at a time, after
    silence seconds of nothing (a long prompt being read, a busy Mac)."""

    def __init__(self, text: str = "Hello from the group's model.", silence: float = 0.0,
                 pieces: int = 3, gap: float = 0.0, status: int = 200, code: str = "") -> None:
        self.text, self.silence, self.pieces, self.gap = text, silence, pieces, gap
        # A status other than 200 is a refusal, its words in text: the engine's (no code), or the
        # host's own (its code).
        self.status, self.code = status, code


def overflow(prompt: int, holds: int) -> Reply:
    """The engine's refusal of a prompt longer than the window this Mac holds the model at."""
    return Reply(status=400, text=f"prompt is {prompt} tokens but the context holds {holds}; raise num_ctx "
                                  "(up to the model's trained context) or shorten the prompt")


def too_long(words: str) -> Reply:
    """The host's own refusal of a prompt longer than the window of the computer the call would run
    on (NativeCluster 0.4.23): OpenAI's code, in plain words that need not name the window."""
    return Reply(status=400, text=words, code="context_length_exceeded")


class FakeHost:
    def __init__(self, root: str, *, clock: Optional[Clock] = None) -> None:
        self.dir = root
        self.path = os.path.join(root, "host.sock")
        self.clock = clock or Clock()
        self.key = secrets.token_bytes(32)
        self.credential = secrets.token_hex(32)
        self.lock = threading.Lock()
        self.calls: list[dict] = []
        self.waits: list[dict] = []
        self.releases: list[dict] = []
        self.model_bodies: list[dict] = []
        self.schedules: dict[str, dict] = {}
        self.unknown: list[str] = []
        # The group's models for a task, best first, and each one's window on
        # the Mac that runs it (the models route's answer); the window a
        # grant names is the one the seat's Mac holds the model at.
        self.models: dict[str, list[str]] = {"agent": [MODEL], "assist": [MODEL]}
        self.windows: dict[str, int] = {MODEL: 262144}
        self.seat_windows: dict[str, int] = {}
        self.replies: list[Reply] = []
        self.default_reply = Reply()
        # When set, the answer for a chat call it returns a Reply for (by the call's body), before
        # the queue: a refusal of every call that carries the person's message, say.
        self.reply_for: Optional[Callable[[dict], Optional[Reply]]] = None
        self.model_started = threading.Event()
        # While set, the models route hangs (a host busy asking a lent Mac that does not answer)
        # until it is cleared; the kit gives up on it after its own timeout.
        self.models_hang = threading.Event()
        self._models_free = threading.Event()
        # Requests the front passed to the app: id -> (issued on the line's clock, person).
        self.issued: dict[str, tuple] = {}
        self._grants = 0
        self.server = _Server(self.path, self)
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def close(self) -> None:
        self._models_free.set()
        self.server.shutdown()
        self.server.server_close()

    # --- what the host hands the app as it starts it ---

    def secrets_json(self) -> bytes:
        return json.dumps({"ticket_key": self.key.hex(), "app_credential": self.credential}).encode()

    # --- the line ---

    def note_request(self, rid: str, person: str) -> None:
        with self.lock:
            self.issued[rid] = (self.clock.now(), person)

    def _lane(self, req: dict) -> tuple:
        """The lane the line gives a wait (or why it refuses it), as the host's
        lineService.ticket and sched.Ticket.Admits decide."""
        asked = req.get("lane", "")
        t = req.get("ticket") or {}
        origin, person, request = t.get("origin", ""), t.get("person", ""), t.get("request", "")
        if origin in ("key", "main", "none", ""):
            return None, "an app cannot wait on a %s ticket" % (origin or "none")
        live = False
        if origin == "request" or (origin == "job" and t.get("from") == "request"):
            with self.lock:
                issued = self.issued.get(request)
            if origin == "job" and request and issued is None:
                return None, "no such request"
            if issued is not None:
                if issued[1] != person:
                    return None, "this request is someone else's"
                live = self.clock.now() - issued[0] < TURN_LIMIT
        if asked == "P":
            return ("P" if live else "B"), ""
        if asked in ("B", "I"):
            return asked, ""
        return None, "no such lane"

    def lanes(self) -> list[str]:
        with self.lock:
            return [w["lane"] for w in self.waits]

    def queue(self, *replies: Reply) -> None:
        with self.lock:
            self.replies.extend(replies)

    def _next_reply(self) -> Reply:
        with self.lock:
            return self.replies.pop(0) if self.replies else self.default_reply


class _Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

    def __init__(self, path: str, host: FakeHost) -> None:
        self.host = host
        super().__init__(path, _Handler)

    def get_request(self) -> Any:
        conn, _ = self.socket.accept()
        return conn, ("host", 0)


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    server: _Server

    def log_message(self, *args: Any) -> None:
        pass

    def _body(self) -> bytes:
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def _send(self, status: int, body: bytes = b"", ctype: str = "application/json") -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj: Any, status: int = 200) -> None:
        self._send(status, json.dumps(obj).encode())

    def do_GET(self) -> None:
        self._serve("GET")

    def do_POST(self) -> None:
        self._serve("POST")

    def do_PUT(self) -> None:
        self._serve("PUT")

    def do_DELETE(self) -> None:
        self._serve("DELETE")

    def _serve(self, method: str) -> None:
        h = self.server.host
        body = self._body()
        path, _, query = self.path.partition("?")
        with h.lock:
            h.calls.append({"method": method, "path": path, "query": query})
        if self.headers.get("Authorization") != "Bearer " + h.credential:
            self._send(401, b"unauthorized", "text/plain")
            return
        q = dict(urllib.parse.parse_qsl(query))
        route = _ROUTES.get(path)
        if route is not None:
            route(self, method, q, body)
        elif path.startswith("/host/v1/triggers/table/"):
            self._table(path.rsplit("/", 1)[-1], json.loads(body or b"{}"))
        elif path.startswith("/host/v1/people/") and path.endswith("/role"):
            self._json({"person": path.split("/")[4], "role": "admin"})
        elif path.startswith("/host/v1/secrets/"):
            self._json({"code": "no_secret", "error": "no value by that name"}, 404)
        else:
            with h.lock:
                h.unknown.append(f"{method} {path}")
            self._send(404, b"not in the host API for this app", "text/plain")

    # --- routes ---

    def _models(self, method: str, q: dict, body: bytes) -> None:
        h = self.server.host
        if h.models_hang.is_set():
            h._models_free.wait(timeout=60)
        task, kind = q.get("task", ""), q.get("kind", "chat")
        if kind != "chat":
            self._json({"task": task, "kind": kind, "models": [], "to_get": []})
            return
        with h.lock:
            models = list(h.models.get(task, []))
            windows = {m: h.windows[m] for m in models if m in h.windows}
        self._json({"task": task, "kind": kind, "models": models, "to_get": [], "windows": windows,
                    "facts": {m: {"speed": None, "window": windows.get(m, 0)} for m in models}})

    def _wait(self, method: str, q: dict, body: bytes) -> None:
        h = self.server.host
        req = json.loads(body or b"{}")
        lane, why = h._lane(req)
        with h.lock:
            h.waits.append({"asked": req.get("lane"), "lane": lane, "refused": why, "ticket": req.get("ticket"),
                            "tag": req.get("tag"), "at": h.clock.now()})
            h._grants += 1
            n = h._grants
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.end_headers()
        if why:
            self.wfile.write(json.dumps({"refused": why}).encode() + b"\n")
            return
        tag = req.get("tag") or {}
        model = tag.get("Model", "")
        g: dict = {"id": f"g{n}", "cache_key": f"ck{n}"}
        if req.get("pick") == "chat" and model:
            g["model"] = model
            with h.lock:
                window = h.seat_windows.get(model) or h.windows.get(model, 0)
            if window:
                g["window"] = window
        self.wfile.write(json.dumps(g).encode() + b"\n")

    def _release(self, method: str, q: dict, body: bytes) -> None:
        h = self.server.host
        with h.lock:
            h.releases.append(json.loads(body or b"{}"))
        self._send(204)

    def _state(self, method: str, q: dict, body: bytes) -> None:
        self._json({"seats_for": {}})

    def _ok(self, method: str, q: dict, body: bytes) -> None:
        self._send(204)

    def _grants_route(self, method: str, q: dict, body: bytes) -> None:
        self._json({"person": q.get("person", ""), "on": []})

    def _group(self, method: str, q: dict, body: bytes) -> None:
        self._json({})

    def _hand(self, method: str, q: dict, body: bytes) -> None:
        # A computer that joined no main: its jobs stay its own.
        self._json({"code": "no_main", "error": "this computer joined no main"}, 409)

    def _v1_models(self, method: str, q: dict, body: bytes) -> None:
        h = self.server.host
        with h.lock:
            names = sorted({m for ms in h.models.values() for m in ms})
        self._json({"object": "list", "data": [{"id": m, "object": "model"} for m in names]})

    def _table(self, op: str, body: dict) -> None:
        """The app's schedules (spec/hostapi.v1.md, "The trigger clock"), kept as rows."""
        h = self.server.host
        with h.lock:
            answer = _TABLE.get(op, _table_other)(h.schedules, body)
        if answer is None:
            self._send(204)
        else:
            self._json(*answer)

    def _chat(self, method: str, q: dict, body: bytes) -> None:
        h = self.server.host
        try:
            call = json.loads(body or b"{}")
        except ValueError:
            call = {}
        with h.lock:
            h.model_bodies.append(call)
        h.model_started.set()
        r = (h.reply_for(call) if h.reply_for else None) or h._next_reply()
        # A silent model: nothing at all, not even the answer's head, until
        # the silence ends or the caller goes.
        end = time.time() + r.silence
        while time.time() < end:
            ready, _, _ = select.select([self.connection], [], [], 0.05)
            if ready:
                try:
                    if self.connection.recv(1, socket.MSG_PEEK) == b"":
                        return
                except OSError:
                    return
        if r.status != 200:
            error = {"message": r.text, "type": "invalid_request_error"}
            if r.code:
                error.update(param="messages", code=r.code)
            self._json({"error": error}, r.status)
            return
        if not call.get("stream"):
            self._json({"id": "c1", "object": "chat.completion", "model": call.get("model", ""),
                        "choices": [{"index": 0, "finish_reason": "stop",
                                     "message": {"role": "assistant", "content": r.text}}],
                        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}})
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        words = r.text.split(" ")
        n = max(1, r.pieces)
        size = max(1, (len(words) + n - 1) // n)
        try:
            for i in range(0, len(words), size):
                piece = " ".join(words[i:i + size]) + (" " if i + size < len(words) else "")
                self._frame({"id": "c1", "object": "chat.completion.chunk", "model": call.get("model", ""),
                             "choices": [{"index": 0, "delta": {"role": "assistant", "content": piece}}]})
                if r.gap:
                    time.sleep(r.gap)  # health: allow HX013 -- a slow stream is what the fake model plays
            self._frame({"id": "c1", "object": "chat.completion.chunk", "model": call.get("model", ""),
                         "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                         "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}})
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
        except OSError:
            return

    def _frame(self, obj: dict) -> None:
        self.wfile.write(b"data: " + json.dumps(obj).encode() + b"\n\n")
        self.wfile.flush()


_ROUTES: dict[str, Callable] = {
    "/host/v1/models": _Handler._models,
    "/host/v1/line/wait": _Handler._wait,
    "/host/v1/line/release": _Handler._release,
    "/host/v1/line/state": _Handler._state,
    "/host/v1/triggers/firings/done": _Handler._ok,
    "/host/v1/triggers/firings/renew": _Handler._ok,
    "/host/v1/triggers/kick": _Handler._ok,
    "/host/v1/units": _Handler._ok,
    "/host/v1/grants": _Handler._grants_route,
    "/host/v1/group": _Handler._group,
    "/host/v1/role": _Handler._ok,
    "/host/v1/main/hand": _Handler._hand,
    "/v1/models": _Handler._v1_models,
    "/v1/chat/completions": _Handler._chat,
}


def _row_id(row: dict) -> str:
    return str(row.get("ID") or row.get("id") or "")


def _table_put(rows: dict, body: dict):
    row = body.get("trigger") or {}
    rows[_row_id(row)] = dict(row, person=body.get("person", ""))


def _table_set(rows: dict, body: dict):
    for row in body.get("list") or []:
        rows[_row_id(row)] = dict(row, person=body.get("person", ""))


def _table_remove(rows: dict, body: dict):
    rows.pop(str(body.get("id") or ""), None)


def _table_list(rows: dict, body: dict):
    return ([r for r in rows.values() if r.get("person") == body.get("person")],)


def _table_get(rows: dict, body: dict):
    row = rows.get(str(body.get("id") or ""))
    return ({"error": "no such schedule"}, 404) if row is None else (row,)


def _table_other(rows: dict, body: dict):
    return None


_TABLE: dict[str, Callable] = {"put": _table_put, "set": _table_set, "remove": _table_remove,
                               "list": _table_list, "get": _table_get}


def sign_ticket(key: bytes, rid: str, person: str, *, host: bool = False) -> str:
    """The X-NC-Ticket header for one request, as the host writes it
    (spec/ticket-vectors.v1.json): base64url(payload) "." base64url(mac)."""
    import base64
    import hashlib
    import hmac

    wire: dict = {"id": rid, "remote": "127.0.0.1:52000", "iat": int(time.time() * 1000)}
    if host:
        wire["host"] = True
    if person:
        wire["person"] = person
    b = json.dumps(wire, separators=(",", ":"), ensure_ascii=False).encode("utf-8")

    def enc(x: bytes) -> str:
        return base64.urlsafe_b64encode(x).rstrip(b"=").decode("ascii")

    payload = enc(b)
    m = hmac.new(key, b"nativecluster-ticket-v1\n", hashlib.sha256)
    m.update(payload.encode("ascii"))
    return payload + "." + enc(m.digest())


class Front:
    """NativeCluster's front for the app: each request it passes on gets a
    fresh request id, noted with the line (its turn starts now), and a ticket
    naming the person."""

    def __init__(self, host: FakeHost, person: str = PERSON) -> None:
        self.host, self.person = host, person

    def headers(self, person: Optional[str] = None) -> dict[str, str]:
        rid = uuid.uuid4().hex
        who = self.person if person is None else person
        self.host.note_request(rid, who)
        return {"X-NC-Ticket": sign_ticket(self.host.key, rid, who)}


class TcpFront:
    """The front as a browser reaches it: an address on this computer where
    each request (a page's fetch, the chat's socket) is passed to the app's
    socket with the host's ticket added, one request per connection, as
    NativeCluster's front passes each on. A page loaded from here (the
    bridge in node) talks to the app as the window does."""

    def __init__(self, front: Front, app_socket: str) -> None:
        self.front, self.app_socket = front, app_socket
        self.paths: list[str] = []
        self.lock = threading.Lock()
        # Each open connection's: set, what the window sends on it reaches no one (stale()).
        self._open: list[threading.Event] = []
        # While set, a new connection is closed at once: Hermes out of reach (down(), up()).
        self._down = threading.Event()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(32)
        self.port = self.sock.getsockname()[1]
        self.origin = f"http://127.0.0.1:{self.port}"
        self._stop = threading.Event()
        threading.Thread(target=self._accept, daemon=True, name="e2e-front").start()

    def stale(self) -> None:
        """Every connection open now goes stale: what the window sends on it reaches no one from
        now on, while it stays open; a connection opened later is not touched."""
        with self.lock:
            for gone in self._open:
                gone.set()

    def down(self) -> None:
        """Hermes out of reach: every new connection is closed at once, until up()."""
        self._down.set()

    def up(self) -> None:
        self._down.clear()

    def close(self) -> None:
        self._stop.set()
        try:
            self.sock.close()
        except OSError:
            pass

    def _accept(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            if self._down.is_set():
                conn.close()
                continue
            threading.Thread(target=self._pass_on, args=(conn,), daemon=True).start()

    def _pass_on(self, client: socket.socket) -> None:
        head = b""
        try:
            while b"\r\n\r\n" not in head:
                chunk = client.recv(65536)
                if not chunk:
                    client.close()
                    return
                head += chunk
        except OSError:
            client.close()
            return
        head, _, rest = head.partition(b"\r\n\r\n")
        lines = head.split(b"\r\n")
        upgrade = any(l.lower().startswith(b"upgrade:") for l in lines[1:])
        kept = [l for l in lines[1:] if not l.lower().startswith((b"x-nc-ticket:", b"connection:"))]
        gone = threading.Event()
        with self.lock:
            self.paths.append(lines[0].decode("latin-1"))
            self._open.append(gone)
        ticket = self.front.headers()["X-NC-Ticket"]
        kept.append(b"X-NC-Ticket: " + ticket.encode("ascii"))
        kept.append(b"Connection: Upgrade" if upgrade else b"Connection: close")
        app = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            app.connect(self.app_socket)
            app.sendall(b"\r\n".join([lines[0]] + kept) + b"\r\n\r\n" + rest)
        except OSError:
            client.close()
            app.close()
            return
        _pipe(client, app, gone)


def _pipe(a: socket.socket, b: socket.socket, gone: Optional[threading.Event] = None) -> None:
    """Bytes both ways until either end closes; a's, once gone is set, to no one."""
    def one_way(src: socket.socket, dst: socket.socket, drop: Optional[threading.Event] = None) -> None:
        try:
            while True:
                data = src.recv(65536)
                if not data:
                    break
                if drop is not None and drop.is_set():
                    continue
                dst.sendall(data)
        except OSError:
            pass
        for s in (src, dst):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    t = threading.Thread(target=one_way, args=(b, a), daemon=True)
    t.start()
    one_way(a, b, gone)
    t.join(timeout=5)
    a.close()
    b.close()
