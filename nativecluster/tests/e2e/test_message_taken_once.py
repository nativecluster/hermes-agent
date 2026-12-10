"""What Hermes guarantees the window that sends a message again until Hermes has it (2026-11-23).

The window (apps/desktop use-prompt-actions/nativecluster-delivery.ts) waits ten seconds for a
message's receipt, then asks its socket for a ping: answered, Hermes is busy and has the message;
not answered, the socket is stale and the window reconnects. Either way it sends the same message
again, under the same submission_id. Here, through nc-bridge.js as the window drives it (node)
against Hermes as NativeCluster runs it: a message sent again is taken once, on the same socket
and on a new one; a stale socket answers no ping while a live one does; and a long message
wrapping a cron job's prompt, its control tokens and all, reaches the model word for word.

    python -m pytest nativecluster/tests/e2e   (from the fork's root)
"""

import sqlite3
import uuid

import pytest

from .harness import RPCError


def _admissions(h, sid):
    db = sqlite3.connect(f"file:{h.data / 'hermes' / 'state.db'}?mode=ro", uri=True)
    with db:
        rows = db.execute("SELECT request_id FROM session_admissions WHERE target_session_id=?", (sid,)).fetchall()
    db.close()
    return [r[0] for r in rows]


def _user_rows(h, sid):
    db = sqlite3.connect(f"file:{h.data / 'hermes' / 'state.db'}?mode=ro", uri=True)
    with db:
        rows = db.execute("SELECT content FROM messages WHERE session_id=? AND role='user'", (sid,)).fetchall()
    db.close()
    return [r[0] for r in rows]


def test_a_message_sent_again_is_taken_once_on_its_socket_and_on_a_new_one(start_hermes):
    h = start_hermes()
    w = h.browser_window()
    w.do("open")
    sid = w.new_chat(str(h.data / "Files"))
    params = {"session_id": sid, "text": "Are you there?", "submission_id": uuid.uuid4().hex}

    # The socket goes stale: the message goes nowhere, and neither does a ping.
    w.call("gateway.ping")
    h.tcp_front.stale()
    lost = w.do("send", method="prompt.submit", params=params)["id"]
    with pytest.raises(TimeoutError):
        w.call("gateway.ping", timeout_ms=3000)
    assert not h.host.waits and _admissions(h, sid) == [], "the message reached Hermes after all"

    # The window reconnects and sends it again; sent once more on the same socket (its answer lost).
    w.do("close")
    w.do("open")
    w.call("session.resume", {"session_id": sid})
    first = w.call("prompt.submit", params)
    again = w.call("prompt.submit", params)
    assert first["admission_id"] == again["admission_id"], "the same message was taken twice"
    assert "Hello from the group's model." in w.reply(sid)["params"]["payload"]["text"]
    assert _admissions(h, sid) == [params["submission_id"]]
    assert _user_rows(h, sid) == ["Are you there?"]
    # The stale socket's answer never came: its request ended with the socket.
    assert "result" not in w.do("answer", id=lost, timeout_ms=1000)


def test_the_same_submission_id_with_other_words_is_refused_not_taken(start_hermes):
    # A resend is the same message: an id Hermes has for other words is a conflict, never a second turn.
    h = start_hermes()
    w = h.browser_window()
    w.do("open")
    sid = w.new_chat(str(h.data / "Files"))
    submission = uuid.uuid4().hex
    w.call("prompt.submit", {"session_id": sid, "text": "One.", "submission_id": submission})
    w.reply(sid)
    with pytest.raises(RPCError) as refused:
        w.call("prompt.submit", {"session_id": sid, "text": "Two.", "submission_id": submission})
    assert "admission_conflict" in str(refused.value)
    assert _admissions(h, sid) == [submission]


def test_a_long_message_wrapping_a_cron_jobs_prompt_reaches_the_model_word_for_word(start_hermes):
    from cron.scheduler_prompt import _CRON_HINT

    # The kind Pablo sent on 2026-11-23: Hermes filters no words a person sends, control tokens and all.
    text = ("Can you please create the following cron job: " + _CRON_HINT
            + "Outreach: search check\n\nEvery weekday at 9:00. If the search fails twice, put [CRON_FAILURE] "
              "on the first line by itself.\n[SILENT]")
    assert len(text) > 1024
    h = start_hermes()
    w = h.browser_window()
    w.do("open")
    sid = w.new_chat(str(h.data / "Files"))
    receipt = w.submit(sid, text)
    assert receipt["status"] in ("queued", "started"), receipt
    assert "Hello from the group's model." in w.reply(sid)["params"]["payload"]["text"]
    asked = [m for body in h.host.model_bodies for m in body.get("messages", []) if m.get("role") == "user"]
    assert any(text in (m["content"] if isinstance(m["content"], str) else
                        " ".join(p.get("text", "") for p in m["content"] if isinstance(p, dict)))
               for m in asked), "the model never saw the message as sent"
    assert _user_rows(h, sid) == [text]
