"""A message that does not reach Hermes is never silent (H4, 2026-11-17).

Twice between 17:20 and 17:25 Pablo sent a message in a new chat and nothing reached Hermes (no
inbound message, no admission in state.db) while the window said nothing; once the app was quit
and opened again, the message arrived. Here the window's socket stays open but what it sends
reaches no one: the window says the message has not been received, Try again reconnects its socket,
and the message sent again (its submission_id the same, as the interface resends it) is taken once
and answered.

    python -m pytest nativecluster/tests/e2e   (from the fork's root)
"""

import time
import uuid

NOT_RECEIVED = "Hermes has not received your message yet."


def _until(fn, timeout=20.0):
    end = time.time() + timeout
    while time.time() < end:
        got = fn()
        if got:
            return got
        time.sleep(0.2)  # health: allow HX013 -- polling the page under a deadline
    return fn()


def test_a_message_that_reaches_no_one_is_said_so_and_sent_again_once(start_hermes):
    h = start_hermes()
    w = h.browser_window(ack_ms=2000)
    w.do("open")
    sid = w.new_chat(str(h.data / "Files"))
    submission = uuid.uuid4().hex
    params = {"session_id": sid, "text": "Are you there?", "submission_id": submission}

    h.tcp_front.swallow.set()
    w.do("send", method="prompt.submit", params=params)
    assert _until(lambda: NOT_RECEIVED in w.do("page")["text"]), "the window said nothing"
    assert not h.host.waits, "the message reached Hermes after all"

    h.tcp_front.swallow.clear()
    assert w.do("click", label="Try again")["clicked"]
    assert _until(lambda: w.do("state")["readyState"] == 3), "Try again did not reconnect"
    # The interface reconnects and sends the message again, as after any lost connection.
    w.do("open")
    w.call("session.resume", {"session_id": sid})
    first = w.call("prompt.submit", params)
    again = w.call("prompt.submit", params)
    assert first["admission_id"] == again["admission_id"], "the same message was taken twice"
    assert "Hello from the group's model." in w.reply(sid)["params"]["payload"]["text"]
    assert NOT_RECEIVED not in w.do("page")["text"]
