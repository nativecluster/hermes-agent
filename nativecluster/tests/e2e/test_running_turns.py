"""A turn still running is never reported as ended (H2, 2026-11-17).

Hermes's window checks a turn that has been silent for 45 s against the backend
(apps/desktop session-states.ts: ``session.active_list``; a turn missing from the list, or idle,
reads as ended and the window paints "Hermes ended this turn without a reply"). On NativeCluster
the gateway runs the chats in the same process as the TUI sidecar, and the sidecar's idle reaper
(every five minutes) read the lease each running turn holds in the active-session registry as an
orphan of its own and dropped it: "Reclaimed 1 orphaned active-session lease(s)" at 16:36:56, while
the 16:35:24 message's model call was still streaming.

Here the model says nothing for longer than the window's 45 s and the reaper sweeps meanwhile.

    python -m pytest nativecluster/tests/e2e   (from the fork's root)
"""

import time

from .fakehost import Reply

WINDOW_SILENCE_CHECK = 45  # apps/desktop session-states.ts LIVE_TURN_EVENT_SILENCE_MS
SELF_ORPHAN_GRACE = 30  # hermes_cli/active_sessions.py _SELF_ORPHAN_GRACE_SECONDS


def _sleep_until(t):
    left = t - time.time()
    if left > 0:
        time.sleep(left)  # health: allow HX013 -- the model's silence, longer than the window's check, is what is tested


def test_a_silent_model_call_stays_running_across_the_reapers_sweep(start_hermes):
    h = start_hermes()
    w = h.browser_window()
    w.do("open")
    sid = w.new_chat(str(h.data / "Files"))
    h.host.queue(Reply(text="At last.", silence=WINDOW_SILENCE_CHECK + 15))
    w.submit(sid, "Read this long document first.")
    assert h.host.model_started.wait(30)
    began = time.time()
    held = h.ctl("leases")["leases"]
    assert held, "the running turn holds no lease"

    # The reaper sweeps once the turn's lease is past its grace, mid-call.
    _sleep_until(began + SELF_ORPHAN_GRACE + 3)
    h.ctl("reap")
    assert h.ctl("leases")["leases"] == held, "the reaper dropped the running turn's lease"
    assert "Reclaimed" not in h.hermes_log()

    # The window's silence check, past 45 s of nothing.
    _sleep_until(began + WINDOW_SILENCE_CHECK + 1)
    listed = {s["id"]: s["status"] for s in w.call("session.active_list", {})["sessions"]}
    assert listed.get(sid) in ("working", "waiting", "starting"), listed

    # And the turn does end with its answer.
    assert "At last." in w.reply(sid)["params"]["payload"]["text"]
    assert h.ctl("leases")["leases"] == []
