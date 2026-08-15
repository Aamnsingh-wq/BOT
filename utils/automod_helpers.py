from __future__ import annotations

import datetime
import json
import os
import time as _time
from typing import Any

import discord

from utils.constants import LOG_CH_ID

AUTOMOD_FILE = os.getenv("AUTOMOD_FILE", "automod.json")

_spam_tracker: dict[int, dict[int, list[float]]] = {}
_raid_tracker: dict[int, list[float]] = {}
_nuke_channel_tracker: dict[int, dict[int, list[float]]] = {}
_nuke_role_tracker: dict[int, dict[int, list[float]]] = {}
_nuke_ban_tracker: dict[int, dict[int, list[float]]] = {}
_audit_ban_tracker: dict[int, dict[int, list[float]]] = {}


def _default_am_config() -> dict[str, Any]:
    return {
        "enabled": False,
        "log_channel": None,
        "quarantine_role": None,
        "quarantined": {},
        "whitelist": {"users": [], "roles": [], "channels": []},
        "anti_spam": {
            "enabled": False,
            "threshold": 5,
            "window": 5,
            "action": "mute",
            "mute_duration": 10,
        },
        "anti_mention": {
            "enabled": False,
            "threshold": 5,
            "action": "mute",
            "mute_duration": 10,
        },
        "anti_raid": {
            "enabled": False,
            "join_threshold": 10,
            "join_window": 10,
            "action": "lockdown",
            "raid_active": False,
        },
        "anti_role": {"enabled": False, "threshold": 3, "window": 10, "action": "ban"},
        "anti_channel": {"enabled": False, "threshold": 3, "window": 10, "action": "ban"},
        "anti_nuke": {
            "enabled": False,
            "window": 10,
            "ban_threshold": 3,
            "channel_threshold": 3,
            "role_threshold": 3,
            "action": "ban",
        },
        "anti_ban": {"enabled": False, "threshold": 3, "window": 10, "action": "quarantine"},
        "anti_link": {
            "enabled": False,
            "action": "delete",
            "allow_discord_invites": False,
            "whitelist_links": [],
        },
        "anti_badwords": {"enabled": False, "action": "delete", "words": []},
        "anti_caps": {
            "enabled": False,
            "min_length": 10,
            "threshold": 70,
            "action": "delete",
        },
        "anti_everyone": {"enabled": False, "action": "delete"},
    }


def load_automod() -> dict[str, Any]:
    if not os.path.exists(AUTOMOD_FILE):
        return {}
    try:
        with open(AUTOMOD_FILE, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
            return payload if isinstance(payload, dict) else {}
    except (OSError, ValueError, json.JSONDecodeError):
        return {}


def save_automod(data: dict[str, Any]) -> None:
    with open(AUTOMOD_FILE, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, ensure_ascii=False)
        handle.write("\n")


def _am_cfg(guild_id: int) -> dict[str, Any]:
    data = load_automod()
    return data.setdefault(str(guild_id), _default_am_config())


def _rate_track(
    tracker: dict[int, dict[int, list[float]]],
    guild_id: int,
    user_id: int,
    window: float,
) -> int:
    now = _time.time()
    tracker.setdefault(guild_id, {}).setdefault(user_id, [])
    tracker[guild_id][user_id] = [
        stamp for stamp in tracker[guild_id][user_id] if now - stamp < window
    ]
    tracker[guild_id][user_id].append(now)
    return len(tracker[guild_id][user_id])


def _am_is_whitelisted(
    cfg: dict[str, Any],
    member: discord.Member,
    channel: discord.abc.GuildChannel | None = None,
) -> bool:
    wl = cfg.get("whitelist", {})
    if member.id in wl.get("users", []):
        return True
    if channel and channel.id in wl.get("channels", []):
        return True
    role_ids = set(wl.get("roles", []))
    if role_ids and any(role.id in role_ids for role in member.roles):
        return True
    if member.guild_permissions.administrator:
        return True
    return False


async def _get_audit_executor(
    guild: discord.Guild,
    action: discord.AuditLogAction,
) -> discord.User | None:
    try:
        async for entry in guild.audit_logs(limit=1, action=action):
            return entry.user
    except (discord.Forbidden, discord.HTTPException):
        return None
    return None


async def _am_log(guild: discord.Guild, embed: discord.Embed) -> None:
    cfg = _am_cfg(guild.id)
    channel_id = cfg.get("log_channel") or LOG_CH_ID
    channel = guild.get_channel(channel_id)
    if channel is None:
        return
    try:
        await channel.send(embed=embed)
    except discord.Forbidden:
        pass


async def _am_action(
    guild: discord.Guild,
    member: discord.Member,
    action: str,
    reason: str,
    mute_duration: int = 10,
) -> str:
    action = (action or "warn").lower()
    try:
        if action == "delete":
            return "deleted"
        if action == "warn":
            return "warned"
        if action == "mute":
            until = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=mute_duration)
            await member.timeout(until, reason=reason)
            return f"muted ({mute_duration}m)"
        if action == "kick":
            await member.kick(reason=reason)
            return "kicked"
        if action == "ban":
            await member.ban(reason=reason, delete_message_days=0)
            return "banned"
        if action == "quarantine":
            cfg = _am_cfg(guild.id)
            role_id = cfg.get("quarantine_role")
            role = guild.get_role(role_id) if role_id else None
            if role is None:
                role = discord.utils.get(guild.roles, name="Quarantined")
            if role is None:
                role = await guild.create_role(name="Quarantined", reason="AutoMod quarantine role")
                cfg["quarantine_role"] = role.id
                data = load_automod()
                data[str(guild.id)] = cfg
                save_automod(data)
            saved_roles = [r.id for r in member.roles if r != guild.default_role]
            cfg.setdefault("quarantined", {})[str(member.id)] = saved_roles
            data = load_automod()
            data[str(guild.id)] = cfg
            save_automod(data)
            await member.edit(roles=[role], reason=reason)
            return "quarantined"
    except discord.Forbidden:
        return f"{action} (failed — missing permissions)"
    except discord.HTTPException:
        return f"{action} (failed — API error)"
    return action
