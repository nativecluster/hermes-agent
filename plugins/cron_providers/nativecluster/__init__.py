"""NativeCluster — Hermes's cron jobs on the clock of a group's always-on main.

Instead of a 60s ticker in this process, each job is one schedule in
NativeCluster's own table (``job:<job id>``, for the person whose Hermes this
is), so NativeCluster's Usage lists it as one line ("Every weekday at 8:00",
its next and last run): a cron job as its cron, an interval job as its
interval, when NativeCluster's clock keeps them exactly as Hermes would (a
cron of digits and ``* / , -`` alone, in a zone that is this computer's own);
anything else, a one-shot job included, as a one-shot at its next run,
re-armed after each (the shape of Chronos). An interval job NativeCluster
would start afresh (made, resumed) is a one-shot at its next run until then,
since the clock runs a new interval at once and Hermes an interval later. NativeCluster's clock wakes the
app then (``POST /nc/v1/wake``, answered by nativecluster/nc_main.py), the
job runs as a firing of that person's, behind people in NativeCluster's one
line, and fire_claimed converges the table again: a repeat-limited job's
row goes with its last run. The host keeps only when, in numbers; what a
job does stays in Hermes's jobs.json.
Each Hermes profile records the schedules it armed (cron/nativecluster.json in
its home) and reconciles only those, so one profile never disarms another's
(profile_scoped_reconcile). start() never blocks or ticks. Inert unless ``cron.provider: nativecluster``
inside NativeCluster (NC_HERMES=1), where the package sets it.
"""

from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime
from typing import Any, Dict, Optional

from cron.scheduler_provider import CronScheduler

logger = logging.getLogger("cron.nativecluster")

# The manifest's trigger every job's schedule is one of (nc-app.json).
TRIGGER = "job"


# What NativeCluster's cron takes: five fields of these characters alone.
_CRON_CHARS = frozenset("0123456789*/,- ")


def _plain_cron(expr: Any) -> bool:
    """Whether expr is a cron NativeCluster's clock reads as Hermes's
    croniter does: five fields of digits and ``* / , -`` (no names, L, W, #
    or seconds)."""
    return isinstance(expr, str) and len(expr.split()) == 5 and set(expr) <= _CRON_CHARS


def _same_zone() -> bool:
    """Whether Hermes's zone keeps this computer's local time, the one
    NativeCluster's clock reads a cron in, now and through the year (summer
    time included)."""
    try:
        from hermes_time import get_timezone

        tz = get_timezone()
    except Exception:  # noqa: BLE001
        return False
    if tz is None:
        return True
    start = time.time()
    for day in range(0, 366, 15):
        ts = start + day * 86400
        theirs = datetime.fromtimestamp(ts, tz).utcoffset()
        if theirs is None or int(theirs.total_seconds()) != time.localtime(ts).tm_gmtoff:
            return False
    return True


def _spec(job: Dict[str, Any]) -> Optional[dict]:
    """The schedule NativeCluster keeps for job, numbers only: its cron or its
    interval when NativeCluster's clock keeps them as Hermes would, else a
    one-shot at its next run; None for none."""
    import nativecluster as nc

    sched = job.get("schedule") or {}
    kind = sched.get("kind")
    if kind == "cron" and _plain_cron(sched.get("expr")) and _same_zone():
        return nc.cron(" ".join(sched["expr"].split()))
    if kind == "interval":
        try:
            minutes = int(sched.get("minutes") or 0)
        except (TypeError, ValueError):
            minutes = 0
        if minutes >= 1:
            return nc.every(minutes * 60)
    when = _at(job.get("next_run_at"))
    return nc.at(when) if when is not None else None


def _wanted(job: Dict[str, Any], spec: dict, kept: Optional[dict]) -> dict:
    """What to keep for job now, its row being kept (None for no row): spec,
    but for an interval job NativeCluster would start afresh, its next run
    as a one-shot until that run. NativeCluster's clock runs a new interval
    at once, where Hermes runs it an interval after it is made or resumed;
    once the one-shot has run, the interval (from then on, as Hermes's)."""
    import nativecluster as nc

    if "every" not in spec:
        return spec
    first = _at(job.get("next_run_at"))
    if first is None or first <= time.time():
        return spec
    if kept is None or ("at" in kept and int(kept["at"]) > time.time()):
        return nc.at(first)
    return spec


def _kept(row: Dict[str, Any]) -> dict:
    """A row's schedule as _spec writes it, from the table's own fields."""
    spec = row.get("Spec") or row.get("spec") or {}
    for key in ("cron", "every", "at"):
        value = spec.get(key) or spec.get(key.capitalize())
        if value:
            return {key: value}
    return {}


def _person() -> str:
    """Whose Hermes this is: the person NativeCluster runs this process for
    (NC_APP_PERSON; Hermes is made for each person, one process each)."""
    return os.environ.get("NC_APP_PERSON", "")


def _at(fire_at: str) -> Optional[int]:
    """A job's next_run_at (ISO 8601) as Unix seconds; None for none."""
    try:
        return int(datetime.fromisoformat(str(fire_at).replace("Z", "+00:00")).timestamp())
    except (TypeError, ValueError):
        return None


def _record_path() -> str:
    """This profile's record of the schedules it armed."""
    from hermes_constants import get_hermes_home

    return os.path.join(str(get_hermes_home()), "cron", "nativecluster.json")


def _armed() -> set:
    try:
        with open(_record_path()) as f:
            return set(json.load(f).get("armed") or [])
    except (OSError, ValueError, AttributeError):
        return set()


def _save_armed(ids: set) -> None:
    path = _record_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"armed": sorted(ids)}, f)
    os.replace(tmp, path)


class NativeClusterCronScheduler(CronScheduler):
    """Hermes's jobs as one-shot schedules on NativeCluster's clock."""

    # reconcile touches only the schedules this profile armed itself.
    profile_scoped_reconcile = True

    @property
    def name(self) -> str:
        return "nativecluster"

    def is_available(self) -> bool:
        if os.environ.get("NC_HERMES") != "1":
            return False
        try:
            import nativecluster  # noqa: F401
        except ImportError:
            return False
        return True

    def _host(self):
        import nativecluster as nc

        return nc.host()

    def start(self, stop_event, *, adapters=None, loop=None, interval=60, **_kw):
        """Arm every enabled job, then return: NativeCluster's clock wakes us.
        The gateway's live adapters and loop are kept for the jobs it fires
        (nativecluster/nc_main.py's on_wake), so a result reaches its chat."""
        if adapters is not None or loop is not None:
            from hermes_cli import embedded_gateway

            embedded_gateway.set_delivery(adapters, loop)
        self.recover_interrupted()
        self._reconcile_logged(logger.warning, "start()")

    def stop(self) -> None:
        pass

    def on_jobs_changed(self) -> None:
        self._reconcile_logged(logger.warning, "on_jobs_changed")

    def register_job(self, job: Dict[str, Any]) -> None:
        """Arm a new job's first fire; raises so its creation can say why not."""
        self._arm(job)

    def _arm(self, job: Dict[str, Any]) -> None:
        person, spec = _person(), _spec(job)
        if not person or spec is None:
            return
        self._put(person, job, _wanted(job, spec, None))
        _save_armed(_armed() | {job["id"]})

    def _put(self, person: str, job: Dict[str, Any], spec: dict) -> None:
        """Keep spec for job; a recurring spec the table refuses falls back
        to a one-shot at its next run."""
        import nativecluster as nc

        rid = "%s:%s" % (TRIGGER, job["id"])
        try:
            self._host().put_schedule(person, nc.schedule(rid, TRIGGER, spec))
        except Exception as e:  # noqa: BLE001
            when = _at(job.get("next_run_at"))
            if "at" in spec or when is None:
                raise
            logger.warning("NativeCluster cron: %s as %s refused (%s); keeping its next run", job["id"], spec, e)
            self._host().put_schedule(person, nc.schedule(rid, TRIGGER, nc.at(when)))

    def _reconcile_logged(self, log, what: str) -> None:
        try:
            self.reconcile()
        except Exception as e:  # noqa: BLE001
            log("NativeCluster cron %s reconcile failed: %s", what, e)

    def reconcile(self) -> None:
        """Converge this profile's schedules toward its jobs.json: arm what
        is missing or moved, remove what it armed that no job wants now."""
        from cron.jobs import load_jobs

        person = _person()
        if not person:
            return
        host = self._host()
        desired, jobs = {}, {}
        for j in load_jobs():
            spec = _spec(j) if j.get("enabled") and j.get("state") != "paused" else None
            if spec is not None:
                desired[j["id"]], jobs[j["id"]] = spec, j
        observed = {}
        for row in host.schedules(person) or []:
            rid = str(row.get("ID") or row.get("id") or "")
            if rid.startswith(TRIGGER + ":"):
                observed[rid[len(TRIGGER) + 1:]] = _kept(row)
        for job_id, spec in desired.items():
            want = _wanted(jobs[job_id], spec, observed.get(job_id))
            if observed.get(job_id) != want:
                self._put(person, jobs[job_id], want)
        kept = set(desired)
        for job_id in (_armed() - kept) & observed.keys():
            try:
                host.remove_schedule("%s:%s" % (TRIGGER, job_id))
            except Exception as e:  # noqa: BLE001
                kept.add(job_id)  # tried again at the next reconcile
                logger.warning("NativeCluster cron: removing %s failed: %s", job_id, e)
        _save_armed(kept)

    # No ``fire_due`` override, as Chronos: claim admission and cancel-aware
    # drain stay Hermes's own.

    def fire_claimed(self, claimed_job: dict, *, adapters: Any = None, loop: Any = None,
                     cancel_event: Any = None) -> bool:
        ran = super().fire_claimed(claimed_job, adapters=adapters, loop=loop, cancel_event=cancel_event)
        if ran:
            # A one-shot's next run armed, a recurring row left as it is, and
            # the row of a job its last run finished (a repeat-limited one)
            # gone.
            self._reconcile_logged(logger.warning, "after %s ran" % claimed_job.get("id"))
        return ran


def register(ctx) -> None:
    """Plugin entrypoint — plugins/cron_providers discovery collects the provider here."""
    ctx.register_cron_scheduler(NativeClusterCronScheduler())
