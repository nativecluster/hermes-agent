"""On a computer with a main, Hermes's jobs live and run on the main (Pablo,
2026-11-04: "I may close my laptop, so it is critical that only the mac
studio is assumed to be always online, and the job still needs to happen";
NativeCluster's docs/plans/jobs-on-the-main.md, first version): each job is
handed whole to the person's Hermes on the main, which keeps it and arms it
on the main's clock; the laptop arms none, and shows where each job is and
the main's last run and answer.

Two Hermes homes here, a laptop's and a main's, each with its own job store
and its own NativeCluster clock; the laptop's kit hands over to the main's
answer_hand, as NativeCluster's host would.

    python -m pytest nativecluster/tests   (from the fork's root)
"""

import contextlib
import os
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

PERSON = "p_" + "c3" * 16


class Away(Exception):
    pass


class NoMain(Exception):
    pass


class _Clock:
    """One computer's NativeCluster table, for one person."""

    def __init__(self):
        self.rows = {}

    def put_schedule(self, person, sched):
        assert person == PERSON
        self.rows[sched["id"]] = sched["spec"]

    def schedules(self, person):
        return [{"ID": rid, "Spec": spec} for rid, spec in self.rows.items()]

    def remove_schedule(self, rid):
        if rid not in self.rows:
            raise RuntimeError("404 no such schedule")
        self.rows.pop(rid)


class _LaptopHost(_Clock):
    """The laptop's host: its own clock, and the hand-over to its main."""

    def __init__(self, world):
        super().__init__()
        self.world = world
        self.handed = []

    def hand_to_main(self, payload):
        if self.world.no_main:
            raise NoMain("409 no_main")
        if self.world.away:
            raise Away("503 away")
        self.handed.append(payload)
        return self.world.main_answers(payload)


class _MainHost(_Clock):
    def hand_to_main(self, payload):
        raise NoMain("409 no_main: this computer is the main")


class _World:
    def __init__(self, tmp, monkeypatch):
        from cron import jobs as jobs_mod
        from plugins.cron_providers import nativecluster as mod

        self.mod, self.jobs = mod, jobs_mod
        self.laptop_home, self.main_home = tmp / "laptop", tmp / "main"
        for h in (self.laptop_home, self.main_home):
            (h / "cron").mkdir(parents=True)
        self.away = self.no_main = False
        self.laptop_host, self.main_host = _LaptopHost(self), _MainHost()
        self.laptop, self.main = mod.NativeClusterCronScheduler(), mod.NativeClusterCronScheduler()
        self._host_now = self.laptop_host
        kit = types.ModuleType("nativecluster")
        kit.host = lambda: self._host_now
        kit.cron = lambda expr: {"cron": expr}
        kit.every = lambda seconds: {"every": int(seconds)}
        kit.at = lambda when: {"at": int(when)}
        kit.schedule = lambda id, trigger, spec, enabled=True: {"id": id, "trigger": trigger, "spec": spec}
        kit.Away, kit.NoMain = Away, NoMain
        monkeypatch.setitem(sys.modules, "nativecluster", kit)
        self.kit = kit
        monkeypatch.setenv("NC_APP_PERSON", PERSON)
        monkeypatch.setenv("HERMES_HOME", str(self.laptop_home))
        import hermes_time

        monkeypatch.setattr(hermes_time, "get_timezone", lambda: None)
        monkeypatch.setattr(mod, "_record_path",
                            lambda: str(jobs_mod._current_cron_store().jobs_file.parent / "nativecluster.json"))
        # Whichever computer's store is in scope, its own provider answers.
        import cron.scheduler_provider as sp

        monkeypatch.setattr(sp, "resolve_cron_scheduler", lambda: self.provider_now())

    def provider_now(self):
        return self.main if self._host_now is self.main_host else self.laptop

    @contextlib.contextmanager
    def on(self, which):
        host, home = (self.main_host, self.main_home) if which == "main" else (self.laptop_host, self.laptop_home)
        before = self._host_now
        self._host_now = host
        try:
            with self.jobs.use_cron_store(home):
                yield
        finally:
            self._host_now = before

    def main_answers(self, payload):
        with self.on("main"):
            return self.mod.answer_hand(payload, jobs_changed=self.main.on_jobs_changed)

    def make(self, **kw):
        """A job made in Hermes on the laptop, as its cron tool makes one."""
        from cron.scheduler import create_job_with_scheduler_registration

        with self.on("laptop"):
            return create_job_with_scheduler_registration(**kw)

    def laptop_jobs(self):
        with self.on("laptop"):
            return {j["id"]: j for j in self.jobs.load_jobs()}

    def main_jobs(self):
        with self.on("main"):
            return {j["id"]: j for j in self.jobs.load_jobs()}

    def reconcile_laptop(self):
        with self.on("laptop"):
            self.laptop.reconcile()


@pytest.fixture
def world(tmp_path, monkeypatch):
    return _World(tmp_path, monkeypatch)


def test_a_job_made_on_a_laptop_is_kept_and_armed_on_the_main_not_the_laptop(world):
    job = world.make(prompt="Summarize the news", schedule="0 9 * * *", name="Morning news")
    jid = job["id"]
    # The main keeps the whole job, by the id it was made with, its answer
    # kept in Hermes, and arms it on its own clock.
    kept = world.main_jobs()[jid]
    assert kept["prompt"] == "Summarize the news" and kept["name"] == "Morning news"
    assert kept["schedule"]["expr"] == "0 9 * * *" and kept["deliver"] == "local"
    assert world.main_host.rows == {"job:" + jid: {"cron": "0 9 * * *"}}
    # The laptop arms nothing, and says where the job is.
    assert world.laptop_host.rows == {}
    here = world.laptop_jobs()[jid]
    assert here["nc_place"] == "main" and here["nc_place_words"] == "On the office's main computer"
    assert "runs on the office's main computer" in job["nc_note"]


def test_a_job_handed_over_never_runs_on_the_laptop(world):
    job = world.make(prompt="p", schedule="0 9 * * *")
    with world.on("laptop"):
        assert world.laptop.claim_fire(job["id"]) is None
        assert world.laptop.runs_elsewhere(world.jobs.get_job(job["id"])) is True
        # A late wake here starts nothing; run now runs it on the main.
        assert world.laptop.fire_due(job["id"]) is False
        assert world.laptop.fire_due(job["id"], manual=True) is True
    assert world.laptop_host.handed[-1] == {"op": "run", "id": job["id"]}


def test_editing_pausing_and_deleting_on_the_laptop_reach_the_main(world):
    job = world.make(prompt="first", schedule="0 9 * * *")
    jid = job["id"]
    with world.on("laptop"):
        world.jobs.update_job(jid, {"prompt": "second", "schedule": "30 7 * * 1-5"})
        world.laptop.on_jobs_changed()
    kept = world.main_jobs()[jid]
    assert kept["prompt"] == "second" and kept["schedule"]["expr"] == "30 7 * * 1-5"
    assert world.main_host.rows == {"job:" + jid: {"cron": "30 7 * * 1-5"}}
    with world.on("laptop"):
        world.jobs.pause_job(jid)
        world.laptop.on_jobs_changed()
    assert world.main_jobs()[jid]["state"] == "paused" and world.main_host.rows == {}
    with world.on("laptop"):
        world.jobs.resume_job(jid)
        world.laptop.on_jobs_changed()
    assert world.main_jobs()[jid]["state"] == "scheduled" and "job:" + jid in world.main_host.rows
    with world.on("laptop"):
        world.jobs.remove_job(jid)
        world.laptop.on_jobs_changed()
    assert jid not in world.main_jobs() and world.main_host.rows == {}


def test_a_job_made_away_waits_and_is_handed_over_when_the_main_answers(world):
    world.away = True
    job = world.make(prompt="p", schedule="0 9 * * *")
    jid = job["id"]
    here = world.laptop_jobs()[jid]
    assert here["nc_place"] == "waiting" and here["nc_place_words"] == "Waiting for the office's main computer"
    assert here["next_run_at"] is None  # never due here
    assert "when this computer is back in reach" in job["nc_note"]
    # Not on the laptop's clock as a job, and never run here; a hand-over
    # schedule wakes Hermes to try again.
    assert world.laptop_host.rows == {world.mod.HANDOVER_ROW: {"every": world.mod.HANDOVER_EVERY}}
    with world.on("laptop"):
        assert world.laptop.claim_fire(jid) is None
    assert world.main_jobs() == {}
    world.away = False
    world.reconcile_laptop()
    assert jid in world.main_jobs()
    assert world.laptop_jobs()[jid]["nc_place"] == "main"
    assert world.laptop_host.rows == {}  # nothing waits: the hand-over schedule is gone


def test_a_computer_with_no_main_keeps_its_jobs_as_today(world):
    world.no_main = True
    job = world.make(prompt="p", schedule="0 9 * * *")
    assert world.laptop_host.rows == {"job:" + job["id"]: {"cron": "0 9 * * *"}}
    assert "nc_place" not in world.laptop_jobs()[job["id"]]
    assert world.main_jobs() == {}


def test_a_kit_without_the_hand_over_keeps_todays_way(world):
    del world.laptop_host.__class__.hand_to_main
    try:
        job = world.make(prompt="p", schedule="0 9 * * *")
        assert world.laptop_host.rows == {"job:" + job["id"]: {"cron": "0 9 * * *"}}
        assert world.main_jobs() == {}
    finally:
        _LaptopHost.hand_to_main = _hand_to_main


_hand_to_main = _LaptopHost.hand_to_main


def test_a_new_job_needing_this_computer_is_refused_in_words(world):
    with pytest.raises(ValueError, match="uses a script or a folder on this computer"):
        world.make(prompt="p", schedule="0 9 * * *", workdir=str(world.laptop_home))
    assert world.laptop_jobs() == {} and world.main_jobs() == {}
    # With no main, it is made as today.
    world.no_main = True
    world.laptop._no_main_until = 0
    job = world.make(prompt="p", schedule="0 9 * * *", workdir=str(world.laptop_home))
    assert job["workdir"]


def test_a_job_asking_for_telegram_is_told_its_answers_stay_in_hermes(world):
    job = world.make(prompt="p", schedule="0 9 * * *", deliver="telegram")
    assert "its answers are kept in Hermes" in job["nc_note"] and "telegram" in job["nc_note"]
    assert world.main_jobs()[job["id"]]["deliver"] == "local"


def test_the_mains_last_run_and_answer_show_on_the_laptop(world):
    job = world.make(prompt="p", schedule="0 9 * * *")
    jid = job["id"]
    with world.on("main"):
        world.jobs.save_job_output(jid, "Three headlines: ...")
        world.jobs.update_job(jid, {"last_run_at": "2026-11-05T09:00:05-07:00", "last_status": "ok"})
    world.reconcile_laptop()
    here = world.laptop_jobs()[jid]
    assert here["last_run_at"] == "2026-11-05T09:00:05-07:00" and here["last_status"] == "ok"
    assert here["next_run_at"] == world.main_jobs()[jid]["next_run_at"]
    with world.on("laptop"):
        outputs = sorted(world.jobs._job_output_dir(jid).glob("*.md"))
    assert len(outputs) == 1 and outputs[0].read_text() == "Three headlines: ..."
    # Copied once: another pass keeps the one answer.
    world.reconcile_laptop()
    with world.on("laptop"):
        assert len(list(world.jobs._job_output_dir(jid).glob("*.md"))) == 1


def test_jobs_armed_on_the_laptop_before_are_handed_over_once_and_disarmed_there(world):
    world.no_main = True
    old = world.make(prompt="old", schedule="0 9 * * *")
    assert "job:" + old["id"] in world.laptop_host.rows
    # The laptop joins a cluster (or its NativeCluster gains the hand-over).
    world.no_main = False
    world.laptop._no_main_until = 0
    world.reconcile_laptop()
    assert world.laptop_host.rows == {}
    assert old["id"] in world.main_jobs() and world.main_host.rows == {"job:" + old["id"]: {"cron": "0 9 * * *"}}
    puts = [p for p in world.laptop_host.handed if p["op"] == "put"]
    world.reconcile_laptop()
    assert [p for p in world.laptop_host.handed if p["op"] == "put"] == puts  # once


def test_a_job_from_before_that_needs_this_computer_keeps_running_here(world):
    world.no_main = True
    old = world.make(prompt="old", schedule="0 9 * * *", workdir=str(world.laptop_home))
    world.no_main = False
    world.laptop._no_main_until = 0
    world.reconcile_laptop()
    assert world.laptop_host.rows == {"job:" + old["id"]: {"cron": "0 9 * * *"}}
    assert world.main_jobs() == {}
    assert world.laptop_jobs()[old["id"]]["nc_place"] == "here"


def test_the_main_never_takes_a_script_or_a_folder(world):
    with world.on("main"):
        out = world.mod.answer_hand({"op": "put", "job": {
            "id": "abc123", "prompt": "p", "schedule": "0 9 * * *", "script": "/tmp/x.sh"}})
        assert out["ok"] is False and "never carries a script" in out["error"]
        out = world.mod.answer_hand({"op": "put", "job": {"id": "../x", "prompt": "p", "schedule": "0 9 * * *"}})
        assert out["ok"] is False
        assert world.mod.answer_hand({"op": "nope"})["ok"] is False
    assert world.main_jobs() == {}


def test_the_mains_list_caps_each_answer(world):
    job = world.make(prompt="p", schedule="0 9 * * *")
    with world.on("main"):
        world.jobs.save_job_output(job["id"], "x" * (world.mod.OUTPUT_CAP * 3))
        out = world.mod.answer_hand({"op": "list"})
    (view,) = out["jobs"]
    assert len(view["output"]) < world.mod.OUTPUT_CAP + 20 and view["output_at"]


def test_the_mains_list_stays_inside_the_hand_overs_size(world, monkeypatch):
    monkeypatch.setattr(world.mod, "LIST_BYTES", 6000)
    made = [world.make(prompt="p%d" % i, schedule="0 9 * * *") for i in range(4)]
    with world.on("main"):
        for job in made:
            world.jobs.save_job_output(job["id"], "y" * 3000)
        views = world.mod.answer_hand({"op": "list"})["jobs"]
        bare = world.mod.answer_hand({"op": "list", "outputs": False})["jobs"]
    assert len(views) == 4 and sum(1 for v in views if "output" in v) < 4
    assert all("output" not in v for v in bare)


def _nc_main(monkeypatch, answered):
    """nc_main with a stand-in for NativeCluster's kit, as its other tests."""
    import asyncio  # noqa: F401

    kit = types.ModuleType("nativecluster")
    kit.otherwise_acting_for = lambda *a, **k: None
    kit.person_of = lambda scope: getattr(scope.get("nc_ticket"), "person", "")
    kit.ticket_of = lambda scope: scope.get("nc_ticket")
    monkeypatch.setitem(sys.modules, "nativecluster", kit)
    monkeypatch.syspath_prepend(str(ROOT / "nativecluster"))
    sys.modules.pop("nc_main", None)
    import nc_main

    monkeypatch.setattr(nc_main, "answer_hand", lambda person, payload: answered.append((person, payload)) or {"ok": True})
    return nc_main


def test_only_the_host_or_this_person_hands_a_job_to_this_hermes(monkeypatch):
    import asyncio
    import json as _json

    answered = []
    nc_main = _nc_main(monkeypatch, answered)

    async def app(scope, receive, send):
        raise AssertionError("a hand-over never reaches Hermes's own server")

    front = nc_main.Front(app, "token", PERSON, "<html></html>")

    def hand(ticket, body):
        sent, chunks = [], [body]

        async def send(m):
            sent.append(m)

        async def receive():
            return {"type": "http.request", "body": chunks.pop(0) if chunks else b"", "more_body": False}

        scope = {"type": "http", "path": "/nc/v1/hand", "method": "POST", "headers": [], "nc_ticket": ticket}
        asyncio.run(front(scope, receive, send))
        return sent[0]["status"], (_json.loads(sent[1]["body"]) if sent[0]["status"] != 403 else None)

    host = types.SimpleNamespace(host=True, person="")
    mine = types.SimpleNamespace(host=False, person=PERSON)
    other = types.SimpleNamespace(host=False, person="p_" + "d4" * 16)
    assert hand(host, b'{"op":"list"}') == (200, {"ok": True})
    assert hand(mine, b'{"op":"list"}') == (200, {"ok": True})
    assert hand(other, b'{"op":"list"}')[0] == 403 and hand(None, b"{}")[0] == 403
    assert hand(host, b"x" * (nc_main.HAND_MAX + 1))[0] == 413
    assert hand(host, b"not json")[0] == 400
    assert answered == [(PERSON, {"op": "list"}), (PERSON, {"op": "list"})]

def test_a_cluster_without_hermes_on_its_main_keeps_the_jobs_here(world):
    """The main answers 503 app_not_here when its cluster has no Hermes: the
    laptop runs its jobs itself, as with no main, never "Waiting" for ever."""
    class NotHere(Exception):
        pass

    def refuse(payload):
        raise NotHere("NativeCluster's host: POST /host/v1/main/hand: 503 " + '{"code":"app_not_here","words":"This app is not on the main computer."}')

    world.laptop_host.hand_to_main = refuse
    job = world.make(prompt="p", schedule="0 9 * * *")
    assert world.laptop_host.rows == {"job:" + job["id"]: {"cron": "0 9 * * *"}}
    assert world.laptop_jobs()[job["id"]].get("nc_place") in (None, "here")
    assert world.main_jobs() == {}


def test_the_hand_over_retry_schedule_has_an_id_the_host_takes():
    """NativeCluster's table takes a schedule's id only as its trigger, a
    colon and a key of lowercase hex or digits (host/triggers table.go);
    "job:handover" was refused with 400, so a waiting job's retry never
    armed (found live 2026-11-04). The id is no job's, and nc_main wakes on
    it as the hand-over, not as a job."""
    import re

    from plugins.cron_providers import nativecluster as mod

    trigger, key = mod.HANDOVER_ROW.split(":", 1)
    assert trigger == mod.TRIGGER and re.fullmatch(r"[0-9a-f-]{1,64}", key)
    assert not mod._JOB_ID.fullmatch(key) or len(key) != 12
    src = open(os.path.join(os.path.dirname(__file__), "..", "nc_main.py"), encoding="utf-8").read()
    assert 'HANDOVER_ROW = "%s"' % mod.HANDOVER_ROW in src
    wake = src[src.index("def on_wake("):]
    assert wake.index("HANDOVER_ROW") < wake.index("JOB.fullmatch")


def test_the_job_modules_load_before_the_socket_answers():
    """A hand-over that starts Hermes on the main is answered on a worker
    thread while the gateway starts: cron must be imported before the
    socket answers, or the two imports deadlock (_DeadlockError, found live
    2026-11-04)."""
    import ast

    src = open(os.path.join(os.path.dirname(__file__), "..", "nc_main.py"), encoding="utf-8").read()
    main = next(n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == "main")
    calls = [n.func.id for n in ast.walk(main) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)]
    assert "_preload_jobs" in calls and calls.index("_preload_jobs") < calls.index("_serve")
    pre = next(n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == "_preload_jobs")
    names = {a.name for n in ast.walk(pre) if isinstance(n, ast.Import) for a in n.names}
    assert {"cron.jobs", "cron.scheduler_provider", "plugins.cron_providers.nativecluster"} <= names
