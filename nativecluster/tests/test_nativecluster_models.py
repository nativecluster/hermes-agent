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


def _picked(config, model):
    """*config* after its person picked *model* (what each of Hermes's ways to pick writes)."""
    return {**config, "model": {**config["model"], "default": model, "nativecluster_pick": model}}


def test_hermes_starts_on_the_groups_best_until_its_person_picks(monkeypatch, tmp_path):
    nc_main = _nc_main(monkeypatch, ANSWER)
    first = _start(nc_main, tmp_path, None)
    assert first["model"]["default"] == "agent/gemma4:31b"
    assert first["model"]["context_length"] == 262144, "the best's window, as the host names it"

    picked = _start(nc_main, tmp_path, _picked(first, "agent/qwen3.8:27b"))
    assert picked["model"]["default"] == "agent/qwen3.8:27b", "a pick the group offers is kept"
    assert picked["model"]["context_length"] == 131072, "the window follows the pick"

    for before in ("agent/gone:7b", "agent", "nous/hermes-4-405b"):
        again = _start(nc_main, tmp_path, _picked(first, before))
        assert again["model"]["default"] == "agent/gemma4:31b", before
        assert "nativecluster_pick" not in again["model"], before


def test_with_no_pick_hermes_follows_the_groups_best_as_it_changes(monkeypatch, tmp_path):
    # Pablo, 2026-11-13: "it also doesn't seem to remember our default model". Before 0.22.10 the
    # best a first start wrote (gemma4:12b-vision on a member's MacBook) was kept as if picked.
    nc_main = _nc_main(monkeypatch, ANSWER)
    first = _start(nc_main, tmp_path, {"model": {"default": "agent/qwen3.8:27b", "context_length": 131072}})
    assert first["model"]["default"] == "agent/gemma4:31b", "a default nobody picked is the group's best"
    better = {**ANSWER, "models": ["qwen3.8:27b", "gemma4:31b"]}
    nc_main = _nc_main(monkeypatch, better)
    again = _start(nc_main, tmp_path, None)
    assert again["model"]["default"] == "agent/qwen3.8:27b" and again["model"]["context_length"] == 131072


def test_a_pick_saved_by_hermes_survives_a_restart_while_the_best_changes(monkeypatch, tmp_path):
    nc_main = _nc_main(monkeypatch, ANSWER)
    monkeypatch.setenv("NC_HERMES", "1")
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    _start(nc_main, tmp_path, None)
    from hermes_cli import nativecluster_models as ncm
    from hermes_cli.model_switch import ModelSwitchResult, persist_model_selection

    # The composer's model menu and Settings → Model save a pick through this one shape.
    persist_model_selection(ModelSwitchResult(success=True, new_model="agent/qwen3.8:27b",
                                              target_provider=ncm.PROVIDER, base_url=ncm.BASE_URL,
                                              api_mode="chat_completions"), tmp_path / "config.yaml")
    nc_main = _nc_main(monkeypatch, {**ANSWER, "models": ["gemma4:12b-vision", "qwen3.8:27b", "gemma4:31b"],
                                     "windows": {**ANSWER["windows"], "gemma4:12b-vision": 65536}})
    restarted = _start(nc_main, tmp_path, None)
    assert restarted["model"]["default"] == "agent/qwen3.8:27b", "the pick stays the person's"
    assert restarted["model"]["context_length"] == 131072


def test_a_kit_that_calls_no_pick_offers_none(monkeypatch, tmp_path):
    nc_main = _nc_main(monkeypatch, ANSWER)
    sys.modules["nativecluster"].Models.model_for = lambda self, task, kind="chat": ""
    from hermes_cli import nativecluster_models as ncm

    assert ncm.offered() == [], "a pick would reach the kit as a task it does not know"
    assert ncm.provider_row("custom", "agent")["models"] == ["agent"]
    assert _start(nc_main, tmp_path, {"model": {"default": "agent/qwen3.8:27b"}})["model"]["default"] == "agent"


def test_a_pick_is_kept_while_the_host_names_no_model(monkeypatch, tmp_path):
    nc_main = _nc_main(monkeypatch, {"task": "agent", "models": [], "to_get": []})
    kept = _start(nc_main, tmp_path, {"model": {"default": "agent/qwen3.8:27b", "nativecluster_pick": "agent/qwen3.8:27b"}})
    assert kept["model"]["default"] == "agent/qwen3.8:27b"
    assert _start(nc_main, tmp_path, {"model": {"default": "agent/gemma4:31b"}})["model"]["default"] == "agent/gemma4:31b", \
        "and the last best, away from the office"
    assert _start(nc_main, tmp_path, {"model": {}})["model"]["default"] == "agent"


# Pablo, 2026-11-02, on Hermes 0.21.6's Settings → Model → Main model (provider
# "custom", model "agent"; on 0.22.6 provider "nativecluster" and "Set up
# provider", no model to pick): "currently hermes doesn't show our models in the
# model selection menu ... we need to modify it to show our models".

MANAGED = ROOT / "nativecluster" / "managed" / "config.yaml"


def _matches(row, provider):
    """apps/desktop/src/lib/model-options.ts's catalogProviderMatches: how
    Settings finds a saved provider's row."""
    return provider in (row["slug"], row["name"]) or provider in (row.get("aliases") or [])


def test_settings_find_the_groups_models_under_every_name_of_their_provider(monkeypatch):
    _kit(monkeypatch, ANSWER)
    from hermes_cli import nativecluster_models as ncm

    managed = yaml.safe_load(MANAGED.read_text())
    saved = {managed["model"]["provider"]} | {slot["provider"] for slot in managed["auxiliary"].values()}
    row = ncm.provider_row(managed["model"]["provider"], "agent/gemma4:31b")
    assert row["name"] == "NativeCluster", "the provider shows as NativeCluster, never custom"
    for provider in saved | {"custom", row["slug"]}:
        assert _matches(row, provider), provider
    assert row["models"] == ["agent/gemma4:31b", "agent/qwen3.8:27b"], "the host's list and order, best first"


def test_a_pick_gives_the_agent_its_models_window(monkeypatch):
    _kit(monkeypatch, ANSWER)
    monkeypatch.setenv("NC_HERMES", "1")
    from hermes_cli import nativecluster_models as ncm
    from hermes_cli.model_switch import ModelSwitchResult, model_selection_config_updates

    before = {"default": "agent/gemma4:31b", "provider": "nativecluster", "context_length": 262144}
    for provider, base_url in (("custom:nativecluster", ncm.BASE_URL), ("nativecluster", ""), ("custom", ncm.BASE_URL)):
        result = ModelSwitchResult(success=True, new_model="agent/qwen3.8:27b", target_provider=provider,
                                   base_url=base_url, api_mode="chat_completions")
        assert model_selection_config_updates(result, before)["context_length"] == 131072, provider
    unknown = ModelSwitchResult(success=True, new_model="agent/gemma4:26b-a4b", target_provider="custom:nativecluster",
                                base_url=ncm.BASE_URL)
    assert model_selection_config_updates(unknown, before)["context_length"] == ncm.WINDOW_UNKNOWN, \
        "a model not yet on this Mac: a window that holds Hermes's"


def test_hermes_reads_a_group_models_window_from_the_host(monkeypatch):
    _kit(monkeypatch, ANSWER)
    monkeypatch.setenv("NC_HERMES", "1")
    from agent.model_metadata import get_model_context_length
    from hermes_cli import nativecluster_models as ncm

    assert get_model_context_length("agent/qwen3.8:27b", base_url=ncm.BASE_URL, provider="nativecluster") == 131072
    assert get_model_context_length("agent", base_url=ncm.BASE_URL, provider="custom:nativecluster") == 262144, \
        "the task alone runs on its best"
    # model.context_length is only the last window the host named: the host's wins over it (0.22.12,
    # Pablo, 2026-11-23: "as given by nativecluster"; test_nativecluster_live_window.py).
    assert get_model_context_length("agent/qwen3.8:27b", base_url=ncm.BASE_URL, provider="nativecluster",
                                    config_context_length=70000) == 131072, "the host's window wins over a pin"


def test_the_helpers_provider_is_fixed_and_their_models_are_the_persons(monkeypatch, tmp_path):
    managed = yaml.safe_load(MANAGED.read_text())
    assert "fallback_providers" not in managed, "fallbacks among the group's models are the person's"
    for task, slot in managed["auxiliary"].items():
        assert slot["provider"] == "nativecluster" and "model" not in slot, task

    nc_main = _nc_main(monkeypatch, ANSWER)
    first = _start(nc_main, tmp_path, None)
    assert {task: first["auxiliary"][task]["model"] for task in managed["auxiliary"]} == {
        "compression": "agent", "approval": "assist", "title_generation": "assist", "vision": "agent"}
    first["auxiliary"]["compression"]["model"] = "agent/qwen3.8:27b"
    again = _start(nc_main, tmp_path, first)
    assert again["auxiliary"]["compression"]["model"] == "agent/qwen3.8:27b", "a person's pick is kept"


def test_a_fallback_is_one_of_the_groups_models(monkeypatch, tmp_path):
    nc_main = _nc_main(monkeypatch, ANSWER)
    ours = [{"provider": "custom:nativecluster", "model": "agent/qwen3.8:27b"},
            {"provider": "nativecluster", "model": "agent"}]
    hosted = {"provider": "openrouter", "model": "anthropic/claude-opus-4.8"}
    kept = _start(nc_main, tmp_path, {"fallback_providers": [ours[0], hosted, ours[1]],
                                      "fallback_model": hosted})
    assert kept["fallback_providers"] == ours, "a hand-written hosted fallback is dropped at a start"
    assert kept["fallback_model"] is None


def test_a_plain_pick_is_the_persons_and_the_next_start_keeps_it(monkeypatch, tmp_path):
    # Pablo, 2026-11-18: "whenever I open Hermes' it switches the model that I had been using. It
    # doesn't remember when I switch models." A plain pick (no --session, no --once) kept to its
    # session unless model.persist_switch_by_default was on, and it was off.
    nc_main = _nc_main(monkeypatch, {**ANSWER, "models": ["qwen3.8:27b", "gemma4:31b"]})
    monkeypatch.setenv("NC_HERMES", "1")
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    first = _start(nc_main, tmp_path, None)
    assert first["model"]["default"] == "agent/qwen3.8:27b"
    assert first["model"]["persist_switch_by_default"] is True
    from hermes_cli import nativecluster_models as ncm
    from hermes_cli.model_switch import ModelSwitchResult, persist_model_selection, resolve_persist_behavior

    assert resolve_persist_behavior(False, False) is True, "a plain pick persists"
    assert resolve_persist_behavior(False, True) is False, "--session keeps it to its session"
    assert resolve_persist_behavior(False, False, is_once=True) is False, "--once too"
    persist_model_selection(ModelSwitchResult(success=True, new_model="agent/gemma4:31b",
                                              target_provider=ncm.PROVIDER, base_url=ncm.BASE_URL,
                                              api_mode="chat_completions"), tmp_path / "config.yaml")
    picked = yaml.safe_load((tmp_path / "config.yaml").read_text())["model"]
    assert (picked["default"], picked["nativecluster_pick"]) == ("agent/gemma4:31b", "agent/gemma4:31b")
    restarted = _start(nc_main, tmp_path, None)
    assert restarted["model"]["default"] == "agent/gemma4:31b", "the next start keeps the person's pick"
    assert restarted["model"]["nativecluster_pick"] == "agent/gemma4:31b"


def test_a_person_who_turned_keeping_picks_off_keeps_it_off(monkeypatch, tmp_path):
    nc_main = _nc_main(monkeypatch, ANSWER)
    kept = _start(nc_main, tmp_path, {"model": {"persist_switch_by_default": False}})
    assert kept["model"]["persist_switch_by_default"] is False
