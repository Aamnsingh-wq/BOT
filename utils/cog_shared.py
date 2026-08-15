from __future__ import annotations

from typing import Any

import discord
from discord import app_commands
from discord.ext import commands

from config import (
    AUTO_ROLE_IDS,
    AUTO_ROLE_MIN_DAYS,
    BANNER_GIF,
    C,
    P,
    PREFIX,
    TICKET_TYPES,
    TICKET_WELCOME,
    _IA,
    _IC,
)
from core.bot import bot, footer, invite_cache, send_log, try_dm
from core.database import load_user_data, save_user_data
from utils.automod_helpers import (
    _am_action,
    _am_cfg,
    _am_is_whitelisted,
    _am_log,
    _audit_ban_tracker,
    _default_am_config,
    _get_audit_executor,
    _nuke_ban_tracker,
    _nuke_channel_tracker,
    _nuke_role_tracker,
    _rate_track,
    _raid_tracker,
    _spam_tracker,
    load_automod,
    save_automod,
)
from utils.checks import staff_check

def mod_embed(title: str, color: int, **fields: Any) -> discord.Embed:
    embed = discord.Embed(
        title=title,
        color=color,
        timestamp=discord.utils.utcnow(),
    )
    for name, value in fields.items():
        embed.add_field(name=name, value=value, inline=False)
    embed.set_footer(text=footer())
    return embed


def register_module_commands(bot_instance: commands.Bot, namespace: dict[str, Any]) -> None:
    for value in namespace.values():
        if isinstance(value, commands.Command):
            if bot_instance.get_command(value.name) is None:
                bot_instance.add_command(value)


async def register_module_app_commands(
    bot_instance: commands.Bot,
    namespace: dict[str, Any],
) -> None:
    for value in namespace.values():
        if isinstance(value, app_commands.Command):
            bot_instance.tree.add_command(value)


def _bot_icon() -> str | None:
    return bot.user.display_avatar.url if bot.user else None
