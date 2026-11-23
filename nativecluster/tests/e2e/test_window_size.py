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


# What the host says, from NativeCluster 0.4.23, of a prompt longer than the window of the computer
# the call would run on: OpenAI's code, in words that name no window.
TOO_LONG = "This conversation no longer fits on the computer that runs qwen3.8:27b now."
# A long earlier conversation, for there to be something to condense.
EARLIER = 24
LONG = " ".join(["The quarterly figures for the northern region were reviewed line by line."] * 160)


def test_a_prompt_the_host_refuses_as_too_long_is_condensed_and_sent_again(start_hermes):
    from .fakehost import too_long

    h = start_hermes()
    w = h.browser_window()
    w.do("open")
    sid = w.new_chat(str(h.data / "Files"))
    for i in range(EARLIER):
        w.submit(sid, f"Part {i + 1}. {LONG}")
        w.reply(sid)
    refused_at = len(h.host.model_bodies)
    h.host.queue(too_long(TOO_LONG))
    w.submit(sid, "Now sum it all up.")
    reply = w.reply(sid)
    assert "Hello from the group's model." in reply["params"]["payload"]["text"], h.tail(200)
    bodies = h.host.model_bodies[refused_at:]
    refused, sent_again = bodies[0], bodies[-1]
    assert len(str(sent_again["messages"])) < len(str(refused["messages"])) / 2, "the conversation was condensed"
    assert sent_again["messages"][-1]["content"].endswith("Now sum it all up.") or \
        "Now sum it all up." in str(sent_again["messages"][-1]), "the person's message is still the one answered"
