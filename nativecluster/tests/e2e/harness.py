"""Hermes as NativeCluster runs it, for a test: the package laid out as
build.sh lays it out (the fork's own files, linked, with NativeCluster's
Python kit), started by its entry the way the host starts it (its sockets
and data folder in the environment, its secrets on stdin), against
fakehost.FakeHost. The test then talks to it as the window does: HTTP
requests and the chat's socket (/api/ws), each passed on with the host's
ticket.

The kit is NativeCluster's sdk/python/nativecluster: $NC_KIT, else the
NativeCluster checkout beside the fork (../nativecluster), as build.sh's
third argument names it.
"""

from __future__ import annotations

import contextlib
import itertools
import json
import os
import queue
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Optional

from .fakehost import PERSON, FakeHost, Front, TcpFront

FORK = Path(__file__).resolve().parents[3]
PACKAGE_FILES = ("nc-app.json", "hermes", "nc_main.py", "nc_cli.py", "chat.html", "nc-bridge.js", "icon.png")
BOOT_SECONDS = float(os.environ.get("NC_E2E_BOOT_SECONDS", "120"))


def kit_dir() -> Path:
    """NativeCluster's Python kit this test runs with; a clear failure when
    there is none."""
    named = os.environ.get("NC_KIT")
    kit = Path(named) if named else FORK.parent / "nativecluster" / "sdk" / "python" / "nativecluster"
    if not (kit / "__init__.py").is_file() or not (kit / "transport.py").is_file():
        raise RuntimeError(f"NativeCluster's Python kit is not at {kit}: set NC_KIT to its sdk/python/nativecluster")
    text = (kit / "_host.py").read_text(encoding="utf-8")
    if "HAND_PATH" not in text:
        raise RuntimeError(f"the kit at {kit} is older than Hermes 0.22.8 needs (no hand-over): set NC_KIT to a newer one")
    return kit


def stage_package(root: Path, kit: Path) -> Path:
    """The package folder, as build.sh lays it out: the launcher, bridge,
    pages and settings from nativecluster/, Hermes's own source as src/, the
    kit as vendor/nativecluster, and a desktop page (the built interface when
    apps/desktop/dist has one)."""
    pkg = root / "pkg"
    pkg.mkdir()
    here = FORK / "nativecluster"
    for name in PACKAGE_FILES:
        (pkg / name).symlink_to(here / name)
    (pkg / "managed").symlink_to(here / "managed")
    (pkg / "bin").symlink_to(here / "bin")
    _stage_python(pkg / "python")
    (pkg / "src").symlink_to(FORK)
    (pkg / "vendor").mkdir()
    (pkg / "vendor" / "nativecluster").symlink_to(kit)
    dist = FORK / "apps" / "desktop" / "dist"
    if (dist / "index.html").is_file():
        (pkg / "desktop").symlink_to(dist)
    else:
        (pkg / "desktop").mkdir()
        (pkg / "desktop" / "index.html").write_text("<!doctype html><html><head></head><body></body></html>\n",
                                                   encoding="utf-8")
    return pkg


def _stage_python(python: Path) -> None:
    """The package's own Python, as build.sh copies it: bin/python3 and its libraries, no other
    program (build.sh installs Hermes's dependencies, never Hermes's own console scripts). It is
    this test's Python; a virtual environment's needs its pyvenv.cfg beside it to find its packages."""
    (python / "bin").mkdir(parents=True)
    (python / "bin" / "python3").symlink_to(Path(sys.executable))
    cfg = Path(sys.prefix) / "pyvenv.cfg"
    if cfg.is_file():
        shutil.copy(cfg, python / "pyvenv.cfg")
        (python / "lib").symlink_to(Path(sys.prefix) / "lib")
    else:
        shutil.rmtree(python)
        python.symlink_to(Path(sys.prefix))


class RPCError(Exception):
    def __init__(self, error: Any) -> None:
        super().__init__(json.dumps(error))
        self.error = error


class Window:
    """The chat's socket, as Hermes's desktop interface holds it: JSON-RPC
    requests out, their answers and the gateway's events in."""

    _ids = itertools.count(1)

    def __init__(self, app: Hermes, path: str = "/api/ws?native_dial=e2e&ticket=nativecluster") -> None:
        from websockets.sync.client import unix_connect

        self.app = app
        self.events: queue.Queue[dict] = queue.Queue()
        self._answers: dict[Any, queue.Queue[dict]] = {}
        self._lock = threading.Lock()
        self.ws = unix_connect(app.app_socket, uri="ws://hermes.e2e" + path,
                               additional_headers=app.front.headers(), subprotocols=["hermes-gateway-v1"],
                               max_size=None, open_timeout=30)
        self.closed = threading.Event()
        threading.Thread(target=self._read, daemon=True, name="e2e-window").start()

    def _read(self) -> None:
        try:
            for raw in self.ws:
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                rid = msg.get("id") if isinstance(msg, dict) else None
                if rid is not None and ("result" in msg or "error" in msg):
                    with self._lock:
                        q = self._answers.get(rid)
                    if q is not None:
                        q.put(msg)
                        continue
                self.events.put(msg)
        except Exception:  # the socket ended
            pass
        finally:
            self.closed.set()

    def send(self, method: str, params: Optional[dict] = None) -> Any:
        """Sends one request; returns its id (answer())."""
        rid = next(self._ids)
        with self._lock:
            self._answers[rid] = queue.Queue()
        self.ws.send(json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}}))
        return rid

    def answer(self, rid: Any, timeout: float = 60.0) -> Any:
        with self._lock:
            q = self._answers[rid]
        msg = q.get(timeout=timeout)
        if "error" in msg:
            raise RPCError(msg["error"])
        return msg["result"]

    def call(self, method: str, params: Optional[dict] = None, timeout: float = 60.0) -> Any:
        return self.answer(self.send(method, params), timeout)

    def until(self, pred, timeout: float = 60.0) -> dict:
        """The first event pred accepts, waiting at most timeout seconds."""
        end = time.time() + timeout
        while True:
            left = end - time.time()
            if left <= 0:
                raise TimeoutError(f"no such event in {timeout:.0f} s")
            msg = self.events.get(timeout=left)
            if pred(msg):
                return msg

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self.ws.close()


class Hermes:
    """One person's Hermes, started as NativeCluster starts it."""

    def __init__(self, root: Path, *, kit: Optional[Path] = None, person: str = PERSON,
                 configure=None, env: Optional[dict[str, str]] = None) -> None:
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        # A socket's path holds about 100 bytes: the sockets live in a short folder.
        self.sockdir = Path(tempfile.mkdtemp(prefix="nce2e-", dir="/tmp"))
        self.host = FakeHost(str(self.sockdir))
        if configure is not None:
            configure(self.host)
        self.front = Front(self.host, person)
        self.person = person
        # A package build.sh made ($NC_E2E_PACKAGE: its Python, source and kit as they ship), else
        # the fork's own files laid out as build.sh lays them out.
        built = os.environ.get("NC_E2E_PACKAGE")
        self.pkg = Path(built) if built else stage_package(root, kit or kit_dir())
        self.data = root / "data"
        self.home = root / "home"
        self.home.mkdir()
        self.app_socket = str(self.sockdir / "app.sock")
        self.control = str(self.sockdir / "ctl.sock")
        (self.sockdir / "s").mkdir()
        self.log = root / "app.log"
        environ = {
            "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
            "HOME": str(self.home),
            "TMPDIR": str(root),
            "LANG": "en_US.UTF-8",
            "LB_APP_SOCKET": self.app_socket,
            "LB_HOST_SOCKET": self.host.path,
            "LB_SECRETS_STDIN": "1",
            "NC_APP_DATA": str(self.data),
            "NC_APP_SOCKETS": str(self.sockdir / "s"),
            "NC_APP_PERSON": person,
            "NC_E2E_CONTROL": self.control,
        }
        environ.update(env or {})
        self.env = environ
        self.proc: Optional[subprocess.Popen] = None
        self.tcp_front: Optional[TcpFront] = None
        self.node_windows: list[NodeWindow] = []

    def start(self) -> Hermes:
        self.data.mkdir(exist_ok=True)
        with open(self.log, "ab") as log:
            self.proc = subprocess.Popen(
                [str(self.pkg / "python" / "bin" / "python3"), "-I", "-B",
                 str(Path(__file__).with_name("app_under_test.py")), str(self.pkg)],
                cwd=str(self.data), env=self.env, stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT)
        assert self.proc.stdin is not None
        self.proc.stdin.write(self.host.secrets_json())
        self.proc.stdin.flush()
        self._wait_ready()
        return self

    def _wait_ready(self) -> None:
        end = time.time() + BOOT_SECONDS
        while time.time() < end:
            if self.proc is not None and self.proc.poll() is not None:
                raise RuntimeError(f"Hermes exited ({self.proc.returncode}) as it started:\n{self.tail()}")
            try:
                r = self.http("GET", "/api/status", timeout=5)
                if r.status_code < 500:
                    return
            except Exception:  # not answering yet
                pass
            time.sleep(0.25)
        raise TimeoutError(f"Hermes did not answer in {BOOT_SECONDS:.0f} s:\n{self.tail()}")

    def tail(self, n: int = 60) -> str:
        try:
            return "\n".join(self.log.read_text(encoding="utf-8", errors="replace").splitlines()[-n:])
        except OSError:
            return ""

    def hermes_log(self, name: str = "agent.log") -> str:
        try:
            return (self.data / "hermes" / "logs" / name).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    def http(self, method: str, path: str, *, json_body: Any = None, timeout: float = 30.0, person: Optional[str] = None):
        import httpx

        transport = httpx.HTTPTransport(uds=self.app_socket)
        with httpx.Client(transport=transport, base_url="http://hermes.e2e", timeout=timeout) as c:
            return c.request(method, path, json=json_body, headers=self.front.headers(person))

    def window(self) -> Window:
        return Window(self)

    def browser_window(self, ack_ms: int = 0) -> NodeWindow:
        """The window as Hermes's interface holds it: nc-bridge.js in a page
        served from the front, with the page's WebSocket and fetch."""
        if self.tcp_front is None:
            self.tcp_front = TcpFront(self.front, self.app_socket)
        w = NodeWindow(self.tcp_front.origin, ack_ms)
        self.node_windows.append(w)
        return w

    def ctl(self, op: str, **kw: Any) -> dict:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(60)
        s.connect(self.control)
        with s:
            s.sendall(json.dumps(dict(kw, op=op)).encode() + b"\n")
            out = s.makefile("r", encoding="utf-8").readline()
        res = json.loads(out)
        if res.get("error"):
            raise RuntimeError(res["error"])
        return res

    def terminal(self, command: str) -> dict:
        """command, run in the agent's own terminal (its terminal tool) in Files: output, exit_code."""
        return self.ctl("terminal", command=command)["result"]

    def restart(self) -> Hermes:
        """Hermes stopped and started again, as NativeCluster does (its data kept, the host the same)."""
        for w in self.node_windows:
            w.quit()
        self.node_windows = []
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(timeout=60)
        for path in (self.app_socket, self.control):
            with contextlib.suppress(OSError):
                os.remove(path)
        return self.start()

    def stop(self) -> None:
        for w in self.node_windows:
            w.quit()
        if self.tcp_front is not None:
            self.tcp_front.close()
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=10)
        self.host.close()
        shutil.rmtree(self.sockdir, ignore_errors=True)


def new_chat(window: Window, cwd: str) -> str:
    """A new chat, as the desktop interface opens one (its canonical create,
    source gui), subscribed on this socket; its session id."""
    import uuid

    created = window.call("session.create", {"request_id": uuid.uuid4().hex, "source": "gui", "cwd": cwd})
    sid = created.get("stored_session_id") or created.get("session_id")
    with contextlib.suppress(RPCError):
        window.call("session.resume", {"session_id": sid})
    return sid


def submit(window: Window, sid: str, text: str) -> dict:
    import uuid

    return window.call("prompt.submit", {"session_id": sid, "text": text, "submission_id": uuid.uuid4().hex})


def turn_ended(sid: str):
    """An event saying sid's turn ended (its message.complete)."""
    def pred(msg: dict) -> bool:
        params = msg.get("params") if isinstance(msg, dict) else None
        if not isinstance(params, dict):
            return False
        kind = params.get("type") or msg.get("method")
        return kind == "message.complete" and params.get("session_id") in (sid, None)
    return pred


def lanes_of(waits: list[dict]) -> list[str]:
    return [w["lane"] for w in waits]


class NodeWindow:
    """window.js in node: the real bridge, driven one command at a time."""

    def __init__(self, origin: str, ack_ms: int = 0) -> None:
        node = shutil.which("node")
        env = dict(os.environ, NC_SUBMIT_ACK_MS=str(ack_ms)) if ack_ms else None
        if not node:
            raise RuntimeError("node runs the window's bridge in these tests")
        self.proc = subprocess.Popen(
            [node, str(Path(__file__).with_name("window.js")), str(FORK / "nativecluster" / "nc-bridge.js"), origin],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1, env=env)
        self._lines: queue.Queue[str] = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            self._lines.put(line)
        self._lines.put("")

    def do(self, op: str, timeout: float = 120.0, **kw: Any) -> dict:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(dict(kw, op=op)) + "\n")
        self.proc.stdin.flush()
        line = self._lines.get(timeout=timeout)
        if not line:
            err = self.proc.stderr.read() if self.proc.stderr else ""
            raise RuntimeError(f"the window ended: {err[-2000:]}")
        out = json.loads(line)
        if "error" in out and isinstance(out["error"], str):
            raise RuntimeError(f"the window: {out['error']}")
        return out

    def call(self, method: str, params: Optional[dict] = None, timeout_ms: int = 60000) -> Any:
        out = self.do("call", method=method, params=params or {}, timeout_ms=timeout_ms,
                      timeout=timeout_ms / 1000 + 30)
        if out.get("timeout"):
            raise TimeoutError(f"no answer to {method}")
        if "error" in out:
            raise RPCError(out["error"])
        return out["result"]

    def new_chat(self, cwd: str) -> str:
        import uuid

        created = self.call("session.create", {"request_id": uuid.uuid4().hex, "source": "gui", "cwd": cwd})
        sid = created.get("stored_session_id") or created.get("session_id")
        with contextlib.suppress(RPCError):
            self.call("session.resume", {"session_id": sid})
        return sid

    def submit(self, sid: str, text: str) -> dict:
        import uuid

        return self.call("prompt.submit", {"session_id": sid, "text": text, "submission_id": uuid.uuid4().hex})

    def reply(self, sid: str, timeout_ms: int = 120000) -> dict:
        out = self.do("wait_event", type="message.complete", session_id=sid, timeout_ms=timeout_ms,
                      timeout=timeout_ms / 1000 + 30)
        if out.get("timeout"):
            raise TimeoutError(f"no reply in {sid}")
        return out["event"]

    def quit(self) -> None:
        if self.proc.poll() is None:
            with contextlib.suppress(Exception):
                assert self.proc.stdin is not None
                self.proc.stdin.close()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
