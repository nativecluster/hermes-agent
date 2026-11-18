"""NativeCluster: closing Hermes's window stops the work it was watching (Pablo, 2026-11-13: "it
should stop immediately", after closing Hermes on every computer left his Mac Studio's and his
MacBook's GPUs at 100% and NativeCluster's Usage showing a Hermes call for minutes).

Hermes keeps a conversation's turn running when its window goes away, so a client can come back
to it; on NativeCluster every such turn holds a place in the group's one line and an engine, for
nobody. So when the window's connection closes and, after GRACE (a window reconnecting, as after
a dropped socket or Hermes quit and opened again, attaches again within it), no window watches a
session it started from the window, that session's queued messages are withdrawn and its running
turn is interrupted, as
Hermes's own Stop does: the turn's model call is closed (its HTTP request to NativeCluster's host
ends mid-stream and the kit gives its grant back), so the line frees the seat and the engine stops.

What nobody watches from a window by design keeps running: scheduled jobs (their own ``cron``
surface) and messages from Telegram or another platform (no local launch policy). The process
itself stays up for them.
"""
import asyncio
import logging

logger = logging.getLogger(__name__)

# Seconds a window has to attach again before its sessions' work stops: ten (Pablo approved,
# 2026-11-18). Two stopped the turn of a window quit and opened again (2026-11-17: its socket closed
# at 17:25:41.208, the new one opened 1.95 s later, and its first call came 4.25 s after the close),
# while a window closed for good still frees its seat and engine within seconds.
GRACE = 10.0
# The launch surface of a session started from Hermes's window (session_policy.SURFACES).
WINDOW_SURFACES = frozenset({'gui'})
# The loop keeps only a weak reference to a task: these wait out their grace here.
_WAITING = set()


def stop_unwatched_later(connection, session_ids):
    """After *connection* closed: stop, GRACE seconds on, the window work of *session_ids* that no
    connection watches by then. Off NativeCluster, nothing."""
    from hermes_cli import nativecluster_models
    session_ids = [sid for sid in session_ids if sid]
    if not nativecluster_models.enabled() or not session_ids:
        return None
    task = asyncio.get_running_loop().create_task(_stop_after_grace(connection, session_ids))
    _WAITING.add(task)
    task.add_done_callback(_WAITING.discard)
    return task


async def _stop_after_grace(connection, session_ids):
    await asyncio.sleep(GRACE)
    for session_id in session_ids:
        try:
            await _stop_if_unwatched(connection, session_id)
        except Exception:  # health: allow BLE001 -- one session's stop never blocks another's
            logger.warning('nativecluster: stopping unwatched session %s failed', session_id, exc_info=True)


def _window_session(authority, live):
    from gateway.session_policy import policy_for_source
    try:
        policy = policy_for_source(authority.runner, live.source)
    except Exception:  # health: allow BLE001 -- a policy that cannot be read is no window's
        return False
    return policy is not None and policy.source in WINDOW_SURFACES


async def _stop_if_unwatched(connection, session_id):
    from gateway.session_contract import SessionRef
    authority = connection.authority
    live = authority.sessions.get(session_id)
    if live is None or live.subscribers or not _window_session(authority, live):
        return
    ref = SessionRef(authority.profile_id, session_id)
    withdrawn = 0
    for row in list(authority._pending_rows(ref)):
        if row['status'] == 'queued':
            # First, so none of them starts once the running turn stops.
            if await authority.cancel_or_claimed(connection.actor, ref, row['admission_id']) is None:
                withdrawn += 1
    handle = authority._handle(ref)
    if handle.execution_state == 'running':
        await connection.interrupt(ref, {'execution_generation': handle.execution_generation})
        logger.info('nativecluster: no window watches session %s: its turn stopped, %d queued withdrawn',
                    session_id, withdrawn)
    elif withdrawn:
        logger.info('nativecluster: no window watches session %s: %d queued withdrawn', session_id, withdrawn)
