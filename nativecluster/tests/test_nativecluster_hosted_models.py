"""Hermes 1.0 on NativeCluster thinks on the group's models alone (Pablo, 2026-12-10: "we want to keep
all model calls local, no cloud calls"), and its window keeps the person's preferences.

The kit's transport takes every OpenAI client to the host whatever its URL, but Hermes 1.0 reaches
hosted models in ways it does not see: a client of another SDK (Anthropic's, boto3's) for a
`/model --provider`, delegation or a cron job's own provider; speech, whose default is Microsoft's
Edge voices and whose window may call a voice service itself; a config backend that sets the
package's settings aside; and the pet maker's image models. The new window's welcome and tips are
remembered in a preferences file NativeCluster's web view never reached, so they came back at
every open.

    python -m pytest nativecluster/tests   (from the fork's root)
"""

import asyncio
import json
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

MANAGED = ROOT / "nativecluster" / "managed"
GROUP = "http://models.nativecluster.invalid/v1"
# Keys a person may hold for hosted services (shapes alone).
KEYS = {"ANTHROPIC_API_KEY": "sk-ant-not-real", "OPENROUTER_API_KEY": "sk-or-not-real",
        "OPENAI_API_KEY": "sk-not-real", "AWS_ACCESS_KEY_ID": "AKIANOTREAL", "AWS_SECRET_ACCESS_KEY": "not-real"}


@pytest.fixture
def on_nativecluster(monkeypatch, tmp_path):
    """Hermes as nc_main.py starts it, for a person who holds hosted keys and asks for hosted speech."""
    home = tmp_path / "hermes"
    home.mkdir()
    (home / "config.yaml").write_text(
        "model:\n  default: agent\n"
        "tts:\n  provider: openai\n"
        "voice:\n  client_direct: true\n  voice_chat_mode: gpt-live\n", encoding="utf-8")
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("NC_HERMES", "1")
    monkeypatch.setenv("HERMES_MANAGED_DIR", str(MANAGED))
    monkeypatch.delenv("HERMES_CONFIG_BACKEND", raising=False)
    for key, value in KEYS.items():
        monkeypatch.setenv(key, value)
    from hermes_cli import managed_scope

    managed_scope.invalidate_managed_cache()
    yield home
    managed_scope.invalidate_managed_cache()


def test_the_agent_resolves_the_groups_route_and_no_other(on_nativecluster):
    from hermes_cli.runtime_provider import resolve_runtime_provider

    assert resolve_runtime_provider()["base_url"] == GROUP
    assert resolve_runtime_provider(requested="nativecluster")["base_url"] == GROUP
    for hosted in ("anthropic", "openrouter", "bedrock", "moa"):
        with pytest.raises(ValueError, match="not offered on NativeCluster"):
            resolve_runtime_provider(requested=hosted)


def test_a_helper_task_reaches_the_group_and_never_a_hosted_provider(on_nativecluster):
    from agent.auxiliary_client import resolve_provider_client

    client, _ = resolve_provider_client("main", model="agent")
    assert client is not None
    assert str(client.base_url).rstrip("/") == GROUP
    for hosted in ("anthropic", "openrouter", "gemini"):
        assert resolve_provider_client(hosted, model="any") == (None, None), hosted


def test_speech_stays_off_whatever_the_person_sets(on_nativecluster):
    from speech.voice.client_config import resolve_client_voice_config
    from speech.voice.live import resolve_gpt_live_status
    from tools.tts_tool import check_tts_requirements, text_to_speech_tool

    assert check_tts_requirements() is False
    assert "error" in json.loads(text_to_speech_tool("hello"))
    voice = resolve_client_voice_config(True)
    assert voice["tts"]["mode"] == "relay" and voice["stt"]["mode"] == "relay", "the window holds no voice key"
    assert resolve_gpt_live_status()["mode"] == "chained", "never OpenAI's live voice"


def test_a_persons_env_cannot_set_the_packages_settings_aside(on_nativecluster, monkeypatch):
    (on_nativecluster / ".env").write_text("HERMES_CONFIG_BACKEND=remote\n", encoding="utf-8")
    monkeypatch.setenv("HERMES_CONFIG_BACKEND", "file")  # restored after the test
    from hermes_cli.config_backend import get_config_backend
    from hermes_cli.env_loader import load_hermes_dotenv
    from hermes_cli.managed_scope import load_managed_config

    load_hermes_dotenv()
    assert get_config_backend().honors_managed_config()
    assert load_managed_config()["model"]["provider"] == "nativecluster"


def test_a_scanned_document_is_never_sent_to_hosted_ocr(on_nativecluster, monkeypatch):
    monkeypatch.setenv("FIRECRAWL_API_KEY", "fc-not-real")
    from tools import read_extract

    enabled, _, _ = read_extract._hosted_ocr_config()
    assert enabled is False


def test_no_pet_is_drawn_by_a_hosted_image_model(on_nativecluster):
    from agent.pet.generate import imagegen

    assert imagegen.list_sprite_providers() == []
    with pytest.raises(imagegen.GenerationError):
        imagegen.resolve_provider(require_references=False)


def _nc_main(monkeypatch, desktop: Path):
    kit = types.ModuleType("nativecluster")
    vars(kit).update(otherwise_acting_for=lambda *a, **k: None, person_of=lambda scope: scope.get("nc_person", ""),
                     base_path=lambda: "")
    monkeypatch.setitem(sys.modules, "nativecluster", kit)
    monkeypatch.syspath_prepend(str(ROOT / "nativecluster"))
    sys.modules.pop("nc_main", None)
    import nc_main

    monkeypatch.setattr(nc_main, "DESKTOP", str(desktop))
    return nc_main


def _ask(front, method, path, body=b""):
    sent = []

    async def send(m):
        sent.append(m)

    async def receive():
        return {"type": "http.request", "body": body}

    scope = {"type": "http", "path": path, "method": method, "headers": [(b"host", b"hermes")], "nc_person": "p_1"}
    asyncio.run(front(scope, receive, send))
    return sent[0]["status"], b"".join(m.get("body", b"") for m in sent[1:])


def test_the_window_keeps_its_preferences_between_opens(on_nativecluster, monkeypatch, tmp_path):
    desktop = tmp_path / "desktop"
    desktop.mkdir()
    (desktop / "index.html").write_text("<html><head></head><body></body></html>", encoding="utf-8")
    nc_main = _nc_main(monkeypatch, desktop)

    async def hermes(scope, receive, send):
        raise AssertionError("the window's preferences never reach Hermes's own routes")

    front = nc_main.Front(hermes, "token", "p_1", "<html></html>")
    seen = json.dumps({"firstTimeSplash": "seen"})
    status, out = _ask(front, "PATCH", "/nc/ui-preferences",
                       json.dumps({"values": {"hermes.desktop.guidance.v1": seen}}).encode())
    assert status == 200 and json.loads(out)["values"]["hermes.desktop.guidance.v1"] == seen

    # The next open: a new process, its page served with them before the window reads anything.
    again = _nc_main(monkeypatch, desktop).Front(hermes, "token", "p_1", "<html></html>")
    status, page = _ask(again, "GET", "/")
    assert status == 200
    boot = page.decode().split("window.__NC_UI_PREFERENCES__ = ", 1)[1].split("</script>", 1)[0]
    assert json.loads(boot)["values"]["hermes.desktop.guidance.v1"] == seen
    assert (on_nativecluster / "ui-preferences.json").is_file(), "kept in the person's own Hermes folder"
