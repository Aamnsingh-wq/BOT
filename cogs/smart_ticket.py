"""
Smart Ticket Routing Cog

Uses the local AI model to identify the likely type of a ticket.

This feature:
    - Does NOT automatically create tickets.
    - Does NOT delete tickets.
    - Does NOT moderate users.
    - Does NOT assign staff automatically.
    - Only analyzes a user's description and suggests a ticket type.

AI model:
    utils.ai_utils

Knowledge:
    ai/knowledge.json
"""

from __future__ import annotations

import discord
from discord.ext import commands

from utils.ai_utils import ask_ai, ai_available


class SmartTicket(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

        # Guilds where Smart Ticket Routing has been enabled.
        self.enabled_guilds: set[int] = set()

        print("[Smart Ticket] Cog initialized.")

    # ========================================================================
    # ENABLE / DISABLE
    # ========================================================================

    @commands.command(
        name="smarticket",
        aliases=["smart-ticket", "smartticket"],
    )
    @commands.has_permissions(administrator=True)
    async def smart_ticket_toggle(
        self,
        ctx: commands.Context,
        action: str | None = None,
    ):
        """
        Enable, disable, or check Smart Ticket Routing.

        Usage:
            ,smarticket on
            ,smarticket off
            ,smarticket status
        """

        if not ctx.guild:
            await ctx.send(
                "❌ This command can only be used inside a server."
            )
            return

        action = action.lower().strip() if action else "status"

        # --------------------------------------------------------------------
        # ENABLE
        # --------------------------------------------------------------------

        if action in {"on", "enable", "enabled"}:

            if not ai_available():
                await ctx.send(
                    embed=discord.Embed(
                        title="❌ AI Model Unavailable",
                        description=(
                            "The local AI model is not currently available.\n\n"
                            "Make sure the model dependencies are installed "
                            "and the model can be loaded."
                        ),
                        color=0xED4245,
                    )
                )
                return

            self.enabled_guilds.add(ctx.guild.id)

            embed = discord.Embed(
                title="🎫 Smart Ticket Routing Enabled",
                description=(
                    "Smart Ticket Routing is now enabled for this server.\n\n"
                    "The AI can analyze a user's ticket description and "
                    "suggest the most appropriate ticket category."
                ),
                color=0x57F287,
            )

            embed.add_field(
                name="Available Categories",
                value=(
                    "🛒 Purchase\n"
                    "🛠️ Support\n"
                    "🚨 Report\n"
                    "🤝 Partnership\n"
                    "💱 Exchange\n"
                    "🎁 ID Claim\n"
                    "❓ Other"
                ),
                inline=False,
            )

            embed.add_field(
                name="Important",
                value=(
                    "The AI only provides a recommendation. "
                    "It does not automatically create or modify tickets."
                ),
                inline=False,
            )

            embed.set_footer(
                text="Server administrators control this feature."
            )

            await ctx.send(embed=embed)
            return

        # --------------------------------------------------------------------
        # DISABLE
        # --------------------------------------------------------------------

        if action in {"off", "disable", "disabled"}:

            self.enabled_guilds.discard(ctx.guild.id)

            await ctx.send(
                embed=discord.Embed(
                    title="🎫 Smart Ticket Routing Disabled",
                    description=(
                        "Smart Ticket Routing has been disabled "
                        "for this server."
                    ),
                    color=0xED4245,
                )
            )

            return

        # --------------------------------------------------------------------
        # STATUS
        # --------------------------------------------------------------------

        if action == "status":

            enabled = ctx.guild.id in self.enabled_guilds

            server_status = (
                "🟢 Enabled"
                if enabled
                else "🔴 Disabled"
            )

            model_status = (
                "🟢 Available"
                if ai_available()
                else "🔴 Unavailable"
            )

            embed = discord.Embed(
                title="🎫 Smart Ticket Routing Status",
                color=(
                    0x57F287
                    if enabled
                    else 0xED4245
                ),
            )

            embed.add_field(
                name="Server Setting",
                value=server_status,
                inline=True,
            )

            embed.add_field(
                name="Local AI Model",
                value=model_status,
                inline=True,
            )

            embed.add_field(
                name="Automatic Ticket Creation",
                value="🔴 Disabled",
                inline=True,
            )

            embed.add_field(
                name="Commands",
                value=(
                    f"`{ctx.prefix}smarticket on`\n"
                    f"`{ctx.prefix}smarticket off`\n"
                    f"`{ctx.prefix}smarticket status`\n"
                    f"`{ctx.prefix}route-ticket <description>`"
                ),
                inline=False,
            )

            await ctx.send(embed=embed)
            return

        # --------------------------------------------------------------------
        # INVALID ACTION
        # --------------------------------------------------------------------

        await ctx.send(
            embed=discord.Embed(
                title="❌ Invalid Option",
                description=(
                    f"Use:\n"
                    f"`{ctx.prefix}smarticket on`\n"
                    f"`{ctx.prefix}smarticket off`\n"
                    f"`{ctx.prefix}smarticket status`"
                ),
                color=0xED4245,
            )
        )

    # ========================================================================
    # ROUTE TICKET
    # ========================================================================

    @commands.command(
        name="route-ticket",
        aliases=[
            "routeticket",
            "ticketroute",
            "ticket-type",
        ],
    )
    async def route_ticket(
        self,
        ctx: commands.Context,
        *,
        description: str,
    ):
        """
        Analyze a ticket description and suggest its category.

        Usage:
            ,route-ticket I want to buy LTC
        """

        if not ctx.guild:
            await ctx.send(
                "❌ This command can only be used inside a server."
            )
            return

        # --------------------------------------------------------------------
        # Check whether Smart Ticket Routing is enabled.
        # --------------------------------------------------------------------

        if ctx.guild.id not in self.enabled_guilds:

            await ctx.send(
                embed=discord.Embed(
                    title="🎫 Smart Ticket Routing Disabled",
                    description=(
                        "Smart Ticket Routing is currently disabled.\n\n"
                        "A server administrator can enable it with:\n"
                        f"`{ctx.prefix}smarticket on`"
                    ),
                    color=0xED4245,
                )
            )

            return

        # --------------------------------------------------------------------
        # Check AI.
        # --------------------------------------------------------------------

        if not ai_available():

            await ctx.send(
                embed=discord.Embed(
                    title="❌ AI Model Unavailable",
                    description=(
                        "The local AI model is currently unavailable."
                    ),
                    color=0xED4245,
                )
            )

            return

        if not description.strip():

            await ctx.send(
                f"❌ Usage: `{ctx.prefix}route-ticket <description>`"
            )
            return

        # Limit input size.
        description = description[:2000]

        # --------------------------------------------------------------------
        # AI prompt
        # --------------------------------------------------------------------

        prompt = f"""
You are an AI assistant that classifies Discord support tickets.

Analyze the user's ticket description.

Ticket description:
{description}

Choose exactly ONE of these categories:

PURCHASE
SUPPORT
REPORT
PARTNERSHIP
EXCHANGE
ID_CLAIM
OTHER

Category meanings:

PURCHASE:
The user wants to buy a product or service.

SUPPORT:
The user needs help with an existing order, account, bot, or service.

REPORT:
The user wants to report a user, problem, abuse, or rule violation.

PARTNERSHIP:
The user is asking about partnerships, collaborations, advertising,
or community collaboration.

EXCHANGE:
The user wants to exchange, convert, swap, or trade currencies or crypto.

ID_CLAIM:
The user wants to claim an ID-related reward or prize.

OTHER:
The request does not clearly fit another category.

Rules:

1. Choose the category that best matches the user's intent.
2. Do not invent information.
3. If the description is ambiguous, use OTHER.
4. Do not take any action.
5. Do not create a ticket.
6. Do not assign staff.
7. Return a short explanation.

Return exactly:

Category: <category>
Confidence: <Low/Medium/High>
Reason: <short explanation>

Ticket description:
{description}
"""

        # --------------------------------------------------------------------
        # Generate response.
        # --------------------------------------------------------------------

        async with ctx.typing():

            try:

                result = await ask_ai(
                    prompt,
                    user_name=ctx.author.display_name,
                )

            except Exception as exc:

                print(
                    f"[Smart Ticket] AI error: {exc!r}"
                )

                await ctx.send(
                    embed=discord.Embed(
                        title="❌ AI Routing Error",
                        description=(
                            "The AI model could not classify "
                            "this ticket description."
                        ),
                        color=0xED4245,
                    )
                )

                return

        if not result:
            result = (
                "Category: OTHER\n"
                "Confidence: Low\n"
                "Reason: The AI could not determine the ticket type."
            )

        result = result[:4000]

        # --------------------------------------------------------------------
        # Result embed.
        # --------------------------------------------------------------------

        embed = discord.Embed(
            title="🎫 Smart Ticket Routing",
            description=result,
            color=0x5865F2,
        )

        embed.add_field(
            name="Ticket Description",
            value=f"> {description[:1000]}",
            inline=False,
        )

        embed.add_field(
            name="⚠️ Human Review",
            value=(
                "This is an AI recommendation only. "
                "A staff member should confirm the category."
            ),
            inline=False,
        )

        embed.set_footer(
            text="AI recommendation • No ticket was automatically created"
        )

        await ctx.send(embed=embed)

    # ========================================================================
    # ERROR HANDLERS
    # ========================================================================

    @smart_ticket_toggle.error
    async def smart_ticket_toggle_error(
        self,
        ctx: commands.Context,
        error: commands.CommandError,
    ):

        if isinstance(
            error,
            commands.MissingPermissions,
        ):
            await ctx.send(
                "❌ You need **Administrator** permission "
                "to change Smart Ticket Routing settings."
            )
            return

        print(
            f"[Smart Ticket] Toggle error: {error!r}"
        )

        await ctx.send(
            "❌ An error occurred while changing Smart Ticket settings."
        )

    @route_ticket.error
    async def route_ticket_error(
        self,
        ctx: commands.Context,
        error: commands.CommandError,
    ):

        if isinstance(
            error,
            commands.MissingRequiredArgument,
        ):
            await ctx.send(
                f"❌ Usage: `{ctx.prefix}route-ticket <description>`"
            )
            return

        print(
            f"[Smart Ticket] Routing error: {error!r}"
        )

        await ctx.send(
            "❌ An error occurred while analyzing the ticket."
        )

    # ========================================================================
    # CLEANUP
    # ========================================================================

    def cog_unload(self):
        self.enabled_guilds.clear()

        print(
            "[Smart Ticket] Cog unloaded."
        )


# ============================================================================
# SETUP
# ============================================================================

async def setup(bot: commands.Bot):
    await bot.add_cog(
        SmartTicket(bot)
    )