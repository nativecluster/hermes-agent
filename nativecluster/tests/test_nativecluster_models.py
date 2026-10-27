"""Hermes's model menu on NativeCluster offers the group's own models: those
the host names for the agent's task, each as ``agent/<model>``, the kit's form
for a person's pick, and nothing else; the agent starts on the group's best
until its person picks another (Pablo, 2026-10-26: "we need to add a model
selector at the bottom of the chat").

    python -m pytest nativecluster/tests   (from the fork's root)
"""

import sys
import types
from pathlib import Path

import hermes_yaml as yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

ANSWER = {
    "task": "agent",
    "kind": "chat",
    "models": ["gemma4:31b", "qwen3.8:27b", "gemma4:4b-small"],
    "to_get": ["gemma4:26b-a4b"],
    "windows": {"gemma4:31b": 262144, "qwen3.8:27b": 131072, "gemma4:4b-small": 32768},
}


def _kit(monkeypatch, answer):
    """A stand-in for NativeCluster's kit (the package carries it in vendor/)."""
    kit = types.ModuleType("nativecluster")
    asked = []

    class Models:
        def model_for(self, task, kind="chat", want=""):
            return want

        def answer(self, task, kind="chat"):
            asked.append((task, kind))
            if isinstance(answer, Exception):
                raise answer
            return answer

        def window(self, task):
            return 0

    kit.Models = Models
    kit.models = lambda: Models()
    kit.otherwise_acting_for = lambda *a, **k: None
    kit.person_of = lambda scope: ""
    monkeypatch.setitem(sys.modules, "nativecluster", kit)
    return asked


def test_the_menu_offers_the_groups_models_that_hold_hermess_window(monkeypatch):
    asked = _kit(monkeypatch, ANSWER)
    from hermes_cli import nativecluster_models as ncm

    assert ncm.offered() == ["gemma4:31b", "qwen3.8:27b"], "a model whose window here is under Hermes's is left out"
    assert asked[0] == ("agent", "chat")
    assert ncm.window() == 131072, "the smallest window among the offered, so either pick fits"
    row = ncm.provider_row("nativecluster", "agent/qwen3.8:27b")
    assert (row["slug"], row["name"], row["is_current"]) == ("custom:nativecluster", "NativeCluster", True)
    assert row["models"] == ["agent/gemma4:31b", "agent/qwen3.8:27b"]
    assert row["api_url"] == "http://models.nativecluster.invalid/v1"


def test_a_pick_the_group_no_longer_offers_stays_shown(monkeypatch):
    _kit(monkeypatch, ANSWER)
    from hermes_cli import nativecluster_models as ncm

    assert ncm.provider_row("custom", "agent/gone:7b")["models"][-1] == "agent/gone:7b"
    assert "agent" not in ncm.provider_row("custom", "agent")["models"], "the task alone is no model to list"


def test_a_host_that_cannot_be_asked_offers_nothing(monkeypatch):
    _kit(monkeypatch, OSError("no host"))
    from hermes_cli import nativecluster_models as ncm

    assert ncm.offered() == []
    assert ncm.provider_row()["models"] == []


def test_the_models_payload_holds_the_groups_row_alone(monkeypatch):
    _kit(monkeypatch, ANSWER)
    monkeypatch.setenv("NC_HERMES", "1")
    from hermes_cli import inventory

    ctx = inventory.ConfigContext(current_provider="custom", current_model="agent/gemma4:31b",
                                  current_base_url="http://models.nativecluster.invalid/v1",
                                  user_providers={}, custom_providers=[])
    payload = inventory.build_models_payload(ctx, picker_hints=True)
    assert [p["name"] for p in payload["providers"]] == ["NativeCluster"], "no hosted provider, no Mixture of Agents"
    assert payload["model"] == "agent/gemma4:31b"


def _nc_main(monkeypatch, answer):
    _kit(monkeypatch, answer)
    monkeypatch.syspath_prepend(str(ROOT / "nativecluster"))
    sys.modules.pop("nc_main", None)
    import nc_main

    return nc_main


def _start(nc_main, tmp_path, config):
    if config is not None:
        (tmp_path / "config.yaml").write_text(yaml.safe_dump(config))
    nc_main._person_config(str(tmp_path))
    return yaml.safe_load((tmp_path / "config.yaml").read_text())


def test_hermes_starts_on_the_groups_best_until_its_person_picks(monkeypatch, tmp_path):
    nc_main = _nc_main(monkeypatch, ANSWER)
    first = _start(nc_main, tmp_path, None)
    assert first["model"]["default"] == "agent/gemma4:31b"
    assert first["model"]["context_length"] == 65536

    picked = _start(nc_main, tmp_path, {**first, "model": {**first["model"], "default": "agent/qwen3.8:27b"}})
    assert picked["model"]["default"] == "agent/qwen3.8:27b", "a pick the group offers is kept"

    for before in ("agent/gone:7b", "agent", "nous/hermes-4-405b"):
        again = _start(nc_main, tmp_path, {**first, "model": {**first["model"], "default": before}})
        assert again["model"]["default"] == "agent/gemma4:31b", before


def test_a_kit_that_calls_no_pick_offers_none(monkeypatch, tmp_path):
    nc_main = _nc_main(monkeypatch, ANSWER)
    sys.modules["nativecluster"].Models.model_for = lambda self, task, kind="chat": ""
    from hermes_cli import nativecluster_models as ncm

    assert ncm.offered() == [], "a pick would reach the kit as a task it does not know"
    assert ncm.provider_row("custom", "agent")["models"] == ["agent"]
    assert _start(nc_main, tmp_path, {"model": {"default": "agent/qwen3.8:27b"}})["model"]["default"] == "agent"


def test_a_pick_is_kept_while_the_host_names_no_model(monkeypatch, tmp_path):
    nc_main = _nc_main(monkeypatch, {"task": "agent", "models": [], "to_get": []})
    kept = _start(nc_main, tmp_path, {"model": {"default": "agent/qwen3.8:27b"}})
    assert kept["model"]["default"] == "agent/qwen3.8:27b"
    assert _start(nc_main, tmp_path, {"model": {}})["model"]["default"] == "agent"
