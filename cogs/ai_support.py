import discord
from discord.ext import commands

from config import C, PREFIX
from utils.ai_utils import ask_ai, ai_available


class AISupport(commands.Cog):
    """
    AI Support Assistant.

    This does not automatically interfere with tickets.
    It provides an AI response when explicitly requested.
    """

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.command(
        name="askai",
        aliases=["ai", "ask"],
    )
    async def ask_ai_cmd(
        self,
        ctx: commands.Context,
        *,
        question: str,
    ):
        """
        Ask the AI support assistant a question.

        Example:
        ,askai How do I purchase LTC?
        """

        if not ai_available():
            await ctx.send(
                embed=discord.Embed(
                    title="❌ AI Unavailable",
                    description=(
                        "The AI support assistant is currently unavailable.\n"
                        "The server administrator needs to configure "
                        "`OPENAI_API_KEY`."
                    ),
                    color=C["danger"],
                )
            )
            return

        async with ctx.typing():
            answer = await ask_ai(
                question,
                system_prompt=(
                    "You are the support assistant for a Discord server.\n"
                    "Help users with common questions about the server, "
                    "its services, products, tickets, payments, and "
                    "procedures.\n\n"
                    "Use the supplied server knowledge base whenever "
                    "possible.\n"
                    "Do not invent prices, policies, addresses, or "
                    "procedures.\n"
                    "If the knowledge base does not contain enough "
                    "information, clearly say that staff should be "
                    "contacted.\n"
                    "Keep responses helpful and reasonably concise."
                ),
                use_knowledge=True,
            )

        # Discord embeds have a 4096-character description limit.
        if len(answer) > 4000:
            answer = answer[:3997] + "..."

        embed = discord.Embed(
            title="🤖 AI Support Assistant",
            description=answer,
            color=C["brand"],
        )

        embed.set_footer(
            text=f"Asked by {ctx.author.display_name}"
        )

        await ctx.send(embed=embed)

    @commands.command(name="aistatus")
    @commands.has_permissions(administrator=True)
    async def ai_status_cmd(
        self,
        ctx: commands.Context,
    ):
        """Show whether the AI service is configured."""

        status = ai_available()

        embed = discord.Embed(
            title="🤖 AI Support Status",
            color=C["success"] if status else C["danger"],
        )

        if status:
            embed.description = (
                "🟢 **OpenAI is configured.**\n\n"
                "The AI Support Assistant is ready to answer "
                "questions using the server knowledge base."
            )
        else:
            embed.description = (
                "🔴 **OpenAI is not configured.**\n\n"
                "Set the `OPENAI_API_KEY` environment variable "
                "to enable the AI Support Assistant."
            )

        await ctx.send(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(AISupport(bot))