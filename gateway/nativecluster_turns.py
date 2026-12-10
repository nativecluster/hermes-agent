"""NativeCluster: a window's turn runs as the turn its person's last message there started.

On NativeCluster every model call waits in the host's one line as what started it, and the host lets
a person's request keep its work in the people's lane while that request's turn lasts (twenty
minutes), behind people after. The chat's socket is one request that stays open for hours, so the
window makes each message a request of its own (nc-bridge.js posts /nc/turn naming the conversation
just before the message goes on the socket) and nativecluster/nc_main.py's Front records the turn it
started here (``note``). The session authority runs that conversation's admitted turn inside
``scope``: its model calls, on whatever thread the agent makes them, wait as that turn, in that
conversation (which keeps its reading warm on the engine), and two conversations running at once each
keep their own. A conversation no window message named (a job's, a bot's) runs as before.

Nothing here runs off NativeCluster: nothing is noted there, and ``scope`` enters nothing.
"""
from __future__ import annotations

import contextlib
import threading
from collections import OrderedDict

# Conversations remembered at once: the person's open chats, far past any window's.
_KEPT = 256
_lock = threading.Lock()
_turns: OrderedDict[str, object] = OrderedDict()


def note(conversation: str, origin) -> None:
    """The turn (the kit's origin) the person's last message in *conversation* started."""
    if not conversation or origin is None:
        return
    with _lock:
        _turns[conversation] = origin
        _turns.move_to_end(conversation)
        while len(_turns) > _KEPT:
            _turns.popitem(last=False)


def turn_of(conversation: str):
    with _lock:
        return _turns.get(conversation)


@contextlib.contextmanager
def scope(session_id: str):
    """Model calls made inside act for *session_id*'s noted turn, in that conversation."""
    origin = turn_of(session_id) if session_id else None
    if origin is None:
        yield
        return
    import nativecluster as nc

    with nc.acting_for(origin), nc.conversation(session_id):
        yield
