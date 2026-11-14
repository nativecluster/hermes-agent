"""A new session after a pick in Hermes's model menu reaches the group's models under every
spelling Hermes produces for their provider (Hermes 0.22.9 on a member's MacBook, 2026-11-13:
"The AI service rejected your sign-in" at a new session's first message, nothing reaching
NativeCluster). The gateway reports a session's provider as the runtime's class, bare ``custom``;
the window's composer keeps it, and with a person's pick ships it on the next session.create.

These run the gateway's own launch path (the profile's config with the package's managed scope,
the launch route, the session's policy) and the resolver a session's first turn uses, on a home
shaped like that MacBook's.

    python -m pytest nativecluster/tests   (from the fork's root)
"""

import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

BASE_URL = "http://models.nativecluster.invalid/v1"
ANSWER = {"task": "agent", "models": ["qwen3.8:27b", "gemma4:12b-vision"],
          "windows": {"qwen3.8:27b": 262144, "gemma4:12b-vision": 65536}}


@pytest.fixture
def home(tmp_path, monkeypatch):
    kit = types.ModuleType("nativecluster")

    class Models:
        def model_for(self, task, kind="chat", want=""):
            return want

        def answer(self, task, kind="chat"):
            return ANSWER

    kit.Models = Models
    kit.models = lambda: Models()
    monkeypatch.setitem(sys.modules, "nativecluster", kit)
    for name in ("OPENAI_API_KEY", "OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "HERMES_INFERENCE_PROVIDER"):
        monkeypatch.delenv(name, raising=False)
    home = tmp_path / "hermes"
    home.mkdir()
    monkeypatch.setenv("NC_HERMES", "1")
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("HERMES_MANAGED_DIR", str(ROOT / "nativecluster" / "managed"))
    # The gateway reads its home as imported (an earlier test's, in one run): this one's.
    from gateway import run
    monkeypatch.setattr(run, "_hermes_home", home)
    # The member's MacBook's model block (its key is the package's own, as a pick saves it).
    (home / "config.yaml").write_text(
        "model:\n  context_length: 65536\n  default: agent/gemma4:12b-vision\n"
        "  base_url: %s\n  api_key: nativecluster-local\nproviders:\n  nativecluster: {}\n" % BASE_URL)
    return home


def _first_turns_route(home, **pick):
    """What the gateway does for a session.create from the window, then for its first turn."""
    from gateway.session_local import load_profile_config
    from gateway.session_local_route import resolve_launch_route
    from gateway.session_policy import build_policy
    from gateway.session_worker_construct import route_runtime

    params = {"source": "gui", "cwd": str(home), **pick}
    config = load_profile_config()
    policy = build_policy(resolve_launch_route(params, config), config, private_secrets={})
    frozen, model = policy.effective()
    runtime, _ = route_runtime(policy, frozen, model, None)
    return frozen["model"], model, runtime


@pytest.mark.parametrize("provider", ["custom", "Custom", "nativecluster", "custom:nativecluster"])
def test_a_new_session_after_a_pick_keeps_the_groups_route_under_every_spelling(home, provider):
    # Another session already holds the window's route: its own create is unchanged by the second.
    _first_turns_route(home)
    block, model, runtime = _first_turns_route(home, model="agent/qwen3.8:27b", provider=provider)
    assert model == "agent/qwen3.8:27b"
    assert block["provider"] == "custom:nativecluster", "every spelling is the group's provider, by its id"
    assert runtime["base_url"].rstrip("/") == BASE_URL and runtime["api_key"], "the endpoint and key are kept"
    assert block.get("context_length"), "the pick is no route change: the window stays"


def test_the_runtimes_class_with_the_packages_address_is_the_groups_route(home):
    block, _, runtime = _first_turns_route(home, model="agent/qwen3.8:27b", provider="custom", base_url=BASE_URL)
    assert block["provider"] == "custom:nativecluster"
    assert runtime["base_url"].rstrip("/") == BASE_URL and runtime["api_key"]


def test_a_pick_the_host_no_longer_offers_still_reaches_the_group(home):
    # The kit calls the task's best in its place (nativecluster.transport); the route must hold.
    block, model, runtime = _first_turns_route(home, model="agent/gone:7b", provider="custom")
    assert model == "agent/gone:7b"
    assert block["provider"] == "custom:nativecluster" and runtime["api_key"]


def test_the_packages_watchdogs_apply_under_the_runtimes_class(home):
    # A call may wait in NativeCluster's line behind people before its first token: the package
    # gives it the day (managed/config.yaml), whichever spelling the agent's provider has.
    from hermes_cli.timeouts import get_provider_request_timeout, get_provider_stale_timeout

    for provider in ("custom", "nativecluster", "custom:nativecluster"):
        assert get_provider_stale_timeout(provider, "agent/qwen3.8:27b") == 86400, provider
        assert get_provider_request_timeout(provider, "agent/qwen3.8:27b") == 86400, provider
