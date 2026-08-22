"""
AI Moderation Cog

Optional AI-powered moderation.

The AI does NOT automatically punish users.
A server administrator must explicitly enable AI moderation.

Commands:
    ,aimod on
    ,aimod off
    ,aimod status
    ,aimod check <message>

The actual AI model is provided by:
    utils.ai_utils
"""

from __future__ import annotations

import discord
from discord.ext import commands

from utils.ai_utils import ask_ai, ai_available


class AIModeration(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

        # Guild IDs where AI moderation has been enabled.
        self.enabled_guilds: set[int] = set()

        print("[AI Moderation] Cog initialized.")

    # ========================================================================
    # ENABLE / DISABLE AI MODERATION
    # ========================================================================

    @commands.command(
        name="aimod",
        aliases=["ai-moderation", "aimoderation"],
    )
    @commands.has_permissions(administrator=True)
    async def ai_mod(
        self,
        ctx: commands.Context,
        action: str | None = None,
    ):
        """
        Enable, disable, or check AI moderation.

        Usage:
            ,aimod on
            ,aimod off
            ,aimod status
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
                title="🛡️ AI Moderation Enabled",
                description=(
                    "AI Moderation has been enabled for this server.\n\n"
                    "**Important:** AI moderation does not automatically "
                    "punish or remove users."
                ),
                color=0x57F287,
            )

            embed.add_field(
                name="What it does",
                value=(
                    "• Analyzes text when explicitly requested\n"
                    "• Classifies potentially inappropriate content\n"
                    "• Provides a moderation recommendation"
                ),
                inline=False,
            )

            embed.add_field(
                name="What it does NOT do",
                value=(
                    "• No automatic bans\n"
                    "• No automatic kicks\n"
                    "• No automatic timeouts\n"
                    "• No automatic message deletion"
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
                    title="🛡️ AI Moderation Disabled",
                    description=(
                        "AI Moderation has been disabled for this server."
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
                title="🛡️ AI Moderation Status",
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
                name="Automatic Actions",
                value="🔴 Disabled",
                inline=True,
            )

            embed.add_field(
                name="Commands",
                value=(
                    f"`{ctx.prefix}aimod on`\n"
                    f"`{ctx.prefix}aimod off`\n"
                    f"`{ctx.prefix}aimod status`\n"
                    f"`{ctx.prefix}aimod check <message>`"
                ),
                inline=False,
            )

            await ctx.send(embed=embed)
            return

        # --------------------------------------------------------------------
        # INVALID OPTION
        # --------------------------------------------------------------------

        await ctx.send(
            embed=discord.Embed(
                title="❌ Invalid Option",
                description=(
                    f"Use:\n"
                    f"`{ctx.prefix}aimod on`\n"
                    f"`{ctx.prefix}aimod off`\n"
                    f"`{ctx.prefix}aimod status`"
                ),
                color=0xED4245,
            )
        )

    # ========================================================================
    # CHECK MESSAGE
    # ========================================================================

    @commands.command(
        name="aimodcheck",
        aliases=["aimod-check", "checkmod"],
    )
    async def ai_mod_check(
        self,
        ctx: commands.Context,
        *,
        message: str,
    ):
        """
        Analyze a message using the local AI model.

        This command ONLY gives a recommendation.
        It does not punish anyone.

        Usage:
            ,aimodcheck some message
        """

        if not ctx.guild:
            await ctx.send(
                "❌ This command can only be used inside a server."
            )
            return

        # --------------------------------------------------------------------
        # Check whether administrator enabled AI moderation.
        # --------------------------------------------------------------------

        if ctx.guild.id not in self.enabled_guilds:

            await ctx.send(
                embed=discord.Embed(
                    title="🛡️ AI Moderation Disabled",
                    description=(
                        "AI Moderation is currently disabled.\n\n"
                        "A server administrator can enable it with:\n"
                        f"`{ctx.prefix}aimod on`"
                    ),
                    color=0xED4245,
                )
            )

            return

        # --------------------------------------------------------------------
        # Check local model.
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

        if not message.strip():

            await ctx.send(
                f"❌ Usage: `{ctx.prefix}aimodcheck <message>`"
            )
            return

        # Keep the prompt within a reasonable size.
        message = message[:2000]

        # --------------------------------------------------------------------
        # Moderation prompt
        # --------------------------------------------------------------------

        prompt = f"""
You are an AI moderation assistant for a Discord server.

Analyze the following Discord message.

Message:
{message}

Classify the message into the most appropriate category:

SAFE
MILD
TOXIC
HARASSMENT
HATEFUL
SEXUAL
THREAT

Important rules:

1. Do NOT punish the user.
2. Do NOT recommend an automatic ban.
3. Do NOT claim that a violation definitely occurred when context is unclear.
4. Consider context and intent.
5. A normal disagreement is not automatically harassment.
6. Explain briefly why you selected the category.
7. Provide a moderation recommendation for a human moderator.

Return exactly this format:

Category: <category>
Confidence: <Low/Medium/High>
Reason: <short explanation>
Recommendation: <Allow / Review / Consider Action>

Message to analyze:
{message}
"""

        # --------------------------------------------------------------------
        # Generate AI result.
        # --------------------------------------------------------------------

        async with ctx.typing():

            try:

                result = await ask_ai(
                    prompt,
                    user_name=ctx.author.display_name,
                )

            except Exception as exc:

                print(
                    f"[AI Moderation] Error: {exc!r}"
                )

                await ctx.send(
                    embed=discord.Embed(
                        title="❌ AI Moderation Error",
                        description=(
                            "The AI model could not analyze the message."
                        ),
                        color=0xED4245,
                    )
                )

                return

        if not result:
            result = (
                "The AI could not provide a moderation recommendation."
            )

        result = result[:4000]

        # --------------------------------------------------------------------
        # Result embed
        # --------------------------------------------------------------------

        embed = discord.Embed(
            title="🛡️ AI Moderation Analysis",
            description=result,
            color=0x5865F2,
        )

        embed.add_field(
            name="Analyzed Message",
            value=(
                f"> {message[:1000]}"
            ),
            inline=False,
        )

        embed.add_field(
            name="⚠️ Human Review",
            value=(
                "This is an AI recommendation only. "
                "A human moderator should make the final decision."
            ),
            inline=False,
        )

        embed.set_footer(
            text="AI analysis • No automatic moderation action was taken"
        )

        await ctx.send(embed=embed)

    # ========================================================================
    # ERROR HANDLER
    # ========================================================================

    @ai_mod.error
    async def ai_mod_error(
        self,
        ctx: commands.Context,
        error: commands.CommandError,
    ):

        if isinstance(
            error,
            commands.MissingPermissions,
        ):
            await ctx.send(
                "❌ You need **Administrator** permission to change AI Moderation settings."
            )
            return

        print(
            f"[AI Moderation] Command error: {error!r}"
        )

        await ctx.send(
            "❌ An error occurred while changing AI Moderation settings."
        )

    @ai_mod_check.error
    async def ai_mod_check_error(
        self,
        ctx: commands.Context,
        error: commands.CommandError,
    ):

        if isinstance(
            error,
            commands.MissingRequiredArgument,
        ):
            await ctx.send(
                f"❌ Usage: `{ctx.prefix}aimodcheck <message>`"
            )
            return

        print(
            f"[AI Moderation] Check error: {error!r}"
        )

        await ctx.send(
            "❌ An error occurred while analyzing the message."
        )

    # ========================================================================
    # CLEANUP
    # ========================================================================

    def cog_unload(self):
        self.enabled_guilds.clear()

        print(
            "[AI Moderation] Cog unloaded."
        )


# ============================================================================
# SETUP
# ============================================================================

async def setup(bot: commands.Bot):
    await bot.add_cog(
        AIModeration(bot)
    )