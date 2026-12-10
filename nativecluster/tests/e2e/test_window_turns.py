"""Each message the window sends is a turn of its own in NativeCluster's line (H1, 2026-11-17).

The host lets a person's request keep its work in the people's lane (P) while its turn lasts, twenty
minutes; the chat's socket is one request that stays open for hours. Before the fix a message sent
more than twenty minutes after the window opened waited behind people (B) and was placed like
background work: the 16:35 message of a window opened at 15:52 went to a slow laptop in lane B.

These drive nc-bridge.js as Hermes's interface does (node, the page's WebSocket and fetch) against
Hermes started as NativeCluster starts it, with the line's clock moved past the first turn.

    python -m pytest nativecluster/tests/e2e   (from the fork's root)
"""

from .fakehost import TURN_LIMIT, Reply


def _files(h):
    return str(h.data / "Files")


def test_a_message_sent_after_the_first_turn_ended_waits_as_the_persons(start_hermes):
    h = start_hermes()
    w = h.browser_window()
    w.do("open")
    sid = w.new_chat(_files(h))
    w.submit(sid, "Good morning.")
    w.reply(sid)
    first = list(h.host.waits)
    assert first and [x["lane"] for x in first] == ["P"] * len(first)

    # The window stays open past the host's twenty-minute turn.
    h.host.clock.advance(TURN_LIMIT + 60)
    n = len(h.host.waits)
    w.submit(sid, "And now?")
    w.reply(sid)
    later = h.host.waits[n:]
    assert later, "the second message made no model call"
    assert [x["lane"] for x in later] == ["P"] * len(later), later
    # It waits as the request the message itself started, in its own conversation.
    assert {x["ticket"]["request"] for x in later}.isdisjoint({x["ticket"]["request"] for x in first})
    assert {x["tag"].get("Conversation") for x in later} == {sid}


def test_two_conversations_at_once_each_wait_as_their_own(start_hermes):
    h = start_hermes()
    w = h.browser_window()
    w.do("open")
    a = w.new_chat(_files(h))
    b = w.new_chat(_files(h))
    # The first conversation's answer is slow; the second is sent while it runs.
    h.host.queue(Reply(text="Slow answer.", silence=4), Reply(text="Quick answer."))
    w.submit(a, "Take your time.")
    assert h.host.model_started.wait(30)
    w.submit(b, "Quick one.")
    w.reply(b)
    w.reply(a)
    by_conversation = {}
    for x in h.host.waits:
        by_conversation.setdefault(x["tag"].get("Conversation"), set()).add(x["ticket"]["request"])
    assert set(by_conversation) == {a, b}, by_conversation
    assert by_conversation[a].isdisjoint(by_conversation[b])
