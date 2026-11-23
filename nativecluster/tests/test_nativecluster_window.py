"""Hermes works in the window NativeCluster serves its model at (H3, 2026-11-17).

Two numbers disagreed in errors.log: "model.context_length pins agent/qwen3.8:27b at 262,144 tokens
but the provider advertises 131,072; the pin wins" (262,144 against 256,000 for gemma4:31b-q8). The
pin is the window NativeCluster's host names for the model (GET /host/v1/models: the catalog's row
for the hardware of the Mac that runs it; the Studio's engine ran both at n_ctx 262,144). The
"advertised" figure was no host's answer: agent/context_pin.py read Hermes's own table for hosted
models of that family ("qwen" 131,072, "gemma4" 256,000). And when a call lands on a Mac that serves
the model at less, its engine says so ("prompt is N tokens but the context holds M"), which Hermes
did not read: it kept the larger window and condensed toward it, so a long conversation could fail
instead of condensing to fit.

    python -m pytest nativecluster/tests   (from the fork's root)
"""

import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

ANSWER = {"task": "agent", "kind": "chat", "models": ["qwen3.8:27b", "gemma4:31b-q8"], "to_get": [],
          "windows": {"qwen3.8:27b": 262144, "gemma4:31b-q8": 262144}}
BASE_URL = "http://models.nativecluster.invalid/v1"
# What NativeCluster's kit hands Hermes for an engine's refusal of a prompt longer than the Mac
# serving the call holds (the kit's overflow_error on the engine's words, sdk/python/nativecluster).
KIT_OVERFLOW = ("context length exceeded: prompt is 70000 tokens but the context holds 65536; raise num_ctx "
                "(up to the model's trained context) or shorten the prompt")


def _kit(monkeypatch, answer):
    kit = types.ModuleType("nativecluster")

    class Models:
        def model_for(self, task, kind="chat", want=""):
            return want

        def answer(self, task, kind="chat"):
            return answer

    kit.Models = Models
    kit.models = lambda: Models()
    monkeypatch.setitem(sys.modules, "nativecluster", kit)
    monkeypatch.setenv("NC_HERMES", "1")


def test_the_advertised_window_of_a_groups_model_is_the_hosts(monkeypatch):
    _kit(monkeypatch, ANSWER)
    from agent import context_pin

    assert context_pin.advertised_context_length("agent/qwen3.8:27b", BASE_URL) == 262144
    assert context_pin.advertised_context_length("agent/gemma4:31b-q8", BASE_URL) == 262144
    # So the host's window written as the pin raises no warning of a disagreement.
    context_pin._warned_pins.clear()
    assert context_pin.warn_once_on_pin_disagreement("agent/qwen3.8:27b", BASE_URL, 262144) is False


def test_a_pin_the_host_disagrees_with_gives_way_to_the_host(monkeypatch):
    # From 0.22.12 the host's window wins over model.context_length, the last window it named
    # (test_nativecluster_live_window.py): no pin wins, so none is reported as winning.
    _kit(monkeypatch, dict(ANSWER, windows={"qwen3.8:27b": 65536}))
    from agent import context_pin
    from agent.model_metadata import get_model_context_length

    context_pin._warned_pins.clear()
    assert context_pin.warn_once_on_pin_disagreement("agent/qwen3.8:27b", BASE_URL, 262144) is False
    assert get_model_context_length("agent/qwen3.8:27b", base_url=BASE_URL, provider="custom",
                                    config_context_length=262144) == 262144, "the pin, while the host has named none"
    from hermes_cli import nativecluster_models as ncm

    assert ncm.window_for("agent/qwen3.8:27b") == 65536
    assert get_model_context_length("agent/qwen3.8:27b", base_url=BASE_URL, provider="custom",
                                    config_context_length=262144) == 65536, "the host's window, once it named one"


def test_the_window_a_mac_serves_is_read_from_its_refusal():
    from agent.model_metadata import get_context_length_from_provider_error, parse_context_limit_from_error

    assert parse_context_limit_from_error(KIT_OVERFLOW) == 65536
    # Overflow recovery adopts it (agent/turn_overflow.py), and condenses to fit it.
    assert get_context_length_from_provider_error(KIT_OVERFLOW, 262144) == 65536
    # A stream that ran out of room names no window: the window is kept and the conversation condensed.
    assert parse_context_limit_from_error("context length exceeded: Context size exceeded") is None
