"""The harness itself: Hermes, started as NativeCluster starts it, answers a window's message
through NativeCluster's line, with the model the host names, as the person whose window it is.

    python -m pytest nativecluster/tests/e2e   (from the fork's root)
"""

from .fakehost import MODEL, PERSON


def test_a_windows_message_is_answered_through_the_line(start_hermes):
    h = start_hermes()
    w = h.browser_window()
    assert w.do("open")["instance"] is True
    sid = w.new_chat(str(h.data / "Files"))
    receipt = w.submit(sid, "Hello.")
    assert receipt["status"] in ("queued", "started")
    reply = w.reply(sid)
    assert "Hello from the group's model." in reply["params"]["payload"]["text"]
    assert h.host.waits, "no model call waited in the line"
    wait = h.host.waits[0]
    assert wait["ticket"]["person"] == PERSON
    assert wait["tag"]["Model"] == MODEL
    assert h.host.model_bodies[0]["model"] == MODEL
    assert h.host.releases, "the call's grant was never given back"
