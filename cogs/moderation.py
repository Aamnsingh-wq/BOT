import discord
from discord.ext import commands
import datetime
import asyncio

from config import (
    PREFIX,
    LOG_CH_ID,
    STAFF_ROLE_ID,
)

from core.database import (
    load_data,
    save_data,
)

from utils.cog_shared import (
    bot,
    C,
    P,
    footer,
    send_log,
)


# ============================================================
# HELPERS
# ============================================================

async def try_dm(
    member: discord.Member,
    content: str,
):
    """Try to DM a member without allowing a closed DM to break the command."""
    try:
        await member.send(content=content)
    except (
        discord.Forbidden,
        discord.HTTPException,
    ):
        pass


def mod_embed(
    title: str,
    color: int,
    **fields,
) -> discord.Embed:
    """Create a standard moderation embed."""

    embed = discord.Embed(
        title=title,
        color=color,
        timestamp=datetime.datetime.now(
            datetime.timezone.utc
        ),
    )

    for name, value in fields.items():
        embed.add_field(
            name=str(name),
            value=str(value),
            inline=True,
        )

    embed.set_footer(
        text=footer("Moderation")
    )

    return embed


async def _am_log(
    guild: discord.Guild,
    embed: discord.Embed,
):
    """Send a moderation/automod log through the existing log system."""

    try:
        await send_log(
            guild,
            embed,
        )
    except Exception as exc:
        print(
            f"⚠️ Moderation log error: "
            f"{type(exc).__name__}: {exc}"
        )


def _default_am_config() -> dict:
    """Default moderation/automod configuration."""

    return {
        "quarantine_role": None,
        "quarantined": {},
    }


def load_automod() -> dict:
    """
    Load automod/quarantine configuration from the existing
    project database.

    This keeps the quarantine system inside the existing
    load_data()/save_data() architecture.
    """

    data = load_data()

    automod = data.setdefault(
        "automod",
        {},
    )

    return automod


def save_automod(data: dict):
    """Persist automod/quarantine configuration."""

    full_data = load_data()

    full_data["automod"] = data

    save_data(
        full_data
    )


# ============================================================
# QUARANTINE HELPERS
# ============================================================

async def _get_quarantine_role(
    guild: discord.Guild,
) -> discord.Role | None:
    """Get the configured quarantine role."""

    data = load_automod()

    config = data.get(
        str(guild.id),
        {},
    )

    role_id = config.get(
        "quarantine_role"
    )

    if not role_id:
        return None

    try:
        return guild.get_role(
            int(role_id)
        )
    except (
        TypeError,
        ValueError,
    ):
        return None


async def _quarantine_member(
    guild: discord.Guild,
    member: discord.Member,
    reason: str,
) -> bool:
    """
    Remove manageable roles from a member and apply the
    configured quarantine role.

    Original roles are stored so they can be restored later.
    """

    if not guild or not member:
        return False

    quarantine_role = await _get_quarantine_role(
        guild
    )

    if quarantine_role is None:
        return False

    # The bot cannot manage a role above/equal to its top role.
    me = guild.me

    if me is None:
        return False

    if (
        quarantine_role >= me.top_role
    ):
        return False

    if (
        member.top_role >= me.top_role
        and member != guild.owner
    ):
        return False

    # Do not quarantine the guild owner.
    if member.id == guild.owner_id:
        return False

    data = load_automod()

    guild_config = data.setdefault(
        str(guild.id),
        _default_am_config(),
    )

    quarantined = guild_config.setdefault(
        "quarantined",
        {},
    )

    # Save current manageable roles.
    original_roles = [
        role.id
        for role in member.roles
        if role != guild.default_role
        and role < me.top_role
        and role != quarantine_role
    ]

    quarantined[str(member.id)] = {
        "original_roles": original_roles,
        "reason": reason,
        "time": datetime.datetime.now(
            datetime.timezone.utc
        ).isoformat(),
    }

    save_automod(
        data
    )

    try:
        # Remove roles the bot can manage.
        removable_roles = [
            role
            for role in member.roles
            if role != guild.default_role
            and role < me.top_role
            and role != quarantine_role
        ]

        if removable_roles:
            await member.remove_roles(
                *removable_roles,
                reason=f"Quarantine: {reason}",
            )

        await member.add_roles(
            quarantine_role,
            reason=f"Quarantine: {reason}",
        )

        return True

    except (
        discord.Forbidden,
        discord.HTTPException,
    ):
        # Roll back the stored quarantine record if Discord
        # rejected the role operation.
        quarantined.pop(
            str(member.id),
            None,
        )

        save_automod(
            data
        )

        return False


async def _unquarantine_member(
    guild: discord.Guild,
    member: discord.Member,
) -> bool:
    """Remove quarantine role and restore previously saved roles."""

    if not guild or not member:
        return False

    data = load_automod()

    guild_config = data.get(
        str(guild.id),
        {},
    )

    quarantined = guild_config.get(
        "quarantined",
        {},
    )

    record = quarantined.get(
        str(member.id)
    )

    if not record:
        return False

    me = guild.me

    if me is None:
        return False

    quarantine_role = await _get_quarantine_role(
        guild
    )

    try:
        if quarantine_role and quarantine_role in member.roles:
            if quarantine_role < me.top_role:
                await member.remove_roles(
                    quarantine_role,
                    reason="Member unquarantined",
                )

        role_ids = record.get(
            "original_roles",
            [],
        )

        roles_to_restore = []

        for role_id in role_ids:

            try:
                role = guild.get_role(
                    int(role_id)
                )
            except (
                TypeError,
                ValueError,
            ):
                continue

            if role is None:
                continue

            if role == guild.default_role:
                continue

            if role >= me.top_role:
                continue

            roles_to_restore.append(
                role
            )

        if roles_to_restore:
            await member.add_roles(
                *roles_to_restore,
                reason="Restore roles after quarantine",
            )

        quarantined.pop(
            str(member.id),
            None,
        )

        save_automod(
            data
        )

        return True

    except (
        discord.Forbidden,
        discord.HTTPException,
    ):
        return False


# ============================================================
# COG
# ============================================================

class Moderation(
    commands.Cog
):

    def __init__(
        self,
        bot: commands.Bot,
    ):
        self.bot = bot


# ============================================================
# KICK
# ============================================================

@commands.command(
    name="kick",
)
@commands.has_permissions(
    kick_members=True,
)
async def kick_cmd(
    ctx,
    member: discord.Member,
    *,
    reason="No reason provided",
):
    await try_dm(
        member,
        content=(
            f"👢 You were **kicked** from "
            f"**{ctx.guild.name}**.\n> {reason}"
        ),
    )

    await member.kick(
        reason=reason
    )

    e = mod_embed(
        "👢 Member Kicked",
        C["warn"],
        User=f"{member}\n`{member.id}`",
        Moderator=ctx.author.mention,
        Reason=reason,
    )

    await ctx.send(
        embed=e
    )

    await send_log(
        ctx.guild,
        e,
    )


# ============================================================
# BAN
# ============================================================

@commands.command(
    name="ban",
)
@commands.has_permissions(
    ban_members=True,
)
async def ban_cmd(
    ctx,
    member: discord.Member,
    *,
    reason="No reason provided",
):
    await try_dm(
        member,
        content=(
            f"🔨 You were **banned** from "
            f"**{ctx.guild.name}**.\n> {reason}"
        ),
    )

    await member.ban(
        reason=reason,
        delete_message_days=0,
    )

    e = mod_embed(
        "🔨 Member Banned",
        C["danger"],
        User=f"{member}\n`{member.id}`",
        Moderator=ctx.author.mention,
        Reason=reason,
    )

    await ctx.send(
        embed=e
    )

    await send_log(
        ctx.guild,
        e,
    )


# ============================================================
# IP BAN
# ============================================================

@commands.command(
    name="ipban",
)
@commands.has_permissions(
    ban_members=True,
)
async def ipban_cmd(
    ctx,
    member: discord.Member,
    *,
    reason="IP Ban",
):
    await try_dm(
        member,
        content=(
            f"🌐 You were **IP banned** from "
            f"**{ctx.guild.name}**.\n> {reason}"
        ),
    )

    await member.ban(
        reason=f"[IP BAN] {reason}",
        delete_message_days=7,
    )

    e = mod_embed(
        "🌐🔨 IP Banned",
        C["danger"],
        User=f"{member}\n`{member.id}`",
        Moderator=ctx.author.mention,
        Reason=reason,
    )

    e.set_footer(
        text=footer(
            "7 days of messages deleted"
        )
    )

    await ctx.send(
        embed=e
    )

    await send_log(
        ctx.guild,
        e,
    )


# ============================================================
# UNBAN
# ============================================================

@commands.command(
    name="unban",
)
@commands.has_permissions(
    ban_members=True,
)
async def unban_cmd(
    ctx,
    user_id: int,
):
    try:
        user = await bot.fetch_user(
            user_id
        )

        await ctx.guild.unban(
            user
        )

        e = mod_embed(
            "✅ Unbanned",
            C["success"],
            User=f"{user}\n`{user.id}`",
            Moderator=ctx.author.mention,
        )

        await ctx.send(
            embed=e
        )

        await send_log(
            ctx.guild,
            e,
        )

    except discord.NotFound:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    "❌ Not banned or user doesn't exist."
                ),
                color=C["danger"],
            )
        )


# ============================================================
# MUTE
# ============================================================

@commands.command(
    name="mute",
)
@commands.has_permissions(
    moderate_members=True,
)
async def mute_cmd(
    ctx,
    member: discord.Member,
    duration: int = 10,
    *,
    reason="No reason",
):
    if duration <= 0:
        await ctx.send(
            embed=discord.Embed(
                description=(
                    "❌ Duration must be greater than 0 minutes."
                ),
                color=C["danger"],
            )
        )
        return

    until = (
        discord.utils.utcnow()
        + datetime.timedelta(
            minutes=duration
        )
    )

    await member.timeout(
        until,
        reason=reason,
    )

    e = mod_embed(
        "🔇 Muted",
        C["warn"],
        User=f"{member}\n`{member.id}`",
        Duration=f"{duration} min",
        Reason=reason,
    )

    await ctx.send(
        embed=e
    )

    await send_log(
        ctx.guild,
        e,
    )

    await try_dm(
        member,
        content=(
            f"🔇 You were **muted** in "
            f"**{ctx.guild.name}** for "
            f"**{duration} min**.\n> {reason}"
        ),
    )


# ============================================================
# UNMUTE
# ============================================================

@commands.command(
    name="unmute",
)
@commands.has_permissions(
    moderate_members=True,
)
async def unmute_cmd(
    ctx,
    member: discord.Member,
):
    await member.timeout(
        None
    )

    e = mod_embed(
        "🔊 Unmuted",
        C["success"],
        User=f"{member}\n`{member.id}`",
        Moderator=ctx.author.mention,
    )

    await ctx.send(
        embed=e
    )

    await send_log(
        ctx.guild,
        e,
    )


# ============================================================
# WARN
# ============================================================

@commands.command(
    name="warn",
)
@commands.has_permissions(
    kick_members=True,
)
async def warn_cmd(
    ctx,
    member: discord.Member,
    *,
    reason="No reason",
):
    data = load_data()

    data.setdefault(
        "warnings",
        {},
    ).setdefault(
        str(member.id),
        [],
    ).append(
        {
            "reason": reason,
            "by": str(ctx.author),
            "at": datetime.datetime.now(
                datetime.timezone.utc
            ).isoformat(),
        }
    )

    save_data(
        data
    )

    count = len(
        data["warnings"][
            str(member.id)
        ]
    )

    e = mod_embed(
        f"⚠️ Warning #{count}",
        C["warn"],
        User=f"{member}\n`{member.id}`",
        Warning=f"#{count}",
        Reason=reason,
    )

    await ctx.send(
        embed=e
    )

    await send_log(
        ctx.guild,
        e,
    )

    await try_dm(
        member,
        content=(
            f"⚠️ You received **Warning #{count}** "
            f"in **{ctx.guild.name}**.\n> {reason}"
        ),
    )


# ============================================================
# WARNINGS
# ============================================================

@commands.command(
    name="warnings",
)
async def warnings_cmd(
    ctx,
    member: discord.Member = None,
):
    member = member or ctx.author

    warns = (
        load_data()
        .get(
            "warnings",
            {},
        )
        .get(
            str(member.id),
            [],
        )
    )

    if not warns:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    f"✅ {member.mention} "
                    "has no warnings."
                ),
                color=C["success"],
            )
        )

        return

    e = discord.Embed(
        title=(
            f"⚠️ Warnings — "
            f"{member.display_name}"
        ),
        color=C["warn"],
        timestamp=datetime.datetime.now(
            datetime.timezone.utc
        ),
    )

    for idx, warning in enumerate(
        warns,
        1,
    ):
        e.add_field(
            name=(
                f"#{idx} · "
                f"{warning.get('at', '')[:10]}"
            ),
            value=(
                f"**Reason:** "
                f"{warning.get('reason', '—')}\n"
                f"**By:** "
                f"{warning.get('by', 'Unknown')}"
            ),
            inline=False,
        )

    e.set_footer(
        text=footer(
            f"{len(warns)} warning(s)"
        )
    )

    await ctx.send(
        embed=e
    )


# ============================================================
# CLEAR WARNINGS
# ============================================================

@commands.command(
    name="clearwarn",
)
@commands.has_permissions(
    kick_members=True,
)
async def clearwarn_cmd(
    ctx,
    member: discord.Member,
):
    data = load_data()

    data.setdefault(
        "warnings",
        {},
    )[str(member.id)] = []

    save_data(
        data
    )

    await ctx.send(
        embed=discord.Embed(
            description=(
                f"✅ Warnings cleared for "
                f"{member.mention}."
            ),
            color=C["success"],
        )
    )


# ============================================================
# PURGE
# ============================================================

@commands.command(
    name="purge",
)
@commands.has_permissions(
    manage_messages=True,
)
async def purge_cmd(
    ctx,
    amount: int,
):
    if not 1 <= amount <= 1000:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    "❌ Amount must be 1–1000."
                ),
                color=C["danger"],
            )
        )

        return

    deleted = await ctx.channel.purge(
        limit=amount + 1
    )

    m = await ctx.send(
        embed=discord.Embed(
            description=(
                f"🗑️ Deleted "
                f"**{len(deleted) - 1}** messages."
            ),
            color=C["success"],
        )
    )

    await asyncio.sleep(
        3
    )

    try:
        await m.delete()
    except discord.NotFound:
        pass


# ============================================================
# LOCK
# ============================================================

@commands.command(
    name="lock",
)
@commands.has_permissions(
    manage_channels=True,
)
async def lock_cmd(
    ctx,
):
    await ctx.channel.set_permissions(
        ctx.guild.default_role,
        send_messages=False,
    )

    e = mod_embed(
        "🔒 Channel Locked",
        C["danger"],
        Channel=ctx.channel.mention,
        By=ctx.author.mention,
    )

    await ctx.send(
        embed=e
    )

    await send_log(
        ctx.guild,
        e,
    )


# ============================================================
# UNLOCK
# ============================================================

@commands.command(
    name="unlock",
)
@commands.has_permissions(
    manage_channels=True,
)
async def unlock_cmd(
    ctx,
):
    await ctx.channel.set_permissions(
        ctx.guild.default_role,
        send_messages=True,
    )

    e = mod_embed(
        "🔓 Channel Unlocked",
        C["success"],
        Channel=ctx.channel.mention,
        By=ctx.author.mention,
    )

    await ctx.send(
        embed=e
    )

    await send_log(
        ctx.guild,
        e,
    )


# ============================================================
# QUARANTINE
# ============================================================

@commands.command(
    name="quarantine",
)
@commands.has_permissions(
    administrator=True,
)
async def quarantine_cmd(
    ctx,
    member: discord.Member = None,
    *,
    reason: str = "No reason provided",
):
    if not member:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    f"❌ Usage: "
                    f"`{P}quarantine @user [reason]`"
                ),
                color=C["danger"],
            )
        )

        return

    if member.guild_permissions.administrator:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    "❌ Cannot quarantine an administrator."
                ),
                color=C["danger"],
            )
        )

        return

    ok = await _quarantine_member(
        ctx.guild,
        member,
        reason,
    )

    if ok:

        e = discord.Embed(
            title="🔒 Member Quarantined",
            color=C["danger"],
            timestamp=datetime.datetime.now(
                datetime.timezone.utc
            ),
        )

        e.add_field(
            name="Member",
            value=(
                f"{member.mention} "
                f"(`{member.id}`)"
            ),
        )

        e.add_field(
            name="By",
            value=ctx.author.mention,
        )

        e.add_field(
            name="Reason",
            value=reason,
            inline=False,
        )

        e.set_footer(
            text=footer(
                "Use ,unquarantine to restore"
            )
        )

        await ctx.send(
            embed=e
        )

        await _am_log(
            ctx.guild,
            e,
        )

        await try_dm(
            member,
            content=(
                f"🔒 You have been **quarantined** "
                f"in **{ctx.guild.name}**.\n"
                f"> **Reason:** {reason}\n"
                "Contact a staff member if you believe "
                "this is a mistake."
            ),
        )

    else:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    "❌ Quarantine failed — check bot "
                    "permissions and role hierarchy."
                ),
                color=C["danger"],
            )
        )


# ============================================================
# UNQUARANTINE
# ============================================================

@commands.command(
    name="unquarantine",
)
@commands.has_permissions(
    administrator=True,
)
async def unquarantine_cmd(
    ctx,
    member: discord.Member = None,
):
    if not member:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    f"❌ Usage: "
                    f"`{P}unquarantine @user`"
                ),
                color=C["danger"],
            )
        )

        return

    ok = await _unquarantine_member(
        ctx.guild,
        member,
    )

    if ok:

        e = discord.Embed(
            title="🔓 Member Unquarantined",
            color=C["success"],
            timestamp=datetime.datetime.now(
                datetime.timezone.utc
            ),
        )

        e.add_field(
            name="Member",
            value=(
                f"{member.mention} "
                f"(`{member.id}`)"
            ),
        )

        e.add_field(
            name="By",
            value=ctx.author.mention,
        )

        e.set_footer(
            text=footer(
                "Original roles restored"
            )
        )

        await ctx.send(
            embed=e
        )

        await _am_log(
            ctx.guild,
            e,
        )

        await try_dm(
            member,
            content=(
                f"🔓 You have been **unquarantined** "
                f"in **{ctx.guild.name}**. "
                "Your roles have been restored."
            ),
        )

    else:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    "❌ That member is not quarantined "
                    "or role restoration failed."
                ),
                color=C["danger"],
            )
        )


# ============================================================
# QUARANTINE LIST
# ============================================================

@commands.command(
    name="quarantinelist",
    aliases=["qlist"],
)
@commands.has_permissions(
    administrator=True,
)
async def quarantinelist_cmd(
    ctx,
):
    d = load_automod()

    cfg = d.get(
        str(ctx.guild.id),
        {},
    )

    quarantined = cfg.get(
        "quarantined",
        {},
    )

    if not quarantined:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    "✅ No members are currently quarantined."
                ),
                color=C["success"],
            )
        )

        return

    e = discord.Embed(
        title="🔒 Quarantined Members",
        color=C["danger"],
        timestamp=datetime.datetime.now(
            datetime.timezone.utc
        ),
    )

    for uid, info in list(
        quarantined.items()
    )[:25]:

        try:
            member = ctx.guild.get_member(
                int(uid)
            )
        except (
            TypeError,
            ValueError,
        ):
            member = None

        name = (
            str(member)
            if member
            else f"`{uid}`"
        )

        e.add_field(
            name=name,
            value=(
                f"**Reason:** "
                f"{info.get('reason', '—')}\n"
                f"**When:** "
                f"{info.get('time', '?')[:10]}\n"
                f"**Roles saved:** "
                f"{len(info.get('original_roles', []))}"
            ),
            inline=False,
        )

    e.set_footer(
        text=footer(
            f"{len(quarantined)} quarantined member(s)"
        )
    )

    await ctx.send(
        embed=e
    )


# ============================================================
# SET QUARANTINE ROLE
# ============================================================

@commands.command(
    name="setquarantinerole",
)
@commands.has_permissions(
    administrator=True,
)
async def setquarantinerole_cmd(
    ctx,
    role: discord.Role = None,
):
    if not role:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    f"❌ Usage: "
                    f"`{P}setquarantinerole @role`"
                ),
                color=C["danger"],
            )
        )

        return

    me = ctx.guild.me

    if me and role >= me.top_role:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    "❌ I cannot manage that role because "
                    "it is above or equal to my highest role."
                ),
                color=C["danger"],
            )
        )

        return

    d = load_automod()

    gid = str(
        ctx.guild.id
    )

    cfg = d.setdefault(
        gid,
        _default_am_config(),
    )

    cfg["quarantine_role"] = role.id

    cfg.setdefault(
        "quarantined",
        {},
    )

    save_automod(
        d
    )

    await ctx.send(
        embed=discord.Embed(
            description=(
                f"✅ **{role.name}** is now the "
                "quarantine role."
            ),
            color=C["success"],
        )
    )


# ============================================================
# EXTENSION SETUP
# ============================================================

async def setup(
    bot: commands.Bot,
):
    await bot.add_cog(
        Moderation(bot)
    )

    print(
        "✅ Moderation module loaded successfully."
    )