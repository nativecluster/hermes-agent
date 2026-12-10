"""A window chat's agent is told that messaging is set up on the window's Messaging page, Telegram by
its Quick setup QR code, and never asks for a token in the chat (H8, 2026-11-18), in the system
prompt the model actually receives.

    python -m pytest nativecluster/tests/e2e   (from the fork's root)
"""


def test_a_window_chats_model_is_told_where_messaging_is_set_up(start_hermes):
    h = start_hermes()
    w = h.browser_window()
    w.do("open")
    sid = w.new_chat(str(h.data / "Files"))
    w.submit(sid, "How can your reports reach me on Telegram?")
    w.reply(sid)
    system = " ".join(str(m.get("content")) for m in h.host.model_bodies[0]["messages"] if m.get("role") == "system")
    assert "Quick setup" in system and "@BotFather" in system and "Never ask for a token" in system
