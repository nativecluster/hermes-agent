"""Hermes is made for each person on NativeCluster (nc-app.json's
per_person): the host runs one process for each person who uses it, in that
person's own data folder, and this process answers its person alone.

    python -m pytest nativecluster/tests   (from the fork's root)
"""

import asyncio
import json
import os
import re
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

ANN, BEA = "p_" + "a1" * 16, "p_" + "b2" * 16


def _nc_main(monkeypatch):
    """nc_main with a stand-in for NativeCluster's kit, which the package
    carries (vendor/) and the fork does not."""
    kit = types.ModuleType("nativecluster")
    kit.otherwise_acting_for = lambda *a, **k: None
    kit.person_of = lambda scope: scope.get("nc_person", "")
    monkeypatch.setitem(sys.modules, "nativecluster", kit)
    monkeypatch.syspath_prepend(str(ROOT / "nativecluster"))
    sys.modules.pop("nc_main", None)
    import nc_main

    return nc_main


def test_the_manifest_makes_hermes_each_persons_own():
    m = json.loads((ROOT / "nativecluster" / "nc-app.json").read_text())
    assert m["per_person"] is True
    assert [int(x) for x in m["min_host"].split(".")] >= [0, 3, 7]


def test_this_process_answers_its_own_person_alone(monkeypatch):
    nc_main = _nc_main(monkeypatch)
    reached = []

    async def app(scope, receive, send):
        reached.append(scope.get("nc_person"))
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    front = nc_main.Front(app, "token", ANN, "<html></html>")

    def ask(person):
        sent = []

        async def send(m):
            sent.append(m)

        async def receive():
            return {"type": "http.request", "body": b""}

        scope = {"type": "http", "path": "/api/status", "method": "GET", "headers": [(b"host", b"x")], "nc_person": person}
        asyncio.run(front(scope, receive, send))
        return sent[0]["status"]

    assert ask(ANN) == 200
    assert ask(BEA) == 403 and ask("") == 403
    assert reached == [ANN]
    # A process the host named no person for answers no one.
    nobody = nc_main.Front(app, "token", "", "<html></html>")
    sent = []

    async def send(m):
        sent.append(m)

    asyncio.run(nobody({"type": "http", "path": "/", "method": "GET", "headers": [], "nc_person": ""}, None, send))
    assert sent[0]["status"] == 403


def test_each_persons_messaging_schedule_has_an_id_of_its_own(monkeypatch):
    nc_main = _nc_main(monkeypatch)
    a, b = nc_main.messaging_id(ANN), nc_main.messaging_id(BEA)
    assert a != b and a == nc_main.messaging_id(ANN)
    # NativeCluster's table takes a row of an app's as <trigger>:<lowercase hex>.
    for rid in (a, b):
        trigger, key = rid.split(":", 1)
        assert trigger == "messaging" and re.fullmatch(r"[0-9a-f]{1,64}", key), rid


def _tree(folder):
    return {str(p.relative_to(folder)): (p.read_bytes() if p.is_file() else None) for p in folder.rglob("*")}


def test_each_person_works_in_a_files_folder_of_their_own_and_keeps_everything_else(monkeypatch, tmp_path):
    """Hermes works in <their folder>/Files, which the interface shows as
    "Files" in place of the host's id for them (p_<hex>); Hermes's home and
    everything an existing person has stay exactly where they are."""
    nc_main = _nc_main(monkeypatch)
    nc_main.nc.sockets_dir = lambda: ""
    nc_main.nc.models = lambda: (_ for _ in ()).throw(RuntimeError("no host here"))
    # _setup writes Hermes's whole environment: this test's own copy of it.
    monkeypatch.setattr(os, "environ", {k: v for k, v in os.environ.items() if k != "TERMINAL_CWD"})
    monkeypatch.chdir(tmp_path)
    data = tmp_path / ANN
    (data / "hermes" / "memories").mkdir(parents=True)
    (data / "hermes" / "memories" / "MEMORY.md").write_text("Ann likes short answers.")
    (data / "hermes" / "state.db").write_bytes(b"sessions")
    (data / "report.pdf").write_bytes(b"%PDF")
    before = _tree(data)

    nc_main._setup(types.SimpleNamespace(data_dir=str(data)))

    work = data / "Files"
    assert work.is_dir() and Path(os.environ["TERMINAL_CWD"]) == work
    assert Path(os.getcwd()).resolve() == work.resolve()
    assert os.environ["HERMES_HOME"] == str(data / "hermes") and os.environ["HERMES_REAL_HOME"] == str(data)
    after = _tree(data)
    # The new folder, and the config Hermes's start writes each time; nothing else moved or changed.
    assert set(after) - set(before) == {"Files", "hermes/config.yaml"}
    assert {k: v for k, v in after.items() if k in before} == before

    # The next start keeps what the person put there.
    (work / "notes.txt").write_text("mine")
    assert nc_main._work_folder(str(data)) == str(work)
    assert (work / "notes.txt").read_text() == "mine"


def test_the_setup_suggests_no_name_from_the_macs_account(monkeypatch):
    # The Mac's account may be another person's (its owner's), so Hermes's
    # name card asks instead (Pablo, 2026-10-27: "Let's remove the Hermes
    # name suggestion").
    from agent import onboarding_facts
    from hermes_platform.host import summary

    monkeypatch.setattr(summary, "summary", lambda: {"full_name": "Pablo Eder"})
    monkeypatch.delenv("NC_HERMES", raising=False)
    assert onboarding_facts.suggested_name() == "Pablo Eder", "Hermes's own app keeps its suggestion"
    monkeypatch.setenv("NC_HERMES", "1")
    assert onboarding_facts.suggested_name() is None
