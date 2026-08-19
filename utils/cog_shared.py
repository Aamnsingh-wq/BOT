"""
Shared helpers used by Discord Cogs.

This module contains:
- Common configuration exports
- Shared Discord bot helpers
- Permission checks
- Embed helpers
- Prefix/slash-command registration helpers
- AutoMod helper exports
- Common wallet/user-data helpers

Keep this module free of Cog-specific business logic.
"""

from __future__ import annotations

from typing import Any

import discord
from discord import app_commands
from discord.ext import commands

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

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

# ---------------------------------------------------------------------------
# Core bot helpers
# ---------------------------------------------------------------------------

from core.bot import (
    bot,
    footer,
    invite_cache,
    send_log,
    try_dm,
)

# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------

from core.database import (
    load_user_data,
    save_user_data,
)

# ---------------------------------------------------------------------------
# AutoMod helpers
# ---------------------------------------------------------------------------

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

# ---------------------------------------------------------------------------
# Permission helpers
# ---------------------------------------------------------------------------

from utils.checks import staff_check


# ===========================================================================
# EMBED HELPERS
# ===========================================================================

def mod_embed(
    title: str,
    color: int,
    **fields: Any,
) -> discord.Embed:
    """
    Create a standard moderation-style embed.

    Example:
        embed = mod_embed(
            "🛡️ Moderation",
            C["brand"],
            User="John",
            Action="Warn",
        )
    """

    embed = discord.Embed(
        title=title,
        color=color,
        timestamp=discord.utils.utcnow(),
    )

    for name, value in fields.items():
        embed.add_field(
            name=str(name),
            value=str(value),
            inline=False,
        )

    try:
        embed.set_footer(text=footer())
    except Exception:
        # The footer helper should normally always work, but shared utility
        # functions should never prevent an embed from being created.
        pass

    return embed


# ===========================================================================
# PREFIX COMMAND REGISTRATION
# ===========================================================================

def register_module_commands(
    bot_instance: commands.Bot,
    namespace: dict[str, Any],
) -> None:
    """
    Register module-level prefix commands.

    Some of the existing Cogs define commands like:

        @commands.command(name="ping")
        async def ping_cmd(...):
            ...

    Those commands are not automatically attached just because the function
    exists in a Cog module.

    This helper explicitly discovers commands from the module namespace and
    adds them to the supplied Bot.

    Duplicate commands are skipped.
    """

    if bot_instance is None:
        raise ValueError("bot_instance cannot be None")

    if not isinstance(namespace, dict):
        raise TypeError("namespace must be a dictionary")

    for value in namespace.values():

        if not isinstance(value, commands.Command):
            continue

        # Avoid registering the exact same command more than once.
        existing = bot_instance.get_command(value.name)

        if existing is not None:
            continue

        try:
            bot_instance.add_command(value)
        except commands.CommandRegistrationError:
            # Another loader may have registered the command between the
            # lookup above and add_command().
            continue


# ===========================================================================
# APPLICATION / SLASH COMMAND REGISTRATION
# ===========================================================================

def register_module_app_commands(
    bot_instance: commands.Bot,
    namespace: dict[str, Any],
) -> None:
    """
    Register module-level application commands.

    Commands defined as:

        @app_commands.command(...)
        async def command(...):
            ...

    are explicitly added to the bot's command tree.

    This function is intentionally synchronous because tree.add_command()
    itself is synchronous.

    Duplicate command names are skipped.
    """

    if bot_instance is None:
        raise ValueError("bot_instance cannot be None")

    if not isinstance(namespace, dict):
        raise TypeError("namespace must be a dictionary")

    tree = bot_instance.tree

    for value in namespace.values():

        if not isinstance(value, app_commands.Command):
            continue

        # Prevent duplicate registration.
        existing = tree.get_command(value.name)

        if existing is not None:
            continue

        try:
            tree.add_command(value)
        except app_commands.CommandAlreadyRegistered:
            # Another module may have registered the same command.
            continue


# ===========================================================================
# BOT ICON
# ===========================================================================

def _bot_icon() -> str | None:
    """
    Return the bot's current avatar URL.

    During startup bot.user may still be None, so this helper safely returns
    None instead of raising AttributeError.
    """

    try:
        if bot.user is None:
            return None

        return bot.user.display_avatar.url

    except (AttributeError, RuntimeError):
        return None


# ===========================================================================
# SAFE MEMBER / ROLE HELPERS
# ===========================================================================

def get_staff_role(
    guild: discord.Guild | None,
) -> discord.Role | None:
    """
    Return the configured staff role for a guild.
    """

    if guild is None:
        return None

    try:
        return guild.get_role(
            int(__import__("config").STAFF_ROLE_ID)
        )
    except (AttributeError, TypeError, ValueError):
        return None


def is_staff(
    member: discord.Member | None,
) -> bool:
    """
    Return True when a member is an administrator or has the configured
    staff role.

    This is a non-command version of staff_check().
    """

    if member is None:
        return False

    try:
        if member.guild_permissions.administrator:
            return True
    except AttributeError:
        return False

    role = get_staff_role(member.guild)

    if role is None:
        return False

    return role in getattr(member, "roles", [])


# ===========================================================================
# SAFE CHANNEL HELPERS
# ===========================================================================

async def safe_send_log(
    guild: discord.Guild | None,
    embed: discord.Embed,
) -> bool:
    """
    Send a log embed without allowing logging failures to break the command.

    Returns:
        True  -> log was sent
        False -> guild/channel unavailable or sending failed
    """

    if guild is None:
        return False

    try:
        await send_log(guild, embed)
        return True
    except Exception as exc:
        print(f"[cog_shared] Failed to send log: {exc!r}")
        return False


# ===========================================================================
# SAFE DM HELPER
# ===========================================================================

async def safe_dm(
    member: discord.Member | discord.User | None,
    **kwargs: Any,
) -> bool:
    """
    Send a DM safely.

    This wraps the project's existing try_dm() helper so individual Cogs
    don't need to duplicate Discord DM exception handling.
    """

    if member is None:
        return False

    try:
        return bool(await try_dm(member, **kwargs))
    except Exception as exc:
        print(f"[cog_shared] Failed to DM {member!r}: {exc!r}")
        return False


# ===========================================================================
# COMMAND CHECK HELPERS
# ===========================================================================

def staff_only() -> commands.Check:
    """
    Alias for the project's standard staff_check() decorator.

    Usage:

        @commands.command()
        @staff_only()
        async def example(ctx):
            ...
    """

    return staff_check()


# ===========================================================================
# COMMAND TREE HELPERS
# ===========================================================================

def has_app_command(
    bot_instance: commands.Bot,
    name: str,
) -> bool:
    """
    Check whether an application command already exists in the tree.
    """

    if bot_instance is None:
        return False

    if not name:
        return False

    return bot_instance.tree.get_command(name) is not None


def has_prefix_command(
    bot_instance: commands.Bot,
    name: str,
) -> bool:
    """
    Check whether a prefix command already exists.
    """

    if bot_instance is None:
        return False

    if not name:
        return False

    return bot_instance.get_command(name) is not None


# ===========================================================================
# EXPORT LIST
# ===========================================================================

__all__ = [
    # Config
    "AUTO_ROLE_IDS",
    "AUTO_ROLE_MIN_DAYS",
    "BANNER_GIF",
    "C",
    "P",
    "PREFIX",
    "TICKET_TYPES",
    "TICKET_WELCOME",
    "_IA",
    "_IC",

    # Core bot
    "bot",
    "footer",
    "invite_cache",
    "send_log",
    "try_dm",

    # Database
    "load_user_data",
    "save_user_data",

    # AutoMod
    "_am_action",
    "_am_cfg",
    "_am_is_whitelisted",
    "_am_log",
    "_audit_ban_tracker",
    "_default_am_config",
    "_get_audit_executor",
    "_nuke_ban_tracker",
    "_nuke_channel_tracker",
    "_nuke_role_tracker",
    "_rate_track",
    "_raid_tracker",
    "_spam_tracker",
    "load_automod",
    "save_automod",

    # Permissions
    "staff_check",
    "staff_only",
    "is_staff",
    "get_staff_role",

    # Embeds / registration
    "mod_embed",
    "register_module_commands",
    "register_module_app_commands",
    "_bot_icon",

    # Safe helpers
    "safe_send_log",
    "safe_dm",

    # Command checks
    "has_app_command",
    "has_prefix_command",
]