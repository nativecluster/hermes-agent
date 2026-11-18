"""On NativeCluster the agent sends its person to the window's Messaging page to connect a
messaging platform, Telegram by its Quick setup QR code, and never asks for a token in the chat
(H8, 2026-11-18: asked how reports could reach Pablo on Telegram, the agent said "create a bot with
@BotFather … paste that token here", while the window's Messaging → Telegram page made the bot from a
QR code). The package's managed settings carry it, for the window's own sessions alone.

    python -m pytest nativecluster/tests   (from the fork's root)
"""

import sys
from pathlib import Path
from types import SimpleNamespace

import hermes_yaml as yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

MANAGED = ROOT / "nativecluster" / "managed" / "config.yaml"


def _hint(platform):
    from agent.system_prompt import platform_hint

    overrides = yaml.safe_load(MANAGED.read_text(encoding="utf-8")).get("platform_hints") or {}
    return platform_hint(SimpleNamespace(platform=platform, _platform_hint_overrides=overrides))


def test_the_window_sends_messaging_setup_to_its_messaging_page():
    hint = _hint("desktop")
    assert "Messaging" in hint and "Quick setup" in hint and "QR code" in hint
    assert "never" in hint.lower() and "token" in hint and "chat" in hint
    assert "fallback" in hint
    assert "scheduled reports" in hint and "/sethome" in hint


def test_a_job_delivering_to_telegram_carries_no_setup_guidance():
    assert "Quick setup" not in _hint("telegram")
