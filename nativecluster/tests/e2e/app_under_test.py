"""Runs the packaged entry (nc_main.py) as the host starts it, with one thing
more for the test: a control socket that asks the running process what only
it knows, or has it do now what it does on a timer (the reaper's sweep).

    python -I -B app_under_test.py <package folder>

The control socket is $NC_E2E_CONTROL; each connection sends one JSON line
({"op": ...}) and gets one back.
"""

import json
import os
import runpy
import socket
import sys
import threading


def _reap(_cmd):
    # The idle reaper's sweep, as its timer runs it every five minutes
    # (tui_gateway/server.py _start_idle_reaper).
    from tui_gateway import server

    server._reap_idle_sessions()
    return {"ok": True}


def _leases(_cmd):
    # The active-session registry of this person's Hermes home.
    from hermes_cli.active_sessions import _state_path

    path = _state_path()
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        raw = []
    entries = raw.get("entries", raw) if isinstance(raw, dict) else raw
    return {"leases": [{"session_id": e.get("session_id"), "pid": e.get("pid"), "surface": e.get("surface")}
                       for e in entries if isinstance(e, dict)]}


def _environ(cmd):
    return {"value": os.environ.get(str(cmd.get("name") or ""))}


def _terminal(cmd):
    # A command in the agent's own terminal (the terminal tool, as the model calls it), in Files.
    from tools.terminal_tool import terminal_tool

    return {"result": json.loads(terminal_tool(command=str(cmd["command"]), task_id="e2e", force=True,
                                               workdir=os.environ.get("TERMINAL_CWD") or None))}


def _cron_tool(cmd):
    # The agent's own cronjob_manage tool, in Hermes's process, as the model calls it.
    from tools.cronjob_tools import cronjob

    return {"result": json.loads(cronjob(action="create", schedule=str(cmd["schedule"]), prompt=str(cmd["prompt"])))}


OPS = {"terminal": _terminal, "cron_tool": _cron_tool, "reap": _reap, "leases": _leases, "environ": _environ, "ping": lambda _cmd: {"ok": True}}


def _serve(path):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.bind(path)
    s.listen(8)
    while True:
        conn, _ = s.accept()
        with conn:
            line = conn.makefile("r", encoding="utf-8").readline()
            try:
                cmd = json.loads(line)
                out = OPS[cmd["op"]](cmd)
            except Exception as e:  # the test reads the error
                out = {"error": f"{type(e).__name__}: {e}"}
            conn.sendall(json.dumps(out).encode("utf-8") + b"\n")


def main():
    pkg = sys.argv[1]
    threading.Thread(target=_serve, args=(os.environ["NC_E2E_CONTROL"],), daemon=True, name="e2e-control").start()
    entry = os.path.join(pkg, "nc_main.py")
    sys.argv = [entry]
    runpy.run_path(entry, run_name="__main__")


if __name__ == "__main__":
    main()
