import discord
from discord.ext import commands

import asyncio
import datetime
import io
import json
import re
import time as _tm

from config import (
    PREFIX,
    LOG_CH_ID,
    STAFF_ROLE_ID,
    C,
)
from core.database import (
    load_data,
    save_data,
)


# ============================================================================
# AUTOMOD STORAGE
# ============================================================================

AUTOMOD_FILE = "automod.json"


def load_automod():
    try:
        with open(
            AUTOMOD_FILE,
            "r",
            encoding="utf-8",
        ) as f:
            data = json.load(f)

        if isinstance(data, dict):
            return data

    except (
        FileNotFoundError,
        json.JSONDecodeError,
        OSError,
    ):
        pass

    return {}


def save_automod(data):
    try:
        with open(
            AUTOMOD_FILE,
            "w",
            encoding="utf-8",
        ) as f:
            json.dump(
                data,
                f,
                indent=2,
                ensure_ascii=False,
            )
    except OSError as e:
        print(
            f"[AUTOMOD] Failed to save configuration: {e}"
        )


def _default_am_config():
    return {
        "enabled": False,

        "log_channel": None,

        "quarantine_role": None,

        "quarantined": {},

        "whitelist": {
            "users": [],
            "roles": [],
            "channels": [],
        },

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

        "anti_role": {
            "enabled": False,
            "threshold": 3,
            "window": 10,
            "action": "ban",
        },

        "anti_channel": {
            "enabled": False,
            "threshold": 3,
            "window": 10,
            "action": "ban",
        },

        "anti_nuke": {
            "enabled": False,
            "ban_threshold": 3,
            "channel_threshold": 3,
            "role_threshold": 3,
            "window": 10,
            "action": "ban",
        },

        "anti_ban": {
            "enabled": False,
            "threshold": 3,
            "window": 10,
            "action": "ban",
        },

        "anti_link": {
            "enabled": False,
            "action": "delete",
        },

        "anti_badwords": {
            "enabled": False,
            "words": [],
            "action": "delete",
        },

        "anti_caps": {
            "enabled": False,
            "threshold": 70,
            "action": "delete",
        },

        "anti_everyone": {
            "enabled": False,
            "action": "delete",
        },
    }


def _am_cfg(guild_id):
    data = load_automod()

    gid = str(guild_id)

    default = _default_am_config()

    existing = data.get(
        gid,
        {},
    )

    if not isinstance(existing, dict):
        existing = {}

    # Merge missing configuration keys without destroying existing settings.
    for key, value in default.items():

        if key not in existing:
            existing[key] = value

        elif isinstance(value, dict):

            if not isinstance(
                existing[key],
                dict,
            ):
                existing[key] = value.copy()

            else:

                for sub_key, sub_value in value.items():

                    if sub_key not in existing[key]:
                        existing[key][sub_key] = sub_value

    data[gid] = existing

    return existing


# ============================================================================
# RUNTIME TRACKERS
# ============================================================================

_spam_tracker = {}

_raid_tracker = {}

_mention_tracker = {}

_role_delete_tracker = {}

_channel_delete_tracker = {}

_ban_tracker = {}

_nuke_tracker = {}


# ============================================================================
# HELPERS
# ============================================================================

def _am_status_line(enabled: bool) -> str:
    return (
        "🟢 Enabled"
        if enabled
        else "🔴 Disabled"
    )


def _am_is_whitelisted(
    cfg,
    member,
    channel=None,
):
    whitelist = cfg.get(
        "whitelist",
        {},
    )

    user_ids = whitelist.get(
        "users",
        [],
    )

    role_ids = whitelist.get(
        "roles",
        [],
    )

    channel_ids = whitelist.get(
        "channels",
        [],
    )

    if str(member.id) in {
        str(x)
        for x in user_ids
    }:
        return True

    if channel is not None:

        if str(channel.id) in {
            str(x)
            for x in channel_ids
        }:
            return True

    for role in getattr(
        member,
        "roles",
        [],
    ):

        if str(role.id) in {
            str(x)
            for x in role_ids
        }:
            return True

    return False


async def _am_log(
    guild,
    embed,
):
    """
    Send an AutoMod log to the configured channel.
    """

    try:

        cfg = _am_cfg(
            guild.id
        )

        channel_id = cfg.get(
            "log_channel"
        )

        if not channel_id:
            channel_id = LOG_CH_ID

        channel = guild.get_channel(
            channel_id
        )

        if channel is None:

            try:
                channel = await guild.fetch_channel(
                    channel_id
                )
            except Exception:
                return

        await channel.send(
            embed=embed
        )

    except Exception as e:

        print(
            f"[AUTOMOD] Log error: {e}"
        )


async def _am_get_quarantine_role(
    guild,
):
    """
    Get or create the AutoMod quarantine role.
    """

    cfg = _am_cfg(
        guild.id
    )

    role_id = cfg.get(
        "quarantine_role"
    )

    if role_id:

        role = guild.get_role(
            role_id
        )

        if role is not None:
            return role

    # Create only when needed.
    try:

        role = await guild.create_role(
            name="AutoMod Quarantine",
            reason="AutoMod: quarantine role",
        )

        # Apply the role to channels so quarantined users cannot send
        # messages.
        for channel in guild.channels:

            try:

                overwrite = channel.overwrites_for(
                    role
                )

                overwrite.send_messages = False
                overwrite.add_reactions = False
                overwrite.connect = False

                await channel.set_permissions(
                    role,
                    overwrite=overwrite,
                    reason="AutoMod: quarantine permissions",
                )

            except Exception:
                pass

        data = load_automod()

        data.setdefault(
            str(guild.id),
            _default_am_config(),
        )[
            "quarantine_role"
        ] = role.id

        save_automod(
            data
        )

        return role

    except Exception as e:

        print(
            f"[AUTOMOD] Failed to create quarantine role: {e}"
        )

        return None


async def _am_quarantine(
    guild,
    member,
    reason,
):
    role = await _am_get_quarantine_role(
        guild
    )

    if role is None:
        return False

    try:

        await member.add_roles(
            role,
            reason=reason,
        )

        data = load_automod()

        cfg = data.setdefault(
            str(guild.id),
            _default_am_config(),
        )

        cfg.setdefault(
            "quarantined",
            {},
        )[
            str(member.id)
        ] = {
            "reason": reason,
            "time": datetime.datetime.now(
                datetime.timezone.utc
            ).isoformat(),
        }

        save_automod(
            data
        )

        return True

    except Exception as e:

        print(
            f"[AUTOMOD] Quarantine failed: {e}"
        )

        return False


async def _am_action(
    guild,
    member,
    action,
    reason,
    mute_duration=10,
):
    """
    Perform the configured moderation action.

    Existing action meanings are preserved:
        mute
        kick
        ban
        quarantine
    """

    action = str(
        action or "mute"
    ).lower()

    if action == "mute":

        try:

            duration = datetime.timedelta(
                minutes=float(
                    mute_duration
                )
            )

            await member.timeout(
                duration,
                reason=reason,
            )

            return "muted"

        except Exception:

            # Preserve the intended mute behavior while supporting older
            # Discord configurations where timeout may fail.
            try:

                role = await _am_get_quarantine_role(
                    guild
                )

                if role:
                    await member.add_roles(
                        role,
                        reason=reason,
                    )

                    return "muted"

            except Exception:
                pass

            return "failed to mute"

    if action == "kick":

        try:

            await member.kick(
                reason=reason
            )

            return "kicked"

        except Exception:

            return "failed to kick"

    if action == "ban":

        try:

            await member.ban(
                reason=reason,
                delete_message_days=0,
            )

            return "banned"

        except Exception:

            return "failed to ban"

    if action == "quarantine":

        success = await _am_quarantine(
            guild,
            member,
            reason,
        )

        return (
            "quarantined"
            if success
            else "failed to quarantine"
        )

    return "ignored"


# ============================================================================
# MESSAGE AUTOMOD
# ============================================================================

async def _automod_check_message(
    self,
    message: discord.Message,
) -> bool:

    if not message.guild:
        return False

    cfg = _am_cfg(
        message.guild.id
    )

    if not cfg.get(
        "enabled"
    ):
        return False

    member = message.author

    if _am_is_whitelisted(
        cfg,
        member,
        message.channel,
    ):
        return False

    # Do not moderate administrators.
    if getattr(
        member.guild_permissions,
        "administrator",
        False,
    ):
        return False

    now = datetime.datetime.now(
        datetime.timezone.utc
    ).timestamp()

    guild = message.guild

    # ========================================================================
    # ANTI-SPAM
    # ========================================================================

    as_cfg = cfg.get(
        "anti_spam",
        {},
    )

    if as_cfg.get(
        "enabled"
    ):

        threshold = int(
            as_cfg.get(
                "threshold",
                5,
            )
        )

        window = float(
            as_cfg.get(
                "window",
                5,
            )
        )

        _spam_tracker.setdefault(
            guild.id,
            {},
        ).setdefault(
            member.id,
            [],
        )

        _spam_tracker[
            guild.id
        ][
            member.id
        ] = [
            t
            for t in _spam_tracker[
                guild.id
            ][
                member.id
            ]
            if now - t < window
        ]

        _spam_tracker[
            guild.id
        ][
            member.id
        ].append(
            now
        )

        count = len(
            _spam_tracker[
                guild.id
            ][
                member.id
            ]
        )

        if count >= threshold:

            _spam_tracker[
                guild.id
            ][
                member.id
            ] = []

            mute_duration = as_cfg.get(
                "mute_duration",
                10,
            )

            result = await _am_action(
                guild,
                member,
                as_cfg.get(
                    "action",
                    "mute",
                ),
                "Anti-Spam: message flooding",
                mute_duration,
            )

            try:
                await message.delete()
            except Exception:
                pass

            try:

                await message.channel.send(
                    embed=discord.Embed(
                        description=(
                            f"🛡️ {member.mention} has been "
                            f"**{result}** for spamming."
                        ),
                        color=C["danger"],
                    ),
                    delete_after=6,
                )

            except Exception:
                pass

            embed = discord.Embed(
                title="🛡️ AutoMod — Anti-Spam",
                color=C["warn"],
                timestamp=datetime.datetime.now(
                    datetime.timezone.utc
                ),
            )

            embed.add_field(
                name="User",
                value=f"{member} (`{member.id}`)",
            )

            embed.add_field(
                name="Channel",
                value=message.channel.mention,
            )

            embed.add_field(
                name="Trigger",
                value=f"{count} msgs in {window}s",
            )

            embed.add_field(
                name="Action",
                value=result,
            )

            await _am_log(
                guild,
                embed,
            )

            return True

    # ========================================================================
    # ANTI-MENTION SPAM
    # ========================================================================

    am_cfg = cfg.get(
        "anti_mention",
        {},
    )

    if am_cfg.get(
        "enabled"
    ):

        mention_count = (
            len(
                message.mentions
            )
            + len(
                message.role_mentions
            )
        )

        threshold = int(
            am_cfg.get(
                "threshold",
                5,
            )
        )

        if mention_count >= threshold:

            mute_duration = am_cfg.get(
                "mute_duration",
                10,
            )

            result = await _am_action(
                guild,
                member,
                am_cfg.get(
                    "action",
                    "mute",
                ),
                (
                    "Anti-Mention: "
                    f"{mention_count} mentions in one message"
                ),
                mute_duration,
            )

            try:
                await message.delete()
            except Exception:
                pass

            try:

                await message.channel.send(
                    embed=discord.Embed(
                        description=(
                            f"🛡️ {member.mention} — "
                            "mention spam is not allowed!"
                        ),
                        color=C["danger"],
                    ),
                    delete_after=6,
                )

            except Exception:
                pass

            embed = discord.Embed(
                title="🛡️ AutoMod — Anti-Mention Spam",
                color=C["warn"],
                timestamp=datetime.datetime.now(
                    datetime.timezone.utc
                ),
            )

            embed.add_field(
                name="User",
                value=f"{member} (`{member.id}`)",
            )

            embed.add_field(
                name="Channel",
                value=message.channel.mention,
            )

            embed.add_field(
                name="Mentions",
                value=str(
                    mention_count
                ),
            )

            embed.add_field(
                name="Action",
                value=result,
            )

            await _am_log(
                guild,
                embed,
            )

            return True

    # ========================================================================
    # ANTI-LINK
    # ========================================================================

    al_cfg = cfg.get(
        "anti_link",
        {},
    )

    if al_cfg.get(
        "enabled"
    ):

        url_pattern = re.compile(
            r"(https?://|www\.)\S+",
            re.IGNORECASE,
        )

        if url_pattern.search(
            message.content
        ):

            action = al_cfg.get(
                "action",
                "delete",
            )

            if action == "delete":

                try:
                    await message.delete()
                except Exception:
                    pass

                result = "deleted"

            else:

                result = await _am_action(
                    guild,
                    member,
                    action,
                    "AutoMod: unauthorized link",
                    10,
                )

            embed = discord.Embed(
                title="🔗 AutoMod — Anti-Link",
                color=C["warn"],
                timestamp=datetime.datetime.now(
                    datetime.timezone.utc
                ),
            )

            embed.add_field(
                name="User",
                value=f"{member} (`{member.id}`)",
            )

            embed.add_field(
                name="Channel",
                value=message.channel.mention,
            )

            embed.add_field(
                name="Action",
                value=result,
            )

            await _am_log(
                guild,
                embed,
            )

            return True

    # ========================================================================
    # ANTI-BAD-WORDS
    # ========================================================================

    bw_cfg = cfg.get(
        "anti_badwords",
        {},
    )

    if bw_cfg.get(
        "enabled"
    ):

        content_lower = message.content.lower()

        words = [
            str(word).lower()
            for word in bw_cfg.get(
                "words",
                [],
            )
            if str(word).strip()
        ]

        matched_word = next(
            (
                word
                for word in words
                if word in content_lower
            ),
            None,
        )

        if matched_word:

            action = bw_cfg.get(
                "action",
                "delete",
            )

            if action == "delete":

                try:
                    await message.delete()
                except Exception:
                    pass

                result = "deleted"

            else:

                result = await _am_action(
                    guild,
                    member,
                    action,
                    "AutoMod: prohibited word",
                    10,
                )

            embed = discord.Embed(
                title="🤬 AutoMod — Anti-Bad-Words",
                color=C["warn"],
                timestamp=datetime.datetime.now(
                    datetime.timezone.utc
                ),
            )

            embed.add_field(
                name="User",
                value=f"{member} (`{member.id}`)",
            )

            embed.add_field(
                name="Channel",
                value=message.channel.mention,
            )

            embed.add_field(
                name="Matched",
                value=f"`{matched_word}`",
            )

            embed.add_field(
                name="Action",
                value=result,
            )

            await _am_log(
                guild,
                embed,
            )

            return True

    # ========================================================================
    # ANTI-CAPS
    # ========================================================================

    caps_cfg = cfg.get(
        "anti_caps",
        {},
    )

    if caps_cfg.get(
        "enabled"
    ):

        letters = [
            char
            for char in message.content
            if char.isalpha()
        ]

        if len(letters) >= 5:

            upper_count = sum(
                1
                for char in letters
                if char.isupper()
            )

            percentage = (
                upper_count
                / len(letters)
                * 100
            )

            threshold = float(
                caps_cfg.get(
                    "threshold",
                    70,
                )
            )

            if percentage >= threshold:

                action = caps_cfg.get(
                    "action",
                    "delete",
                )

                if action == "delete":

                    try:
                        await message.delete()
                    except Exception:
                        pass

                    result = "deleted"

                else:

                    result = await _am_action(
                        guild,
                        member,
                        action,
                        "AutoMod: excessive capital letters",
                        10,
                    )

                embed = discord.Embed(
                    title="🔡 AutoMod — Anti-Caps",
                    color=C["warn"],
                    timestamp=datetime.datetime.now(
                        datetime.timezone.utc
                    ),
                )

                embed.add_field(
                    name="User",
                    value=f"{member} (`{member.id}`)",
                )

                embed.add_field(
                    name="Caps",
                    value=f"{percentage:.1f}%",
                )

                embed.add_field(
                    name="Threshold",
                    value=f"{threshold}%",
                )

                embed.add_field(
                    name="Action",
                    value=result,
                )

                await _am_log(
                    guild,
                    embed,
                )

                return True

    # ========================================================================
    # ANTI-EVERYONE / HERE
    # ========================================================================

    everyone_cfg = cfg.get(
        "anti_everyone",
        {},
    )

    if everyone_cfg.get(
        "enabled"
    ):

        if (
            message.mention_everyone
            or "@everyone" in message.content
            or "@here" in message.content
        ):

            action = everyone_cfg.get(
                "action",
                "delete",
            )

            if action == "delete":

                try:
                    await message.delete()
                except Exception:
                    pass

                result = "deleted"

            else:

                result = await _am_action(
                    guild,
                    member,
                    action,
                    "AutoMod: everyone/here mention",
                    10,
                )

            embed = discord.Embed(
                title="📢 AutoMod — Anti-Everyone",
                color=C["warn"],
                timestamp=datetime.datetime.now(
                    datetime.timezone.utc
                ),
            )

            embed.add_field(
                name="User",
                value=f"{member} (`{member.id}`)",
            )

            embed.add_field(
                name="Channel",
                value=message.channel.mention,
            )

            embed.add_field(
                name="Action",
                value=result,
            )

            await _am_log(
                guild,
                embed,
            )

            return True

    return False


# ============================================================================
# ANTI-RAID
# ============================================================================

async def _automod_anti_raid(
    self,
    member: discord.Member,
    guild: discord.Guild,
):
    """
    Anti-raid join detection.

    This function intentionally keeps the original signature because
    welcome.py calls it as a helper from the Welcome Cog.
    """

    cfg = _am_cfg(
        guild.id
    )

    if not cfg.get(
        "enabled"
    ):
        return

    ar = cfg.get(
        "anti_raid",
        {},
    )

    if not ar.get(
        "enabled"
    ):
        return

    now_ts = datetime.datetime.now(
        datetime.timezone.utc
    ).timestamp()

    window = float(
        ar.get(
            "join_window",
            10,
        )
    )

    _raid_tracker.setdefault(
        guild.id,
        [],
    )

    _raid_tracker[
        guild.id
    ] = [
        timestamp
        for timestamp in _raid_tracker[
            guild.id
        ]
        if now_ts - timestamp < window
    ]

    _raid_tracker[
        guild.id
    ].append(
        now_ts
    )

    count = len(
        _raid_tracker[
            guild.id
        ]
    )

    threshold = int(
        ar.get(
            "join_threshold",
            10,
        )
    )

    if count < threshold:
        return

    action = ar.get(
        "action",
        "lockdown",
    )

    # ========================================================================
    # LOCKDOWN
    # ========================================================================

    if action == "lockdown":

        for channel in guild.text_channels:

            try:

                overwrite = channel.overwrites_for(
                    guild.default_role
                )

                overwrite.send_messages = False

                await channel.set_permissions(
                    guild.default_role,
                    overwrite=overwrite,
                    reason=(
                        "AutoMod: Anti-Raid lockdown"
                    ),
                )

            except Exception:
                pass

        data = load_automod()

        data.setdefault(
            str(guild.id),
            _default_am_config(),
        )[
            "anti_raid"
        ][
            "raid_active"
        ] = True

        save_automod(
            data
        )

        embed = discord.Embed(
            title=(
                "🚨 AutoMod — RAID DETECTED — "
                "Server Locked Down"
            ),
            color=C["danger"],
            timestamp=datetime.datetime.now(
                datetime.timezone.utc
            ),
        )

        embed.description = (
            f"**{count}** members joined in the "
            f"last **{window}s** — possible raid!\n"
            "All text channels have been **locked** "
            "for @everyone.\n\n"
            "Use `,antiraidoff` to lift the lockdown "
            "once the raid is over."
        )

        await _am_log(
            guild,
            embed,
        )

    # ========================================================================
    # KICK
    # ========================================================================

    elif action == "kick":

        if not member.bot:

            try:

                await member.kick(
                    reason=(
                        "AutoMod: Anti-Raid — "
                        "mass join detected"
                    )
                )

            except Exception:
                pass

        embed = discord.Embed(
            title=(
                "🚨 AutoMod — Anti-Raid "
                "(Auto-Kick)"
            ),
            color=C["danger"],
            timestamp=datetime.datetime.now(
                datetime.timezone.utc
            ),
        )

        embed.add_field(
            name="Kicked",
            value=f"{member} (`{member.id}`)",
        )

        embed.add_field(
            name="Trigger",
            value=f"{count} joins in {window}s",
        )

        await _am_log(
            guild,
            embed,
        )

    # ========================================================================
    # BAN
    # ========================================================================

    elif action == "ban":

        if not member.bot:

            try:

                await member.ban(
                    reason=(
                        "AutoMod: Anti-Raid — "
                        "mass join detected"
                    ),
                    delete_message_days=0,
                )

            except Exception:
                pass

        embed = discord.Embed(
            title=(
                "🚨 AutoMod — Anti-Raid "
                "(Auto-Ban)"
            ),
            color=C["danger"],
            timestamp=datetime.datetime.now(
                datetime.timezone.utc
            ),
        )

        embed.add_field(
            name="Banned",
            value=f"{member} (`{member.id}`)",
        )

        embed.add_field(
            name="Trigger",
            value=f"{count} joins in {window}s",
        )

        await _am_log(
            guild,
            embed,
        )


# ============================================================================
# AUTOMOD COMMAND
# ============================================================================

@commands.command(
    name="automod"
)
@commands.has_permissions(
    administrator=True
)
async def automod_cmd(
    ctx,
    sub: str = None,
):
    """
    ,automod
    ,automod enable
    ,automod disable
    ,automod log #channel
    """

    if ctx.guild is None:
        return

    d = load_automod()

    gid = str(
        ctx.guild.id
    )

    cfg = d.setdefault(
        gid,
        _default_am_config(),
    )

    if sub is None:

        embed = discord.Embed(
            title="🛡️ AutoMod — Status Panel",
            color=C["brand"],
            timestamp=datetime.datetime.now(
                datetime.timezone.utc
            ),
        )

        log_channel = cfg.get(
            "log_channel"
        )

        quarantine_role = cfg.get(
            "quarantine_role"
        )

        log_string = (
            f"<#{log_channel}>"
            if log_channel
            else f"<#{LOG_CH_ID}> (default)"
        )

        quarantine_string = (
            f"<@&{quarantine_role}>"
            if quarantine_role
            else "auto-created on first use"
        )

        embed.description = (
            f"**Global:** "
            f"{_am_status_line(cfg.get('enabled', False))}\n"
            f"**Log Channel:** {log_string}\n"
            f"**Quarantine Role:** {quarantine_string}\n"
            f"**Quarantined Members:** "
            f"{len(cfg.get('quarantined', {}))}"
        )

        modules = [
            (
                "🗨️ Anti-Spam",
                "anti_spam",
            ),
            (
                "📣 Anti-Mention Spam",
                "anti_mention",
            ),
            (
                "🚨 Anti-Raid",
                "anti_raid",
            ),
            (
                "🎭 Anti-Role Deletion",
                "anti_role",
            ),
            (
                "📁 Anti-Channel Delete",
                "anti_channel",
            ),
            (
                "💣 Anti-Nuke",
                "anti_nuke",
            ),
            (
                "🔨 Anti-Ban",
                "anti_ban",
            ),
            (
                "🔗 Anti-Link",
                "anti_link",
            ),
            (
                "🤬 Anti-Bad-Words",
                "anti_badwords",
            ),
            (
                "🔡 Anti-Caps",
                "anti_caps",
            ),
            (
                "📢 Anti-Everyone",
                "anti_everyone",
            ),
        ]

        for label, key in modules:

            sub_cfg = cfg.get(
                key,
                {},
            )

            enabled = _am_status_line(
                sub_cfg.get(
                    "enabled",
                    False,
                )
            )

            action = sub_cfg.get(
                "action",
                "—",
            )

            extra = ""

            if key == "anti_spam":

                extra = (
                    f"  `{sub_cfg.get('threshold', 5)} "
                    f"msgs/{sub_cfg.get('window', 5)}s`"
                )

            elif key == "anti_mention":

                extra = (
                    f"  `>{sub_cfg.get('threshold', 5)} mentions`"
                )

            elif key == "anti_raid":

                extra = (
                    f"  `{sub_cfg.get('join_threshold', 10)} "
                    f"joins/{sub_cfg.get('join_window', 10)}s`"
                )

                if sub_cfg.get(
                    "raid_active"
                ):
                    extra += (
                        "  ⚠️ **LOCKDOWN ACTIVE**"
                    )

            elif key in (
                "anti_role",
                "anti_channel",
                "anti_ban",
            ):

                extra = (
                    f"  `{sub_cfg.get('threshold', 3)} "
                    f"in {sub_cfg.get('window', 10)}s`"
                )

            elif key == "anti_nuke":

                extra = (
                    f"  `bans:{sub_cfg.get('ban_threshold', 3)} "
                    f"ch:{sub_cfg.get('channel_threshold', 3)} "
                    f"roles:{sub_cfg.get('role_threshold', 3)}`"
                )

            elif key == "anti_badwords":

                extra = (
                    f"  `{len(sub_cfg.get('words', []))} word(s)`"
                )

            elif key == "anti_caps":

                extra = (
                    f"  `>{sub_cfg.get('threshold', 70)}% caps`"
                )

            embed.add_field(
                name=label,
                value=(
                    f"{enabled}  ·  action: "
                    f"`{action}`{extra}"
                ),
                inline=False,
            )

        whitelist = cfg.get(
            "whitelist",
            {},
        )

        whitelist_info = (
            f"Users: {len(whitelist.get('users', []))}  ·  "
            f"Roles: {len(whitelist.get('roles', []))}  ·  "
            f"Channels: {len(whitelist.get('channels', []))}"
        )

        embed.add_field(
            name="⬜ Whitelist",
            value=whitelist_info,
            inline=False,
        )

        embed.set_footer(
            text=(
                "Use ,automod enable/disable to toggle · "
                ",automodhelp for all commands"
            )
        )

        await ctx.send(
            embed=embed
        )

        return

    sub = sub.lower()

    if sub == "enable":

        cfg["enabled"] = True

        d[gid] = cfg

        save_automod(
            d
        )

        await ctx.send(
            embed=discord.Embed(
                description=(
                    "✅ AutoMod **enabled** globally."
                ),
                color=C["success"],
            )
        )

    elif sub == "disable":

        cfg["enabled"] = False

        d[gid] = cfg

        save_automod(
            d
        )

        await ctx.send(
            embed=discord.Embed(
                description=(
                    "✅ AutoMod **disabled** globally."
                ),
                color=C["warn"],
            )
        )

    elif sub == "log":

        await ctx.send(
            embed=discord.Embed(
                description=(
                    f"💡 Usage: `{PREFIX}automod log #channel` "
                    "— mention the channel."
                ),
                color=C["brand"],
            )
        )

    else:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    "❌ Unknown subcommand. "
                    "Use `,automod` for status or "
                    "`,automodhelp` for all commands."
                ),
                color=C["danger"],
            )
        )


# ============================================================================
# AUTOMOD LOG COMMAND
# ============================================================================

@commands.command(
    name="automodlog"
)
@commands.has_permissions(
    administrator=True
)
async def automodlog_cmd(
    ctx,
    channel: discord.TextChannel = None,
):
    """
    ,automodlog #channel
    """

    if ctx.guild is None:
        return

    channel = (
        channel
        or ctx.channel
    )

    d = load_automod()

    gid = str(
        ctx.guild.id
    )

    cfg = d.setdefault(
        gid,
        _default_am_config(),
    )

    cfg["log_channel"] = channel.id

    save_automod(
        d
    )

    await ctx.send(
        embed=discord.Embed(
            description=(
                "✅ AutoMod logs will be sent to "
                f"{channel.mention}."
            ),
            color=C["success"],
        )
    )


# ============================================================================
# AUTOMOD HELP
# ============================================================================

@commands.command(
    name="automodhelp"
)
@commands.has_permissions(
    administrator=True
)
async def automodhelp_cmd(
    ctx,
):
    """
    Full AutoMod command reference.
    """

    P2 = PREFIX

    embed = discord.Embed(
        title=(
            "🛡️ AutoMod — Full Command Reference"
        ),
        color=C["brand"],
        timestamp=datetime.datetime.now(
            datetime.timezone.utc
        ),
    )

    embed.add_field(
        name="⚙️ Global",
        value=(
            f"`{P2}automod` — status panel\n"
            f"`{P2}automod enable / disable`\n"
            f"`{P2}automodlog [#ch]` — set log channel"
        ),
        inline=False,
    )

    embed.add_field(
        name="🗨️ Anti-Spam",
        value=(
            f"`{P2}antispam on/off`\n"
            f"`{P2}antispam set threshold <n>` — "
            "messages allowed (default 5)\n"
            f"`{P2}antispam set window <secs>` — "
            "time window (default 5)\n"
            f"`{P2}antispam set action "
            "mute/kick/ban/quarantine`\n"
            f"`{P2}antispam set mute <mins>` — "
            "mute duration (default 10)"
        ),
        inline=False,
    )

    embed.add_field(
        name="📣 Anti-Mention",
        value=(
            f"`{P2}antimention on/off`\n"
            f"`{P2}antimention set threshold <n>` — "
            "max mentions/msg (default 5)\n"
            f"`{P2}antimention set action "
            "mute/kick/ban`\n"
            f"`{P2}antimention set mute <mins>`"
        ),
        inline=False,
    )

    embed.add_field(
        name="🚨 Anti-Raid",
        value=(
            f"`{P2}antiraid on/off`\n"
            f"`{P2}antiraid set threshold <n>` — "
            "joins to trigger (default 10)\n"
            f"`{P2}antiraid set window <secs>` — "
            "time window (default 10)\n"
            f"`{P2}antiraid set action "
            "lockdown/kick/ban`\n"
            f"`{P2}antiraidoff` — lift active lockdown"
        ),
        inline=False,
    )

    embed.add_field(
        name="🎭 Anti-Role / 📁 Anti-Channel",
        value=(
            f"`{P2}antirole on/off` · "
            f"`{P2}antichannel on/off`\n"
            f"`{P2}antirole set threshold <n>` "
            "(default 3)\n"
            f"`{P2}antirole set window <secs>` "
            "(default 10)\n"
            f"`{P2}antirole set action "
            "ban/kick/quarantine`\n"
            f"Same flags apply to "
            f"`{P2}antichannel set ...`"
        ),
        inline=False,
    )

    embed.add_field(
        name="💣 Anti-Nuke",
        value=(
            f"`{P2}antinuke on/off`\n"
            f"`{P2}antinuke set bans <n>`\n"
            f"`{P2}antinuke set channels <n>`\n"
            f"`{P2}antinuke set roles <n>`\n"
            f"`{P2}antinuke set window <secs>`"
        ),
        inline=False,
    )

    embed.add_field(
        name="🔨 Anti-Ban",
        value=(
            f"`{P2}antiban on/off`\n"
            f"`{P2}antiban set threshold <n>`\n"
            f"`{P2}antiban set window <secs>`\n"
            f"`{P2}antiban set action ban/kick/quarantine`"
        ),
        inline=False,
    )

    embed.add_field(
        name="🔗 Anti-Link",
        value=(
            f"`{P2}antilink on/off`\n"
            f"`{P2}antilink set action delete/mute/kick/ban`"
        ),
        inline=False,
    )

    embed.add_field(
        name="🤬 Anti-Bad-Words",
        value=(
            f"`{P2}antibadwords on/off`\n"
            f"`{P2}antibadwords add <word>`\n"
            f"`{P2}antibadwords remove <word>`\n"
            f"`{P2}antibadwords list`\n"
            f"`{P2}antibadwords set action delete/mute/kick/ban`"
        ),
        inline=False,
    )

    embed.add_field(
        name="🔡 Anti-Caps",
        value=(
            f"`{P2}anticaps on/off`\n"
            f"`{P2}anticaps set threshold <percent>`\n"
            f"`{P2}anticaps set action delete/mute/kick/ban`"
        ),
        inline=False,
    )

    embed.add_field(
        name="📢 Anti-Everyone",
        value=(
            f"`{P2}antieveryone on/off`\n"
            f"`{P2}antieveryone set action delete/mute/kick/ban`"
        ),
        inline=False,
    )

    embed.set_footer(
        text=(
            "All AutoMod commands require Administrator."
        )
    )

    await ctx.send(
        embed=embed
    )


# ============================================================================
# ANTI-SPAM COMMAND
# ============================================================================

@commands.command(
    name="antispam"
)
@commands.has_permissions(
    administrator=True
)
async def antispam_cmd(
    ctx,
    sub: str = None,
    option: str = None,
    value: str = None,
):
    if ctx.guild is None:
        return

    d = load_automod()

    gid = str(
        ctx.guild.id
    )

    cfg = d.setdefault(
        gid,
        _default_am_config(),
    )

    target = cfg["anti_spam"]

    if sub is None:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    f"🗨️ Anti-Spam: "
                    f"{_am_status_line(target.get('enabled', False))}\n"
                    f"Threshold: `{target.get('threshold', 5)}`\n"
                    f"Window: `{target.get('window', 5)}s`\n"
                    f"Action: `{target.get('action', 'mute')}`\n"
                    f"Mute: `{target.get('mute_duration', 10)} min`"
                ),
                color=C["brand"],
            )
        )

        return

    sub = sub.lower()

    if sub in (
        "on",
        "enable",
    ):

        target["enabled"] = True

    elif sub in (
        "off",
        "disable",
    ):

        target["enabled"] = False

    elif sub == "set":

        if option is None or value is None:

            await ctx.send(
                "Usage: `,antispam set "
                "threshold/window/action/mute <value>`"
            )

            return

        option = option.lower()

        if option == "threshold":

            try:
                target["threshold"] = max(
                    1,
                    int(value),
                )
            except ValueError:
                await ctx.send(
                    "❌ Threshold must be a number."
                )
                return

        elif option == "window":

            try:
                target["window"] = max(
                    1,
                    float(value),
                )
            except ValueError:
                await ctx.send(
                    "❌ Window must be a number."
                )
                return

        elif option == "action":

            value = value.lower()

            if value not in {
                "mute",
                "kick",
                "ban",
                "quarantine",
            }:

                await ctx.send(
                    "❌ Invalid action."
                )

                return

            target["action"] = value

        elif option == "mute":

            try:
                target["mute_duration"] = max(
                    1,
                    int(value),
                )
            except ValueError:
                await ctx.send(
                    "❌ Mute duration must be a number."
                )
                return

        else:

            await ctx.send(
                "❌ Unknown setting."
            )

            return

    else:

        await ctx.send(
            "❌ Unknown option. Use `,automodhelp`."
        )

        return

    d[gid] = cfg

    save_automod(
        d
    )

    await ctx.send(
        embed=discord.Embed(
            description="✅ Anti-Spam configuration updated.",
            color=C["success"],
        )
    )


# ============================================================================
# ANTI-MENTION COMMAND
# ============================================================================

@commands.command(
    name="antimention"
)
@commands.has_permissions(
    administrator=True
)
async def antimention_cmd(
    ctx,
    sub: str = None,
    option: str = None,
    value: str = None,
):
    if ctx.guild is None:
        return

    d = load_automod()

    gid = str(
        ctx.guild.id
    )

    cfg = d.setdefault(
        gid,
        _default_am_config(),
    )

    target = cfg["anti_mention"]

    if sub is None:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    f"📣 Anti-Mention: "
                    f"{_am_status_line(target.get('enabled', False))}\n"
                    f"Threshold: `{target.get('threshold', 5)}`\n"
                    f"Action: `{target.get('action', 'mute')}`\n"
                    f"Mute: `{target.get('mute_duration', 10)} min`"
                ),
                color=C["brand"],
            )
        )

        return

    sub = sub.lower()

    if sub in (
        "on",
        "enable",
    ):

        target["enabled"] = True

    elif sub in (
        "off",
        "disable",
    ):

        target["enabled"] = False

    elif sub == "set":

        if option is None or value is None:

            await ctx.send(
                "Usage: `,antimention set "
                "threshold/action/mute <value>`"
            )

            return

        option = option.lower()

        if option == "threshold":

            try:
                target["threshold"] = max(
                    1,
                    int(value),
                )
            except ValueError:
                await ctx.send(
                    "❌ Threshold must be a number."
                )
                return

        elif option == "action":

            value = value.lower()

            if value not in {
                "mute",
                "kick",
                "ban",
            }:

                await ctx.send(
                    "❌ Invalid action."
                )

                return

            target["action"] = value

        elif option == "mute":

            try:
                target["mute_duration"] = max(
                    1,
                    int(value),
                )
            except ValueError:
                await ctx.send(
                    "❌ Mute duration must be a number."
                )
                return

        else:

            await ctx.send(
                "❌ Unknown setting."
            )

            return

    else:

        await ctx.send(
            "❌ Unknown option. Use `,automodhelp`."
        )

        return

    d[gid] = cfg

    save_automod(
        d
    )

    await ctx.send(
        embed=discord.Embed(
            description="✅ Anti-Mention configuration updated.",
            color=C["success"],
        )
    )


# ============================================================================
# ANTI-RAID COMMAND
# ============================================================================

@commands.command(
    name="antiraid"
)
@commands.has_permissions(
    administrator=True
)
async def antiraid_cmd(
    ctx,
    sub: str = None,
    option: str = None,
    value: str = None,
):
    if ctx.guild is None:
        return

    d = load_automod()

    gid = str(
        ctx.guild.id
    )

    cfg = d.setdefault(
        gid,
        _default_am_config(),
    )

    target = cfg["anti_raid"]

    if sub is None:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    f"🚨 Anti-Raid: "
                    f"{_am_status_line(target.get('enabled', False))}\n"
                    f"Threshold: `{target.get('join_threshold', 10)}`\n"
                    f"Window: `{target.get('join_window', 10)}s`\n"
                    f"Action: `{target.get('action', 'lockdown')}`\n"
                    f"Lockdown: "
                    f"{'ACTIVE' if target.get('raid_active') else 'inactive'}"
                ),
                color=C["brand"],
            )
        )

        return

    sub = sub.lower()

    if sub in (
        "on",
        "enable",
    ):

        target["enabled"] = True

    elif sub in (
        "off",
        "disable",
    ):

        target["enabled"] = False

    elif sub == "set":

        if option is None or value is None:

            await ctx.send(
                "Usage: `,antiraid set "
                "threshold/window/action <value>`"
            )

            return

        option = option.lower()

        if option == "threshold":

            try:
                target["join_threshold"] = max(
                    1,
                    int(value),
                )
            except ValueError:
                await ctx.send(
                    "❌ Threshold must be a number."
                )
                return

        elif option == "window":

            try:
                target["join_window"] = max(
                    1,
                    float(value),
                )
            except ValueError:
                await ctx.send(
                    "❌ Window must be a number."
                )
                return

        elif option == "action":

            value = value.lower()

            if value not in {
                "lockdown",
                "kick",
                "ban",
            }:

                await ctx.send(
                    "❌ Invalid action."
                )

                return

            target["action"] = value

        else:

            await ctx.send(
                "❌ Unknown setting."
            )

            return

    else:

        await ctx.send(
            "❌ Unknown option. Use `,automodhelp`."
        )

        return

    d[gid] = cfg

    save_automod(
        d
    )

    await ctx.send(
        embed=discord.Embed(
            description="✅ Anti-Raid configuration updated.",
            color=C["success"],
        )
    )


# ============================================================================
# ANTI-RAID OFF
# ============================================================================

@commands.command(
    name="antiraidoff"
)
@commands.has_permissions(
    administrator=True
)
async def antiraidoff_cmd(
    ctx,
):
    """
    Lift an active Anti-Raid lockdown.
    """

    if ctx.guild is None:
        return

    guild = ctx.guild

    for channel in guild.text_channels:

        try:

            overwrite = channel.overwrites_for(
                guild.default_role
            )

            overwrite.send_messages = None

            await channel.set_permissions(
                guild.default_role,
                overwrite=overwrite,
                reason=(
                    "AutoMod: Anti-Raid lockdown lifted"
                ),
            )

        except Exception:
            pass

    data = load_automod()

    cfg = data.setdefault(
        str(guild.id),
        _default_am_config(),
    )

    cfg.setdefault(
        "anti_raid",
        _default_am_config()["anti_raid"],
    )[
        "raid_active"
    ] = False

    save_automod(
        data
    )

    await ctx.send(
        embed=discord.Embed(
            description=(
                "✅ Anti-Raid lockdown has been lifted."
            ),
            color=C["success"],
        )
    )


# ============================================================================
# ANTI-ROLE COMMAND
# ============================================================================

@commands.command(
    name="antirole"
)
@commands.has_permissions(
    administrator=True
)
async def antirole_cmd(
    ctx,
    sub: str = None,
    option: str = None,
    value: str = None,
):
    if ctx.guild is None:
        return

    d = load_automod()

    gid = str(
        ctx.guild.id
    )

    cfg = d.setdefault(
        gid,
        _default_am_config(),
    )

    target = cfg["anti_role"]

    if sub in (
        "on",
        "enable",
    ):

        target["enabled"] = True

    elif sub in (
        "off",
        "disable",
    ):

        target["enabled"] = False

    elif sub == "set":

        if option is None or value is None:
            await ctx.send(
                "Usage: `,antirole set threshold/window/action <value>`"
            )
            return

        option = option.lower()

        if option == "threshold":

            try:
                target["threshold"] = max(
                    1,
                    int(value),
                )
            except ValueError:
                await ctx.send(
                    "❌ Invalid threshold."
                )
                return

        elif option == "window":

            try:
                target["window"] = max(
                    1,
                    float(value),
                )
            except ValueError:
                await ctx.send(
                    "❌ Invalid window."
                )
                return

        elif option == "action":

            if value.lower() not in {
                "ban",
                "kick",
                "quarantine",
            }:

                await ctx.send(
                    "❌ Invalid action."
                )
                return

            target["action"] = value.lower()

        else:

            await ctx.send(
                "❌ Unknown setting."
            )
            return

    else:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    f"🎭 Anti-Role: "
                    f"{_am_status_line(target.get('enabled', False))}\n"
                    f"Threshold: `{target.get('threshold', 3)}`\n"
                    f"Window: `{target.get('window', 10)}s`\n"
                    f"Action: `{target.get('action', 'ban')}`"
                ),
                color=C["brand"],
            )
        )
        return

    d[gid] = cfg

    save_automod(
        d
    )

    await ctx.send(
        embed=discord.Embed(
            description=(
                "✅ Anti-Role configuration updated."
            ),
            color=C["success"],
        )
    )


# ============================================================================
# ANTI-CHANNEL COMMAND
# ============================================================================

@commands.command(
    name="antichannel"
)
@commands.has_permissions(
    administrator=True
)
async def antichannel_cmd(
    ctx,
    sub: str = None,
    option: str = None,
    value: str = None,
):
    if ctx.guild is None:
        return

    d = load_automod()

    gid = str(
        ctx.guild.id
    )

    cfg = d.setdefault(
        gid,
        _default_am_config(),
    )

    target = cfg["anti_channel"]

    if sub in (
        "on",
        "enable",
    ):

        target["enabled"] = True

    elif sub in (
        "off",
        "disable",
    ):

        target["enabled"] = False

    elif sub == "set":

        if option is None or value is None:
            await ctx.send(
                "Usage: `,antichannel set threshold/window/action <value>`"
            )
            return

        option = option.lower()

        if option == "threshold":

            try:
                target["threshold"] = max(
                    1,
                    int(value),
                )
            except ValueError:
                await ctx.send(
                    "❌ Invalid threshold."
                )
                return

        elif option == "window":

            try:
                target["window"] = max(
                    1,
                    float(value),
                )
            except ValueError:
                await ctx.send(
                    "❌ Invalid window."
                )
                return

        elif option == "action":

            if value.lower() not in {
                "ban",
                "kick",
                "quarantine",
            }:

                await ctx.send(
                    "❌ Invalid action."
                )
                return

            target["action"] = value.lower()

        else:

            await ctx.send(
                "❌ Unknown setting."
            )
            return

    else:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    f"📁 Anti-Channel: "
                    f"{_am_status_line(target.get('enabled', False))}\n"
                    f"Threshold: `{target.get('threshold', 3)}`\n"
                    f"Window: `{target.get('window', 10)}s`\n"
                    f"Action: `{target.get('action', 'ban')}`"
                ),
                color=C["brand"],
            )
        )
        return

    d[gid] = cfg

    save_automod(
        d
    )

    await ctx.send(
        embed=discord.Embed(
            description=(
                "✅ Anti-Channel configuration updated."
            ),
            color=C["success"],
        )
    )


# ============================================================================
# ANTI-BAN COMMAND
# ============================================================================

@commands.command(
    name="antiban"
)
@commands.has_permissions(
    administrator=True
)
async def antiban_cmd(
    ctx,
    sub: str = None,
    option: str = None,
    value: str = None,
):
    if ctx.guild is None:
        return

    d = load_automod()

    gid = str(
        ctx.guild.id
    )

    cfg = d.setdefault(
        gid,
        _default_am_config(),
    )

    target = cfg["anti_ban"]

    if sub in (
        "on",
        "enable",
    ):

        target["enabled"] = True

    elif sub in (
        "off",
        "disable",
    ):

        target["enabled"] = False

    elif sub == "set":

        if option is None or value is None:
            await ctx.send(
                "Usage: `,antiban set threshold/window/action <value>`"
            )
            return

        option = option.lower()

        if option == "threshold":

            try:
                target["threshold"] = max(
                    1,
                    int(value),
                )
            except ValueError:
                await ctx.send(
                    "❌ Invalid threshold."
                )
                return

        elif option == "window":

            try:
                target["window"] = max(
                    1,
                    float(value),
                )
            except ValueError:
                await ctx.send(
                    "❌ Invalid window."
                )
                return

        elif option == "action":

            if value.lower() not in {
                "ban",
                "kick",
                "quarantine",
            }:

                await ctx.send(
                    "❌ Invalid action."
                )
                return

            target["action"] = value.lower()

        else:

            await ctx.send(
                "❌ Unknown setting."
            )
            return

    else:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    f"🔨 Anti-Ban: "
                    f"{_am_status_line(target.get('enabled', False))}\n"
                    f"Threshold: `{target.get('threshold', 3)}`\n"
                    f"Window: `{target.get('window', 10)}s`\n"
                    f"Action: `{target.get('action', 'ban')}`"
                ),
                color=C["brand"],
            )
        )
        return

    d[gid] = cfg

    save_automod(
        d
    )

    await ctx.send(
        embed=discord.Embed(
            description=(
                "✅ Anti-Ban configuration updated."
            ),
            color=C["success"],
        )
    )


# ============================================================================
# ANTI-NUKE COMMAND
# ============================================================================

@commands.command(
    name="antinuke"
)
@commands.has_permissions(
    administrator=True
)
async def antinuke_cmd(
    ctx,
    sub: str = None,
    option: str = None,
    value: str = None,
):
    if ctx.guild is None:
        return

    d = load_automod()

    gid = str(
        ctx.guild.id
    )

    cfg = d.setdefault(
        gid,
        _default_am_config(),
    )

    target = cfg["anti_nuke"]

    if sub in (
        "on",
        "enable",
    ):

        target["enabled"] = True

    elif sub in (
        "off",
        "disable",
    ):

        target["enabled"] = False

    elif sub == "set":

        if option is None or value is None:
            await ctx.send(
                "Usage: `,antinuke set bans/channels/roles/window <value>`"
            )
            return

        option = option.lower()

        key_map = {
            "bans": "ban_threshold",
            "channels": "channel_threshold",
            "roles": "role_threshold",
            "window": "window",
        }

        key = key_map.get(
            option
        )

        if key is None:
            await ctx.send(
                "❌ Unknown setting."
            )
            return

        try:

            number = float(
                value
            )

            if key != "window":
                number = int(
                    number
                )

            target[key] = max(
                1,
                number,
            )

        except ValueError:

            await ctx.send(
                "❌ Value must be a number."
            )
            return

    else:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    f"💣 Anti-Nuke: "
                    f"{_am_status_line(target.get('enabled', False))}\n"
                    f"Bans: `{target.get('ban_threshold', 3)}`\n"
                    f"Channels: `{target.get('channel_threshold', 3)}`\n"
                    f"Roles: `{target.get('role_threshold', 3)}`\n"
                    f"Window: `{target.get('window', 10)}s`"
                ),
                color=C["brand"],
            )
        )
        return

    d[gid] = cfg

    save_automod(
        d
    )

    await ctx.send(
        embed=discord.Embed(
            description=(
                "✅ Anti-Nuke configuration updated."
            ),
            color=C["success"],
        )
    )


# ============================================================================
# ANTI-LINK COMMAND
# ============================================================================

@commands.command(
    name="antilink"
)
@commands.has_permissions(
    administrator=True
)
async def antilink_cmd(
    ctx,
    sub: str = None,
    option: str = None,
    value: str = None,
):
    if ctx.guild is None:
        return

    d = load_automod()

    gid = str(
        ctx.guild.id
    )

    cfg = d.setdefault(
        gid,
        _default_am_config(),
    )

    target = cfg["anti_link"]

    if sub in (
        "on",
        "enable",
    ):

        target["enabled"] = True

    elif sub in (
        "off",
        "disable",
    ):

        target["enabled"] = False

    elif sub == "set":

        if option != "action" or value is None:

            await ctx.send(
                "Usage: `,antilink set action delete/mute/kick/ban`"
            )
            return

        if value.lower() not in {
            "delete",
            "mute",
            "kick",
            "ban",
        }:

            await ctx.send(
                "❌ Invalid action."
            )
            return

        target["action"] = value.lower()

    else:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    f"🔗 Anti-Link: "
                    f"{_am_status_line(target.get('enabled', False))}\n"
                    f"Action: `{target.get('action', 'delete')}`"
                ),
                color=C["brand"],
            )
        )
        return

    d[gid] = cfg

    save_automod(
        d
    )

    await ctx.send(
        embed=discord.Embed(
            description=(
                "✅ Anti-Link configuration updated."
            ),
            color=C["success"],
        )
    )


# ============================================================================
# ANTI-BAD-WORDS COMMAND
# ============================================================================

@commands.command(
    name="antibadwords"
)
@commands.has_permissions(
    administrator=True
)
async def antibadwords_cmd(
    ctx,
    sub: str = None,
    value: str = None,
    extra: str = None,
):
    if ctx.guild is None:
        return

    d = load_automod()

    gid = str(
        ctx.guild.id
    )

    cfg = d.setdefault(
        gid,
        _default_am_config(),
    )

    target = cfg["anti_badwords"]

    if sub is None:

        words = target.get(
            "words",
            [],
        )

        await ctx.send(
            embed=discord.Embed(
                description=(
                    f"🤬 Anti-Bad-Words: "
                    f"{_am_status_line(target.get('enabled', False))}\n"
                    f"Words: `{len(words)}`\n"
                    f"Action: `{target.get('action', 'delete')}`"
                ),
                color=C["brand"],
            )
        )

        return

    sub = sub.lower()

    if sub in (
        "on",
        "enable",
    ):

        target["enabled"] = True

    elif sub in (
        "off",
        "disable",
    ):

        target["enabled"] = False

    elif sub == "add":

        if not value:
            await ctx.send(
                "❌ Provide a word."
            )
            return

        words = target.setdefault(
            "words",
            [],
        )

        if value.lower() not in [
            str(word).lower()
            for word in words
        ]:

            words.append(
                value
            )

    elif sub == "remove":

        if not value:
            await ctx.send(
                "❌ Provide a word."
            )
            return

        words = target.setdefault(
            "words",
            [],
        )

        target["words"] = [
            word
            for word in words
            if str(word).lower()
            != value.lower()
        ]

    elif sub == "list":

        words = target.get(
            "words",
            [],
        )

        await ctx.send(
            embed=discord.Embed(
                description=(
                    "🤬 Configured words:\n"
                    + (
                        "\n".join(
                            f"• `{word}`"
                            for word in words
                        )
                        if words
                        else "None"
                    )
                ),
                color=C["brand"],
            )
        )

        return

    elif sub == "set":

        if value != "action" or extra is None:

            await ctx.send(
                "Usage: `,antibadwords set action delete/mute/kick/ban`"
            )
            return

        if extra.lower() not in {
            "delete",
            "mute",
            "kick",
            "ban",
        }:

            await ctx.send(
                "❌ Invalid action."
            )
            return

        target["action"] = extra.lower()

    else:

        await ctx.send(
            "❌ Unknown option. Use `,automodhelp`."
        )
        return

    d[gid] = cfg

    save_automod(
        d
    )

    await ctx.send(
        embed=discord.Embed(
            description=(
                "✅ Anti-Bad-Words configuration updated."
            ),
            color=C["success"],
        )
    )


# ============================================================================
# ANTI-CAPS COMMAND
# ============================================================================

@commands.command(
    name="anticaps"
)
@commands.has_permissions(
    administrator=True
)
async def anticaps_cmd(
    ctx,
    sub: str = None,
    option: str = None,
    value: str = None,
):
    if ctx.guild is None:
        return

    d = load_automod()

    gid = str(
        ctx.guild.id
    )

    cfg = d.setdefault(
        gid,
        _default_am_config(),
    )

    target = cfg["anti_caps"]

    if sub in (
        "on",
        "enable",
    ):

        target["enabled"] = True

    elif sub in (
        "off",
        "disable",
    ):

        target["enabled"] = False

    elif sub == "set":

        if option is None or value is None:

            await ctx.send(
                "Usage: `,anticaps set threshold/action <value>`"
            )
            return

        option = option.lower()

        if option == "threshold":

            try:
                target["threshold"] = float(
                    value
                )
            except ValueError:
                await ctx.send(
                    "❌ Threshold must be a number."
                )
                return

        elif option == "action":

            if value.lower() not in {
                "delete",
                "mute",
                "kick",
                "ban",
            }:

                await ctx.send(
                    "❌ Invalid action."
                )
                return

            target["action"] = value.lower()

        else:

            await ctx.send(
                "❌ Unknown setting."
            )
            return

    else:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    f"🔡 Anti-Caps: "
                    f"{_am_status_line(target.get('enabled', False))}\n"
                    f"Threshold: `{target.get('threshold', 70)}%`\n"
                    f"Action: `{target.get('action', 'delete')}`"
                ),
                color=C["brand"],
            )
        )
        return

    d[gid] = cfg

    save_automod(
        d
    )

    await ctx.send(
        embed=discord.Embed(
            description=(
                "✅ Anti-Caps configuration updated."
            ),
            color=C["success"],
        )
    )


# ============================================================================
# ANTI-EVERYONE COMMAND
# ============================================================================

@commands.command(
    name="antieveryone"
)
@commands.has_permissions(
    administrator=True
)
async def antieveryone_cmd(
    ctx,
    sub: str = None,
    option: str = None,
    value: str = None,
):
    if ctx.guild is None:
        return

    d = load_automod()

    gid = str(
        ctx.guild.id
    )

    cfg = d.setdefault(
        gid,
        _default_am_config(),
    )

    target = cfg["anti_everyone"]

    if sub in (
        "on",
        "enable",
    ):

        target["enabled"] = True

    elif sub in (
        "off",
        "disable",
    ):

        target["enabled"] = False

    elif sub == "set":

        if option != "action" or value is None:

            await ctx.send(
                "Usage: `,antieveryone set action delete/mute/kick/ban`"
            )
            return

        if value.lower() not in {
            "delete",
            "mute",
            "kick",
            "ban",
        }:

            await ctx.send(
                "❌ Invalid action."
            )
            return

        target["action"] = value.lower()

    else:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    f"📢 Anti-Everyone: "
                    f"{_am_status_line(target.get('enabled', False))}\n"
                    f"Action: `{target.get('action', 'delete')}`"
                ),
                color=C["brand"],
            )
        )
        return

    d[gid] = cfg

    save_automod(
        d
    )

    await ctx.send(
        embed=discord.Embed(
            description=(
                "✅ Anti-Everyone configuration updated."
            ),
            color=C["success"],
        )
    )


# ============================================================================
# AUDIT LOG HELPERS
# ============================================================================

async def _get_audit_actor(
    guild,
    action,
):
    try:

        async for entry in guild.audit_logs(
            limit=5,
            action=action,
        ):

            if (
                datetime.datetime.now(
                    datetime.timezone.utc
                )
                - entry.created_at
            ).total_seconds() < 15:

                return entry.user

    except Exception:
        pass

    return None


async def _handle_destructive_event(
    guild,
    actor,
    cfg,
    tracker,
    action_name,
    target,
    module_key,
):
    """
    Shared threshold handling for role/channel deletion and bans.
    """

    if actor is None:
        return

    if actor.bot:
        return

    if actor.guild_permissions.administrator:
        return

    if _am_is_whitelisted(
        cfg,
        actor,
    ):
        return

    now = _tm.monotonic()

    tracker.setdefault(
        guild.id,
        {},
    ).setdefault(
        actor.id,
        [],
    )

    tracker[
        guild.id
    ][
        actor.id
    ] = [
        timestamp
        for timestamp in tracker[
            guild.id
        ][
            actor.id
        ]
        if now - timestamp < float(
            cfg.get(
                "window",
                10,
            )
        )
    ]

    tracker[
        guild.id
    ][
        actor.id
    ].append(
        now
    )

    count = len(
        tracker[
            guild.id
        ][
            actor.id
        ]
    )

    threshold = int(
        cfg.get(
            "threshold",
            3,
        )
    )

    if count < threshold:
        return

    tracker[
        guild.id
    ][
        actor.id
    ] = []

    result = await _am_action(
        guild,
        actor,
        cfg.get(
            "action",
            "ban",
        ),
        action_name,
        10,
    )

    embed = discord.Embed(
        title=f"🚨 AutoMod — {module_key}",
        color=C["danger"],
        timestamp=datetime.datetime.now(
            datetime.timezone.utc
        ),
    )

    embed.add_field(
        name="Actor",
        value=f"{actor} (`{actor.id}`)",
    )

    embed.add_field(
        name="Trigger",
        value=f"{count} events",
    )

    embed.add_field(
        name="Action",
        value=result,
    )

    if target is not None:

        embed.add_field(
            name="Target",
            value=str(target),
        )

    await _am_log(
        guild,
        embed,
    )


# ============================================================================
# COG
# ============================================================================

class AutoMod(commands.Cog):

    def __init__(
        self,
        bot,
    ):
        self.bot = bot

    # ========================================================================
    # MESSAGE LISTENER
    # ========================================================================

    @commands.Cog.listener()
    async def on_message(
        self,
        message,
    ):

        if message.author.bot:
            return

        try:

            await _automod_check_message(
                self,
                message,
            )

        except Exception as e:

            print(
                "[AUTOMOD] Message check failed: "
                f"{type(e).__name__}: {e}"
            )

    # ========================================================================
    # MEMBER BAN
    # ========================================================================

    @commands.Cog.listener()
    async def on_member_ban(
        self,
        guild,
        user,
    ):

        cfg = _am_cfg(
            guild.id
        )

        if not cfg.get(
            "enabled"
        ):
            return

        ban_cfg = cfg.get(
            "anti_ban",
            {},
        )

        if not ban_cfg.get(
            "enabled"
        ):
            return

        actor = await _get_audit_actor(
            guild,
            discord.AuditLogAction.ban,
        )

        await _handle_destructive_event(
            guild,
            actor,
            ban_cfg,
            _ban_tracker,
            "Mass ban detected",
            user,
            "Anti-Ban",
        )

    # ========================================================================
    # ROLE DELETE
    # ========================================================================

    @commands.Cog.listener()
    async def on_guild_role_delete(
        self,
        role,
    ):

        guild = role.guild

        cfg = _am_cfg(
            guild.id
        )

        if not cfg.get(
            "enabled"
        ):
            return

        role_cfg = cfg.get(
            "anti_role",
            {},
        )

        if not role_cfg.get(
            "enabled"
        ):
            return

        actor = await _get_audit_actor(
            guild,
            discord.AuditLogAction.role_delete,
        )

        await _handle_destructive_event(
            guild,
            actor,
            role_cfg,
            _role_delete_tracker,
            "Mass role deletion detected",
            role,
            "Anti-Role Deletion",
        )

    # ========================================================================
    # CHANNEL DELETE
    # ========================================================================

    @commands.Cog.listener()
    async def on_guild_channel_delete(
        self,
        channel,
    ):

        guild = channel.guild

        cfg = _am_cfg(
            guild.id
        )

        if not cfg.get(
            "enabled"
        ):
            return

        channel_cfg = cfg.get(
            "anti_channel",
            {},
        )

        if not channel_cfg.get(
            "enabled"
        ):
            return

        actor = await _get_audit_actor(
            guild,
            discord.AuditLogAction.channel_delete,
        )

        await _handle_destructive_event(
            guild,
            actor,
            channel_cfg,
            _channel_delete_tracker,
            "Mass channel deletion detected",
            channel,
            "Anti-Channel Delete",
        )


# ============================================================================
# EXTENSION SETUP
# ============================================================================

async def setup(
    bot,
):
    await bot.add_cog(
        AutoMod(bot)
    )

    # These commands are module-level commands, so they must be explicitly
    # registered with the bot. They are not methods of AutoMod.
    module_commands = [
        automod_cmd,
        automodlog_cmd,
        automodhelp_cmd,
        antispam_cmd,
        antimention_cmd,
        antiraid_cmd,
        antiraidoff_cmd,
        antirole_cmd,
        antichannel_cmd,
        antiban_cmd,
        antinuke_cmd,
        antilink_cmd,
        antibadwords_cmd,
        anticaps_cmd,
        antieveryone_cmd,
    ]

    for command in module_commands:

        if bot.get_command(
            command.name
        ) is None:

            bot.add_command(
                command
            )