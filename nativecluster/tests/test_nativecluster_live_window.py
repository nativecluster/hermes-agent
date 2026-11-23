"""Hermes works in the window NativeCluster gives its model now, and condenses a conversation as it
nears 75% of it (Pablo, 2026-11-23: "When it approaches 75% of context window, as given by
nativecluster, since on every computer the context window is dynamic").

Before 0.22.12 the window was read once, when Hermes started (nc_main.py wrote it into the person's
config.yaml as model.context_length), and that pin then won over anything the host said: a Mac
joining the cluster with less memory, or leaving it, changed the window only after a restart.
Hermes's own threshold was 50%, raised to 75% only below 512K tokens. Now each turn starts by asking
the host (hermes_cli/nativecluster_models.py follow_window), its answer wins over the pin, the last
window the host named stands while it cannot be asked, and the person's config starts at 75%.

    python -m pytest nativecluster/tests   (from the fork's root)
"""

import sys
import threading
import time
import types
from pathlib import Path

import hermes_yaml as yaml
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

MODEL = "qwen3.8:27b"
PICK = "agent/" + MODEL
BASE_URL = "http://models.nativecluster.invalid/v1"
MANAGED = ROOT / "nativecluster" / "managed"


class Host:
    """What the host's models route answers now: a window that changes, a host that cannot be
    asked (an exception), or one that does not answer until it is let go."""

    def __init__(self, window):
        self.windows = {MODEL: window, "gemma4:31b": 131072}
        self.fails = None
        self.held = threading.Event()
        self.held.set()
        self.asked = 0

    def answer(self):
        self.asked += 1
        self.held.wait(30)
        if self.fails is not None:
            raise self.fails
        return {"task": "agent", "kind": "chat", "models": [MODEL, "gemma4:31b"], "to_get": [],
                "windows": dict(self.windows)}


def _kit(monkeypatch, host):
    kit = types.ModuleType("nativecluster")

    class Models:
        def model_for(self, task, kind="chat", want=""):
            return want

        def answer(self, task, kind="chat"):
            return host.answer()

    kit.Models = Models
    kit.models = lambda: Models()
    kit.otherwise_acting_for = lambda *a, **k: None
    kit.person_of = lambda scope: ""
    monkeypatch.setitem(sys.modules, "nativecluster", kit)
    monkeypatch.setenv("NC_HERMES", "1")
    from hermes_cli import nativecluster_models as ncm

    monkeypatch.setattr(ncm, "ASK_AGAIN", 0.0)
    return ncm


def _nc_main(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "nativecluster"))
    sys.modules.pop("nc_main", None)
    import nc_main

    return nc_main


def _home(monkeypatch, tmp_path, config):
    home = tmp_path / "hermes"
    home.mkdir()
    (home / "config.yaml").write_text(yaml.safe_dump(config, sort_keys=False))
    monkeypatch.setenv("HERMES_HOME", str(home))
    return home


def _saved(home):
    return yaml.safe_load((home / "config.yaml").read_text())


def _agent(threshold, pin, model=PICK):
    """An agent on the group's models as Hermes builds one: its compressor given the window
    config.yaml pins (agent/agent_init.py)."""
    from agent.context_compressor import ContextCompressor

    compressor = ContextCompressor(model=model, threshold_percent=threshold, base_url=BASE_URL, provider="custom",
                                   api_mode="chat_completions", config_context_length=pin, quiet_mode=True)
    return types.SimpleNamespace(model=model, provider="custom", base_url=BASE_URL, api_key="nativecluster-local",
                                 api_mode="chat_completions", context_compressor=compressor,
                                 _config_context_length=pin)


def test_the_window_follows_the_host_from_one_turn_to_the_next(monkeypatch, tmp_path):
    host = Host(262144)
    ncm = _kit(monkeypatch, host)
    home = _home(monkeypatch, tmp_path, {"model": {"default": PICK, "context_length": 262144}})
    agent = _agent(0.75, 262144)

    assert ncm.follow_window(agent) == 262144
    assert agent.context_compressor.threshold_tokens == 196608

    # A Mac that holds the model at less joins the cluster: the host names its window.
    host.windows[MODEL] = 98304
    assert ncm.follow_window(agent) == 98304, "the next turn runs in the window the host names now"
    assert agent.context_compressor.context_length == 98304
    assert agent.context_compressor.threshold_tokens == 73728, "75% of the window now"
    assert agent._config_context_length == agent.context_compressor._config_context_length == 98304
    assert _saved(home)["model"]["context_length"] == 98304, "Settings → Model shows the window now"

    # It leaves: the window grows back without a restart.
    host.windows[MODEL] = 262144
    assert ncm.follow_window(agent) == 262144 and agent.context_compressor.threshold_tokens == 196608
    assert _saved(home)["model"]["context_length"] == 262144

    # A model picked for this conversation alone runs in its own window; the person's model's stays saved.
    other = _agent(0.75, None, model="agent/gemma4:31b")
    assert ncm.follow_window(other) == 131072
    assert _saved(home)["model"] == {"default": PICK, "context_length": 262144}


def test_condensing_starts_at_75_percent_of_the_live_window_at_every_size(monkeypatch, tmp_path):
    host = Host(1048576)
    ncm = _kit(monkeypatch, host)
    nc_main = _nc_main(monkeypatch)
    home = tmp_path / "hermes"
    home.mkdir()
    nc_main._person_config(str(home))
    assert (_saved(home)["model"]["default"], _saved(home)["model"]["context_length"]) == (PICK, 1048576)
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("HERMES_MANAGED_DIR", str(MANAGED))
    from agent.agent_init import _parse_compression_config
    from hermes_cli.config import load_config

    config = load_config()
    assert config["compression"]["threshold"] == 0.75, "the person's Hermes starts at 75%"
    threshold = _parse_compression_config(types.SimpleNamespace(model=PICK, provider="custom"), config).threshold
    agent = _agent(threshold, config["model"]["context_length"])

    # Hermes's own 50% is raised to 75% only under 512K tokens; a Mac that gives a million holds 75% too.
    assert ncm.follow_window(agent) == 1048576
    assert agent.context_compressor.threshold_tokens == 786432
    for window in (262144, 131072, 98304):
        host.windows[MODEL] = window
        assert ncm.follow_window(agent) == window
        assert agent.context_compressor.threshold_tokens == int(window * 0.75), window
    # A setting the person changed is theirs.
    (home / "config.yaml").write_text(yaml.safe_dump({**_saved(home), "compression": {"threshold": 0.6}}))
    nc_main._person_config(str(home))
    assert _saved(home)["compression"]["threshold"] == 0.6


def test_the_last_window_known_stands_while_the_host_cannot_be_asked(monkeypatch, tmp_path):
    host = Host(262144)
    ncm = _kit(monkeypatch, host)
    monkeypatch.setattr(ncm, "LIVE_WAIT", 0.5)
    home = _home(monkeypatch, tmp_path, {"model": {"default": PICK, "context_length": 262144}})
    agent = _agent(0.75, 262144)
    assert ncm.follow_window(agent) == 262144

    host.windows[MODEL] = 98304
    host.fails = OSError("the host's socket is gone")
    assert ncm.follow_window(agent) == 262144, "the window the host last named"
    assert agent.context_compressor.context_length == 262144 and _saved(home)["model"]["context_length"] == 262144

    # A host slow to answer never holds a turn's start: the last window stands meanwhile, and its
    # answer, once it comes, is the next turn's.
    host.fails = None
    host.held.clear()
    began = time.monotonic()
    assert ncm.follow_window(agent) == 262144
    assert time.monotonic() - began < 2, "the turn waited on the host"
    host.held.set()
    deadline = time.monotonic() + 5
    while ncm.known_window(PICK) != 98304 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert ncm.follow_window(agent) == 98304


def test_hermes_starts_in_the_last_window_known_when_the_host_cannot_be_asked(monkeypatch, tmp_path):
    host = Host(262144)
    host.fails = OSError("the host's socket is gone")
    ncm = _kit(monkeypatch, host)
    nc_main = _nc_main(monkeypatch)
    home = tmp_path / "hermes"
    home.mkdir()
    (home / "config.yaml").write_text(yaml.safe_dump({"model": {"default": PICK, "nativecluster_pick": PICK,
                                                                 "context_length": 131072}}))
    nc_main._person_config(str(home))
    assert _saved(home)["model"]["context_length"] == 131072, "not a window of the package's in its place"
    # A model the window was not named for (another provider's, from an older config) starts in one
    # that holds Hermes's.
    (home / "config.yaml").write_text(yaml.safe_dump({"model": {"default": "nous/hermes-4-405b",
                                                                 "context_length": 131072}}))
    nc_main._person_config(str(home))
    assert _saved(home)["model"]["default"] == "agent"
    assert _saved(home)["model"]["context_length"] == ncm.WINDOW_UNKNOWN


def test_a_pinned_window_never_wins_over_the_hosts(monkeypatch):
    host = Host(98304)
    ncm = _kit(monkeypatch, host)
    from agent import context_pin
    from agent.model_metadata import get_model_context_length

    # While the host has said nothing, the pin is the last window it named.
    assert get_model_context_length(PICK, base_url=BASE_URL, provider="custom", config_context_length=262144) == 262144
    assert host.asked == 0, "a pin is read without asking the host"
    assert ncm.follow_window(_agent(0.75, 262144)) == 98304
    for provider in ("custom", "nativecluster", "custom:nativecluster"):
        assert get_model_context_length(PICK, base_url=BASE_URL, provider=provider,
                                        config_context_length=262144) == 98304, provider
    # So nothing claims a pin wins.
    context_pin._warned_pins.clear()
    assert context_pin.warn_once_on_pin_disagreement(PICK, BASE_URL, 262144) is False
