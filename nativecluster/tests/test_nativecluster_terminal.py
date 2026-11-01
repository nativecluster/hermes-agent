"""Hermes's terminal panel on NativeCluster: each terminal is a shell in a
terminal of the process's own, over the page's socket (nc_main.py's
/nc/terminal, nc-bridge.js's terminal), which NativeCluster's sandbox allows
only when the group let Hermes in with the terminal item (Pablo, 2026-10-27:
"I think we can allow it for this one, but we have to be cautious for each
app").

    python -m pytest nativecluster/tests   (from the fork's root)
"""

import asyncio
import json
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def _nc_main(monkeypatch):
    kit = types.ModuleType("nativecluster")
    kit.otherwise_acting_for = lambda *a, **k: None
    kit.person_of = lambda scope: ""
    monkeypatch.setitem(sys.modules, "nativecluster", kit)
    monkeypatch.syspath_prepend(str(ROOT / "nativecluster"))
    sys.modules.pop("nc_main", None)
    import nc_main

    return nc_main


def test_the_manifest_asks_for_a_terminal_from_a_host_that_has_them():
    m = json.loads((ROOT / "nativecluster" / "nc-app.json").read_text())
    assert any(p["id"] == "terminal" for p in m["permissions"])
    assert [int(x) for x in m["min_host"].split(".")] >= [0, 4, 0]


def test_a_terminal_runs_a_shell_in_the_persons_folder(monkeypatch, tmp_path):
    nc_main = _nc_main(monkeypatch)
    monkeypatch.setenv("TERMINAL_CWD", str(tmp_path))
    monkeypatch.setenv("SHELL", "/bin/sh")
    monkeypatch.setenv("HERMES_DASHBOARD_SESSION_TOKEN", "not-for-the-shell")
    sent, inbox = [], asyncio.Queue()

    async def receive():
        return await inbox.get()

    async def send(m):
        sent.append(m)
        if m.get("type") == "websocket.send":
            msg = json.loads(m["text"])
            if msg["type"] == "started":
                await inbox.put({"type": "websocket.receive", "text": json.dumps(
                    {"type": "input", "data": "pwd; echo token=${HERMES_DASHBOARD_SESSION_TOKEN:-none}; exit 3\n"})})
        if m.get("type") == "websocket.close":
            await inbox.put({"type": "websocket.disconnect"})

    async def run():
        await inbox.put({"type": "websocket.connect"})
        await asyncio.wait_for(nc_main._terminal({"query_string": b"cols=90&rows=20"}, receive, send), 20)

    asyncio.run(run())
    msgs = [json.loads(m["text"]) for m in sent if m.get("type") == "websocket.send"]
    started = msgs[0]
    assert started["type"] == "started" and started["cwd"] == str(tmp_path) and started["shell"] == "sh"
    out = "".join(m["data"] for m in msgs if m["type"] == "data")
    assert str(tmp_path.resolve()) in out or str(tmp_path) in out
    assert "token=none" in out, "the shell inherits none of this process's credentials"
    assert msgs[-1] == {"type": "exit", "code": 3, "signal": None}


def test_a_refused_terminal_says_why_in_words(monkeypatch, tmp_path):
    # Found 2026-11-01 on a 0.4.6 test host: with the terminal item not yet
    # given when Hermes started, the panel said "... only when the group
    # allows it (None)." It says so without the None, and that an OK given
    # since takes effect when Hermes starts again (its sandbox is fixed at
    # its start).
    nc_main = _nc_main(monkeypatch)
    monkeypatch.setenv("TERMINAL_CWD", str(tmp_path))
    import pty

    def refused():
        raise OSError("out of pty devices")

    monkeypatch.setattr(pty, "fork", refused)
    sent, inbox = [], asyncio.Queue()

    async def receive():
        return await inbox.get()

    async def send(m):
        sent.append(m)

    async def run():
        await inbox.put({"type": "websocket.connect"})
        await asyncio.wait_for(nc_main._terminal({"query_string": b""}, receive, send), 5)

    asyncio.run(run())
    msgs = [json.loads(m["text"]) for m in sent if m.get("type") == "websocket.send"]
    assert msgs[0]["type"] == "error" and "None" not in msgs[0]["message"]
    assert "(out of pty devices)" in msgs[0]["message"] and "starts again" in msgs[0]["message"]
    assert sent[-1] == {"type": "websocket.close", "code": 1011}
