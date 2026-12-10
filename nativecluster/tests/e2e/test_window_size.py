"""Hermes works in the window NativeCluster serves its model at (H3, 2026-11-17).

The window Hermes is given at each start is the one the host names for the model; nothing in its
logs claims another for the provider (before: "the provider advertises 131,072", Hermes's own figure
for hosted Qwen models). A Mac that serves the model at less refuses a longer prompt in its engine's
words; Hermes reads the window from them and condenses to fit it.

    python -m pytest nativecluster/tests/e2e   (from the fork's root)
"""

import hermes_yaml as yaml

from .fakehost import MODEL, overflow

SERVED = 98304


def _served(host):
    host.windows[MODEL] = SERVED


def _config(h):
    return yaml.safe_load((h.data / "hermes" / "config.yaml").read_text(encoding="utf-8"))


def test_the_window_hermes_is_given_is_the_one_the_host_serves(start_hermes):
    h = start_hermes(configure=_served)
    assert _config(h)["model"]["context_length"] == SERVED
    w = h.browser_window()
    w.do("open")
    sid = w.new_chat(str(h.data / "Files"))
    w.submit(sid, "Hello.")
    w.reply(sid)
    logs = h.hermes_log("agent.log") + h.hermes_log("errors.log")
    assert "provider advertises" not in logs, [l for l in logs.splitlines() if "advertises" in l]


def test_a_smaller_window_a_mac_serves_is_adopted_and_the_turn_answers(start_hermes):
    h = start_hermes(configure=_served)
    w = h.browser_window()
    w.do("open")
    sid = w.new_chat(str(h.data / "Files"))
    h.host.queue(overflow(prompt=70000, holds=65536))
    w.submit(sid, "Hello again.")
    reply = w.reply(sid)
    assert "Hello from the group's model." in reply["params"]["payload"]["text"]
    assert "65,536" in h.hermes_log("agent.log") + h.tail(400), "the served window was not read from the refusal"


def test_each_turn_runs_in_the_window_the_host_names_whatever_was_pinned(start_hermes):
    # A turn's start asks the host for the window (hermes_cli/nativecluster_models.py follow_window):
    # a window pinned since (here by a hand in config.yaml, as a Settings save of a stale page would)
    # gives way to the host's, in the agent and in what Settings shows.
    h = start_hermes(configure=_served)
    w = h.browser_window()
    w.do("open")
    sid = w.new_chat(str(h.data / "Files"))
    w.submit(sid, "Hello.")
    w.reply(sid)
    path = h.data / "hermes" / "config.yaml"
    config = _config(h)
    config["model"]["context_length"] = 200000
    path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
    w.submit(sid, "Hello again.")
    usage = w.reply(sid)["params"]["payload"]["usage"]
    assert usage["context_max"] == SERVED, "the turn ran in the window the host names"
    assert _config(h)["model"]["context_length"] == SERVED, "Settings → Model shows it"


# A long earlier conversation, for there to be something to condense.
EARLIER = 24
LONG = " ".join(["The quarterly figures for the northern region were reviewed line by line."] * 160)
ASK = "Now sum it all up."


def _past_window(prompt, holds, computer="Eder's Mac Studio"):
    """What the host says, from NativeCluster 0.4.23, of a prompt longer than the window of the
    computer the call would run on (host/host/line.go pastWindowWords), with OpenAI's code."""
    from .fakehost import too_long

    return too_long(f"This call's prompt is {prompt:,} tokens, more than the {holds:,} tokens {MODEL} holds on "
                    f"{computer}: shorten it to the window NativeCluster's models route names for its task.")


def _asks(bodies):
    """The model calls that carry the person's message (the turn's own, not the condensing's)."""
    out = []
    for body in bodies:
        last = (body.get("messages") or [{}])[-1]
        content = last.get("content")
        text = content if isinstance(content, str) else " ".join(
            part.get("text", "") for part in content or [] if isinstance(part, dict))
        if last.get("role") == "user" and text.strip().endswith(ASK):
            out.append(body)
    return out


def _long_conversation(start_hermes):
    h = start_hermes()
    w = h.browser_window()
    w.do("open")
    sid = w.new_chat(str(h.data / "Files"))
    for i in range(EARLIER):
        w.submit(sid, f"Part {i + 1}. {LONG}")
        w.reply(sid)
    return h, w, sid


def test_a_refusal_past_the_window_is_condensed_to_the_window_read_afresh_and_sent_again_once(start_hermes):
    h, w, sid = _long_conversation(start_hermes)
    started = len(h.host.model_bodies)
    refused = []

    def refuse_first(call):
        # The call is refused as past the window of the computer it would run on, and the models route
        # names that window now (98,304), where the kit's answer, kept a minute, still says 262,144.
        if refused or not _asks([call]):
            return None
        refused.append(call)
        h.host.windows[MODEL] = SERVED
        return _past_window(300000, 131072)

    h.host.reply_for = refuse_first
    w.submit(sid, ASK)
    reply = w.reply(sid)
    assert "Hello from the group's model." in reply["params"]["payload"]["text"], h.tail(200)
    asks = _asks(h.host.model_bodies[started:])
    assert len(asks) == 2, "refused, then condensed and sent again once"
    assert len(str(asks[1]["messages"])) < len(str(asks[0]["messages"])) / 2, "the conversation was condensed"
    # The window the models route names now, read afresh: not the kit's kept 262,144 nor the words' 131,072.
    assert reply["params"]["payload"]["usage"]["context_max"] == SERVED
    assert f"{MODEL}@http://models.nativecluster.invalid/v1 -> 98,304 tokens" in h.hermes_log("agent.log")


def test_a_conversation_still_past_the_window_after_condensing_ends_in_words(start_hermes):
    h, w, sid = _long_conversation(start_hermes)
    started = len(h.host.model_bodies)
    h.host.reply_for = lambda call: _past_window(300000, 262144) if _asks([call]) else None
    w.submit(sid, ASK)
    text = w.reply(sid)["params"]["payload"]["text"]
    assert "still longer than" in text and "even after Hermes condensed it" in text, text
    assert "num_ctx" not in text
    assert len(_asks(h.host.model_bodies[started:])) == 2, "condensed and sent again once, never again"
