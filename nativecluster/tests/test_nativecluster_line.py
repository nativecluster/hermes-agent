"""A model call NativeCluster's line refused is final in Hermes
(plugins/nativecluster_line): the person sees the line's words at once,
instead of Hermes retrying it as an overloaded server.

    python -m pytest nativecluster/tests   (from the fork's root)
"""

import sys
from pathlib import Path

import httpx
import openai
import pytest
import hermes_yaml as yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

WORDS = "This Mac's switch is off: connect to the office network to use Eder's Mac Studio."


def _refused(code="nc_refused", status=503):
    """The kit transport's answer to a call the line refused, as Hermes's
    OpenAI client raises it."""
    req = httpx.Request("POST", "http://models.nativecluster.invalid/v1/chat/completions")
    body = {"error": {"message": WORDS, "type": "server_error", "code": code}}
    resp = httpx.Response(status, json=body, request=req)
    return openai.APIStatusError(WORDS, response=resp, body=body["error"])


def test_the_plugins_verdict_is_final_for_the_lines_refusals_alone():
    from plugins.nativecluster_line import classify

    for code in ("nc_refused", "NC_REFUSED", "inference_off", "nc_no_origin"):
        v = classify(error_code=code, status_code=503)
        assert v == {"reason": "server_error", "retryable": False, "should_fallback": False}, code
    # The host's words travel with the verdict, from the whole body or the
    # error object alone.
    for body in ({"error": {"message": WORDS, "code": "nc_refused"}}, {"message": WORDS, "code": "nc_refused"}):
        assert classify(error_code="nc_refused", error_body=body)["error_context"] == {"nativecluster_words": WORDS}
    for code in ("", "rate_limit_exceeded", "model_not_found", "server_error"):
        assert classify(error_code=code, status_code=503) is None, code


def test_hermes_finds_the_plugin_and_shows_the_lines_words_at_once(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.yaml").write_text(yaml.safe_dump({"plugins": {"enabled": ["nativecluster_line"]}}))
    monkeypatch.setenv("HERMES_HOME", str(home))
    from hermes_cli import plugins

    manager = plugins.PluginManager()
    manager.discover_and_load(force=True)
    monkeypatch.setattr(plugins, "_delivery_manager", lambda: manager)
    from agent.error_classifier import classify_api_error

    got = classify_api_error(_refused(), provider="custom", model="agent")
    assert got.retryable is False and got.should_fallback is False
    assert WORDS in got.message
    # The chat says the host's words alone, not Hermes's copy about a provider.
    from agent.turn_failure_copy import nonretryable_copy

    assert nonretryable_copy(got, provider="custom", model="agent", summary="HTTP 503: " + WORDS) == WORDS
    # Any other 503 is still Hermes's: overloaded, retried.
    other = classify_api_error(_refused(code="overloaded"), provider="custom", model="agent")
    assert other.retryable is True


def test_nc_main_turns_the_plugin_on_in_each_persons_config(tmp_path, monkeypatch):
    import types

    kit = types.ModuleType("nativecluster")
    kit.otherwise_acting_for = lambda *a, **k: None
    kit.person_of = lambda scope: ""

    class _Models:
        def window(self, task):
            return 65536

    kit.models = lambda: _Models()
    monkeypatch.setitem(sys.modules, "nativecluster", kit)
    monkeypatch.syspath_prepend(str(ROOT / "nativecluster"))
    sys.modules.pop("nc_main", None)
    import nc_main

    (tmp_path / "config.yaml").write_text(yaml.safe_dump({"plugins": {"enabled": ["spotify"]}}))
    nc_main._person_config(str(tmp_path))
    got = yaml.safe_load((tmp_path / "config.yaml").read_text())
    assert got["plugins"]["enabled"] == ["spotify", "nativecluster_line"]
    nc_main._person_config(str(tmp_path))
    assert yaml.safe_load((tmp_path / "config.yaml").read_text())["plugins"]["enabled"] == ["spotify", "nativecluster_line"]


# The host's refusal of a prompt longer than the window of the computer the call would run on
# (NativeCluster 0.4.23, host/host/line.go pastWindowWords): OpenAI's code, in words outside Hermes's
# list of overflow phrases (test_nativecluster_window_refusal.py has both shapes).
TOO_LONG = ("This call's prompt is 300,000 tokens, more than the 262,144 tokens qwen3.8:27b holds on Eder's "
            "Mac Studio: shorten it to the window NativeCluster's models route names for its task.")


def _too_long(words=TOO_LONG, code="context_length_exceeded"):
    req = httpx.Request("POST", "http://models.nativecluster.invalid/v1/chat/completions")
    body = {"error": {"message": words, "type": "invalid_request_error", "param": "messages", "code": code}}
    resp = httpx.Response(400, json=body, request=req)
    return openai.BadRequestError(words, response=resp, body=body["error"])


def test_a_prompt_too_long_for_the_window_is_condensed_never_a_dead_turn(tmp_path, monkeypatch):
    from plugins.nativecluster_line import classify

    v = classify(error_code="context_length_exceeded", status_code=400)
    assert v["reason"] == "context_overflow" and v["should_compress"] is True and v["retryable"] is True

    home = tmp_path / "home"
    home.mkdir()
    (home / "config.yaml").write_text(yaml.safe_dump({"plugins": {"enabled": ["nativecluster_line"]}}))
    monkeypatch.setenv("HERMES_HOME", str(home))
    from hermes_cli import plugins

    manager = plugins.PluginManager()
    manager.discover_and_load(force=True)
    monkeypatch.setattr(plugins, "_delivery_manager", lambda: manager)
    from agent.error_classifier import FailoverReason, classify_api_error

    # Before 0.22.12 these words, outside Hermes's list of overflow phrases, made the 400 a malformed
    # request (format_error): the turn ended. They are a context overflow: condensed, then sent again
    # (agent/turn_overflow.py), as compression does for any over-long context.
    got = classify_api_error(_too_long(), provider="custom", model="agent/qwen3.8:27b",
                             approx_tokens=90000, context_length=262144, num_messages=40)
    assert got.reason == FailoverReason.context_overflow and got.should_compress is True
    # Any other 400 is still Hermes's to read.
    other = _too_long("messages[3].content: invalid type", code="invalid_value")
    assert classify_api_error(other, provider="custom", model="agent").reason == FailoverReason.format_error
