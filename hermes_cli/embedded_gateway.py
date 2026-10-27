"""The messaging gateway inside the web server's own process.

A host that runs Hermes as one sandboxed program (NativeCluster: NC_HERMES=1)
has no launchd or systemd unit to start ``hermes gateway`` under, and a child
process would hold none of what the host gave this one (the key to its model
socket arrives on this process's stdin alone). There the gateway runs here,
on a thread of its own with its own event loop, and the interface's Start and
Stop drive that thread instead of a service (hermes_cli/web_routers/ops.py).
It stops as ``hermes gateway stop`` stops one, with the planned-stop marker
the gateway watches for, so its sessions drain and resume as ever.

The host sets what the thread's work runs as (``set_scope``): on NativeCluster,
a job of the person Hermes is set up for, so a message from Telegram is that
person's work in NativeCluster's line. It may also set what each message's
handling runs inside, given a way to tell that message's chat something at
once (``per_message``): on NativeCluster, that this computer is away from the
office and the answer waits until it is back (Pablo, 2026-10-25: "then we
just explain that it can't reply yet").
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import threading
import time
from typing import Callable, ContextManager, Optional

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_thread: Optional[threading.Thread] = None
_scope: Callable[[], ContextManager] = contextlib.nullcontext
_on_start: Callable[[], None] = lambda: None
_per_message: Callable[[Callable[[str], None]], ContextManager] = lambda say: contextlib.nullcontext()


_listener: Optional[tuple] = None


def set_listener(sock, wrap: Callable) -> None:
    """The socket the host serves this process on, already listening, and wrap(app), what stands
    before the gateway's API there: the gateway serves on it (gateway/run_api.py) instead of a port
    of its own, which the host's sandbox would refuse."""
    global _listener
    _listener = (sock, wrap)


def listener() -> Optional[tuple]:
    return _listener


_delivery: tuple = (None, None)


def set_delivery(adapters, loop) -> None:
    """The gateway's live adapters and its loop, as it starts its cron provider
    (gateway/run_bootstrap.py): a job NativeCluster's clock fires delivers its
    result through them (to the desktop chat it came from, or a bot)."""
    global _delivery
    _delivery = (adapters, loop)


def delivery() -> tuple:
    """(adapters, loop) for a fired job's delivery; (None, None) before the gateway starts."""
    return _delivery


def enabled() -> bool:
    """Whether the gateway runs in this process instead of as a service."""
    return os.environ.get("NC_HERMES") == "1"


def set_scope(scope: Callable[[], ContextManager], on_start: Optional[Callable[[], None]] = None,
              per_message: Optional[Callable[[Callable[[str], None]], ContextManager]] = None) -> None:
    """What the gateway's thread runs inside: a context manager, entered
    on the thread before the gateway starts (its tasks and threads carry it);
    on_start, told at each start (the host's schedule that brings the
    process back for it); and per_message(say), a context manager entered
    around each incoming message's handling, where say(text) posts text to
    that message's chat, once whatever is said after."""
    global _scope, _on_start, _per_message
    _scope = scope
    _on_start = on_start or (lambda: None)
    _per_message = per_message or (lambda say: contextlib.nullcontext())


def _scoped_handler(adapter, handler):
    """handler (an adapter's message handler) run inside _per_message for
    each message, its say posting to that message's chat on the gateway's
    loop: said once, from any thread (a model call's wait runs on one)."""
    async def handled(event):
        loop = asyncio.get_running_loop()
        said = threading.Event()

        def say(text: str) -> None:
            if not text or said.is_set():
                return
            said.set()
            metadata = None
            with contextlib.suppress(Exception):
                from gateway.platforms.base import _thread_metadata_for_event
                metadata = _thread_metadata_for_event(event)
            post = adapter.send(event.source.chat_id, text, metadata=metadata)
            try:
                on_loop = asyncio.get_running_loop() is loop
            except RuntimeError:
                on_loop = False
            if on_loop:
                loop.create_task(post)
            else:
                asyncio.run_coroutine_threadsafe(post, loop)

        with _per_message(say):
            return await handler(event)

    return handled


def _hold_messages_to_their_scope() -> None:
    """Every adapter's message handler, as the gateway sets it, runs each
    message inside _per_message (once per process)."""
    from gateway.platforms.base import BasePlatformAdapter

    if getattr(BasePlatformAdapter.set_message_handler, "_nc_scoped", False):
        return
    set_handler = BasePlatformAdapter.set_message_handler

    def set_message_handler(self, handler):
        return set_handler(self, _scoped_handler(self, handler) if handler is not None else None)

    set_message_handler._nc_scoped = True
    BasePlatformAdapter.set_message_handler = set_message_handler


def running() -> bool:
    with _lock:
        return _thread is not None and _thread.is_alive()


def connected() -> bool:
    """Whether any messaging platform is set up (its token or key saved)."""
    try:
        from gateway.config import load_gateway_config
        return bool(load_gateway_config().get_connected_platforms())
    except Exception:  # noqa: BLE001 — a config that does not load starts nothing
        logger.exception("embedded gateway: reading the gateway's config")
        return False


def _run() -> None:
    from gateway.run import start_gateway
    from hermes_cli.config import reload_env
    # What a gateway process reads as it starts: the settings saved since
    # this process began (a platform's token saved in the interface).
    reload_env()
    _hold_messages_to_their_scope()
    with _scope():
        try:
            ok = asyncio.run(start_gateway(force=True))
            logger.info("embedded gateway: stopped (%s)", "clean" if ok else "it did not start")
        except SystemExit as e:
            # What exits the CLI's process (a token the platform rejected:
            # 78) ends only this thread here.
            logger.warning("embedded gateway: stopped (exit %s)", e.code)
        except Exception:  # noqa: BLE001 — the web server goes on without it
            logger.exception("embedded gateway: ended")


def start() -> bool:
    """Start the gateway on its thread; False when it was running already."""
    global _thread
    with _lock:
        if _thread is not None and _thread.is_alive():
            return False
        # A planned stop left from the last run would stop this one at once.
        from gateway.status import _get_planned_stop_marker_path
        with contextlib.suppress(Exception):
            _get_planned_stop_marker_path().unlink(missing_ok=True)
        _thread = threading.Thread(target=_run, daemon=True, name="hermes-messaging-gateway")
        _thread.start()
    try:
        _on_start()
    except Exception:  # noqa: BLE001 — the gateway runs without it
        logger.exception("embedded gateway: on start")
    return True


def stop(timeout: float = 60.0) -> bool:
    """Stop the gateway as ``hermes gateway stop`` does, and wait for its
    thread; False when it was not running."""
    with _lock:
        thread = _thread
    if thread is None or not thread.is_alive():
        return False
    from gateway.status import write_planned_stop_marker
    write_planned_stop_marker(os.getpid())
    deadline = time.monotonic() + timeout
    while thread.is_alive() and time.monotonic() < deadline:
        thread.join(0.5)
    return not thread.is_alive()


class _Restart:
    """A restart's handle as the web server keeps a spawned one's (its pid,
    and poll(): None while it runs, 0 once done)."""

    def __init__(self, thread: threading.Thread):
        self.pid = os.getpid()
        self._thread = thread

    def poll(self) -> Optional[int]:
        return None if self._thread.is_alive() else 0


def restart() -> _Restart:
    """Stop the gateway and start it again, off the caller's thread (a
    settings change it reads at start, such as a platform's token)."""
    def again() -> None:
        stop()
        start()
    thread = threading.Thread(target=again, daemon=True, name="hermes-messaging-gateway-restart")
    thread.start()
    return _Restart(thread)
