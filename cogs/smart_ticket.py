import discord
from discord.ext import commands
from openai import AsyncOpenAI

from config import C, OPENAI_API_KEY


class SmartTicket(commands.Cog):
    """
    AI-powered ticket classification.

    The AI only identifies the likely ticket type.
    It does NOT automatically close, delete, or moderate tickets.
    """

    TICKET_TYPES = {
        "buy": "Purchase / Buying",
        "support": "Support",
        "report": "Report",
        "partner": "Partnership",
        "exchange": "Currency Exchange",
        "idclaim": "ID Claim / Reward",
    }

    def __init__(self, bot: commands.Bot):
        self.bot = bot

        self.client = (
            AsyncOpenAI(api_key=OPENAI_API_KEY)
            if OPENAI_API_KEY
            else None
        )

    # ------------------------------------------------------------------
    # CLASSIFY TICKET
    # ------------------------------------------------------------------

    async def classify_ticket(
        self,
        content: str,
    ) -> tuple[str, float]:
        """
        Ask OpenAI to identify the most appropriate ticket type.

        Returns:
            (ticket_type, confidence)
        """

        if not self.client:
            return "support", 0.0

        if not content or not content.strip():
            return "support", 0.0

        allowed = ", ".join(self.TICKET_TYPES.keys())

        try:
            response = await self.client.responses.create(
                model="gpt-4o-mini",
                input=[
                    {
                        "role": "system",
                        "content": (
                            "You classify Discord support tickets.\n\n"
                            f"Allowed ticket types: {allowed}\n\n"
                            "Choose exactly one type.\n"
                            "Return ONLY valid JSON in this format:\n"
                            '{"type":"support","confidence":0.90}\n\n'
                            "Do not invent additional categories."
                        ),
                    },
                    {
                        "role": "user",
                        "content": content[:6000],
                    },
                ],
            )

            import json

            data = json.loads(
                response.output_text.strip()
            )

            ticket_type = str(
                data.get("type", "support")
            ).lower()

            confidence = float(
                data.get("confidence", 0.0)
            )

            if ticket_type not in self.TICKET_TYPES:
                ticket_type = "support"

            confidence = max(
                0.0,
                min(1.0, confidence),
            )

            return ticket_type, confidence

        except Exception as exc:
            print(
                f"[Smart Ticket] Classification error: {exc!r}"
            )

            return "support", 0.0

    # ------------------------------------------------------------------
    # ADMIN TEST COMMAND
    # ------------------------------------------------------------------

    @commands.command(
        name="classifyticket",
        aliases=["ticketai"],
    )
    @commands.has_permissions(administrator=True)
    async def classify_ticket_cmd(
        self,
        ctx: commands.Context,
        *,
        content: str,
    ):
        """
        Test the AI ticket classifier.

        Example:
        ,classifyticket I want to exchange USDT for LTC
        """

        if not self.client:
            await ctx.send(
                embed=discord.Embed(
                    title="❌ OpenAI Not Configured",
                    description=(
                        "The `OPENAI_API_KEY` environment variable "
                        "has not been configured."
                    ),
                    color=C["danger"],
                )
            )
            return

        ticket_type, confidence = await self.classify_ticket(
            content
        )

        readable = self.TICKET_TYPES.get(
            ticket_type,
            ticket_type.title(),
        )

        embed = discord.Embed(
            title="🎫 Smart Ticket Classification",
            color=C["brand"],
        )

        embed.add_field(
            name="Detected Type",
            value=f"**{readable}**",
            inline=True,
        )

        embed.add_field(
            name="Confidence",
            value=f"`{confidence:.0%}`",
            inline=True,
        )

        embed.add_field(
            name="AI Decision",
            value=(
                "The AI only classified the request. "
                "No ticket was created or modified."
            ),
            inline=False,
        )

        await ctx.send(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(SmartTicket(bot))