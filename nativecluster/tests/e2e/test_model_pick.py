"""A model picked in Hermes's window is remembered across a restart (H6, 2026-11-18).

Pablo: "whenever I open Hermes' it switches the model that I had been using. It doesn't remember
when I switch models." The window switches the session (session.mutate, kept to that session by
design) and saves the pick where Settings → Model saves the main model (POST /api/model/set,
apps/desktop store/native-cluster-pick.ts); each start keeps it while the group offers it.

    python -m pytest nativecluster/tests/e2e   (from the fork's root)
"""

import uuid

import hermes_yaml as yaml

from .fakehost import MODEL

PICK = "gemma4:31b-q8"


def _two_models(host):
    host.models["agent"] = [MODEL, PICK]
    host.windows[PICK] = 262144


def _model(h):
    return yaml.safe_load((h.data / "hermes" / "config.yaml").read_text(encoding="utf-8"))["model"]


def test_a_pick_in_the_window_holds_across_a_restart(start_hermes):
    h = start_hermes(configure=_two_models)
    assert _model(h)["default"] == "agent/" + MODEL
    w = h.browser_window()
    w.do("open")
    sid = w.new_chat(str(h.data / "Files"))
    w.submit(sid, "Hello.")
    w.reply(sid)
    live = w.call("session.resume", {"session_id": sid})
    # The window's pick, as its model menu sends it: the session's switch, then the save.
    switched = w.call("session.mutate", {
        "session_id": sid, "request_id": uuid.uuid4().hex, "expected_revision": live["revision"],
        "expected_generation": live["execution_generation"], "operation": "model",
        "payload": {"model": "agent/" + PICK, "provider": "custom:nativecluster"}})
    assert switched.get("model") == "agent/" + PICK, switched
    saved = h.http("POST", "/api/model/set", json_body={"scope": "main", "provider": "custom:nativecluster",
                                                         "model": "agent/" + PICK})
    assert saved.status_code == 200, saved.text
    assert (_model(h)["default"], _model(h)["nativecluster_pick"]) == ("agent/" + PICK, "agent/" + PICK)

    h.restart()
    assert _model(h)["default"] == "agent/" + PICK, "the start put back the group's best"
    w = h.browser_window()
    w.do("open")
    fresh = w.new_chat(str(h.data / "Files"))
    n = len(h.host.model_bodies)
    w.submit(fresh, "Which model are you?")
    w.reply(fresh)
    assert {b["model"] for b in h.host.model_bodies[n:]} == {PICK}
