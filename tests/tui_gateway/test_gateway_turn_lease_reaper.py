"""The idle reaper keeps the leases of the turns a gateway runs in the same process.

A gateway that serves its API in the sidecar's process (Desktop's ``serve``, NativeCluster's one
process) claims an active-session lease for each running turn under the same pid. The reaper's
orphan sweep vouched only for the sidecar's own session records, so every such running turn's lease
went at the first sweep past its 30 s grace ("Reclaimed 1 orphaned active-session lease(s)" while
the turn ran, NativeCluster, 2026-11-17). A lease the gateway no longer holds still goes.
"""

from __future__ import annotations

from pathlib import Path

from hermes_cli import active_sessions
from hermes_cli.active_sessions import ActiveSessionLease, try_acquire_active_session
from tui_gateway import server


def _lease(home: Path, key: str) -> ActiveSessionLease:
    lease, err = try_acquire_active_session(session_id=key, surface="gateway:local", config={}, registry_home=home)
    assert err is None and lease is not None
    return lease


def _registry(home: Path) -> set[str]:
    return {str(e.get("lease_id")) for e in active_sessions._read_entries(active_sessions._state_path(home))}


def test_a_running_gateway_turns_lease_survives_the_orphan_sweep(monkeypatch, tmp_path):
    from gateway import run, run_api

    runner = run.GatewayRunner.__new__(run.GatewayRunner)
    running = _lease(tmp_path, "agent:main:local:dm:running")
    leaked = _lease(tmp_path, "agent:main:local:dm:leaked")
    runner._session_state("agent:main:local:dm:running").turn.lease = running
    monkeypatch.setattr(run_api, "_ACTIVE_RUNNER", runner)
    monkeypatch.setattr(active_sessions, "_SELF_ORPHAN_GRACE_SECONDS", 0.0)

    own = server._own_live_lease_ids()
    assert str(running.lease_id) in own
    assert str(leaked.lease_id) not in own

    dropped = active_sessions._release_orphaned_leases_in_home(tmp_path, own)

    assert dropped == 1
    assert _registry(tmp_path) == {str(running.lease_id)}


def test_a_turns_released_lease_is_no_longer_vouched_for(monkeypatch):
    from gateway import run, run_api

    runner = run.GatewayRunner.__new__(run.GatewayRunner)
    lease = ActiveSessionLease(lease_id="l-1", session_id="agent:main:local:dm:x", surface="gateway:local",
                               enabled=True, released=True)
    runner._session_state("agent:main:local:dm:x").turn.lease = lease
    monkeypatch.setattr(run_api, "_ACTIVE_RUNNER", runner)

    assert "l-1" not in server._own_live_lease_ids()
