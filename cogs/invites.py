from __future__ import annotations

import datetime

import discord
from discord.ext import commands

from config import (
    PREFIX,
    C,
)

from core.database import (
    load_data,
    save_data,
)

from utils.cog_shared import (
    footer,
    register_module_commands,
)


# ============================================================
# INVITE CACHE
# ============================================================

invites_cache: dict[int, dict[str, int]] = {}


async def cache_invites(
    guild: discord.Guild,
) -> None:
    """
    Cache the current invite usage for a guild.

    The cache is used by the invite tracking system to compare
    invite usage when members join.
    """

    if guild is None:
        return

    try:
        invites = await guild.invites()

        invites_cache[guild.id] = {
            invite.code: (
                invite.uses or 0
            )
            for invite in invites
        }

    except (
        discord.Forbidden,
        discord.HTTPException,
        discord.NotFound,
    ):
        # The bot may not have permission to view invites.
        return

    except Exception as exc:
        print(
            "⚠️ Failed to cache invites for "
            f"{guild.name} ({guild.id}): "
            f"{type(exc).__name__}: {exc}"
        )


# ============================================================
# MEMBER STATUS
# ============================================================

def _status_str(
    member: discord.Member | None,
) -> str:
    """
    Return a simple online/offline status indicator.

    This fixes the undefined _status_str() used throughout
    the original file.
    """

    if member is None:
        return "⚫"

    status = member.status

    if status == discord.Status.online:
        return "🟢"

    if status == discord.Status.idle:
        return "🟡"

    if status == discord.Status.dnd:
        return "🔴"

    return "⚫"


# ============================================================
# INVITE COG
# ============================================================

class Invites(
    commands.Cog
):

    def __init__(
        self,
        bot: commands.Bot,
    ):
        self.bot = bot

    # --------------------------------------------------------
    # READY
    # --------------------------------------------------------

    @commands.Cog.listener()
    async def on_ready(
        self,
    ):
        """
        Populate the invite cache after the bot is ready.

        This does not overwrite the existing invite statistics.
        It only initializes the runtime cache.
        """

        for guild in self.bot.guilds:
            await cache_invites(
                guild
            )

    # --------------------------------------------------------
    # INVITE CREATED
    # --------------------------------------------------------

    @commands.Cog.listener()
    async def on_invite_create(
        self,
        invite: discord.Invite,
    ):
        if invite.guild is None:
            return

        await cache_invites(
            invite.guild
        )

    # --------------------------------------------------------
    # INVITE DELETED
    # --------------------------------------------------------

    @commands.Cog.listener()
    async def on_invite_delete(
        self,
        invite: discord.Invite,
    ):
        if invite.guild is None:
            return

        await cache_invites(
            invite.guild
        )


# ============================================================
# INVITES
# ============================================================

@commands.command(
    name="invites",
    aliases=["inv"],
)
async def invites_cmd(
    ctx: commands.Context,
    member: discord.Member | None = None,
):
    """
    ,invites [@user]

    Full invite breakdown with live status of each
    currently tracked invited member.
    """

    member = member or ctx.author

    data = load_data()

    stats = data.get(
        "invite_stats",
        {},
    ).get(
        str(member.id),
        {},
    )

    total = int(
        stats.get(
            "total",
            0,
        )
    )

    left = int(
        stats.get(
            "left",
            0,
        )
    )

    fake = int(
        stats.get(
            "fake",
            0,
        )
    )

    rejoins = int(
        stats.get(
            "rejoins",
            0,
        )
    )

    bonus = int(
        stats.get(
            "bonus",
            0,
        )
    )

    real = max(
        0,
        total - left - fake + bonus,
    )

    joined_ids = stats.get(
        "joined",
        [],
    )

    if not isinstance(
        joined_ids,
        list,
    ):
        joined_ids = []

    embed = discord.Embed(
        title=(
            f"📨 Invites · "
            f"{member.display_name}"
        ),
        color=C["teal"],
        timestamp=datetime.datetime.now(
            datetime.timezone.utc
        ),
    )

    embed.set_thumbnail(
        url=member.display_avatar.url
    )

    embed.add_field(
        name="✅ Real",
        value=f"**{real}**",
        inline=True,
    )

    embed.add_field(
        name="📊 Total",
        value=f"**{total}**",
        inline=True,
    )

    embed.add_field(
        name="🎁 Bonus",
        value=f"**{bonus}**",
        inline=True,
    )

    embed.add_field(
        name="👥 In Server",
        value=f"**{len(joined_ids)}**",
        inline=True,
    )

    embed.add_field(
        name="🚪 Left",
        value=f"**{left}**",
        inline=True,
    )

    embed.add_field(
        name="👻 Fake",
        value=f"**{fake}**",
        inline=True,
    )

    embed.add_field(
        name="🔄 Rejoins",
        value=f"**{rejoins}**",
        inline=True,
    )

    # --------------------------------------------------------
    # CURRENT INVITED MEMBERS
    # --------------------------------------------------------

    if joined_ids:

        rows = []

        for uid in joined_ids[-10:]:

            try:
                member_id = int(uid)
            except (
                TypeError,
                ValueError,
            ):
                continue

            invited_member = (
                ctx.guild.get_member(
                    member_id
                )
            )

            if invited_member:

                rows.append(
                    f"{_status_str(invited_member)}  "
                    f"{invited_member.display_name}"
                )

            else:

                rows.append(
                    f"⚫ <@{member_id}> *(left)*"
                )

        label = (
            "👥 Invited Members "
            f"({min(len(joined_ids), 10)} shown)"
        )

        embed.add_field(
            name=label,
            value="\n".join(rows) or "—",
            inline=False,
        )

    embed.set_footer(
        text=footer(
            "Fake = left within 10 min · "
            "Real = Total − Left − Fake + Bonus"
        )
    )

    await ctx.send(
        embed=embed
    )


# ============================================================
# INVITE INFO
# ============================================================

@commands.command(
    name="inviteinfo",
    aliases=["whoinvited"],
)
async def inviteinfo_cmd(
    ctx: commands.Context,
    member: discord.Member | None = None,
):
    """
    ,inviteinfo @user

    Shows who invited the user, when they joined,
    their current status and account age.
    """

    if member is None:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    f"❌ Usage: "
                    f"`{PREFIX}inviteinfo @user`"
                ),
                color=C["danger"],
            )
        )

        return

    data = load_data()

    invite_stats = data.get(
        "invite_stats",
        {},
    )

    inviter_id = None

    for uid, stats in invite_stats.items():

        joined = stats.get(
            "joined",
            [],
        )

        if not isinstance(
            joined,
            list,
        ):
            continue

        if str(
            member.id
        ) in {
            str(x)
            for x in joined
        }:

            inviter_id = uid
            break

    embed = discord.Embed(
        title=(
            f"🔍 Invite Info · "
            f"{member.display_name}"
        ),
        color=C["teal"],
        timestamp=datetime.datetime.now(
            datetime.timezone.utc
        ),
    )

    embed.set_thumbnail(
        url=member.display_avatar.url
    )

    embed.add_field(
        name="👤 User",
        value=(
            f"{member.mention}\n"
            f"`{member.id}`"
        ),
        inline=True,
    )

    joined_at = member.joined_at

    if joined_at:

        joined_value = (
            f"<t:{int(joined_at.timestamp())}:D>"
        )

    else:

        joined_value = "Unknown"

    embed.add_field(
        name="📅 Joined",
        value=joined_value,
        inline=True,
    )

    embed.add_field(
        name="📡 Status",
        value=_status_str(member),
        inline=True,
    )

    # --------------------------------------------------------
    # ACTIVITY
    # --------------------------------------------------------

    normal_activity = next(
        (
            activity
            for activity in member.activities
            if not isinstance(
                activity,
                discord.CustomActivity,
            )
        ),
        None,
    )

    custom_activity = next(
        (
            activity
            for activity in member.activities
            if isinstance(
                activity,
                discord.CustomActivity,
            )
        ),
        None,
    )

    if normal_activity:

        activity_name = getattr(
            normal_activity,
            "name",
            None,
        )

        if activity_name:

            embed.add_field(
                name="🎮 Activity",
                value=str(
                    activity_name
                )[:100],
                inline=True,
            )

    if (
        custom_activity
        and custom_activity.name
    ):

        embed.add_field(
            name="💬 Custom Status",
            value=str(
                custom_activity.name
            )[:80],
            inline=True,
        )

    # --------------------------------------------------------
    # INVITER
    # --------------------------------------------------------

    if inviter_id:

        try:
            inviter_member = (
                ctx.guild.get_member(
                    int(inviter_id)
                )
            )
        except (
            TypeError,
            ValueError,
        ):
            inviter_member = None

        if inviter_member:

            inviter_text = (
                inviter_member.mention
            )

        else:

            inviter_text = (
                f"<@{inviter_id}> *(left)*"
            )

        embed.add_field(
            name="📨 Invited By",
            value=inviter_text,
            inline=False,
        )

    else:

        embed.add_field(
            name="📨 Invited By",
            value=(
                "Unknown / used a direct link"
            ),
            inline=False,
        )

    # --------------------------------------------------------
    # ACCOUNT AGE
    # --------------------------------------------------------

    embed.add_field(
        name="📆 Account Age",
        value=(
            f"<t:{int(member.created_at.timestamp())}:R>"
        ),
        inline=True,
    )

    embed.set_footer(
        text=footer()
    )

    await ctx.send(
        embed=embed
    )


# ============================================================
# INVITE LEADERBOARD
# ============================================================

@commands.command(
    name="inviteleader",
    aliases=[
        "invitetop",
        "topinvites",
    ],
)
async def inviteleader_cmd(
    ctx: commands.Context,
):

    stats = load_data().get(
        "invite_stats",
        {},
    )

    if not stats:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    "❌ No invite data yet."
                ),
                color=C["danger"],
            )
        )

        return

    def real_invites(
        record: dict,
    ) -> int:

        return max(
            0,
            int(
                record.get(
                    "total",
                    0,
                )
            )
            - int(
                record.get(
                    "left",
                    0,
                )
            )
            - int(
                record.get(
                    "fake",
                    0,
                )
            )
            + int(
                record.get(
                    "bonus",
                    0,
                )
            ),
        )

    ranked = sorted(
        stats.items(),
        key=lambda item: real_invites(
            item[1]
        ),
        reverse=True,
    )[:10]

    medals = [
        "🥇",
        "🥈",
        "🥉",
    ]

    embed = discord.Embed(
        title="📨 Invite Leaderboard",
        color=C["teal"],
        timestamp=datetime.datetime.now(
            datetime.timezone.utc
        ),
    )

    for index, (
        user_id,
        record,
    ) in enumerate(
        ranked,
        1,
    ):

        try:
            member_id = int(
                user_id
            )
        except (
            TypeError,
            ValueError,
        ):
            continue

        invited_member = (
            ctx.guild.get_member(
                member_id
            )
        )

        name = (
            invited_member.display_name
            if invited_member
            else f"<@{member_id}>"
        )

        label = (
            medals[index - 1]
            if index <= 3
            else f"`#{index}`"
        )

        bonus = int(
            record.get(
                "bonus",
                0,
            )
        )

        real = real_invites(
            record
        )

        status = (
            _status_str(
                invited_member
            )
            if invited_member
            else "⚫ Left"
        )

        value = (
            f"✅ Real: **{real}**  ·  "
            f"📊 Total: **{record.get('total', 0)}**  ·  "
            f"🚪 Left: **{record.get('left', 0)}**  ·  "
            f"👻 Fake: **{record.get('fake', 0)}**"
        )

        if bonus:

            value += (
                f"  ·  🎁 Bonus: **{bonus}**"
            )

        embed.add_field(
            name=(
                f"{label}  {name}  {status}"
            ),
            value=value,
            inline=False,
        )

    embed.set_footer(
        text=footer(
            "Sorted by real invites"
        )
    )

    await ctx.send(
        embed=embed
    )


# ============================================================
# SERVER INVITE STATISTICS
# ============================================================

@commands.command(
    name="invitestats",
    aliases=["serverinvites"],
)
async def invitestats_cmd(
    ctx: commands.Context,
):

    stats = load_data().get(
        "invite_stats",
        {},
    )

    if not stats:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    "❌ No invite data yet."
                ),
                color=C["danger"],
            )
        )

        return

    total_invites = sum(
        int(
            record.get(
                "total",
                0,
            )
        )
        for record in stats.values()
    )

    total_real = sum(
        max(
            0,
            int(
                record.get(
                    "total",
                    0,
                )
            )
            - int(
                record.get(
                    "left",
                    0,
                )
            )
            - int(
                record.get(
                    "fake",
                    0,
                )
            )
            + int(
                record.get(
                    "bonus",
                    0,
                )
            ),
        )
        for record in stats.values()
    )

    total_left = sum(
        int(
            record.get(
                "left",
                0,
            )
        )
        for record in stats.values()
    )

    total_fake = sum(
        int(
            record.get(
                "fake",
                0,
            )
        )
        for record in stats.values()
    )

    total_rejoins = sum(
        int(
            record.get(
                "rejoins",
                0,
            )
        )
        for record in stats.values()
    )

    active_inviters = len(
        [
            record
            for record in stats.values()
            if int(
                record.get(
                    "total",
                    0,
                )
            ) > 0
        ]
    )

    embed = discord.Embed(
        title=(
            f"📊 Server Invite Statistics · "
            f"{ctx.guild.name}"
        ),
        color=C["teal"],
        timestamp=datetime.datetime.now(
            datetime.timezone.utc
        ),
    )

    if ctx.guild.icon:

        embed.set_thumbnail(
            url=ctx.guild.icon.url
        )

    embed.add_field(
        name="📨 Total Invites",
        value=f"**{total_invites}**",
        inline=True,
    )

    embed.add_field(
        name="✅ Real Invites",
        value=f"**{total_real}**",
        inline=True,
    )

    embed.add_field(
        name="👥 Active Inviters",
        value=f"**{active_inviters}**",
        inline=True,
    )

    embed.add_field(
        name="🚪 Left",
        value=f"**{total_left}**",
        inline=True,
    )

    embed.add_field(
        name="👻 Fake",
        value=f"**{total_fake}**",
        inline=True,
    )

    embed.add_field(
        name="🔄 Rejoins",
        value=f"**{total_rejoins}**",
        inline=True,
    )

    embed.set_footer(
        text=footer(
            f"{len(stats)} tracked member(s)"
        )
    )

    await ctx.send(
        embed=embed
    )


# ============================================================
# ADD BONUS INVITES
# ============================================================

@commands.command(
    name="addinvites",
    aliases=["bonusinvites"],
)
@commands.has_permissions(
    administrator=True
)
async def addinvites_cmd(
    ctx: commands.Context,
    member: discord.Member,
    amount: int,
):

    if amount <= 0:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    "❌ Amount must be greater than 0."
                ),
                color=C["danger"],
            )
        )

        return

    data = load_data()

    invite_stats = data.setdefault(
        "invite_stats",
        {},
    )

    member_stats = invite_stats.setdefault(
        str(member.id),
        {},
    )

    member_stats["bonus"] = (
        int(
            member_stats.get(
                "bonus",
                0,
            )
        )
        + amount
    )

    save_data(
        data
    )

    new_bonus = member_stats[
        "bonus"
    ]

    await ctx.send(
        embed=discord.Embed(
            description=(
                f"✅ Added **{amount}** bonus invite(s) "
                f"to {member.mention}.\n"
                f"Total bonus: **{new_bonus}**."
            ),
            color=C["success"],
        )
    )


# ============================================================
# REMOVE BONUS INVITES
# ============================================================

@commands.command(
    name="removeinvites",
    aliases=["deductinvites"],
)
@commands.has_permissions(
    administrator=True
)
async def removeinvites_cmd(
    ctx: commands.Context,
    member: discord.Member,
    amount: int,
):

    if amount <= 0:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    "❌ Amount must be greater than 0."
                ),
                color=C["danger"],
            )
        )

        return

    data = load_data()

    invite_stats = data.setdefault(
        "invite_stats",
        {},
    )

    member_stats = invite_stats.setdefault(
        str(member.id),
        {},
    )

    current_bonus = int(
        member_stats.get(
            "bonus",
            0,
        )
    )

    member_stats["bonus"] = max(
        0,
        current_bonus - amount,
    )

    save_data(
        data
    )

    new_bonus = member_stats[
        "bonus"
    ]

    await ctx.send(
        embed=discord.Embed(
            description=(
                f"✅ Removed **{amount}** bonus invite(s) "
                f"from {member.mention}.\n"
                f"Bonus now: **{new_bonus}**."
            ),
            color=C["success"],
        )
    )


# ============================================================
# RESET MEMBER INVITES
# ============================================================

@commands.command(
    name="invitereset",
    aliases=["resetinvite"],
)
@commands.has_permissions(
    administrator=True
)
async def invitereset_cmd(
    ctx: commands.Context,
    member: discord.Member,
):

    data = load_data()

    invite_stats = data.setdefault(
        "invite_stats",
        {},
    )

    invite_stats.pop(
        str(member.id),
        None,
    )

    save_data(
        data
    )

    await ctx.send(
        embed=discord.Embed(
            description=(
                f"✅ Invite stats reset for "
                f"{member.mention}."
            ),
            color=C["success"],
        )
    )


# ============================================================
# RESET ALL INVITES
# ============================================================

@commands.command(
    name="resetallinvites",
    aliases=["clearallinvites"],
)
@commands.has_permissions(
    administrator=True
)
async def resetallinvites_cmd(
    ctx: commands.Context,
):

    data = load_data()

    count = len(
        data.get(
            "invite_stats",
            {},
        )
    )

    data["invite_stats"] = {}

    save_data(
        data
    )

    await ctx.send(
        embed=discord.Embed(
            description=(
                f"✅ All invite stats wiped.\n"
                f"**{count}** record(s) cleared."
            ),
            color=C["success"],
        )
    )


# ============================================================
# SETUP
# ============================================================

async def setup(
    bot: commands.Bot,
):
    """
    Cog entry point.

    NOTE:
    The original file had:
        async def setup(self, bot)

    which is incorrect. Discord.py calls setup(bot).
    """

    await bot.add_cog(
        Invites(bot)
    )

    # These commands are defined at module level rather
    # than inside the Cog, so register them explicitly.
    for command in (
        invites_cmd,
        inviteinfo_cmd,
        inviteleader_cmd,
        invitestats_cmd,
        addinvites_cmd,
        removeinvites_cmd,
        invitereset_cmd,
        resetallinvites_cmd,
    ):

        if bot.get_command(
            command.name
        ) is None:

            bot.add_command(
                command
            )

    print(
        "✅ Invites module loaded successfully."
    )