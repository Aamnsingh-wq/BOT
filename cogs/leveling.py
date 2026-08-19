import discord
from discord.ext import commands
import datetime

from core.database import (
    load_data,
    save_data,
)

from config import (
    PREFIX,
    LOG_CH_ID,
    STAFF_ROLE_ID,
)

from utils.cog_shared import (
    C,
    P,
    footer,
    _bot_icon,
)


# ============================================================
# LEVEL / XP HELPERS
# ============================================================

def xp_needed(level: int) -> int:
    """
    Return the XP required to move from the current level
    to the next level.

    Keeps the existing XP system self-contained.
    """
    level = max(0, int(level))
    return 100 + (level * 50)


async def _announce_level_up(
    member: discord.Member,
    level: int,
    fallback_channel=None,
):
    """
    Announce a level-up in the configured level channel.

    Falls back to the channel where the XP was earned if no
    level channel has been configured.
    """

    data = load_data()

    channel_id = (
        data
        .get("settings", {})
        .get("level_channel")
    )

    channel = None

    if channel_id:
        try:
            channel = member.guild.get_channel(
                int(channel_id)
            )
        except (
            TypeError,
            ValueError,
        ):
            channel = None

    if channel is None:
        channel = fallback_channel

    if channel is None:
        return

    embed = discord.Embed(
        title="🎉 Level Up!",
        description=(
            f"{member.mention} has reached "
            f"**Level {level}**!"
        ),
        color=C["purple"],
        timestamp=datetime.datetime.now(
            datetime.timezone.utc
        ),
    )

    embed.set_thumbnail(
        url=member.display_avatar.url
    )

    embed.set_footer(
        text=footer()
    )

    try:
        await channel.send(
            embed=embed
        )
    except (
        discord.Forbidden,
        discord.HTTPException,
    ):
        pass


async def _apply_level_roles(
    member: discord.Member,
    level: int,
):
    """
    Apply the configured role for the member's new level.

    Existing role mappings are preserved.
    """

    data = load_data()

    level_roles = (
        data
        .get("settings", {})
        .get("level_roles", {})
    )

    role_name = level_roles.get(
        str(level)
    )

    if not role_name:
        return

    role = discord.utils.get(
        member.guild.roles,
        name=role_name,
    )

    if role is None:
        return

    me = member.guild.me

    if me is None:
        return

    if role >= me.top_role:
        return

    try:
        if role not in member.roles:
            await member.add_roles(
                role,
                reason=f"Reached level {level}",
            )
    except (
        discord.Forbidden,
        discord.HTTPException,
    ):
        pass


# ============================================================
# COG
# ============================================================

class Leveling(
    commands.Cog
):

    def __init__(
        self,
        bot: commands.Bot,
    ):
        self.bot = bot


# ============================================================
# RANK
# ============================================================

@commands.command(
    name="rank",
    aliases=[
        "level",
        "lvl",
    ],
)
async def rank_cmd(
    ctx,
    member: discord.Member = None,
):
    member = member or ctx.author

    d = load_data()

    xpd = (
        d
        .get("xp", {})
        .get(
            str(member.id),
            {
                "xp": 0,
                "level": 0,
                "total_msgs": 0,
            },
        )
    )

    lvl = xpd.get(
        "level",
        0,
    )

    cur = xpd.get(
        "xp",
        0,
    )

    need = xp_needed(
        lvl
    )

    pct = (
        min(
            1.0,
            cur / need,
        )
        if need
        else 0
    )

    dot_total = 10

    dot_filled = int(
        dot_total * pct
    )

    xp_bar = (
        "🔵" * dot_filled
        + "⚫" * (
            dot_total - dot_filled
        )
    )

    all_xp = d.get(
        "xp",
        {},
    )

    ranked = sorted(
        all_xp.items(),
        key=lambda x: (
            x[1].get("level", 0),
            x[1].get("xp", 0),
        ),
        reverse=True,
    )

    rank_pos = next(
        (
            i + 1
            for i, (
                uid,
                _,
            ) in enumerate(ranked)
            if uid == str(member.id)
        ),
        None,
    )

    e = discord.Embed(
        title=(
            f"🏅 Rank Card · "
            f"{member.display_name}"
        ),
        description=(
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"> 🎚️ **Level:** `{lvl}`\n"
            f"> ✨ **XP:** `{cur:,} / {need:,}`\n"
            f"> 🏆 **Server Rank:** "
            f"`{'#' + str(rank_pos) if rank_pos else '—'}`\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"**Progress to Level {lvl + 1}**\n"
            f"{xp_bar} `{pct * 100:.1f}%`"
        ),
        color=(
            member.color
            if member.color.value
            else C["purple"]
        ),
        timestamp=datetime.datetime.now(
            datetime.timezone.utc
        ),
    )

    e.set_thumbnail(
        url=member.display_avatar.url
    )

    e.add_field(
        name="💬 Messages",
        value=(
            f"**{xpd.get('total_msgs', 0):,}**"
        ),
        inline=True,
    )

    e.add_field(
        name="⬆️ Next Level at",
        value=f"**{need:,} XP**",
        inline=True,
    )

    icon = _bot_icon()

    if icon:
        e.set_author(
            name="Blood Oath Bot",
            icon_url=icon,
        )

    e.set_footer(
        text=footer()
    )

    await ctx.send(
        embed=e
    )


# ============================================================
# LEADERBOARD
# ============================================================

@commands.command(
    name="leaderboard",
    aliases=[
        "lb",
        "top",
    ],
)
async def leaderboard_cmd(
    ctx,
):
    d = load_data().get(
        "xp",
        {},
    )

    if not d:

        await ctx.send(
            embed=discord.Embed(
                description="❌ No XP data yet.",
                color=C["danger"],
            )
        )

        return

    ranked = sorted(
        d.items(),
        key=lambda x: (
            x[1].get("level", 0),
            x[1].get("xp", 0),
        ),
        reverse=True,
    )[:10]

    medals = [
        "🥇",
        "🥈",
        "🥉",
    ]

    e = discord.Embed(
        title="🏆 XP Leaderboard",
        color=C["gold"],
        timestamp=datetime.datetime.now(
            datetime.timezone.utc
        ),
    )

    for i, (
        uid,
        xpd,
    ) in enumerate(
        ranked,
        1,
    ):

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
            member.display_name
            if member
            else f"<@{uid}>"
        )

        label = (
            medals[i - 1]
            if i <= 3
            else f"#{i}"
        )

        e.add_field(
            name=f"{label} {name}",
            value=(
                f"Level **{xpd.get('level', 0)}** "
                f"· XP **{xpd.get('xp', 0)}** "
                f"· Msgs {xpd.get('total_msgs', 0)}"
            ),
            inline=False,
        )

    e.set_footer(
        text=footer()
    )

    await ctx.send(
        embed=e
    )


# ============================================================
# SET LEVEL CHANNEL
# ============================================================

@commands.command(
    name="setlevelchannel",
)
@commands.has_permissions(
    administrator=True,
)
async def setlevelchannel_cmd(
    ctx,
    channel: discord.TextChannel = None,
):
    channel = channel or ctx.channel

    d = load_data()

    d.setdefault(
        "settings",
        {},
    )["level_channel"] = channel.id

    save_data(
        d
    )

    await ctx.send(
        embed=discord.Embed(
            description=(
                "✅ Level-up announcements will be "
                f"posted in {channel.mention}."
            ),
            color=C["success"],
        )
    )


# ============================================================
# SET LEVEL ROLE
# ============================================================

@commands.command(
    name="setlevelrole",
)
@commands.has_permissions(
    administrator=True,
)
async def setlevelrole_cmd(
    ctx,
    level: int,
    *,
    role_name: str,
):
    """
    ,setlevelrole <level> <role name>

    Example:
    ,setlevelrole 5 New Client
    ,setlevelrole 10 Regular Client
    ,setlevelrole 15 Old Client
    ,setlevelrole 20 VIP Client
    """

    if level < 1:

        await ctx.send(
            embed=discord.Embed(
                description="❌ Level must be ≥ 1.",
                color=C["danger"],
            )
        )

        return

    role = discord.utils.get(
        ctx.guild.roles,
        name=role_name,
    )

    created = False

    if not role:

        try:
            role = await ctx.guild.create_role(
                name=role_name,
                reason=f"Level {level} role",
            )

            created = True

        except discord.Forbidden:

            await ctx.send(
                embed=discord.Embed(
                    description=(
                        "❌ I don't have permission "
                        "to create roles."
                    ),
                    color=C["danger"],
                )
            )

            return

        except discord.HTTPException:

            await ctx.send(
                embed=discord.Embed(
                    description=(
                        "❌ Discord rejected the role creation."
                    ),
                    color=C["danger"],
                )
            )

            return

    d = load_data()

    d.setdefault(
        "settings",
        {},
    ).setdefault(
        "level_roles",
        {},
    )[str(level)] = role.name

    save_data(
        d
    )

    await ctx.send(
        embed=discord.Embed(
            description=(
                f"✅ Members will receive "
                f"**{role.mention}** at **Level {level}**."
                + (
                    "\n*(role auto-created)*"
                    if created
                    else ""
                )
            ),
            color=C["success"],
        )
    )


# ============================================================
# LEVEL ROLES
# ============================================================

@commands.command(
    name="levelroles",
)
async def levelroles_cmd(
    ctx,
):
    lr = (
        load_data()
        .get("settings", {})
        .get("level_roles", {})
    )

    if not lr:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    f"❌ No level roles set. "
                    f"Use `{P}setlevelrole <lvl> <role>`."
                ),
                color=C["danger"],
            )
        )

        return

    rows = sorted(
        lr.items(),
        key=lambda x: int(x[0]),
    )

    e = discord.Embed(
        title="🏷️ Level Role Rewards",
        color=C["purple"],
        timestamp=datetime.datetime.now(
            datetime.timezone.utc
        ),
    )

    e.description = "\n".join(
        f"**Level {lvl}** → `{name}`"
        for lvl, name in rows
    )

    e.set_footer(
        text=footer()
    )

    await ctx.send(
        embed=e
    )


# ============================================================
# REMOVE LEVEL ROLE
# ============================================================

@commands.command(
    name="removelevelrole",
)
@commands.has_permissions(
    administrator=True,
)
async def removelevelrole_cmd(
    ctx,
    level: int,
):
    d = load_data()

    lr = (
        d.setdefault(
            "settings",
            {},
        ).setdefault(
            "level_roles",
            {},
        )
    )

    if str(level) not in lr:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    f"❌ No role set for level {level}."
                ),
                color=C["danger"],
            )
        )

        return

    lr.pop(
        str(level)
    )

    save_data(
        d
    )

    await ctx.send(
        embed=discord.Embed(
            description=(
                f"✅ Removed level {level} "
                "role mapping."
            ),
            color=C["success"],
        )
    )


# ============================================================
# ADD XP
# ============================================================

@commands.command(
    name="addxp",
)
@commands.has_permissions(
    administrator=True,
)
async def addxp_cmd(
    ctx,
    member: discord.Member,
    amount: int,
):
    if amount <= 0:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    "❌ XP amount must be greater than 0."
                ),
                color=C["danger"],
            )
        )

        return

    d = load_data()

    xpd = (
        d.setdefault(
            "xp",
            {},
        ).setdefault(
            str(member.id),
            {
                "xp": 0,
                "level": 0,
                "total_msgs": 0,
            },
        )
    )

    xpd["xp"] = (
        xpd.get("xp", 0)
        + amount
    )

    leveled = False

    while xpd["xp"] >= xp_needed(
        xpd.get("level", 0)
    ):

        xpd["xp"] -= xp_needed(
            xpd.get("level", 0)
        )

        xpd["level"] = (
            xpd.get("level", 0)
            + 1
        )

        leveled = True

    save_data(
        d
    )

    await ctx.send(
        embed=discord.Embed(
            description=(
                f"✅ Added **{amount} XP** "
                f"to {member.mention}. "
                f"Now Level **{xpd['level']}** "
                f"({xpd['xp']} XP)."
            ),
            color=C["success"],
        )
    )

    if leveled:

        await _apply_level_roles(
            member,
            xpd["level"],
        )

        await _announce_level_up(
            member,
            xpd["level"],
            ctx.channel,
        )


# ============================================================
# RESET XP
# ============================================================

@commands.command(
    name="resetxp",
)
@commands.has_permissions(
    administrator=True,
)
async def resetxp_cmd(
    ctx,
    member: discord.Member,
):
    d = load_data()

    d.setdefault(
        "xp",
        {},
    )[str(member.id)] = {
        "xp": 0,
        "level": 0,
        "total_msgs": 0,
    }

    save_data(
        d
    )

    await ctx.send(
        embed=discord.Embed(
            description=(
                f"✅ XP reset for "
                f"{member.mention}."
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
        Leveling(bot)
    )

    print(
        "✅ Leveling module loaded successfully."
    )