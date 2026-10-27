"""Away from the office, a message from Telegram is told so at once and
answered when the office's computers are back (Pablo, 2026-10-25: "then we
just explain that it can't reply yet"): each message's handling runs inside
the kit's when_away, whose words Hermes posts to that message's chat once.

    python -m pytest nativecluster/tests   (from the fork's root)
"""

import asyncio
import contextlib
import contextvars
import sys
import types
from pathlib import Path

import hermes_yaml as yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

WORDS = "Hermes's AI runs on your office's computers. Connect to the office network to use it."

# The kit's when_away, as it is: a context variable a model call's wait reads.
_away = contextvars.ContextVar("away", default=None)


@contextlib.contextmanager
def when_away(fn):
    token = _away.set(fn)
    try:
        yield
    finally:
        _away.reset(token)


class _Source:
    chat_id = "42"


class _Event:
    source = _Source()
    message_id = "7"
    metadata = {}


class _Adapter:
    def __init__(self):
        self.sent = []

    async def send(self, chat_id, content, reply_to=None, metadata=None):
        self.sent.append((chat_id, content))


def _model_call():
    """What a model call's wait does when the host says the cluster is out
    of reach, twice over (two calls in one turn), then the answer."""
    fn = _away.get()
    if fn is not None:
        fn(WORDS)
        fn(WORDS)
    return "the answer"


def test_a_message_away_from_the_office_is_told_so_once_and_answered(monkeypatch):
    from hermes_cli import embedded_gateway

    monkeypatch.setattr(embedded_gateway, "_per_message", lambda say: when_away(say))
    adapter = _Adapter()

    async def handler(event):
        loop = asyncio.get_running_loop()
        # Hermes runs a turn's model calls on worker threads, which carry
        # the context (the kit's carry_origin_into_threads).
        return await loop.run_in_executor(None, contextvars.copy_context().run, _model_call)

    async def run():
        reply = await embedded_gateway._scoped_handler(adapter, handler)(_Event())
        await asyncio.sleep(0.05)  # the post scheduled from the worker thread
        return reply

    assert asyncio.run(run()) == "the answer"
    assert adapter.sent == [("42", WORDS)]


def test_a_message_in_the_office_is_told_nothing(monkeypatch):
    from hermes_cli import embedded_gateway

    monkeypatch.setattr(embedded_gateway, "_per_message", lambda say: when_away(say))
    adapter = _Adapter()

    async def handler(event):
        return "the answer"

    assert asyncio.run(embedded_gateway._scoped_handler(adapter, handler)(_Event())) == "the answer"
    assert adapter.sent == []


def test_each_message_is_told_on_its_own(monkeypatch):
    from hermes_cli import embedded_gateway

    monkeypatch.setattr(embedded_gateway, "_per_message", lambda say: when_away(say))
    adapter = _Adapter()

    async def handler(event):
        return _model_call()

    async def run():
        h = embedded_gateway._scoped_handler(adapter, handler)
        await asyncio.gather(h(_Event()), h(_Event()))
        await asyncio.sleep(0.05)

    asyncio.run(run())
    assert adapter.sent == [("42", WORDS), ("42", WORDS)]


def test_nc_main_hands_the_gateway_the_kits_when_away(monkeypatch):
    kit = types.ModuleType("nativecluster")
    kit.otherwise_acting_for = lambda *a, **k: None
    kit.person_of = lambda scope: ""
    kit.when_away = when_away
    kit.acting_for = lambda origin: contextlib.nullcontext()
    kit.for_job = lambda person, **k: None

    class _Host:
        def remove_schedule(self, _id):
            pass

    kit.host = lambda: _Host()
    monkeypatch.setitem(sys.modules, "nativecluster", kit)
    monkeypatch.syspath_prepend(str(ROOT / "nativecluster"))
    sys.modules.pop("nc_main", None)
    import nc_main
    from hermes_cli import embedded_gateway

    got = {}
    monkeypatch.setattr(embedded_gateway, "set_scope", lambda scope, on_start=None, per_message=None: got.update(per_message=per_message))
    monkeypatch.setattr(embedded_gateway, "connected", lambda: False)
    nc_main._messaging("p_" + "a1" * 16)
    said = []
    with got["per_message"](said.append):
        _away.get()(WORDS)
    assert said == [WORDS]


def test_the_package_lets_a_wait_for_the_office_last_the_day():
    cfg = yaml.safe_load((ROOT / "nativecluster" / "managed" / "config.yaml").read_text())
    ours = cfg["providers"]["nativecluster"]
    assert ours["request_timeout_seconds"] >= 12 * 3600 and ours["stale_timeout_seconds"] >= 12 * 3600


def test_every_adapters_handler_runs_inside_the_message_scope(monkeypatch):
    from gateway.platforms.base import BasePlatformAdapter
    from hermes_cli import embedded_gateway

    monkeypatch.setattr(BasePlatformAdapter, "set_message_handler", BasePlatformAdapter.set_message_handler)
    monkeypatch.setattr(embedded_gateway, "_per_message", lambda say: when_away(say))
    embedded_gateway._hold_messages_to_their_scope()
    embedded_gateway._hold_messages_to_their_scope()  # once, however often the gateway starts

    sent = []

    class Telegramish(BasePlatformAdapter):
        async def connect(self):
            return True

        async def disconnect(self):
            pass

        async def get_chat_info(self, chat_id):
            return {}

        async def send(self, chat_id, content, reply_to=None, metadata=None):
            sent.append((chat_id, content))

    adapter = object.__new__(Telegramish)

    async def handler(event):
        return _model_call()

    adapter.set_message_handler(handler)
    assert adapter._message_handler is not handler

    async def run():
        reply = await adapter._message_handler(_Event())
        await asyncio.sleep(0.05)
        return reply

    assert asyncio.run(run()) == "the answer"
    assert sent == [("42", WORDS)]
