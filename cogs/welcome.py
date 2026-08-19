import datetime

import discord
from discord.ext import commands

from config import (
    AUTO_ROLE_IDS,
    AUTO_ROLE_MIN_DAYS,
    C,
)

from core.database import (
    load_data,
    save_data,
)

from core.bot import (
    cache_invites,
    footer,
    invite_cache,
)

# AutoMod anti-raid is implemented in automod.py.
#
# The original welcome.py called:
#     _automod_anti_raid(member, guild)
#
# but that function was not defined/imported in welcome.py.
#
# The implementation in automod.py currently has a legacy first argument
# ("self"), so we preserve that function's existing behavior and pass the
# Welcome Cog instance when calling it.
try:
    from cogs.automod import _automod_anti_raid
except ImportError:
    _automod_anti_raid = None


class Welcome(commands.Cog):
    """
    Welcome / Leave system.

    Existing functionality preserved:
        - Welcome-channel configuration
        - Leave-channel configuration
        - Anti-raid check
        - Account-age auto-role
        - Invite detection
        - Invite statistics
        - Rejoin tracking
        - Fake-invite tracking
        - Welcome embed
        - Leave embed
    """

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    # ========================================================================
    # COMMANDS
    # ========================================================================

    @commands.command(
        name="setwelcomechannel",
    )
    @commands.has_permissions(
        administrator=True,
    )
    async def setwelcomechannel_cmd(
        self,
        ctx: commands.Context,
        channel: discord.TextChannel | None = None,
    ):
        """
        Set the channel used for welcome messages.

        Usage:
            ,setwelcomechannel
            ,setwelcomechannel #channel
        """

        channel = channel or ctx.channel

        if not isinstance(
            channel,
            discord.TextChannel,
        ):
            await ctx.send(
                embed=discord.Embed(
                    description=(
                        "❌ Please select a text channel."
                    ),
                    color=C["danger"],
                )
            )
            return

        data = load_data()

        settings = data.setdefault(
            "settings",
            {},
        )

        settings["welcome_channel"] = channel.id

        save_data(data)

        await ctx.send(
            embed=discord.Embed(
                description=(
                    "✅  Welcome messages will be posted in "
                    f"{channel.mention}."
                ),
                color=C["success"],
            )
        )

    @commands.command(
        name="setleavechannel",
    )
    @commands.has_permissions(
        administrator=True,
    )
    async def setleavechannel_cmd(
        self,
        ctx: commands.Context,
        channel: discord.TextChannel | None = None,
    ):
        """
        Set the channel used for leave messages.

        Usage:
            ,setleavechannel
            ,setleavechannel #channel
        """

        channel = channel or ctx.channel

        if not isinstance(
            channel,
            discord.TextChannel,
        ):
            await ctx.send(
                embed=discord.Embed(
                    description=(
                        "❌ Please select a text channel."
                    ),
                    color=C["danger"],
                )
            )
            return

        data = load_data()

        settings = data.setdefault(
            "settings",
            {},
        )

        settings["leave_channel"] = channel.id

        save_data(data)

        await ctx.send(
            embed=discord.Embed(
                description=(
                    "✅  Leave messages will be posted in "
                    f"{channel.mention}."
                ),
                color=C["success"],
            )
        )

    # ========================================================================
    # MEMBER JOIN
    # ========================================================================

    @commands.Cog.listener()
    async def on_member_join(
        self,
        member: discord.Member,
    ):
        """
        Handle a new member joining the server.
        """

        guild = member.guild

        # --------------------------------------------------------------------
        # AutoMod Anti-Raid
        # --------------------------------------------------------------------

        if _automod_anti_raid is not None:

            try:
                # The existing automod helper has a legacy "self" parameter.
                await _automod_anti_raid(
                    self,
                    member,
                    guild,
                )

            except Exception as exc:
                # Preserve original behavior:
                # Anti-raid failure must never prevent the welcome system.
                print(
                    "[WELCOME] Anti-raid check failed: "
                    f"{type(exc).__name__}: {exc}"
                )

        # --------------------------------------------------------------------
        # Auto-role
        # Account must be at least AUTO_ROLE_MIN_DAYS old.
        # --------------------------------------------------------------------

        print(
            f"[AUTO-ROLE] on_member_join fired for "
            f"{member} ({member.id})"
        )

        if not member.bot:

            try:

                now = datetime.datetime.now(
                    datetime.timezone.utc
                )

                account_age = (
                    now - member.created_at
                )

                print(
                    "[AUTO-ROLE] account age: "
                    f"{account_age.days} days  |  "
                    f"threshold: {AUTO_ROLE_MIN_DAYS} days"
                )

                if account_age.days >= AUTO_ROLE_MIN_DAYS:

                    me = guild.me

                    if me is None:

                        print(
                            "[AUTO-ROLE] ❌ Could not resolve bot member."
                        )

                    else:

                        print(
                            "[AUTO-ROLE] bot top role: "
                            f"{me.top_role} "
                            f"(pos {me.top_role.position})  |  "
                            f"manage_roles="
                            f"{me.guild_permissions.manage_roles}"
                        )

                        roles_to_add: list[
                            discord.Role
                        ] = []

                        for role_id in AUTO_ROLE_IDS:

                            role = guild.get_role(
                                role_id
                            )

                            if role is None:

                                print(
                                    "[AUTO-ROLE] ❌ role id "
                                    f"{role_id} NOT FOUND in guild "
                                    f"{guild.name}"
                                )

                                continue

                            if role >= me.top_role:

                                print(
                                    "[AUTO-ROLE] ❌ role "
                                    f"'{role.name}' "
                                    f"(pos {role.position}) is ABOVE "
                                    "bot's top role — move bot role "
                                    "HIGHER"
                                )

                                continue

                            if role in member.roles:

                                print(
                                    "[AUTO-ROLE] ↪ member already "
                                    f"has '{role.name}', skipping"
                                )

                                continue

                            roles_to_add.append(
                                role
                            )

                        if roles_to_add:

                            await member.add_roles(
                                *roles_to_add,
                                reason=(
                                    "Auto-role: account age "
                                    "≥ 4 months"
                                ),
                            )

                            print(
                                "[AUTO-ROLE] ✅ assigned "
                                f"{[r.name for r in roles_to_add]} "
                                f"to {member}"
                            )

                        else:

                            print(
                                "[AUTO-ROLE] nothing to assign"
                            )

                else:

                    print(
                        "[AUTO-ROLE] account too new "
                        f"({account_age.days}d < "
                        f"{AUTO_ROLE_MIN_DAYS}d) — skipped"
                    )

            except discord.Forbidden as exc:

                print(
                    "[AUTO-ROLE] ❌ Forbidden: "
                    f"{exc} → bot lacks Manage Roles "
                    "OR role is above bot"
                )

            except discord.HTTPException as exc:

                print(
                    "[AUTO-ROLE] ❌ HTTPException: "
                    f"{exc}"
                )

            except Exception as exc:

                print(
                    "[AUTO-ROLE] ❌ Unexpected error: "
                    f"{type(exc).__name__}: {exc}"
                )

        else:

            print(
                "[AUTO-ROLE] member is a bot, skipped"
            )

        # --------------------------------------------------------------------
        # Invite detection
        # --------------------------------------------------------------------

        old = invite_cache.get(
            guild.id,
            {},
        ).copy()

        try:
            await cache_invites(
                guild
            )
        except Exception as exc:
            print(
                "[WELCOME] Failed to refresh invite cache: "
                f"{type(exc).__name__}: {exc}"
            )

        new = invite_cache.get(
            guild.id,
            {},
        )

        used_code = None
        inviter = None
        inviter_id = None

        for code, uses in new.items():

            if uses > old.get(
                code,
                0,
            ):

                used_code = code

                try:

                    invites = await guild.invites()

                    invite = next(
                        (
                            item
                            for item in invites
                            if item.code == code
                        ),
                        None,
                    )

                    if (
                        invite is not None
                        and invite.inviter is not None
                    ):

                        inviter = invite.inviter

                        inviter_id = (
                            invite.inviter.id
                        )

                except discord.Forbidden:

                    pass

                except discord.HTTPException:

                    pass

                break

        # --------------------------------------------------------------------
        # Invite statistics
        # --------------------------------------------------------------------

        data = load_data()

        member_id = str(
            member.id
        )

        inviter_id_str = (
            str(inviter_id)
            if inviter_id
            else None
        )

        data.setdefault(
            "invite_map",
            {},
        )[member_id] = inviter_id_str

        data.setdefault(
            "join_times",
            {},
        )[member_id] = (
            datetime.datetime.now(
                datetime.timezone.utc
            ).isoformat()
        )

        if inviter_id:

            invite_stats = data.setdefault(
                "invite_stats",
                {},
            )

            stats = invite_stats.setdefault(
                inviter_id_str,
                {
                    "total": 0,
                    "joined": [],
                    "left": 0,
                    "fake": 0,
                    "rejoins": 0,
                    "ever": [],
                },
            )

            # --------------------------------------------------------------
            # Rejoin tracking
            # --------------------------------------------------------------

            if member_id in stats.get(
                "ever",
                [],
            ):

                stats["rejoins"] = (
                    stats.get(
                        "rejoins",
                        0,
                    )
                    + 1
                )

            else:

                stats["total"] = (
                    stats.get(
                        "total",
                        0,
                    )
                    + 1
                )

                stats.setdefault(
                    "ever",
                    [],
                ).append(
                    member_id
                )

            # --------------------------------------------------------------
            # Currently joined members
            # --------------------------------------------------------------

            if member_id not in stats.get(
                "joined",
                [],
            ):

                stats.setdefault(
                    "joined",
                    [],
                ).append(
                    member_id
                )

        save_data(
            data
        )

        # --------------------------------------------------------------------
        # Welcome channel
        # --------------------------------------------------------------------

        welcome_channel_id = data.get(
            "settings",
            {},
        ).get(
            "welcome_channel"
        )

        welcome_channel = (
            guild.get_channel(
                welcome_channel_id
            )
            if welcome_channel_id
            else None
        )

        if not welcome_channel:

            return

        # --------------------------------------------------------------------
        # Welcome embed
        # --------------------------------------------------------------------

        now = datetime.datetime.now(
            datetime.timezone.utc
        )

        account_age_days = (
            now - member.created_at
        ).days

        joined_str = (
            member.joined_at.strftime(
                "%d %b %Y · %H:%M UTC"
            )
            if member.joined_at
            else "?"
        )

        created_str = member.created_at.strftime(
            "%d %b %Y · %H:%M UTC"
        )

        invite_link = (
            f"https://discord.gg/{used_code}"
            if used_code
            else "—"
        )

        inviter_str = (
            f"{inviter.mention}  (`{inviter}`)"
            if inviter
            else "Unknown / Vanity URL"
        )

        embed = discord.Embed(
            title=(
                f"👋  Welcome to {guild.name}!"
            ),
            description=(
                f"Hey {member.mention}, "
                "glad to have you here! 🎉\n"
                f"You are member **#{guild.member_count}**."
            ),
            color=C["success"],
            timestamp=now,
        )

        embed.set_thumbnail(
            url=member.display_avatar.url
        )

        if guild.icon:

            embed.set_author(
                name=guild.name,
                icon_url=guild.icon.url,
            )

        embed.add_field(
            name="🧑 Username",
            value=f"`{member}`",
            inline=True,
        )

        embed.add_field(
            name="🆔 User ID",
            value=f"`{member.id}`",
            inline=True,
        )

        embed.add_field(
            name="🤖 Bot?",
            value=(
                "Yes"
                if member.bot
                else "No"
            ),
            inline=True,
        )

        embed.add_field(
            name="🎂 Account Created",
            value=(
                f"{created_str}\n"
                f"*({account_age_days} days ago)*"
            ),
            inline=False,
        )

        embed.add_field(
            name="📅 Joined Server",
            value=joined_str,
            inline=False,
        )

        embed.add_field(
            name="🎟️ Invite Code Used",
            value=(
                f"`{used_code}`"
                if used_code
                else "—"
            ),
            inline=True,
        )

        embed.add_field(
            name="🔗 Invite Link",
            value=invite_link,
            inline=True,
        )

        embed.add_field(
            name="🙋 Invited By",
            value=inviter_str,
            inline=False,
        )

        embed.set_image(
            url=member.display_avatar.url
        )

        embed.set_footer(
            text=footer(
                f"Member #{guild.member_count}"
            )
        )

        try:

            await welcome_channel.send(
                content=member.mention,
                embed=embed,
            )

        except discord.Forbidden:

            print(
                "[WELCOME] ❌ Cannot send welcome message "
                f"in #{welcome_channel.name}."
            )

        except discord.HTTPException as exc:

            print(
                "[WELCOME] ❌ Failed to send welcome message: "
                f"{exc}"
            )

    # ========================================================================
    # MEMBER REMOVE
    # ========================================================================

    @commands.Cog.listener()
    async def on_member_remove(
        self,
        member: discord.Member,
    ):
        """
        Handle a member leaving the server.

        Preserves:
            - invite left count
            - fake invite detection
            - currently-joined list
            - leave embed
        """

        data = load_data()

        member_id = str(
            member.id
        )

        join_time = data.get(
            "join_times",
            {},
        ).get(
            member_id
        )

        inviter_id = data.get(
            "invite_map",
            {},
        ).get(
            member_id
        )

        # --------------------------------------------------------------------
        # Invite statistics
        # --------------------------------------------------------------------

        if (
            inviter_id
            and inviter_id in data.get(
                "invite_stats",
                {},
            )
        ):

            stats = data[
                "invite_stats"
            ][inviter_id]

            joined_members = stats.get(
                "joined",
                [],
            )

            if member_id in joined_members:

                joined_members.remove(
                    member_id
                )

            stats["left"] = (
                stats.get(
                    "left",
                    0,
                )
                + 1
            )

            # --------------------------------------------------------------
            # Fake invite = member left within 10 minutes.
            # --------------------------------------------------------------

            if join_time:

                try:

                    joined_at = datetime.datetime.fromisoformat(
                        join_time
                    )

                    elapsed = (
                        datetime.datetime.now(
                            datetime.timezone.utc
                        )
                        - joined_at
                    ).total_seconds()

                    if elapsed < 600:

                        stats["fake"] = (
                            stats.get(
                                "fake",
                                0,
                            )
                            + 1
                        )

                except (
                    ValueError,
                    TypeError,
                ):

                    pass

            save_data(
                data
            )

        # --------------------------------------------------------------------
        # Leave channel
        # --------------------------------------------------------------------

        leave_channel_id = data.get(
            "settings",
            {},
        ).get(
            "leave_channel"
        )

        guild = member.guild

        leave_channel = (
            guild.get_channel(
                leave_channel_id
            )
            if leave_channel_id
            else None
        )

        if not leave_channel:

            return

        # --------------------------------------------------------------------
        # Leave information
        # --------------------------------------------------------------------

        now = datetime.datetime.now(
            datetime.timezone.utc
        )

        created_str = member.created_at.strftime(
            "%d %b %Y · %H:%M UTC"
        )

        joined_str = (
            member.joined_at.strftime(
                "%d %b %Y · %H:%M UTC"
            )
            if member.joined_at
            else "?"
        )

        # --------------------------------------------------------------------
        # Time spent in server
        # --------------------------------------------------------------------

        stay = "?"

        if member.joined_at:

            delta = (
                now - member.joined_at
            )

            days = delta.days

            hours = (
                delta.seconds
                // 3600
            )

            stay = f"{days}d {hours}h"

        # --------------------------------------------------------------------
        # Resolve inviter
        # --------------------------------------------------------------------

        inviter = None

        if inviter_id:

            try:

                inviter = guild.get_member(
                    int(inviter_id)
                )

            except (
                TypeError,
                ValueError,
            ):

                inviter = None

        # --------------------------------------------------------------------
        # Leave embed
        # --------------------------------------------------------------------

        embed = discord.Embed(
            title=(
                f"👋  {member} Left the Server"
            ),
            description=(
                "We're sad to see you go, "
                f"**{member.display_name}**."
            ),
            color=C["danger"],
            timestamp=now,
        )

        embed.set_thumbnail(
            url=member.display_avatar.url
        )

        if guild.icon:

            embed.set_author(
                name=guild.name,
                icon_url=guild.icon.url,
            )

        embed.add_field(
            name="🧑 Username",
            value=f"`{member}`",
            inline=True,
        )

        embed.add_field(
            name="🆔 User ID",
            value=f"`{member.id}`",
            inline=True,
        )

        embed.add_field(
            name="🤖 Bot?",
            value=(
                "Yes"
                if member.bot
                else "No"
            ),
            inline=True,
        )

        embed.add_field(
            name="🎂 Account Created",
            value=created_str,
            inline=False,
        )

        embed.add_field(
            name="📅 Joined Server",
            value=joined_str,
            inline=True,
        )

        embed.add_field(
            name="⏳ Stayed For",
            value=stay,
            inline=True,
        )

        embed.add_field(
            name="🙋 Invited By",
            value=(
                inviter.mention
                if inviter
                else (
                    f"<@{inviter_id}>"
                    if inviter_id
                    else "Unknown"
                )
            ),
            inline=False,
        )

        embed.add_field(
            name="👥 Members Now",
            value=str(
                guild.member_count
            ),
            inline=True,
        )

        embed.set_image(
            url=member.display_avatar.url
        )

        embed.set_footer(
            text=footer(
                "Member Left"
            )
        )

        try:

            await leave_channel.send(
                embed=embed
            )

        except discord.Forbidden:

            print(
                "[WELCOME] ❌ Cannot send leave message "
                f"in #{leave_channel.name}."
            )

        except discord.HTTPException as exc:

            print(
                "[WELCOME] ❌ Failed to send leave message: "
                f"{exc}"
            )


# ============================================================================
# EXTENSION SETUP
# ============================================================================

async def setup(
    bot: commands.Bot,
):
    """
    Discord.py extension entry point.

    IMPORTANT:
        setup() takes exactly one argument: bot.
    """

    await bot.add_cog(
        Welcome(bot)
    )