"""NativeCluster: a Telegram bot made by the window's Quick setup delivers to its person at once.

Quick setup makes the bot and detects its owner's Telegram user id (hermes_cli/telegram_managed_bot.py
``owner_user_id``), but a scheduled job's report to Telegram had no home channel until the person
sent /sethome to the bot, which nothing told them (Pablo, 2026-11-18: "I had to do /sethome after
initiating which the agent didn't know but it seems to work"). On NativeCluster the owner's private
chat with the bot (a private chat's id is the person's user id) becomes Telegram's home channel as
the setup is applied, written as /sethome writes it (gateway/slash_commands.py
``_handle_set_home_command``), unless a home channel is set already. /sethome in another chat still
moves it there.
"""
from __future__ import annotations

import os


def keep_owner_as_home(owner_user_id, allowed_user_ids) -> bool:
    """Make the bot owner's private chat Telegram's home channel, in the active profile, when the
    owner is one of the bot's allowed users and no home channel is set; whether it did."""
    owner = str(owner_user_id or "").strip()
    if os.environ.get("NC_HERMES") != "1" or not owner or owner not in {str(u) for u in allowed_user_ids}:
        return False
    from hermes_cli.config import load_config, load_env, save_env_value

    telegram = (load_config().get("platforms") or {}).get("telegram") or {}
    if telegram.get("home_channel") or str(load_env().get("TELEGRAM_HOME_CHANNEL") or "").strip():
        return False
    from gateway.config import HomeChannel, Platform, persist_home_channel

    persist_home_channel(HomeChannel(platform=Platform.TELEGRAM, chat_id=owner, name="Telegram", user_id=owner))
    # The legacy env var cron delivery and setup still read, as /sethome keeps it.
    save_env_value("TELEGRAM_HOME_CHANNEL", owner)
    return True
