"""A prompt longer than the window of the computer a call would run on is condensed to the window the
host means and sent again once; still too long, the turn ends and says so.

NativeCluster refuses such a prompt in one of two shapes: from 0.4.23 in the host's words, with
OpenAI's code ("This call's prompt is 300,000 tokens, more than the 262,144 tokens <model> holds on
<computer>: shorten it to the window NativeCluster's models route names for its task.";
host/host/line.go pastWindowWords), and from 0.4.15 to 0.4.22 in the engine's, with no code
("prompt is N tokens but the context holds M; raise num_ctx ..."). Hermes reads a 400 by its words,
and neither shape is among its overflow phrases: it took them for a malformed request. The window
to condense to is the models route's for the model, read afresh (the kit keeps its answer a
minute), else the one the words name; num_ctx is the host's to set, never Hermes's.

    python -m pytest nativecluster/tests   (from the fork's root)
"""

import sys
import threading
import time
import types
from pathlib import Path

import httpx
import openai
import hermes_yaml as yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

MODEL = "qwen3.8:27b"
PICK = "agent/" + MODEL
BASE_URL = "http://models.nativecluster.invalid/v1"


def past_window(prompt="300,000", holds="262,144"):
    return (f"This call's prompt is {prompt} tokens, more than the {holds} tokens {MODEL} holds on Eder's Mac "
            "Studio: shorten it to the window NativeCluster's models route names for its task.")


def context_holds(prompt=300000, holds=65536):
    return (f"prompt is {prompt} tokens but the context holds {holds}; raise num_ctx (up to the model's "
            "trained context) or shorten the prompt")


def _refused(words, code=None):
    req = httpx.Request("POST", BASE_URL + "/chat/completions")
    error = {"message": words, "type": "invalid_request_error"}
    if code:
        error.update(param="messages", code=code)
    resp = httpx.Response(400, json={"error": error}, request=req)
    return openai.BadRequestError(words, response=resp, body=error)


def _classifier(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.yaml").write_text(yaml.safe_dump({"plugins": {"enabled": ["nativecluster_line"]}}))
    monkeypatch.setenv("HERMES_HOME", str(home))
    from hermes_cli import plugins

    manager = plugins.PluginManager()
    manager.discover_and_load(force=True)
    monkeypatch.setattr(plugins, "_delivery_manager", lambda: manager)
    from agent.error_classifier import classify_api_error

    return lambda err: classify_api_error(err, provider="custom", model=PICK, approx_tokens=90000,
                                          context_length=262144, num_messages=40)


def test_both_shapes_of_a_refusal_past_the_window_are_an_overflow(tmp_path, monkeypatch):
    from agent.error_classifier import FailoverReason

    classify = _classifier(tmp_path, monkeypatch)
    for err in (_refused(past_window(), "context_length_exceeded"),       # 0.4.23 and later
                _refused(context_holds()),                                # 0.4.15 to 0.4.22, as the engine said it
                _refused("context length exceeded: " + context_holds(), "context_length_exceeded")):  # as the kit says it
        got = classify(err)
        assert got.reason == FailoverReason.context_overflow and got.should_compress is True, err.message
    assert classify(_refused("messages[3].content: invalid type", "invalid_value")).reason == FailoverReason.format_error


def test_the_window_the_words_name(monkeypatch):
    from hermes_cli import nativecluster_models as ncm

    assert ncm.window_in_words(past_window()) == 262144, "thousands separators dropped"
    assert ncm.window_in_words(past_window("2,000,000", "1,048,576")) == 1048576
    assert ncm.window_in_words(context_holds(70000, 65536)) == 65536, "the context's, never the prompt's"
    assert ncm.window_in_words("context length exceeded: " + context_holds()) == 65536
    assert ncm.window_in_words("This model's maximum context length is 65536 tokens.") == 0
    assert ncm.is_window_refusal(past_window()) and ncm.is_window_refusal(context_holds().upper())
    assert not ncm.is_window_refusal("more than the 3 tokens you allowed") and not ncm.is_window_refusal("")


class _Host:
    def __init__(self):
        self.windows = {MODEL: 262144}
        self.asked = 0


def _kit(monkeypatch, host):
    """NativeCluster's kit as it keeps the models route's answer: a minute, under its own lock, in
    Models._answers keyed by (task, kind, lang) (sdk/python/nativecluster/_models.py)."""
    kit = types.ModuleType("nativecluster")

    class Models:
        def __init__(self):
            self._lock = threading.Lock()
            self._answers = {}

        def model_for(self, task, kind="chat", want=""):
            return want

        def answer(self, task, kind="chat", lang=""):
            key, now = (task, kind, lang), time.monotonic()
            with self._lock:
                kept = self._answers.get(key)
            if kept and now - kept[0] < 60.0:
                return kept[1]
            host.asked += 1
            out = {"task": task, "kind": kind, "models": [MODEL], "to_get": [], "windows": dict(host.windows)}
            with self._lock:
                self._answers[key] = (now, out)
            return out

    the_models = Models()
    kit.Models = Models
    kit.models = lambda: the_models
    monkeypatch.setitem(sys.modules, "nativecluster", kit)
    monkeypatch.setenv("NC_HERMES", "1")
    from hermes_cli import nativecluster_models as ncm

    monkeypatch.setattr(ncm, "ASK_AGAIN", 0.0)
    return ncm


def _agent():
    return types.SimpleNamespace(model=PICK, provider="custom", base_url=BASE_URL, _current_api_request_id="t1:api:3")


def test_a_refusal_reads_the_window_afresh_else_takes_the_words(monkeypatch):
    host = _Host()
    ncm = _kit(monkeypatch, host)
    agent = _agent()
    assert ncm.window_for(PICK) == 262144 and host.asked == 1

    # A computer that holds the model at less now runs it: the route names its window, the kit still its kept one.
    host.windows[MODEL] = 98304
    assert ncm.window_for(PICK) == 262144, "the kit's answer, kept a minute"
    assert ncm.window_after_refusal(agent, past_window(holds="131,072"), 262144) == 98304, \
        "the route's window, read afresh, over the words'"
    assert host.asked == 2
    # A host before 0.4.22 names the main's window, where a lent Mac holds less: the words' window.
    host.windows[MODEL] = 262144
    assert ncm.window_after_refusal(agent, context_holds(300000, 65536), 262144) == 65536
    # Neither below the window the agent has: nothing to adopt; the conversation is condensed all the same.
    assert ncm.window_after_refusal(agent, past_window(), 262144) is None


def test_a_call_condensed_once_and_refused_again_ends_the_turn_in_words(monkeypatch):
    host = _Host()
    ncm = _kit(monkeypatch, host)
    agent = _agent()
    agent.context_compressor = types.SimpleNamespace(context_length=98304)
    assert ncm.on_group_route(agent) and not ncm.refused_again(agent)
    ncm.note_condensed(agent)
    assert ncm.refused_again(agent), "the same call, sent again after condensing, refused again"
    agent._current_api_request_id = "t1:api:9"
    assert not ncm.refused_again(agent), "a later call of the turn may be condensed for once more"
    words = ncm.still_too_long(agent)
    assert "still longer than the 98,304 tokens agent/qwen3.8:27b holds" in words and "/new" in words
    assert "num_ctx" not in words
