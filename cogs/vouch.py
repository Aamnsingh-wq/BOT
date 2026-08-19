from __future__ import annotations

import datetime
import re
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from config import (
    PREFIX,
    VOUCH_CH_ID,
    PROOFS_CH_ID,
    VOUCHER_ROLE_ID,
)

from core.database import (
    load_data,
    _pending_vouches,
)

from utils.cog_shared import (
    bot,
    P,
    _IA,
    _IC,
    footer,
    staff_check,
    register_module_commands,
    register_module_app_commands,
)


# ============================================================
# CONFIGURATION
# ============================================================

# Temporary role used while the buyer is submitting a vouch.
VOUCH_ROLE_NAME = "✅ Voucher"


# ============================================================
# HELPERS
# ============================================================

def _embed(
    title: str,
    description: str = "",
    color: int = 0x5865F2,
) -> discord.Embed:
    """Create a standard Blood Oath embed."""
    return discord.Embed(
        title=title,
        description=description,
        color=color,
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )


def _bot_icon() -> Optional[str]:
    """Safely return the bot avatar URL."""
    try:
        if bot.user:
            return bot.user.display_avatar.url
    except Exception:
        pass
    return None


def _get_vouch_channel(guild: discord.Guild):
    """Return the configured vouch channel."""
    if not guild:
        return None

    try:
        return guild.get_channel(VOUCH_CH_ID)
    except Exception:
        return None


def _vouch_channel_link(guild: discord.Guild) -> Optional[str]:
    """Return a jump URL for the configured vouch channel."""
    channel = _get_vouch_channel(guild)

    if channel is None:
        return None

    try:
        return channel.jump_url
    except Exception:
        return f"https://discord.com/channels/{guild.id}/{channel.id}"


async def _get_or_create_voucher_role(
    guild: discord.Guild,
) -> Optional[discord.Role]:
    """
    Get the temporary Voucher role.

    If VOUCHER_ROLE_ID is configured, prefer that role.
    Otherwise create/find the temporary role.
    """

    if not guild:
        return None

    # First use the configured permanent role if it exists.
    if VOUCHER_ROLE_ID:
        role = guild.get_role(VOUCHER_ROLE_ID)
        if role:
            return role

    # Otherwise find our temporary role.
    role = discord.utils.get(
        guild.roles,
        name=VOUCH_ROLE_NAME,
    )

    if role:
        return role

    try:
        return await guild.create_role(
            name=VOUCH_ROLE_NAME,
            color=discord.Color.green(),
            mentionable=False,
            reason="Vouch system temporary access role",
        )
    except discord.Forbidden:
        return None
    except discord.HTTPException:
        return None


async def _give_voucher_role(
    member: discord.Member,
) -> Optional[discord.Role]:
    """Give the configured voucher role to a member."""
    if not member or not member.guild:
        return None

    role = None

    if VOUCHER_ROLE_ID:
        role = member.guild.get_role(VOUCHER_ROLE_ID)

    if role is None:
        role = await _get_or_create_voucher_role(member.guild)

    if role is None:
        return None

    try:
        await member.add_roles(
            role,
            reason="Vouch system",
        )
    except discord.Forbidden:
        pass
    except discord.HTTPException:
        pass

    return role


def _clean_seller_text(value: str) -> str:
    """
    Clean seller input.

    Accepts:
        @username
        <@123>
        <@!123>
        username
    """
    value = value.strip()

    if not value:
        return value

    # Discord mention -> preserve as mention.
    match = re.fullmatch(r"<@!?(\d+)>", value)

    if match:
        return f"<@{match.group(1)}>"

    return value


def _build_vouch_text(
    seller: str,
    product: str,
    amount: str,
    price: str,
) -> str:
    """Build the standard +rep message."""
    seller = _clean_seller_text(seller)
    product = product.strip()
    amount = amount.strip()
    price = price.strip()

    return (
        f"+rep {seller} LEGIT BOUGHT {product} {amount} "
        f"IN {price} [Legit And Instant] || TYSM"
    )


# ============================================================
# PROOF SYSTEM
# ============================================================

# Kept locally so this cog does not depend on an undefined
# _pending_prf variable from another file.
_pending_prf: dict[int, dict] = {}


class ProofRequestView(discord.ui.View):
    """
    Buyer receives this view when a proof submission is requested.
    """

    def __init__(
        self,
        buyer_id: int,
        product_name: str,
    ):
        super().__init__(timeout=300)

        self.buyer_id = buyer_id
        self.product_name = product_name

    @discord.ui.button(
        label="📸 Submit Proof",
        style=discord.ButtonStyle.primary,
        custom_id="vouch:proof:submit",
    )
    async def submit_proof(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ):
        if interaction.user.id != self.buyer_id:
            await interaction.response.send_message(
                "❌ Only the buyer can submit this proof.",
                ephemeral=True,
            )
            return

        _pending_prf[self.buyer_id] = {
            "product": self.product_name,
            "created_at": datetime.datetime.now(
                datetime.timezone.utc
            ).timestamp(),
        }

        await interaction.response.send_message(
            (
                "📸 **Proof submission enabled.**\n\n"
                "Please send your delivery screenshot **in this DM** "
                "as your next message."
            ),
            ephemeral=False,
        )

        button.disabled = True
        button.label = "✅ Screenshot Expected"

        try:
            await interaction.message.edit(view=self)
        except Exception:
            pass

        self.stop()


# ============================================================
# VOUCH INFORMATION MODAL
# ============================================================

class VouchInfoModal(discord.ui.Modal):
    """Modal used by staff to create a vouch request."""

    def __init__(self):
        super().__init__(title="📋 Vouch Information")

        self.seller_username = discord.ui.TextInput(
            label="Seller Username / @mention",
            placeholder="e.g. @YourName",
            max_length=100,
            required=True,
        )

        self.product_name = discord.ui.TextInput(
            label="Product Name",
            placeholder="e.g. Netflix Premium",
            max_length=100,
            required=True,
        )

        self.product_amount = discord.ui.TextInput(
            label="Product Amount / Quantity",
            placeholder="e.g. 1 Month / 2x / 1 Account",
            max_length=80,
            required=True,
        )

        self.product_price = discord.ui.TextInput(
            label="Product Price",
            placeholder="e.g. $5 / ₹250 / 0.01 LTC",
            max_length=80,
            required=True,
        )

        self.add_item(self.seller_username)
        self.add_item(self.product_name)
        self.add_item(self.product_amount)
        self.add_item(self.product_price)

    async def on_submit(
        self,
        interaction: discord.Interaction,
    ):
        seller = self.seller_username.value.strip()
        product = self.product_name.value.strip()
        amount = self.product_amount.value.strip()
        price = self.product_price.value.strip()

        if not seller or not product or not amount or not price:
            await interaction.response.send_message(
                embed=_embed(
                    "❌ Invalid Vouch Information",
                    "All fields are required.",
                    0xED4245,
                ),
                ephemeral=True,
            )
            return

        fmt = _build_vouch_text(
            seller=seller,
            product=product,
            amount=amount,
            price=price,
        )

        # Store the pending vouch against the ticket channel.
        channel_id = interaction.channel.id if interaction.channel else None

        if channel_id is None:
            await interaction.response.send_message(
                embed=_embed(
                    "❌ Invalid Channel",
                    "This vouch flow must be started inside a ticket.",
                    0xED4245,
                ),
                ephemeral=True,
            )
            return

        _pending_vouches[channel_id] = {
            "format": fmt,
            "seller": seller,
            "seller_id": interaction.user.id,
            "client_id": None,
            "product": product,
            "amount": amount,
            "price": price,
            "created_at": datetime.datetime.now(
                datetime.timezone.utc
            ).isoformat(),
        }

        confirmation = _embed(
            "✅ Vouch Format Created",
            (
                "**Generated message:**\n"
                f"```text\n{fmt}\n```\n\n"
                "The **⭐ Vouch Now** button has been posted "
                "for the buyer."
            ),
            0x2ECC71,
        )

        confirmation.set_footer(
            text=footer("Vouch System")
        )

        await interaction.response.send_message(
            embed=confirmation,
            ephemeral=True,
        )

        client_embed = _embed(
            "⭐ Please Leave a Vouch!",
            (
                "Your order is complete — thank you for shopping "
                "with us! 🎉\n\n"
                "Click **⭐ Vouch Now** below to receive your "
                "copy-ready vouch message."
            ),
            0xF1C40F,
        )

        client_embed.set_footer(
            text=footer("Vouch System")
        )

        try:
            await interaction.channel.send(
                embed=client_embed,
                view=VouchClientView(),
            )
        except discord.Forbidden:
            pass
        except discord.HTTPException:
            pass


# ============================================================
# START VOUCH PANEL
# ============================================================

class VouchStartView(discord.ui.View):
    """Button that opens the vouch information modal."""

    def __init__(self):
        super().__init__(timeout=300)

    @discord.ui.button(
        label="📋 Enter Vouch Info",
        style=discord.ButtonStyle.primary,
        custom_id="vouch:start:open_modal",
    )
    async def open_modal(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ):
        await interaction.response.send_modal(
            VouchInfoModal()
        )


# ============================================================
# CLIENT VOUCH BUTTON
# ============================================================

class VouchClientView(discord.ui.View):
    """Button shown to the buyer inside the ticket."""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="⭐ Vouch Now",
        style=discord.ButtonStyle.success,
        custom_id="vouch:client:vouch_now",
    )
    async def vouch_now(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ):
        if interaction.guild is None:
            await interaction.response.send_message(
                "❌ This button can only be used inside a server ticket.",
                ephemeral=True,
            )
            return

        channel = interaction.channel

        if channel is None:
            await interaction.response.send_message(
                "❌ I couldn't determine the ticket channel.",
                ephemeral=True,
            )
            return

        pending = _pending_vouches.get(channel.id)

        if not pending:
            await interaction.response.send_message(
                embed=_embed(
                    "❌ No Vouch Information",
                    (
                        "No pending vouch was found for this ticket.\n\n"
                        f"Ask staff to run `{P}vouchpanel` first."
                    ),
                    0xED4245,
                ),
                ephemeral=True,
            )
            return

        # Prevent the seller/staff from accidentally using their own button.
        seller_id = pending.get("seller_id")

        if seller_id and interaction.user.id == seller_id:
            await interaction.response.send_message(
                "❌ The seller cannot submit their own vouch.",
                ephemeral=True,
            )
            return

        pending["client_id"] = interaction.user.id

        fmt = pending.get("format", "")

        if not fmt:
            await interaction.response.send_message(
                "❌ The vouch format is missing. Please ask staff to recreate it.",
                ephemeral=True,
            )
            return

        # Give the buyer the configured voucher role.
        await _give_voucher_role(interaction.user)

        vouch_channel = _get_vouch_channel(interaction.guild)
        vouch_link = _vouch_channel_link(interaction.guild)

        # If the channel is not configured, still provide the text.
        if vouch_link:
            destination = (
                f"📌 **Paste it here:**\n"
                f"➜ {vouch_link}"
            )
        else:
            destination = (
                "⚠️ **Vouch channel is not configured.**\n"
                "Ask an administrator to configure `VOUCH_CH_ID`."
            )

        instruction_embed = _embed(
            "📋 Your Vouch Message",
            (
                "Your vouch is ready! 🎉\n\n"
                "**Copy the message below and paste it "
                "in the vouch channel.**\n\n"
                f"```text\n{fmt}\n```\n\n"
                f"{destination}"
            ),
            0xF1C40F,
        )

        instruction_embed.set_footer(
            text=footer(
                "Copy the message → open the vouch channel → paste & send"
            )
        )

        await interaction.response.send_message(
            embed=instruction_embed,
            ephemeral=True,
        )

        # Also send a copy-friendly plain-text message in the ticket.
        try:
            await channel.send(
                (
                    f"{interaction.user.mention} — **copy the line below:**\n"
                    f"```text\n{fmt}\n```"
                )
            )
        except discord.Forbidden:
            pass
        except discord.HTTPException:
            pass

        # Keep the pending record so AutoBuy/reminder systems can still
        # use it if the record was created by AutoBuy.
        pending["vouched"] = True
        pending["vouched_by"] = interaction.user.id


# ============================================================
# TAP-TO-COPY VOUCH VIEW
# ============================================================

class VouchNowView(discord.ui.View):
    """
    Used by the standalone /vouch slash command.

    The button returns a clean copy-ready message.
    """

    def __init__(
        self,
        vouch_text: str,
        vouch_link: Optional[str],
    ):
        super().__init__(timeout=None)

        self.vouch_text = vouch_text
        self.vouch_link = vouch_link

    @discord.ui.button(
        label="🎟️ Vouch Now",
        style=discord.ButtonStyle.success,
        custom_id="vouch:standalone:now",
    )
    async def vouch_now(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ):
        divider = "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"

        if self.vouch_link:
            message = (
                f"{divider}\n"
                "✅ **VOUCH — COPY & PASTE**\n"
                f"{divider}\n\n"
                "📋 **Your Vouch:**\n"
                f"```text\n{self.vouch_text}\n```\n\n"
                "📌 **Vouch Channel:**\n"
                f"{self.vouch_link}\n\n"
                "💬 Copy the text → open the channel → paste & send!\n"
                f"{divider}"
            )
        else:
            message = (
                f"{divider}\n"
                "✅ **VOUCH — COPY & PASTE**\n"
                f"{divider}\n\n"
                "📋 **Your Vouch:**\n"
                f"```text\n{self.vouch_text}\n```\n\n"
                "⚠️ Vouch channel is not configured.\n"
                f"{divider}"
            )

        button.disabled = True
        button.label = "✅ Vouch Generated"

        try:
            await interaction.message.edit(view=self)
        except Exception:
            pass

        await interaction.response.send_message(
            message,
            ephemeral=True,
        )


# ============================================================
# PREFIX COMMAND: ,vouch
# ============================================================

@commands.command(name="vouch")
async def vouch_cmd(
    ctx: commands.Context,
    user: Optional[discord.Member] = None,
    product: Optional[str] = None,
    product_amount: Optional[str] = None,
    *,
    product_price: Optional[str] = None,
):
    """
    ,vouch @seller <product> <amount> <price>
    """

    if (
        user is None
        or not product
        or not product_amount
        or not product_price
    ):
        embed = _embed(
            "⭐ Vouch Generator — Usage",
            (
                f"**Syntax:**\n"
                f"`{P}vouch @seller <product> <amount> <price>`\n\n"
                "**Examples:**\n"
                f"`{P}vouch @seller Netflix 2 ₹199`\n"
                f"`{P}vouch @seller Spotify 1 $5`\n"
                f"`{P}vouch @seller Discord Nitro 1 ₹499`\n\n"
                "The bot generates a ready-to-copy vouch message."
            ),
            0xF1C40F,
        )

        await ctx.send(embed=embed)
        return

    product_clean = product.strip()

    amount_clean = (
        product_amount
        .strip()
        .lstrip("xX")
    )

    price_clean = product_price.strip()

    vouch_text = _build_vouch_text(
        seller=user.mention,
        product=product_clean,
        amount=amount_clean,
        price=price_clean,
    )

    vouch_link = None

    if ctx.guild:
        vouch_link = _vouch_channel_link(ctx.guild)

    embed = _embed(
        "⭐ Vouch Generated",
        color=0xF1C40F,
    )

    embed.set_author(
        name="Blood Oath Bot",
        icon_url=_bot_icon(),
    )

    embed.add_field(
        name="🧑 Seller",
        value=user.mention,
        inline=True,
    )

    embed.add_field(
        name="📦 Product",
        value=product_clean,
        inline=True,
    )

    embed.add_field(
        name="🔢 Amount",
        value=amount_clean,
        inline=True,
    )

    embed.add_field(
        name="💰 Price",
        value=price_clean,
        inline=True,
    )

    if vouch_link:
        embed.add_field(
            name="📌 Post In",
            value=vouch_link,
            inline=False,
        )

    embed.add_field(
        name="👇 Copy This",
        value=f"```text\n{vouch_text}\n```",
        inline=False,
    )

    embed.set_footer(
        text=footer(
            f"Generated for {ctx.author.display_name}"
        )
    )

    await ctx.send(
        embed=embed,
        view=VouchNowView(
            vouch_text=vouch_text,
            vouch_link=vouch_link,
        ),
    )


# ============================================================
# PREFIX COMMAND: ,vouchpanel
# ============================================================

@commands.command(
    name="vp",
    aliases=[
        "vouchinit",
        "vouchflow",
        "vouchpanel",
    ],
)
@staff_check()
async def vouchpanel_cmd(ctx: commands.Context):
    """
    Start the interactive vouch flow.

    Must be used inside a ticket.
    """

    if not ctx.guild:
        await ctx.send(
            embed=_embed(
                "❌ Server Only",
                "This command can only be used inside a server.",
                0xED4245,
            )
        )
        return

    data = load_data()

    tickets = data.get("tickets", {})

    if str(ctx.channel.id) not in tickets:
        await ctx.send(
            embed=_embed(
                "❌ Not a Ticket",
                "This command must be used inside a ticket channel.",
                0xED4245,
            )
        )
        return

    embed = _embed(
        "📋 Vouch Setup",
        (
            "Click the button below to enter the product details.\n\n"
            "The bot will generate the vouch format and create "
            "a button for the buyer."
        ),
        0x5865F2,
    )

    embed.set_footer(
        text=footer("Vouch System • Staff Only")
    )

    await ctx.send(
        embed=embed,
        view=VouchStartView(),
    )


# ============================================================
# /VOUCH SLASH COMMAND
# ============================================================

@app_commands.command(
    name="vouch",
    description="Generate a +rep vouch message for a seller",
)
@_IA
@_IC
@app_commands.describe(
    seller="Seller mention, username, or Discord User ID",
    product="Product you purchased",
    amount="Quantity, e.g. 1 or 2x",
    price="Price paid, e.g. $5, ₹500, 0.01 LTC",
)
async def slash_vouch(
    interaction: discord.Interaction,
    seller: str,
    product: str,
    amount: str,
    price: str,
):
    """Slash-command version of the vouch generator."""

    await interaction.response.defer()

    try:
        seller_clean = seller.strip()

        resolved_seller: Optional[discord.User] = None

        # --------------------------------------------------------
        # Try Discord mention
        # --------------------------------------------------------

        match = re.fullmatch(
            r"<@!?(\d+)>",
            seller_clean,
        )

        if match:
            seller_id = int(match.group(1))

            try:
                resolved_seller = await bot.fetch_user(
                    seller_id
                )
            except Exception:
                resolved_seller = None

        # --------------------------------------------------------
        # Try numeric ID
        # --------------------------------------------------------

        if resolved_seller is None and seller_clean.isdigit():
            try:
                resolved_seller = await bot.fetch_user(
                    int(seller_clean)
                )
            except Exception:
                resolved_seller = None

        # --------------------------------------------------------
        # Try guild member by name / display name
        # --------------------------------------------------------

        if resolved_seller is None and interaction.guild:
            search = seller_clean.lower()

            for member in interaction.guild.members:
                if (
                    member.name.lower() == search
                    or member.display_name.lower() == search
                    or str(member).lower() == search
                ):
                    resolved_seller = member
                    break

        # --------------------------------------------------------
        # Could not resolve seller
        # --------------------------------------------------------

        if resolved_seller is None:
            await interaction.followup.send(
                embed=_embed(
                    "❌ Seller Not Found",
                    (
                        "I couldn't find that seller.\n\n"
                        "Try one of these:\n"
                        "• Mention the seller\n"
                        "• Enter their Discord User ID\n"
                        "• Enter their exact username"
                    ),
                    0xED4245,
                ),
                ephemeral=True,
            )
            return

        seller_mention = (
            resolved_seller.mention
            if hasattr(resolved_seller, "mention")
            else f"<@{resolved_seller.id}>"
        )

        vouch_text = _build_vouch_text(
            seller=seller_mention,
            product=product,
            amount=amount,
            price=price,
        )

        vouch_link = None

        if interaction.guild:
            vouch_link = _vouch_channel_link(
                interaction.guild
            )

        embed = _embed(
            "💰 Vouch Generated!",
            (
                "Your vouch is ready! 🎉\n\n"
                "Press **🎟️ Vouch Now** to receive the "
                "copy-ready message."
            ),
            0xF1C40F,
        )

        embed.set_author(
            name=(
                f"{interaction.user.display_name}"
                " • Vouch System"
            ),
            icon_url=interaction.user.display_avatar.url,
        )

        try:
            embed.set_thumbnail(
                url=resolved_seller.display_avatar.url
            )
        except Exception:
            pass

        embed.add_field(
            name="👑 Seller",
            value=(
                f"{seller_mention}\n"
                f"`{resolved_seller.name}`"
            ),
            inline=True,
        )

        embed.add_field(
            name="📦 Product",
            value=f"**{product.strip()}**",
            inline=True,
        )

        embed.add_field(
            name="🔢 Amount",
            value=f"**{amount.strip()}**",
            inline=True,
        )

        embed.add_field(
            name="💵 Price Paid",
            value=f"**{price.strip()}**",
            inline=True,
        )

        embed.add_field(
            name="⚡ Status",
            value="✅ Legit & Instant",
            inline=True,
        )

        if vouch_link:
            embed.add_field(
                name="📌 Vouch Channel",
                value=vouch_link,
                inline=False,
            )
        else:
            embed.add_field(
                name="⚠️ Vouch Channel",
                value=(
                    "No vouch channel is configured."
                ),
                inline=False,
            )

        embed.add_field(
            name="📋 Vouch Text",
            value=f"```text\n{vouch_text}\n```",
            inline=False,
        )

        embed.set_footer(
            text=(
                "🎟️ Click Vouch Now → "
                "copy the text → paste it in the vouch channel"
            )
        )

        await interaction.followup.send(
            embed=embed,
            view=VouchNowView(
                vouch_text=vouch_text,
                vouch_link=vouch_link,
            ),
        )

    except Exception as exc:
        print(
            f"⚠️ slash_vouch error: "
            f"{type(exc).__name__}: {exc}"
        )

        try:
            await interaction.followup.send(
                (
                    "❌ Failed to generate the vouch.\n"
                    f"`{type(exc).__name__}: {exc}`"
                ),
                ephemeral=True,
            )
        except Exception:
            pass


# ============================================================
# /PRF — DELIVERY PROOF
# ============================================================

@app_commands.command(
    name="prf",
    description="Submit a delivery proof",
)
@_IA
@_IC
@app_commands.describe(
    product="Product name or description",
    image_url="Direct URL to your screenshot",
    note="Optional note",
)
async def slash_prf(
    interaction: discord.Interaction,
    product: str,
    image_url: Optional[str] = None,
    note: Optional[str] = None,
):
    """
    Submit a proof using a direct image URL.

    If no URL is provided, the bot asks the user to DM
    the screenshot.
    """

    product = product.strip()

    if not product:
        await interaction.response.send_message(
            "❌ Product name cannot be empty.",
            ephemeral=True,
        )
        return

    # --------------------------------------------------------
    # No image URL -> wait for DM
    # --------------------------------------------------------

    if not image_url:
        _pending_prf[interaction.user.id] = {
            "product": product,
            "note": note.strip() if note else None,
            "created_at": datetime.datetime.now(
                datetime.timezone.utc
            ).timestamp(),
        }

        try:
            await interaction.user.send(
                (
                    "📸 **Delivery Proof Submission**\n\n"
                    f"Product: **{product}**\n\n"
                    "Send your delivery screenshot in this DM "
                    "now. The bot will automatically post it "
                    "to the proofs channel."
                )
            )

            await interaction.response.send_message(
                (
                    "📸 Check your DMs!\n"
                    "Send the screenshot there and I'll "
                    "post it automatically."
                ),
                ephemeral=True,
            )

        except discord.Forbidden:
            await interaction.response.send_message(
                (
                    "❌ I couldn't DM you.\n\n"
                    "Please enable DMs from server members and "
                    "send your screenshot directly to the bot."
                ),
                ephemeral=True,
            )

        return

    # --------------------------------------------------------
    # Image URL supplied
    # --------------------------------------------------------

    await interaction.response.defer(
        ephemeral=True
    )

    proofs_channel = bot.get_channel(
        PROOFS_CH_ID
    )

    if proofs_channel is None:
        try:
            proofs_channel = await bot.fetch_channel(
                PROOFS_CH_ID
            )
        except Exception:
            proofs_channel = None

    if proofs_channel is None:
        await interaction.followup.send(
            embed=_embed(
                "❌ Proof Channel Not Found",
                (
                    "The configured proofs channel could not "
                    "be accessed."
                ),
                0xED4245,
            ),
            ephemeral=True,
        )
        return

    proof_embed = _embed(
        "📸 Delivery Proof",
        color=0x2ECC71,
    )

    proof_embed.add_field(
        name="🛒 Product",
        value=product,
        inline=False,
    )

    proof_embed.add_field(
        name="👤 Submitted By",
        value=interaction.user.mention,
        inline=True,
    )

    if note:
        proof_embed.add_field(
            name="💬 Note",
            value=note.strip(),
            inline=False,
        )

    image_url = image_url.strip()

    if image_url:
        proof_embed.set_image(
            url=image_url
        )
    else:
        proof_embed.add_field(
            name="🔗 Image",
            value=image_url,
            inline=False,
        )

    proof_embed.set_footer(
        text=footer("Proof System")
    )

    try:
        await proofs_channel.send(
            embed=proof_embed
        )

    except discord.Forbidden:
        await interaction.followup.send(
            embed=_embed(
                "❌ Permission Error",
                (
                    f"I cannot send messages in "
                    f"<#{PROOFS_CH_ID}>.\n\n"
                    "Give the bot **View Channel**, "
                    "**Send Messages**, and **Embed Links**."
                ),
                0xED4245,
            ),
            ephemeral=True,
        )
        return

    except discord.HTTPException as exc:
        await interaction.followup.send(
            embed=_embed(
                "❌ Discord Error",
                f"Discord rejected the proof:\n`{exc}`",
                0xED4245,
            ),
            ephemeral=True,
        )
        return

    await interaction.followup.send(
        embed=_embed(
            "✅ Proof Submitted",
            (
                f"Your proof has been posted in "
                f"<#{PROOFS_CH_ID}>. 🙏"
            ),
            0x2ECC71,
        ),
        ephemeral=True,
    )


# ============================================================
# DM PROOF LISTENER
# ============================================================

@bot.event
async def on_message(message: discord.Message):
    """
    This listener handles screenshots sent to the bot's DMs.

    IMPORTANT:
    We intentionally call bot.process_commands() so normal
    prefix commands continue to work.
    """

    if message.author.bot:
        return

    # --------------------------------------------------------
    # Only process DMs with pending proof requests.
    # --------------------------------------------------------

    if isinstance(message.channel, discord.DMChannel):

        pending = _pending_prf.get(
            message.author.id
        )

        if pending and message.attachments:

            attachment = next(
                (
                    a
                    for a in message.attachments
                    if a.content_type
                    and a.content_type.startswith("image/")
                ),
                None,
            )

            if attachment:

                proofs_channel = bot.get_channel(
                    PROOFS_CH_ID
                )

                if proofs_channel is None:
                    try:
                        proofs_channel = (
                            await bot.fetch_channel(
                                PROOFS_CH_ID
                            )
                        )
                    except Exception:
                        proofs_channel = None

                if proofs_channel:

                    proof_embed = _embed(
                        "📸 Delivery Proof",
                        color=0x2ECC71,
                    )

                    proof_embed.add_field(
                        name="🛒 Product",
                        value=pending.get(
                            "product",
                            "Unknown",
                        ),
                        inline=False,
                    )

                    proof_embed.add_field(
                        name="👤 Submitted By",
                        value=(
                            f"<@{message.author.id}>"
                        ),
                        inline=True,
                    )

                    if pending.get("note"):
                        proof_embed.add_field(
                            name="💬 Note",
                            value=pending["note"],
                            inline=False,
                        )

                    proof_embed.set_image(
                        url=attachment.url
                    )

                    proof_embed.set_footer(
                        text=footer(
                            "Proof System • DM Submission"
                        )
                    )

                    try:
                        await proofs_channel.send(
                            embed=proof_embed
                        )

                        await message.channel.send(
                            (
                                "✅ **Proof submitted successfully!**\n"
                                "Your screenshot has been posted "
                                "to the proofs channel. 🙏"
                            )
                        )

                        _pending_prf.pop(
                            message.author.id,
                            None,
                        )

                    except Exception as exc:
                        print(
                            f"⚠️ Proof DM upload failed: "
                            f"{type(exc).__name__}: {exc}"
                        )

                else:
                    await message.channel.send(
                        "❌ The proofs channel is currently unavailable."
                    )

    # --------------------------------------------------------
    # IMPORTANT: preserve prefix commands.
    # --------------------------------------------------------

    try:
        await bot.process_commands(message)
    except Exception as exc:
        print(
            f"⚠️ process_commands error: "
            f"{type(exc).__name__}: {exc}"
        )


# ============================================================
# COG
# ============================================================

class Vouch(commands.Cog):
    """
    Vouch cog.

    Commands are registered through the project's existing
    module registration system.
    """

    def __init__(self, bot_instance: commands.Bot):
        self.bot = bot_instance


# ============================================================
# SETUP
# ============================================================

async def setup(bot_instance: commands.Bot):
    """
    Called by the bot's cog loader.
    """

    # Add the cog exactly once.
    await bot_instance.add_cog(
        Vouch(bot_instance)
    )

    # Register prefix commands from this module.
    register_module_commands(
        bot_instance,
        globals(),
    )



    print("✅ Vouch module loaded successfully.")