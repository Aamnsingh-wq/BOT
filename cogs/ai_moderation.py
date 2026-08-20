import discord
from discord.ext import commands
from openai import AsyncOpenAI

from config import C, OPENAI_API_KEY


class AIModeration(commands.Cog):
    """
    Optional AI moderation system.

    AI moderation is NOT automatic by default.
    A server administrator must enable it with:

        ,ai-moderation on

    Disable with:

        ,ai-moderation off
    """

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.enabled_guilds: set[int] = set()

        self.client = (
            AsyncOpenAI(api_key=OPENAI_API_KEY)
            if OPENAI_API_KEY
            else None
        )

    # ------------------------------------------------------------------
    # ADMIN COMMAND
    # ------------------------------------------------------------------

    @commands.group(
        name="ai-moderation",
        aliases=["aimod"],
        invoke_without_command=True,
    )
    @commands.has_permissions(administrator=True)
    async def ai_moderation(self, ctx: commands.Context):
        """Manage AI moderation."""

        enabled = ctx.guild.id in self.enabled_guilds

        status = "🟢 Enabled" if enabled else "🔴 Disabled"

        embed = discord.Embed(
            title="🛡️ AI Moderation",
            description=(
                f"**Status:** {status}\n\n"
                f"Use `{ctx.prefix}ai-moderation on` to enable AI moderation.\n"
                f"Use `{ctx.prefix}ai-moderation off` to disable it."
            ),
            color=C["success"] if enabled else C["danger"],
        )

        await ctx.send(embed=embed)

    @ai_moderation.command(name="on")
    @commands.has_permissions(administrator=True)
    async def ai_moderation_on(self, ctx: commands.Context):
        """Enable AI moderation for this server."""

        if not self.client:
            await ctx.send(
                embed=discord.Embed(
                    description=(
                        "❌ OpenAI is not configured.\n"
                        "Set the `OPENAI_API_KEY` environment variable first."
                    ),
                    color=C["danger"],
                )
            )
            return

        self.enabled_guilds.add(ctx.guild.id)

        await ctx.send(
            embed=discord.Embed(
                title="🛡️ AI Moderation Enabled",
                description=(
                    "AI moderation is now enabled for this server.\n\n"
                    "Messages will be checked by the AI moderation system."
                ),
                color=C["success"],
            )
        )

    @ai_moderation.command(name="off")
    @commands.has_permissions(administrator=True)
    async def ai_moderation_off(self, ctx: commands.Context):
        """Disable AI moderation for this server."""

        self.enabled_guilds.discard(ctx.guild.id)

        await ctx.send(
            embed=discord.Embed(
                title="🛡️ AI Moderation Disabled",
                description=(
                    "AI moderation has been disabled for this server."
                ),
                color=C["success"],
            )
        )

    # ------------------------------------------------------------------
    # MESSAGE LISTENER
    # ------------------------------------------------------------------

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        # Ignore bots and DMs.
        if message.author.bot:
            return

        if not message.guild:
            return

        # Do nothing unless the server owner/admin enabled AI moderation.
        if message.guild.id not in self.enabled_guilds:
            return

        # Safety check.
        if not self.client:
            return

        try:
            result = await self.check_message(message)

            if not result:
                return

            category = result.get("category", "unknown")
            confidence = result.get("confidence", 0)

            # This system does NOT automatically delete, timeout,
            # kick, or ban users.
            #
            # It only reports the AI classification to the channel.
            embed = discord.Embed(
                title="🛡️ AI Moderation Alert",
                description=(
                    f"Message from {message.author.mention} "
                    f"was flagged for review."
                ),
                color=C["warn"],
            )

            embed.add_field(
                name="Category",
                value=f"`{category}`",
                inline=True,
            )

            embed.add_field(
                name="Confidence",
                value=f"`{confidence:.0%}`",
                inline=True,
            )

            embed.add_field(
                name="Action",
                value="Manual review required",
                inline=False,
            )

            embed.set_footer(
                text="AI moderation does not take automatic action."
            )

            await message.channel.send(embed=embed)

        except Exception as exc:
            print(
                f"[AI Moderation] Error in guild "
                f"{message.guild.id}: {exc!r}"
            )

    # ------------------------------------------------------------------
    # OPENAI CLASSIFICATION
    # ------------------------------------------------------------------

    async def check_message(
        self,
        message: discord.Message,
    ) -> dict | None:
        """Classify a Discord message using OpenAI."""

        if not message.content.strip():
            return None

        response = await self.client.responses.create(
            model="gpt-4o-mini",
            input=[
                {
                    "role": "system",
                    "content": (
                        "You are an AI moderation classifier for a Discord "
                        "server.\n\n"
                        "Classify the user's message into exactly one "
                        "category:\n"
                        "- safe\n"
                        "- harassment\n"
                        "- hate\n"
                        "- sexual\n"
                        "- violence\n"
                        "- self_harm\n"
                        "- other\n\n"
                        "Do not take action against the user.\n"
                        "Return ONLY valid JSON in this format:\n"
                        '{"category":"safe","confidence":0.95}'
                    ),
                },
                {
                    "role": "user",
                    "content": message.content,
                },
            ],
        )

        text = response.output_text.strip()

        try:
            import json

            data = json.loads(text)

            category = str(
                data.get("category", "other")
            ).lower()

            confidence = float(
                data.get("confidence", 0)
            )

            confidence = max(
                0.0,
                min(1.0, confidence),
            )

            # Safe messages should not create an alert.
            if category == "safe":
                return None

            return {
                "category": category,
                "confidence": confidence,
            }

        except (json.JSONDecodeError, ValueError, TypeError):
            print(
                "[AI Moderation] Invalid AI response:",
                text,
            )
            return None


async def setup(bot: commands.Bot):
    await bot.add_cog(AIModeration(bot))