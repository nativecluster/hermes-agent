"""Each of Hermes's recurring jobs is one row in NativeCluster's schedule
table, so Usage lists it as one line ("Every weekday at 8:00", its next and
last run): a cron as its cron, an interval as its interval, when the clock
keeps them as Hermes would; anything else a one-shot at its next run. The
rows hold numbers only.

    python -m pytest nativecluster/tests   (from the fork's root)
"""

import sys
import time
import types
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

PERSON = "p_" + "c3" * 16


class _Host:
    """NativeCluster's table for one person, as the host answers it."""

    def __init__(self, refuse_cron=False):
        self.rows = {}
        self.refuse_cron = refuse_cron

    def put_schedule(self, person, sched):
        assert person == PERSON
        if self.refuse_cron and "cron" in sched["spec"]:
            raise RuntimeError("400 the trigger's timing is not valid")
        self.rows[sched["id"]] = sched["spec"]

    def schedules(self, person):
        return [{"ID": rid, "Spec": spec} for rid, spec in self.rows.items()]

    def remove_schedule(self, rid):
        self.rows.pop(rid)


@pytest.fixture
def provider(tmp_path, monkeypatch):
    kit = types.ModuleType("nativecluster")
    host = _Host()
    kit.host = lambda: host
    kit.cron = lambda expr: {"cron": expr}
    kit.every = lambda seconds: {"every": int(seconds)}
    kit.at = lambda when: {"at": int(when)}
    kit.schedule = lambda id, trigger, spec, enabled=True: {"id": id, "trigger": trigger, "spec": spec}
    monkeypatch.setitem(sys.modules, "nativecluster", kit)
    monkeypatch.setenv("NC_APP_PERSON", PERSON)
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    jobs = {}
    import cron.jobs as jobs_mod

    monkeypatch.setattr(jobs_mod, "load_jobs", lambda: list(jobs.values()))
    monkeypatch.setattr(jobs_mod, "get_job", lambda job_id: jobs.get(job_id))
    import hermes_time

    monkeypatch.setattr(hermes_time, "get_timezone", lambda: None)
    from plugins.cron_providers import nativecluster as provider_mod

    monkeypatch.setattr(provider_mod, "_record_path", lambda: str(tmp_path / "cron" / "nativecluster.json"))
    p = provider_mod.NativeClusterCronScheduler()
    return p, host, jobs, provider_mod, monkeypatch


NEXT = "2026-10-27T08:00:00+00:00"
NEXT_UNIX = int(datetime.fromisoformat(NEXT).timestamp())


def _job(id, schedule, **kw):
    return {"id": id, "enabled": True, "schedule": schedule, "next_run_at": NEXT, **kw}


def test_each_recurring_job_is_one_row_in_numbers(provider):
    p, host, jobs, _, _ = provider
    jobs["a"] = _job("a", {"kind": "cron", "expr": "0 8 * * 1-5", "display": "every weekday at 8am"})
    jobs["b"] = _job("b", {"kind": "interval", "minutes": 30, "display": "every 30m"})
    jobs["c"] = _job("c", {"kind": "once", "run_at": NEXT, "display": "once"})
    p.reconcile()
    assert host.rows == {"job:a": {"cron": "0 8 * * 1-5"}, "job:b": {"every": 1800}, "job:c": {"at": NEXT_UNIX}}
    # No words of the job's: not its display, its prompt or its name.
    assert "weekday" not in repr(host.rows) and "8am" not in repr(host.rows)
    # Converged: another pass changes nothing.
    before = dict(host.rows)
    p.reconcile()
    assert host.rows == before


def test_a_cron_the_clock_would_read_otherwise_is_its_next_run(provider):
    p, host, jobs, _, _ = provider
    for i, expr in enumerate(["0 9 * * MON", "0 0 L * *", "*/5 * * * * *", "@daily", "0 9 ? * 1"]):
        jobs[str(i)] = _job(str(i), {"kind": "cron", "expr": expr})
    p.reconcile()
    assert all(v == {"at": NEXT_UNIX} for v in host.rows.values())
    assert len(host.rows) == 5


def test_a_cron_in_another_zone_is_its_next_run(provider):
    p, host, jobs, mod, monkeypatch = provider
    import hermes_time

    local = time.localtime().tm_gmtoff
    other = "Asia/Kolkata" if local != 19800 else "America/New_York"
    monkeypatch.setattr(hermes_time, "get_timezone", lambda: ZoneInfo(other))
    jobs["a"] = _job("a", {"kind": "cron", "expr": "0 8 * * *"})
    p.reconcile()
    assert host.rows == {"job:a": {"at": NEXT_UNIX}}
    # Hermes's own zone, the computer's: its cron.
    monkeypatch.setattr(hermes_time, "get_timezone", lambda: None)
    p.reconcile()
    assert host.rows == {"job:a": {"cron": "0 8 * * *"}}


def test_a_cron_the_table_refuses_falls_back_to_its_next_run(provider):
    p, host, jobs, _, _ = provider
    host.refuse_cron = True
    jobs["a"] = _job("a", {"kind": "cron", "expr": "0 8 * * *"})
    p.reconcile()
    assert host.rows == {"job:a": {"at": NEXT_UNIX}}


def test_a_jobs_row_goes_when_its_last_run_ends_it(provider, monkeypatch):
    p, host, jobs, mod, _ = provider
    jobs["a"] = _job("a", {"kind": "cron", "expr": "0 8 * * *"}, repeat={"times": 2, "completed": 1})
    jobs["b"] = _job("b", {"kind": "interval", "minutes": 60})
    p.reconcile()
    assert set(host.rows) == {"job:a", "job:b"}
    from cron.scheduler_provider import CronScheduler

    def ran_and_finished(self, claimed_job, **kw):
        # Hermes ends a repeat-limited job after its last run.
        jobs[claimed_job["id"]]["enabled"] = False
        return True

    monkeypatch.setattr(CronScheduler, "fire_claimed", ran_and_finished)
    assert p.fire_claimed({"id": "a"}) is True
    assert set(host.rows) == {"job:b"}


def test_a_one_shots_next_run_is_armed_after_it_runs_and_a_recurring_row_is_left(provider, monkeypatch):
    p, host, jobs, mod, _ = provider
    jobs["a"] = _job("a", {"kind": "once", "run_at": NEXT})
    jobs["b"] = _job("b", {"kind": "cron", "expr": "30 7 * * *"})
    p.reconcile()
    from cron.scheduler_provider import CronScheduler

    def ran(self, claimed_job, **kw):
        jobs[claimed_job["id"]]["next_run_at"] = "2026-10-28T08:00:00+00:00"
        return True

    monkeypatch.setattr(CronScheduler, "fire_claimed", ran)
    p.fire_claimed({"id": "a"})
    p.fire_claimed({"id": "b"})
    assert host.rows == {"job:a": {"at": NEXT_UNIX + 86400}, "job:b": {"cron": "30 7 * * *"}}
