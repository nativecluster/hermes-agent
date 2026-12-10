"""Closing Hermes's window stops the work it was watching (Pablo, 2026-11-13: "it should stop
immediately", after closing Hermes left two Macs' GPUs at 100% and a Hermes call on NativeCluster's
Usage for minutes): once no window watches a session started from the window, its queued messages
are withdrawn and its running turn interrupted (gateway/nativecluster_close.py). A window that
attaches again within the grace keeps its work, and so does work nobody watches by design.

These run Hermes's own session authority (session.create, prompt.submit, the window's connection
closing); a turn interrupted mid-call is checked live against NativeCluster's Usage.

    python -m pytest nativecluster/tests   (from the fork's root)
"""

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


async def _authority(tmp_path, monkeypatch):
    from gateway import run
    from gateway.config import GatewayConfig
    from gateway.session import SessionStore
    from gateway.session_authority import initialize_session_authority

    monkeypatch.setattr(run, '_load_gateway_config', lambda: {'model': {'default': 'fixture'}, 'platform_toolsets': {'cli': []}})
    monkeypatch.setattr(run, '_resolve_gateway_model', lambda config: 'fixture')
    monkeypatch.setenv('HERMES_HOME', str(tmp_path))
    store = SessionStore(tmp_path / 'sessions', GatewayConfig())
    runner = run.GatewayRunner.__new__(run.GatewayRunner)
    runner.adapters, runner.session_store, runner._session_db, runner._draining = {}, store, store.persistence, False
    authority = await initialize_session_authority(runner, profile_id=str(tmp_path), instance_id='test')
    authority._schedule = lambda ref: None  # nothing runs: a submitted message stays queued
    return authority


def _window(authority):
    from gateway.session_controls import AuthorityConnection
    return AuthorityConnection(authority, SimpleNamespace(write=lambda frame: None), {'user_id': 'person'})


async def _session_with_a_queued_message(authority, window, source):
    cwd = authority.profile_id
    created = await window.dispatch({'id': 1, 'method': 'session.create',
                                     'params': {'request_id': 'r-' + source, 'source': source, 'cwd': cwd}})
    sid = created['result']['stored_session_id']
    if sid not in window.subscriptions:
        await window.dispatch({'id': 2, 'method': 'session.resume', 'params': {'session_id': sid}})
    sent = await window.dispatch({'id': 3, 'method': 'prompt.submit',
                                  'params': {'session_id': sid, 'text': 'hello', 'submission_id': 's-' + source}})
    assert 'result' in sent, sent
    return sid


def _queued(authority, sid):
    from gateway.session_contract import SessionRef
    return [r for r in authority._pending_rows(SessionRef(authority.profile_id, sid)) if r['status'] == 'queued']


def _run(tmp_path, monkeypatch, scenario):
    monkeypatch.setenv('NC_HERMES', '1')
    (tmp_path / 'home').mkdir()
    monkeypatch.setenv('HERMES_HOME', str(tmp_path / 'home'))
    from gateway import nativecluster_close
    monkeypatch.setattr(nativecluster_close, 'GRACE', 0.05)

    async def go():
        authority = await _authority(tmp_path, monkeypatch)
        try:
            return await scenario(authority)
        finally:
            from persistence.sqlite._registry import close_all_under
            close_all_under(tmp_path)
    return asyncio.run(go())


def test_closing_the_window_withdraws_its_sessions_waiting_work(tmp_path, monkeypatch):
    async def scenario(authority):
        window = _window(authority)
        sid = await _session_with_a_queued_message(authority, window, 'gui')
        assert _queued(authority, sid)
        await window.close()
        await asyncio.sleep(0.3)
        return _queued(authority, sid)
    assert _run(tmp_path, monkeypatch, scenario) == [], "nothing waits for a window that is gone"


def test_a_window_attaching_again_within_the_grace_keeps_its_work(tmp_path, monkeypatch):
    async def scenario(authority):
        window = _window(authority)
        sid = await _session_with_a_queued_message(authority, window, 'gui')
        await window.close()
        again = _window(authority)
        await again.dispatch({'id': 4, 'method': 'session.resume', 'params': {'session_id': sid}})
        await asyncio.sleep(0.3)
        kept = _queued(authority, sid)
        await again.close()
        return kept
    assert len(_run(tmp_path, monkeypatch, scenario)) == 1


def test_work_no_window_started_keeps_running(tmp_path, monkeypatch):
    # A scheduled job or a platform's message is nobody's window work; ``cli`` stands for a
    # surface other than the window's here (the window's surface is ``gui``).
    async def scenario(authority):
        window = _window(authority)
        sid = await _session_with_a_queued_message(authority, window, 'cli')
        await window.close()
        await asyncio.sleep(0.3)
        return _queued(authority, sid)
    assert len(_run(tmp_path, monkeypatch, scenario)) == 1


def test_off_nativecluster_closing_the_window_stops_nothing(tmp_path, monkeypatch):
    async def scenario(authority):
        monkeypatch.delenv('NC_HERMES')
        window = _window(authority)
        sid = await _session_with_a_queued_message(authority, window, 'gui')
        await window.close()
        await asyncio.sleep(0.3)
        return _queued(authority, sid)
    assert len(_run(tmp_path, monkeypatch, scenario)) == 1
