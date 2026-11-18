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
