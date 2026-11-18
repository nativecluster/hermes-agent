"""A new chat answers its first message at once, whatever the model menu waits for (H7, 2026-11-18).

Pablo: "when I started a new conversation Hermes' would fail. I hadn't even send a prompt yet and it
failed." Every failed new chat was one the window created that never got a turn (state.db source
`gui`, 0 messages; a chat is relabelled `local` by its first turn, it is the same road). Here the
host's models route does not answer (a host asking another Mac that does not answer): the window's
model menu (model.options) asks it, the kit gives up after 15 s, and the chat's socket held the
person's first message behind the menu, unacknowledged, for 15 s per lookup. The message is now
acknowledged at once, the menu answers from the last answer the host gave or none, and once the host
answers again the turn runs.

    python -m pytest nativecluster/tests/e2e   (from the fork's root)
"""

import time
import uuid


def _hangs(host):
    host.models_hang.set()


def test_a_new_chats_first_message_never_waits_behind_the_model_menu(start_hermes):
    h = start_hermes(configure=_hangs)
    w = h.browser_window()
    w.do("open")
    sid = w.new_chat(str(h.data / "Files"))
    began = time.time()
    menu = w.do("send", method="model.options", params={"session_id": sid})["id"]
    sent = w.do("send", method="prompt.submit",
                params={"session_id": sid, "text": "Hello.", "submission_id": uuid.uuid4().hex})["id"]
    receipt = w.do("answer", id=sent, timeout_ms=30000, timeout=60)
    acknowledged = time.time() - began
    assert receipt.get("result", {}).get("status") in ("queued", "started"), receipt
    assert acknowledged < 3, f"the first message waited {acknowledged:.1f} s behind the model menu"
    options = w.do("answer", id=menu, timeout_ms=30000, timeout=60)
    assert "result" in options, options
    assert time.time() - began < 6, "the model menu asked the silent host again"

    # The host answers again: the chat is alive and its message answered.
    h.host.models_hang.clear()
    h.host._models_free.set()
    assert "Hello from the group's model." in w.reply(sid)["params"]["payload"]["text"]
