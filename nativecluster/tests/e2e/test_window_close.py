"""Hermes quit and opened again keeps its window's running turn; a window closed for good stops
its work after the grace (gateway/nativecluster_close.py GRACE; Pablo, 2026-11-13: "it should stop
immediately", and 2026-11-18, ten seconds approved).

2026-11-17: Pablo quit and relaunched Hermes; its socket closed at 17:25:41.208, the new window's
socket opened at 17:25:43.162 and its first call came at 17:25:45.454, 4.25 s after the close. The
turn was stopped at 17:25:43.221, two seconds after the close, before the new window attached.

    python -m pytest nativecluster/tests/e2e   (from the fork's root)
"""

import time

from .fakehost import Reply

RELAUNCH = 4.25
STOPPED = "its turn stopped"


def _wait(seconds):
    time.sleep(seconds)  # health: allow HX013 -- the time a relaunch takes is what is tested


def test_a_window_back_within_a_relaunch_keeps_its_running_turn(start_hermes):
    h = start_hermes()
    w = h.browser_window()
    w.do("open")
    sid = w.new_chat(str(h.data / "Files"))
    h.host.queue(Reply(text="Still here.", silence=RELAUNCH + 8))
    w.submit(sid, "Take your time.")
    assert h.host.model_started.wait(30)
    w.do("close")
    _wait(RELAUNCH)
    w.do("open")
    w.call("session.resume", {"session_id": sid})
    assert "Still here." in w.reply(sid)["params"]["payload"]["text"]
    assert STOPPED not in h.hermes_log()


def test_a_window_closed_for_good_has_its_turn_stopped_after_the_grace(start_hermes):
    from gateway import nativecluster_close

    h = start_hermes()
    w = h.browser_window()
    w.do("open")
    sid = w.new_chat(str(h.data / "Files"))
    h.host.queue(Reply(text="Nobody reads this.", silence=60))
    w.submit(sid, "Take your time.")
    assert h.host.model_started.wait(30)
    closed = time.time()
    w.do("close")
    _wait(RELAUNCH)
    assert STOPPED not in h.hermes_log(), "stopped before a relaunch could attach again"
    end = closed + nativecluster_close.GRACE + 10
    while STOPPED not in h.hermes_log() and time.time() < end:
        _wait(0.25)
    assert STOPPED in h.hermes_log(), "a window closed for good left its turn running"
    assert time.time() - closed >= nativecluster_close.GRACE - 0.5
