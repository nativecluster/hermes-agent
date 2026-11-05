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
(profile_scoped_reconcile). start() never blocks. Inert unless ``cron.provider: nativecluster``
inside NativeCluster (NC_HERMES=1), where the package sets it.

On a computer with a main (a laptop of the office's), its jobs live and run
on the main instead (docs/plans/jobs-on-the-main.md in NativeCluster, Pablo,
2026-11-04: "I may close my laptop, so it is critical that only the mac
studio is assumed to be always online, and the job still needs to happen"):
each is handed whole to this person's Hermes on the main
(``host().hand_to_main``, answered there by ``answer_hand``), which keeps it
and arms it on the main's clock; this computer arms none of them, keeps
each in its jobs.json marked "On the main" or "Waiting for the main" (the
main out of reach: handed over once it answers), and shows the main's last
run and answer. A job that needs this computer (a script, a working folder)
is refused when made, and one from before keeps running here. A kit or a
main without the hand-over, or a computer with no main, keeps today's way.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import time
from datetime import datetime
from typing import Any, Dict, Optional, Tuple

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


def _record() -> dict:
    """This profile's record: the schedules it armed here ("armed"), the jobs
    it handed to its main and in what shape ("handed": id → fingerprint), and
    the last answer of each it copied here ("outputs": id → the main's
    stamp)."""
    try:
        with open(_record_path()) as f:
            rec = json.load(f)
        return rec if isinstance(rec, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_record(rec: dict) -> None:
    path = _record_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(rec, f, sort_keys=True)
    os.replace(tmp, path)


def _armed() -> set:
    try:
        return set(_record().get("armed") or [])
    except (TypeError, AttributeError):
        return set()


def _save_armed(ids: set) -> None:
    rec = _record()
    rec["armed"] = sorted(ids)
    _save_record(rec)


class _Never(Exception):
    """Stands in for a kit error the kit does not have."""


# --- Jobs on the main ---------------------------------------------------------

# Where a job of this computer's is, in its jobs.json (nc_place), and the
# words its jobs list shows (nc_place_words).
ON_MAIN, WAITING, HERE = "main", "waiting", "here"
# What a computer with no main, or a kit or main without the hand-over, is
# taken to be for this long before it asks again.
_NO_MAIN_AGAIN = 600.0
# The schedule that wakes Hermes here while a job waits for the main, so it
# is handed over even with Hermes at rest; not a job's (no hex id), so
# nativecluster/nc_main.py's on_wake only reconciles for it.
# Its key is "0", the host's rule for a schedule's key (lowercase hex or
# digits, ^[0-9a-f-]{1,64}$: NativeCluster's host/triggers table.go), and no
# job's id (twelve hex digits); "handover" was refused (400), found live
# 2026-11-04.
HANDOVER_ROW = "%s:0" % TRIGGER
HANDOVER_EVERY = 600
# Keep refreshing what the main says while Hermes runs here.
REFRESH_EVERY = 300.0
# A job's fields that only this computer has: a job with one runs here.
_HERE_ONLY = ("script", "workdir", "monitor_script", "monitor_url", "interpreter", "no_agent")
# A job's fields handed to the main as they are.
_HANDED = ("name", "prompt", "skills", "model", "provider", "enabled_toolsets", "context_from",
           "reasoning_effort")
# What the main sends back for each job, copied into this computer's record.
_MIRRORED = ("next_run_at", "last_run_at", "last_status", "last_error")
_JOB_ID = re.compile(r"[0-9a-f]{1,64}")
# The main's answer for each job is kept to this many characters, and its
# whole list well inside the hand-over's 256 KiB.
OUTPUT_CAP = 4000
LIST_CAP = 100
LIST_BYTES = 192 * 1024

MAIN_WORDS = "the office's main computer"
HERE_ONLY_WORDS = (
    "This job uses a script or a folder on this computer, so it can't run on the office's main "
    "computer while this computer is closed. Make it without a script or working folder and it "
    "runs there, on time, whether this computer is open or not.")


def _main_name(answer: Any) -> str:
    """The main as its jobs list names it: the name the hand-over gives, if
    any, else in words."""
    if isinstance(answer, dict):
        for key in ("main_name", "main"):
            name = answer.get(key)
            if isinstance(name, str) and name.strip():
                return name.strip()
    return MAIN_WORDS


def place_words(place: str, main: str = MAIN_WORDS) -> str:
    if place == ON_MAIN:
        return "On %s" % main
    if place == WAITING:
        return "Waiting for %s" % main
    return "On this computer"


def needs_here(job: Dict[str, Any]) -> bool:
    """Whether job needs this computer itself: a script, a working folder."""
    return any(job.get(k) for k in _HERE_ONLY)


def _handed_kind(job: Dict[str, Any]) -> bool:
    """Whether job is one to hand over: on, or paused (the main keeps it
    paused); never one that has ended."""
    if job.get("state") in ("completed", "error") and not job.get("enabled"):
        return False
    if job.get("state") == "completed":
        return False
    return bool(job.get("enabled")) or job.get("state") == "paused"


def schedule_text(sched: Dict[str, Any]) -> Optional[str]:
    """A parsed schedule as the text Hermes parses it from again."""
    kind = (sched or {}).get("kind")
    if kind == "cron" and sched.get("expr"):
        return " ".join(str(sched["expr"]).split())
    if kind == "interval":
        try:
            minutes = int(sched.get("minutes") or 0)
        except (TypeError, ValueError):
            return None
        return "every %dm" % minutes if minutes >= 1 else None
    if kind == "once" and sched.get("run_at"):
        return str(sched["run_at"])
    return None


def handed(job: Dict[str, Any]) -> Optional[dict]:
    """What is handed to the main for job: its prompt, schedule, name,
    model, skills and tools, never a script or a folder; None when its
    schedule cannot travel."""
    text = schedule_text(job.get("schedule") or {})
    if text is None:
        return None
    out = {"id": job["id"], "schedule": text,
           "paused": job.get("state") == "paused" or not job.get("enabled", True)}
    for key in _HANDED:
        value = job.get(key)
        # [] is a zero-tool allowlist, kept as it is (#82010).
        if value is None or value == "" or (value == [] and key != "enabled_toolsets"):
            continue
        out[key] = value
    times = (job.get("repeat") or {}).get("times")
    if times:
        out["repeat"] = times
    return out


def _fingerprint(payload: dict) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()[:24]


def _kit_errors() -> Tuple[tuple, tuple]:
    """The kit's Away and NoMain, (none) with a kit from before them."""
    try:
        import nativecluster as nc
    except ImportError:
        return (), ()
    away, no_main = getattr(nc, "Away", None), getattr(nc, "NoMain", None)
    return ((away,) if isinstance(away, type) else ()), ((no_main,) if isinstance(no_main, type) else ())


def _unsupported(err: Exception) -> bool:
    """A refusal that means the hand-over cannot be had here at all: a host
    or main from before it, or a main without Hermes (app_not_on_main from
    a main that runs no Hermes, app_not_here from a main whose cluster has
    none): the jobs stay this computer's, and the main is asked again later,
    never retried as if it were out of reach."""
    text = str(err)
    return any(w in text for w in ("404", "app_not_on_main", "app_not_here", "no_main", "not found", "unknown op"))


def _store_jobs(apply) -> None:
    """Rewrite this profile's jobs under the store's lock, apply(jobs) saying
    whether anything changed; never through update_job, which would fill a
    job's next run back in."""
    from cron.jobs import _jobs_lock, load_jobs, save_jobs

    with _jobs_lock():
        jobs = load_jobs()
        if apply(jobs):
            save_jobs(jobs)


class NativeClusterCronScheduler(CronScheduler):
    """Hermes's jobs as one-shot schedules on NativeCluster's clock."""

    # reconcile touches only the schedules this profile armed itself.
    profile_scoped_reconcile = True

    def __init__(self) -> None:
        super().__init__()
        self._lock = threading.RLock()
        # Until when this computer is taken to have no main (or no hand-over).
        self._no_main_until = 0.0
        self._refresher: Optional[threading.Thread] = None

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
        self._start_refresher(stop_event)

    def _start_refresher(self, stop_event) -> None:
        """While Hermes runs on a computer with a main, what the main says of
        its jobs (their runs, their answers) is fetched again every few
        minutes, and a job waiting for the main is handed over."""
        if self._refresher is not None or stop_event is None:
            return

        def run():
            while not stop_event.wait(REFRESH_EVERY):
                if self._no_main_until > time.monotonic():
                    continue
                self._reconcile_logged(logger.info, "refresh")

        self._refresher = threading.Thread(target=run, name="nc-cron-refresh", daemon=True)
        self._refresher.start()

    def stop(self) -> None:
        pass

    def on_jobs_changed(self) -> None:
        self._reconcile_logged(logger.warning, "on_jobs_changed")

    def register_job(self, job: Dict[str, Any]) -> None:
        """Arm a new job's first fire; raises so its creation can say why not.
        On a computer with a main, hand it over instead, and say where it
        runs (job["nc_note"], which the cron tool tells)."""
        mode, _ = self._probe(self._host(), outputs=False)
        if mode == HERE:
            self._arm(job)
            return
        self.reconcile()
        stored = None
        try:
            from cron.jobs import get_job

            stored = get_job(job["id"])
        except Exception:  # noqa: BLE001
            pass
        place = (stored or {}).get("nc_place") or WAITING
        words = (stored or {}).get("nc_place_words") or place_words(place)
        note = "It runs on the office's main computer, so it runs on time with this computer closed."
        if place == WAITING:
            note += " %s: it reaches it when this computer is back in reach." % words
        deliver = str(job.get("deliver") or "local")
        if deliver != "local":
            target = deliver
            if deliver == "origin":
                target = str((job.get("origin") or {}).get("platform") or "the chat it was made in")
            note += (" In this version its answers are kept in Hermes, under Jobs, "
                     "not sent to %s." % target)
        job["nc_place"], job["nc_place_words"], job["nc_note"] = place, words, note

    def check_new_job(self, fields: Dict[str, Any]) -> Optional[str]:
        """Words refusing a new job before it is saved: on a computer with a
        main, one that needs this computer itself."""
        if not needs_here(fields):
            return None
        mode, _ = self._probe(self._host(), outputs=False)
        return None if mode == HERE else HERE_ONLY_WORDS

    def claim_fire(self, job_id: str, *, force: bool = False, manual: bool = False):
        """A job on the main, or waiting for it, never runs here: not on a
        late wake, not by Hermes's own catch-up."""
        if self._elsewhere(job_id):
            logger.info("NativeCluster cron: %s runs on the main, not here", job_id)
            return None
        return super().claim_fire(job_id, force=force, manual=manual)

    def fire_due(self, job_id: str, *, adapters: Any = None, loop: Any = None, force: bool = False,
                 manual: bool = False) -> bool:
        """Run now: a job on the main is run there."""
        if self._elsewhere(job_id):
            if not (manual or force):
                return False
            try:
                self._host().hand_to_main({"op": "run", "id": job_id})
                return True
            except Exception as e:  # noqa: BLE001
                logger.warning("NativeCluster cron: running %s on the main: %s", job_id, e)
                return False
        return super().fire_due(job_id, adapters=adapters, loop=loop, force=force, manual=manual)

    def runs_elsewhere(self, job: Dict[str, Any]) -> bool:
        """Whether job runs on the main, not here (Hermes's own catch-up of
        late jobs leaves it alone)."""
        return (job or {}).get("nc_place") in (ON_MAIN, WAITING)

    def _elsewhere(self, job_id: str) -> bool:
        try:
            from cron.jobs import get_job

            job = get_job(job_id)
        except Exception:  # noqa: BLE001
            return False
        return bool(job) and job.get("nc_place") in (ON_MAIN, WAITING)

    def _probe(self, host, outputs: bool = True) -> Tuple[str, Any]:
        """Where this computer's jobs live: HERE (no main, or no hand-over),
        ON_MAIN with the main's list of them, or WAITING (the main out of
        reach)."""
        if not callable(getattr(host, "hand_to_main", None)):
            return HERE, None
        if self._no_main_until > time.monotonic():
            return HERE, None
        away, no_main = _kit_errors()
        try:
            answer = host.hand_to_main({"op": "list", "outputs": outputs})
        except no_main or (_Never,):
            self._no_main_until = time.monotonic() + _NO_MAIN_AGAIN
            return HERE, None
        except away or (_Never,):
            return WAITING, None
        except Exception as e:  # noqa: BLE001
            if _unsupported(e):
                self._no_main_until = time.monotonic() + _NO_MAIN_AGAIN
                return HERE, None
            logger.warning("NativeCluster cron: the main's list of jobs: %s", e)
            return WAITING, None
        if not isinstance(answer, dict) or not isinstance(answer.get("jobs"), list):
            # A main whose Hermes has no hand-over: keep today's way here.
            self._no_main_until = time.monotonic() + _NO_MAIN_AGAIN
            return HERE, None
        return ON_MAIN, answer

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
        """Converge this profile's jobs: on a computer with a main, toward the
        main (handed over, removed, their runs copied back); the schedules
        armed here toward the jobs that run here."""
        person = _person()
        if not person:
            return
        with self._lock:
            host = self._host()
            mode, answer = self._probe(host)
            if mode == HERE:
                self._unmark()
                self._keep_handover(host, person, False)
                self._reconcile_here(host, person, None)
                return
            here = self._reconcile_main(host, mode, answer)
            self._reconcile_here(host, person, here)

    def _reconcile_main(self, host, mode: str, answer: Any) -> set:
        """Hand over what the main does not have in its current shape, remove
        what was handed and is gone here, copy each job's runs back, and mark
        each where it is. Returns the jobs that stay here (they need this
        computer)."""
        from cron.jobs import load_jobs

        away, _ = _kit_errors()
        rec = _record()
        given = dict(rec.get("handed") or {})
        outputs = dict(rec.get("outputs") or {})
        here, want = set(), {}
        for j in load_jobs():
            if needs_here(j):
                here.add(j["id"])
            elif _handed_kind(j):
                payload = handed(j)
                if payload is not None:
                    want[j["id"]] = payload
        theirs = {}
        if mode == ON_MAIN:
            theirs = {str(v.get("id")): v for v in answer.get("jobs") or [] if isinstance(v, dict)}
            for job_id, payload in want.items():
                fp = _fingerprint(payload)
                if given.get(job_id) == fp and job_id in theirs:
                    continue
                try:
                    got = host.hand_to_main({"op": "put", "job": payload})
                except away or (_Never,):
                    mode = WAITING
                    break
                except Exception as e:  # noqa: BLE001
                    logger.warning("NativeCluster cron: handing %s to the main: %s", job_id, e)
                    continue
                if isinstance(got, dict) and got.get("ok") is False:
                    logger.warning("NativeCluster cron: the main did not take %s: %s", job_id, got.get("error"))
                    continue
                given[job_id] = fp
                if isinstance(got, dict) and isinstance(got.get("job"), dict):
                    theirs[job_id] = got["job"]
        if mode == ON_MAIN:
            for job_id in [i for i in given if i not in want]:
                if job_id in theirs and theirs[job_id].get("state") == "completed":
                    del given[job_id]  # it ended there; the main keeps its record
                    continue
                try:
                    host.hand_to_main({"op": "remove", "id": job_id})
                except away or (_Never,):
                    mode = WAITING
                    break
                except Exception as e:  # noqa: BLE001
                    logger.warning("NativeCluster cron: removing %s from the main: %s", job_id, e)
                    continue
                del given[job_id]
        main = _main_name(answer)
        on_main = {i for i, p in want.items() if given.get(i) == _fingerprint(p)}
        for job_id, view in theirs.items():
            stamp, text = view.get("output_at"), view.get("output")
            if job_id in on_main and stamp and text and outputs.get(job_id) != stamp:
                try:
                    from cron.jobs import save_job_output

                    save_job_output(job_id, str(text))
                    outputs[job_id] = stamp
                except Exception as e:  # noqa: BLE001
                    logger.warning("NativeCluster cron: keeping %s's answer: %s", job_id, e)

        def mark(jobs):
            changed = False
            for j in jobs:
                job_id = j.get("id")
                if job_id in here:
                    fields = {"nc_place": HERE, "nc_place_words": place_words(HERE)}
                elif job_id in on_main:
                    fields = {"nc_place": ON_MAIN, "nc_place_words": place_words(ON_MAIN, main)}
                    view = theirs.get(job_id)
                    if view:
                        fields.update({k: view.get(k) for k in _MIRRORED})
                        if view.get("state") == "completed":
                            fields.update({"enabled": False, "state": "completed", "next_run_at": None})
                elif job_id in want:
                    # Not on the main in its current shape yet: it never runs
                    # here, and has no next run until the main has it.
                    fields = {"nc_place": WAITING, "nc_place_words": place_words(WAITING, main),
                              "next_run_at": None}
                else:
                    continue
                for k, v in fields.items():
                    if j.get(k) != v:
                        j[k] = v
                        changed = True
            return changed

        _store_jobs(mark)
        rec = _record()
        rec["handed"], rec["outputs"] = given, outputs
        _save_record(rec)
        self._keep_handover(host, _person(), bool(set(want) - on_main) or bool(set(given) - set(want)))
        return here

    def _keep_handover(self, host, person: str, waiting: bool) -> None:
        """While something waits for the main, a schedule here wakes Hermes
        every HANDOVER_EVERY seconds to hand it over; none otherwise."""
        import nativecluster as nc

        rec = _record()
        if waiting and not rec.get("handover"):
            try:
                host.put_schedule(person, nc.schedule(HANDOVER_ROW, TRIGGER, nc.every(HANDOVER_EVERY)))
                rec["handover"] = True
                _save_record(rec)
            except Exception as e:  # noqa: BLE001
                logger.warning("NativeCluster cron: the hand-over schedule: %s", e)
        elif not waiting and rec.get("handover"):
            try:
                host.remove_schedule(HANDOVER_ROW)
            except Exception as e:  # noqa: BLE001
                if "404" not in str(e):
                    logger.warning("NativeCluster cron: removing the hand-over schedule: %s", e)
                    return
            rec["handover"] = False
            _save_record(rec)

    def _unmark(self) -> None:
        """A computer with no main (or no hand-over): its jobs are its own
        again, their marks gone."""
        def apply(jobs):
            changed = False
            for j in jobs:
                for k in ("nc_place", "nc_place_words"):
                    if k in j:
                        del j[k]
                        changed = True
            return changed

        try:
            _store_jobs(apply)
        except Exception as e:  # noqa: BLE001
            logger.warning("NativeCluster cron: clearing where jobs run: %s", e)
        rec = _record()
        if rec.get("handed"):
            rec["handed"] = {}
            _save_record(rec)

    def _reconcile_here(self, host, person: str, only: Optional[set]) -> None:
        """Converge the schedules armed here toward the jobs that run here
        (only those in only, when given): arm what is missing or moved,
        remove what it armed that no job wants now."""
        from cron.jobs import load_jobs

        desired, jobs = {}, {}
        for j in load_jobs():
            if only is not None and j["id"] not in only:
                continue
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

    # fire_due is overridden only for a job on the main (run there); claim
    # admission and cancel-aware drain stay Hermes's own, as Chronos.

    def fire_claimed(self, claimed_job: dict, *, adapters: Any = None, loop: Any = None,
                     cancel_event: Any = None) -> bool:
        ran = super().fire_claimed(claimed_job, adapters=adapters, loop=loop, cancel_event=cancel_event)
        if ran:
            # A one-shot's next run armed, a recurring row left as it is, and
            # the row of a job its last run finished (a repeat-limited one)
            # gone.
            self._reconcile_logged(logger.warning, "after %s ran" % claimed_job.get("id"))
        return ran


# --- On the main: the jobs handed to it --------------------------------------


def _view(job: Dict[str, Any], outputs: bool = True) -> dict:
    """A job as the main tells the computer it came from: where it stands
    and its latest answer, capped."""
    from cron.jobs import _job_output_dir, _normalize_job_record

    j = _normalize_job_record(dict(job))
    out = {k: j.get(k) for k in ("id", "name", "state", "enabled", "schedule_display") + _MIRRORED}
    if not outputs:
        return out
    try:
        files = sorted(p for p in _job_output_dir(j["id"]).glob("*.md") if p.is_file())
    except (OSError, ValueError):
        files = []
    if files:
        latest = files[-1]
        try:
            text = latest.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        out["output_at"] = latest.stem
        out["output"] = text if len(text) <= OUTPUT_CAP else text[:OUTPUT_CAP] + "\n\n[…]"
    return out


def _put_handed(job: Dict[str, Any]) -> dict:
    """Keep a job handed to this main, by the id it was made with: made here
    when new, changed in place (its runs so far kept) when not. Its answers
    stay in Hermes (deliver local); it never carries a script or a folder."""
    from cron.jobs import (_jobs_lock, create_job, get_job, load_jobs, pause_job, resume_job,
                           save_jobs, update_job)

    job_id = str(job.get("id") or "")
    if not _JOB_ID.fullmatch(job_id):
        raise ValueError("A job's id is hex digits.")
    if needs_here(job):
        raise ValueError("A job handed to the main never carries a script or a folder.")
    schedule = job.get("schedule")
    if not isinstance(schedule, str) or not schedule.strip():
        raise ValueError("A job handed to the main names its schedule.")
    fields = {k: job[k] for k in _HANDED if k in job}
    paused = bool(job.get("paused"))
    repeat = job.get("repeat")
    existing = get_job(job_id)
    if existing is None:
        made = create_job(
            prompt=fields.get("prompt"), schedule=schedule, name=fields.get("name"), repeat=repeat,
            deliver="local", skills=fields.get("skills"), model=fields.get("model"),
            provider=fields.get("provider"), context_from=fields.get("context_from"),
            enabled_toolsets=fields.get("enabled_toolsets"),
            reasoning_effort=fields.get("reasoning_effort"), paused=paused,
            **({"paused_reason": "Paused where it was made."} if paused else {}))
        with _jobs_lock():
            jobs = load_jobs()
            for j in jobs:
                if j.get("id") == made["id"]:
                    j["id"], j["nc_handed"] = job_id, True
            save_jobs(jobs, removed_ids={made["id"]})
        return get_job(job_id)
    updates = dict(fields)
    for key in ("model", "provider", "enabled_toolsets", "context_from", "reasoning_effort"):
        updates.setdefault(key, None)  # cleared where it was made
    updates["skills"] = fields.get("skills") or []
    updates["deliver"] = "local"
    if schedule_text(existing.get("schedule") or {}) != " ".join(schedule.split()) and \
            schedule_text(existing.get("schedule") or {}) != schedule:
        updates["schedule"] = schedule
    if (existing.get("repeat") or {}).get("times") != repeat:
        updates["repeat"] = repeat
    update_job(job_id, updates)
    now_paused = existing.get("state") == "paused"
    if paused and not now_paused:
        pause_job(job_id, "Paused where it was made.")
    elif not paused and now_paused:
        resume_job(job_id)
    return get_job(job_id)


def answer_hand(payload: Any, *, jobs_changed=None) -> dict:
    """Answers a job handed to this main by the person's own computer
    (POST /nc/v1/hand, nativecluster/nc_main.py): list, put or remove; run
    is nc_main's. jobs_changed (this profile's provider reconcile, so a job
    is armed on this main's clock) runs after a change."""
    from cron.jobs import load_jobs, remove_job

    if not isinstance(payload, dict):
        return {"ok": False, "error": "A hand-over is a JSON object."}
    op = payload.get("op")

    def changed():
        if jobs_changed is not None:
            jobs_changed()

    try:
        if op == "list":
            views, size = [], 0
            for j in load_jobs()[:LIST_CAP]:
                view = _view(j, outputs=payload.get("outputs", True) is not False)
                size += len(json.dumps(view))
                if size > LIST_BYTES:  # the rest without their answers, fetched next time
                    view.pop("output", None)
                    view.pop("output_at", None)
                views.append(view)
            return {"ok": True, "jobs": views}
        if op == "put":
            job = payload.get("job")
            if not isinstance(job, dict):
                return {"ok": False, "error": "put names a job."}
            kept = _put_handed(job)
            changed()
            return {"ok": True, "job": _view(kept)}
        if op == "remove":
            job_id = str(payload.get("id") or "")
            if not _JOB_ID.fullmatch(job_id):
                return {"ok": False, "error": "A job's id is hex digits."}
            removed = remove_job(job_id)
            changed()
            return {"ok": True, "removed": bool(removed)}
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": False, "error": "unknown op %r" % (op,)}


def register(ctx) -> None:
    """Plugin entrypoint — plugins/cron_providers discovery collects the provider here."""
    ctx.register_cron_scheduler(NativeClusterCronScheduler())
