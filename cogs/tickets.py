from __future__ import annotations

import asyncio
import datetime
import io
import json
import os
import re
from typing import Any

import discord
from discord.ext import commands

from config import (
    PREFIX,
    P,
    LOG_CH_ID,
    STAFF_ROLE_ID,
    TICKET_CATEGORY_ID,
    EXCHANGER_ROLE_ID,
    BANNER_GIF,
    TICKET_TYPES,
    TICKET_WELCOME,
    C,
)

from core.database import (
    load_data,
    save_data,
)

from utils.cog_shared import (
    footer,
    send_log,
    staff_check,
    register_module_commands,
)


# ============================================================================
# SHARED EXCHANGE STATE
# ============================================================================

_ex_sessions: dict[int, dict[str, Any]] = {}
_ex_presessions: dict[int, dict[str, Any]] = {}

EXCHANGE_CRYPTO_EMOJI = {
    "LTC": "🪙",
    "SOL": "◎",
    "USDT": "💵",
    "BTC": "₿",
}

EXCHANGE_FIAT_INFO = {
    "INR": {
        "symbol": "₹",
        "label": "₹ INR",
        "name": "INR EXCHANGES",
    },
    "NPR": {
        "symbol": "Rs",
        "label": "Rs NPR",
        "name": "NPR EXCHANGES",
    },
    "BDT": {
        "symbol": "৳",
        "label": "৳ BDT",
        "name": "BDT EXCHANGES",
    },
    "PKR": {
        "symbol": "Rs",
        "label": "Rs PKR",
        "name": "PKR EXCHANGES",
    },
}


# ============================================================================
# EXCHANGE RATE STORAGE
# ============================================================================

EXCHANGE_RATES_FILE = "exchange_rates.json"


def load_exchange_rates() -> dict:
    try:
        with open(
            EXCHANGE_RATES_FILE,
            "r",
            encoding="utf-8",
        ) as f:
            data = json.load(f)

        return data if isinstance(data, dict) else {}

    except (
        FileNotFoundError,
        json.JSONDecodeError,
        OSError,
    ):
        return {}


def save_exchange_rates(
    rates: dict,
) -> None:

    with open(
        EXCHANGE_RATES_FILE,
        "w",
        encoding="utf-8",
    ) as f:

        json.dump(
            rates,
            f,
            indent=2,
            ensure_ascii=False,
        )


def _ex_rate_embed() -> discord.Embed:

    rates = load_exchange_rates()

    embed = discord.Embed(
        title="💱  Exchange Rates",
        description=(
            "Current directional exchange rates.\n"
            "Rates are stored per **$1 USD**."
        ),
        color=C["teal"],
        timestamp=datetime.datetime.now(
            datetime.timezone.utc
        ),
    )

    if not rates:

        embed.add_field(
            name="No Rates Configured",
            value=(
                "No exchange rates have been configured yet."
            ),
            inline=False,
        )

    else:

        for currency, value in rates.items():

            if not isinstance(
                value,
                dict,
            ):
                continue

            buy = value.get(
                "buy"
            )

            sell = value.get(
                "sell"
            )

            lines = []

            if buy is not None:
                lines.append(
                    f"**Buy:** `{buy}/$`"
                )

            if sell is not None:
                lines.append(
                    f"**Sell:** `{sell}/$`"
                )

            if not lines:
                lines.append(
                    str(value)
                )

            embed.add_field(
                name=str(
                    currency
                ).upper(),
                value="\n".join(
                    lines
                ),
                inline=True,
            )

    embed.set_footer(
        text=footer(
            "Rates per $1 USD · set by staff · Press 🔄 to refresh"
        )
    )

    return embed


# ============================================================================
# EXCHANGE RATES VIEW
# ============================================================================

class ExchangeRatesView(
    discord.ui.View
):

    def __init__(self):
        super().__init__(
            timeout=120
        )

    @discord.ui.button(
        label="🔄  Refresh Rates",
        style=discord.ButtonStyle.secondary,
    )
    async def refresh_btn(
        self,
        interaction: discord.Interaction,
        _: discord.ui.Button,
    ):

        await interaction.response.edit_message(
            embed=_ex_rate_embed(),
            view=self,
        )


# ============================================================================
# EXCHANGE WIZARD
# ============================================================================

class ExchangeWizardTOSView(
    discord.ui.View
):

    def __init__(
        self,
        user_id: int,
    ):
        super().__init__(
            timeout=300
        )

        self._uid = user_id

    @discord.ui.button(
        label="✅  I Agree — Continue",
        style=discord.ButtonStyle.success,
    )
    async def agree_btn(
        self,
        interaction: discord.Interaction,
        _: discord.ui.Button,
    ):

        if interaction.user.id != self._uid:

            await interaction.response.send_message(
                "❌  Not your wizard.",
                ephemeral=True,
            )

            return

        _ex_presessions[
            self._uid
        ] = {
            "guild_id": interaction.guild.id,
            "input": "",
        }

        embed = discord.Embed(
            title="💱  Step 1 of 5 — Exchange Direction",
            description=(
                "Which direction would you like to exchange?\n\n"
                "💸  **Fiat → Crypto** — send fiat "
                "(INR / NPR / BDT / PKR), receive crypto\n"
                "🔄  **Crypto → Fiat** — send crypto, receive fiat"
            ),
            color=C["teal"],
        )

        embed.set_footer(
            text=footer(
                "Step 1 / 5"
            )
        )

        await interaction.response.edit_message(
            embed=embed,
            view=ExchangeWizardDirectionView(
                self._uid
            ),
        )

    @discord.ui.button(
        label="✖️  Cancel",
        style=discord.ButtonStyle.danger,
    )
    async def cancel_btn(
        self,
        interaction: discord.Interaction,
        _: discord.ui.Button,
    ):

        _ex_presessions.pop(
            interaction.user.id,
            None,
        )

        await interaction.response.edit_message(
            embed=discord.Embed(
                description="✖️  Cancelled.",
                color=C["warn"],
            ),
            view=None,
        )


class ExchangeWizardDirectionView(
    discord.ui.View
):

    def __init__(
        self,
        user_id: int,
    ):
        super().__init__(
            timeout=300
        )

        self._uid = user_id

    async def _pick(
        self,
        interaction: discord.Interaction,
        direction: str,
    ):

        if interaction.user.id != self._uid:

            await interaction.response.send_message(
                "❌  Not your wizard.",
                ephemeral=True,
            )

            return

        session = _ex_presessions.setdefault(
            self._uid,
            {},
        )

        session[
            "direction"
        ] = direction

        embed = discord.Embed(
            title="💱  Step 2 of 5 — Fiat Currency",
            description=(
                "Choose the fiat currency for this exchange."
            ),
            color=C["teal"],
        )

        embed.set_footer(
            text=footer(
                "Step 2 / 5"
            )
        )

        await interaction.response.edit_message(
            embed=embed,
            view=ExchangeWizardFiatView(
                self._uid
            ),
        )

    @discord.ui.button(
        label="💸  Fiat → Crypto",
        style=discord.ButtonStyle.primary,
    )
    async def fiat_to_crypto(
        self,
        interaction,
        _,
    ):

        await self._pick(
            interaction,
            "FIAT_TO_CRYPTO",
        )

    @discord.ui.button(
        label="🔄  Crypto → Fiat",
        style=discord.ButtonStyle.secondary,
    )
    async def crypto_to_fiat(
        self,
        interaction,
        _,
    ):

        await self._pick(
            interaction,
            "CRYPTO_TO_FIAT",
        )

    @discord.ui.button(
        label="✖️  Cancel",
        style=discord.ButtonStyle.danger,
        row=1,
    )
    async def cancel_btn(
        self,
        interaction,
        _,
    ):

        _ex_presessions.pop(
            interaction.user.id,
            None,
        )

        await interaction.response.edit_message(
            embed=discord.Embed(
                description="✖️  Cancelled.",
                color=C["warn"],
            ),
            view=None,
        )


class ExchangeWizardFiatView(
    discord.ui.View
):

    def __init__(
        self,
        user_id: int,
    ):
        super().__init__(
            timeout=300
        )

        self._uid = user_id

        for currency, info in EXCHANGE_FIAT_INFO.items():

            button = discord.ui.Button(
                label=info["label"],
                style=discord.ButtonStyle.secondary,
            )

            async def callback(
                interaction,
                currency=currency,
            ):
                await self._pick(
                    interaction,
                    currency,
                )

            button.callback = callback

            self.add_item(
                button
            )

    async def _pick(
        self,
        interaction,
        currency: str,
    ):

        if interaction.user.id != self._uid:

            await interaction.response.send_message(
                "❌  Not your wizard.",
                ephemeral=True,
            )

            return

        session = _ex_presessions.setdefault(
            self._uid,
            {},
        )

        session[
            "currency"
        ] = currency

        direction = session.get(
            "direction",
            "FIAT_TO_CRYPTO",
        )

        embed = discord.Embed(
            title="💱  Step 3 of 5 — Crypto",
            description=(
                "Choose the cryptocurrency involved "
                "in the exchange."
            ),
            color=C["teal"],
        )

        embed.set_footer(
            text=footer(
                "Step 3 / 5"
            )
        )

        await interaction.response.edit_message(
            embed=embed,
            view=ExchangeWizardCryptoView(
                self._uid,
                direction,
            ),
        )


class ExchangeWizardCryptoView(
    discord.ui.View
):

    def __init__(
        self,
        user_id: int,
        direction: str,
    ):
        super().__init__(
            timeout=300
        )

        self._uid = user_id
        self._direction = direction

        for coin, emoji in EXCHANGE_CRYPTO_EMOJI.items():

            button = discord.ui.Button(
                label=coin,
                emoji=emoji,
                style=discord.ButtonStyle.secondary,
            )

            async def callback(
                interaction,
                coin=coin,
            ):
                await self._pick(
                    interaction,
                    coin,
                )

            button.callback = callback

            self.add_item(
                button
            )

    async def _pick(
        self,
        interaction,
        coin: str,
    ):

        if interaction.user.id != self._uid:

            await interaction.response.send_message(
                "❌  Not your wizard.",
                ephemeral=True,
            )

            return

        session = _ex_presessions.setdefault(
            self._uid,
            {},
        )

        session[
            "crypto"
        ] = coin

        currency = session.get(
            "currency",
            "INR",
        )

        info = EXCHANGE_FIAT_INFO.get(
            currency,
            EXCHANGE_FIAT_INFO["INR"],
        )

        rates = load_exchange_rates()

        rate_info = rates.get(
            currency,
            {},
        )

        direction = session.get(
            "direction",
            "FIAT_TO_CRYPTO",
        )

        rate = (
            rate_info.get(
                "buy"
                if direction == "FIAT_TO_CRYPTO"
                else "sell"
            )
            if isinstance(
                rate_info,
                dict,
            )
            else None
        )

        rate = rate or 0

        embed = discord.Embed(
            title=(
                f"💱  Step 4 of 5 — Amount"
            ),
            description=(
                f"Currency: **{info['label']}**\n"
                f"Crypto: **{EXCHANGE_CRYPTO_EMOJI.get(coin, '🪙')} {coin}**\n\n"
                f"Current rate: **{info['symbol']}{rate}/$**"
            ),
            color=C["teal"],
        )

        embed.set_footer(
            text=footer(
                "Step 4 / 5"
            )
        )

        await interaction.response.edit_message(
            embed=embed,
            view=ExchangeWizardAmountView(
                self._uid,
                coin,
                direction,
            ),
        )


class ExchangeWizardAmountView(
    discord.ui.View
):

    def __init__(
        self,
        user_id: int,
        coin: str,
        direction: str,
    ):
        super().__init__(
            timeout=300
        )

        self._uid = user_id
        self._coin = coin
        self._dir = direction

    @discord.ui.button(
        label="Enter Amount",
        style=discord.ButtonStyle.primary,
    )
    async def amount_btn(
        self,
        interaction,
        _,
    ):

        if interaction.user.id != self._uid:

            await interaction.response.send_message(
                "❌  Not your wizard.",
                ephemeral=True,
            )

            return

        await interaction.response.send_modal(
            ExchangeAmountModal(
                self._uid,
                self._coin,
                self._dir,
            )
        )

    @discord.ui.button(
        label="✖️  Cancel",
        style=discord.ButtonStyle.danger,
    )
    async def cancel_btn(
        self,
        interaction,
        _,
    ):

        _ex_presessions.pop(
            interaction.user.id,
            None,
        )

        await interaction.response.edit_message(
            embed=discord.Embed(
                description="✖️  Cancelled.",
                color=C["warn"],
            ),
            view=None,
        )


class ExchangeAmountModal(
    discord.ui.Modal,
    title="💱  Exchange Amount",
):

    amount = discord.ui.TextInput(
        label="Amount",
        placeholder="Enter the amount",
        required=True,
        max_length=30,
    )

    def __init__(
        self,
        user_id: int,
        coin: str,
        direction: str,
    ):

        super().__init__()

        self._uid = user_id
        self._coin = coin
        self._direction = direction

    async def on_submit(
        self,
        interaction,
    ):

        if interaction.user.id != self._uid:

            await interaction.response.send_message(
                "❌  Not your wizard.",
                ephemeral=True,
            )

            return

        try:

            amount = float(
                self.amount.value.strip()
            )

            if amount <= 0:
                raise ValueError

        except ValueError:

            await interaction.response.send_message(
                embed=discord.Embed(
                    description=(
                        "❌ Enter a valid positive amount."
                    ),
                    color=C["danger"],
                ),
                ephemeral=True,
            )

            return

        session = _ex_presessions.get(
            self._uid,
            {},
        )

        session[
            "amount"
        ] = amount

        session[
            "crypto"
        ] = self._coin

        session[
            "direction"
        ] = self._direction

        _ex_presessions[
            self._uid
        ] = session

        await interaction.response.edit_message(
            embed=discord.Embed(
                title="💱  Step 5 of 5 — Final Details",
                description=(
                    f"**Amount:** `{amount}`\n"
                    f"**Fiat:** `{session.get('currency', 'INR')}`\n"
                    f"**Crypto:** `{self._coin}`\n\n"
                    "Click **Create Exchange Ticket** "
                    "to continue."
                ),
                color=C["teal"],
            ),
            view=ExchangeWizardFinalView(
                self._uid
            ),
        )


class ExchangeWizardFinalView(
    discord.ui.View
):

    def __init__(
        self,
        user_id: int,
    ):

        super().__init__(
            timeout=300
        )

        self._uid = user_id

    @discord.ui.button(
        label="🎫  Create Exchange Ticket",
        style=discord.ButtonStyle.success,
    )
    async def create_btn(
        self,
        interaction,
        _,
    ):

        if interaction.user.id != self._uid:

            await interaction.response.send_message(
                "❌  Not your wizard.",
                ephemeral=True,
            )

            return

        session = _ex_presessions.pop(
            self._uid,
            None,
        )

        if not session:

            await interaction.response.send_message(
                "❌  Exchange session expired.",
                ephemeral=True,
            )

            return

        await interaction.response.defer(
            ephemeral=True
        )

        channel = await create_exchange_ticket(
            interaction.guild,
            interaction.user,
            session,
        )

        if channel is None:

            await interaction.followup.send(
                embed=discord.Embed(
                    description=(
                        "❌  Failed to create the exchange ticket."
                    ),
                    color=C["danger"],
                ),
                ephemeral=True,
            )

            return

        await interaction.followup.send(
            embed=discord.Embed(
                description=(
                    f"✅  Exchange ticket created: "
                    f"{channel.mention}"
                ),
                color=C["success"],
            ),
            ephemeral=True,
        )

    @discord.ui.button(
        label="✖️  Cancel",
        style=discord.ButtonStyle.danger,
    )
    async def cancel_btn(
        self,
        interaction,
        _,
    ):

        _ex_presessions.pop(
            interaction.user.id,
            None,
        )

        await interaction.response.edit_message(
            embed=discord.Embed(
                description="✖️  Cancelled.",
                color=C["warn"],
            ),
            view=None,
        )


# ============================================================================
# TICKET OPEN VIEW
# ============================================================================

class TicketTypeSelect(
    discord.ui.Select
):

    def __init__(self):

        options = []

        for key, info in TICKET_TYPES.items():

            options.append(
                discord.SelectOption(
                    label=info.get(
                        "label",
                        key.title(),
                    ).strip(),
                    value=key,
                    emoji=info.get(
                        "emoji"
                    ),
                )
            )

        super().__init__(
            placeholder=(
                "📂  Choose a ticket category …"
            ),
            options=options,
            custom_id="ticket:type_select",
        )

    async def callback(
        self,
        interaction: discord.Interaction,
    ):

        ttype = self.values[0]

        if ttype == "exchange":

            embed = discord.Embed(
                title="💱  Exchange Terms",
                description=(
                    "Please review the exchange terms "
                    "before continuing."
                ),
                color=C["teal"],
            )

            await interaction.response.send_message(
                embed=embed,
                view=ExchangeWizardTOSView(
                    interaction.user.id
                ),
                ephemeral=True,
            )

            return

        await create_ticket(
            interaction,
            ttype,
        )


class TicketOpenView(
    discord.ui.View
):

    def __init__(self):

        super().__init__(
            timeout=None
        )

        self.add_item(
            TicketTypeSelect()
        )


# ============================================================================
# ADD USER MODAL
# ============================================================================

class AddUserModal(
    discord.ui.Modal,
    title="➕  Add User",
):

    user_id = discord.ui.TextInput(
        label="User ID",
        placeholder="Enter the Discord user ID",
        max_length=30,
        required=True,
    )

    def __init__(
        self,
        channel,
    ):

        super().__init__()

        self.channel = channel

    async def on_submit(
        self,
        interaction,
    ):

        try:

            member = await interaction.guild.fetch_member(
                int(
                    self.user_id.value.strip()
                )
            )

        except (
            ValueError,
            discord.NotFound,
            discord.HTTPException,
        ):

            await interaction.response.send_message(
                "❌ User not found.",
                ephemeral=True,
            )

            return

        await self.channel.set_permissions(
            member,
            view_channel=True,
            send_messages=True,
            read_message_history=True,
        )

        await interaction.response.send_message(
            embed=discord.Embed(
                description=(
                    f"✅ {member.mention} added to the ticket."
                ),
                color=C["success"],
            )
        )


# ============================================================================
# REMINDER MODAL
# ============================================================================

class ReminderModal(
    discord.ui.Modal,
    title="🔔  Send Reminder",
):

    note = discord.ui.TextInput(
        label="Reminder Note",
        placeholder="What does the user need to do?",
        style=discord.TextStyle.paragraph,
        max_length=1000,
        required=False,
    )

    def __init__(
        self,
        channel,
        opener,
    ):

        super().__init__()

        self.channel = channel
        self.opener = opener

    async def on_submit(
        self,
        interaction,
    ):

        message = (
            self.note.value.strip()
            or "Please check your ticket and respond when possible."
        )

        embed = discord.Embed(
            title="🔔  Ticket Reminder",
            description=message,
            color=C["warn"],
            timestamp=datetime.datetime.now(
                datetime.timezone.utc
            ),
        )

        embed.set_footer(
            text=footer(
                "Ticket Reminder"
            )
        )

        if self.opener:

            try:

                await self.opener.send(
                    embed=embed
                )

            except discord.Forbidden:
                pass

        await self.channel.send(
            content=(
                self.opener.mention
                if self.opener
                else ""
            ),
            embed=embed,
        )

        await interaction.response.send_message(
            embed=discord.Embed(
                description="✅ Reminder sent.",
                color=C["success"],
            ),
            ephemeral=True,
        )


# ============================================================================
# TICKET CONTROL VIEW
# ============================================================================

class TicketControlView(
    discord.ui.View
):

    def __init__(self):

        super().__init__(
            timeout=None
        )

    @discord.ui.button(
        label="Close",
        emoji="🔒",
        style=discord.ButtonStyle.danger,
        custom_id="t:close",
        row=0,
    )
    async def close_btn(
        self,
        interaction,
        _,
    ):

        data = load_data()

        if str(
            interaction.channel.id
        ) not in data.get(
            "tickets",
            {},
        ):

            await interaction.response.send_message(
                embed=discord.Embed(
                    description=(
                        "❌ Not a ticket channel."
                    ),
                    color=C["danger"],
                ),
                ephemeral=True,
            )

            return

        await interaction.response.send_message(
            embed=discord.Embed(
                description=(
                    "🔒 Closing in **5 seconds** …"
                ),
                color=C["danger"],
            )
        )

        await asyncio.sleep(
            5
        )

        await close_ticket(
            interaction.channel,
            interaction.user,
            interaction.guild,
        )

    @discord.ui.button(
        label="Transcript",
        emoji="📋",
        style=discord.ButtonStyle.secondary,
        custom_id="t:transcript",
        row=0,
    )
    async def transcript_btn(
        self,
        interaction,
        _,
    ):

        if not is_staff(
            interaction.user
        ):

            await interaction.response.send_message(
                "❌ Staff only.",
                ephemeral=True,
            )

            return

        data = load_data()

        info = data.get(
            "tickets",
            {},
        ).get(
            str(
                interaction.channel.id
            )
        )

        if not info:

            await interaction.response.send_message(
                "❌ Not a ticket channel.",
                ephemeral=True,
            )

            return

        opener = interaction.guild.get_member(
            info.get(
                "opener_id"
            )
        )

        html = await build_transcript(
            interaction.channel,
            opener or interaction.user,
        )

        await interaction.response.send_message(
            "📋 Transcript:",
            file=discord.File(
                io.BytesIO(html),
                filename=(
                    f"transcript-"
                    f"{interaction.channel.name}.html"
                ),
            ),
            ephemeral=True,
        )

    @discord.ui.button(
        label="Add User",
        emoji="➕",
        style=discord.ButtonStyle.primary,
        custom_id="t:add",
        row=0,
    )
    async def add_btn(
        self,
        interaction,
        _,
    ):

        if not is_staff(
            interaction.user
        ):

            await interaction.response.send_message(
                embed=discord.Embed(
                    description=(
                        "❌ Only staff can add users."
                    ),
                    color=C["danger"],
                ),
                ephemeral=True,
            )

            return

        await interaction.response.send_modal(
            AddUserModal(
                interaction.channel
            )
        )

    @discord.ui.button(
        label="Claim",
        emoji="⚡",
        style=discord.ButtonStyle.success,
        custom_id="t:claim",
        row=0,
    )
    async def claim_btn(
        self,
        interaction,
        _,
    ):

        if not is_staff(
            interaction.user
        ):

            await interaction.response.send_message(
                "❌ Staff only.",
                ephemeral=True,
            )

            return

        data = load_data()

        tid = str(
            interaction.channel.id
        )

        if tid in data.get(
            "tickets",
            {},
        ):

            data[
                "tickets"
            ][tid][
                "claimed_by"
            ] = "@" + str(
                interaction.user
            )

            save_data(
                data
            )

        await interaction.response.send_message(
            embed=discord.Embed(
                description=(
                    f"⚡ Ticket claimed by "
                    f"{interaction.user.mention}."
                ),
                color=C["success"],
            )
        )

    @discord.ui.button(
        label="Send Reminder",
        emoji="🔔",
        style=discord.ButtonStyle.secondary,
        custom_id="t:remind",
        row=1,
    )
    async def remind_btn(
        self,
        interaction,
        _,
    ):

        if not is_staff(
            interaction.user
        ):

            await interaction.response.send_message(
                embed=discord.Embed(
                    description=(
                        "❌ Only staff can send reminders."
                    ),
                    color=C["danger"],
                ),
                ephemeral=True,
            )

            return

        data = load_data()

        info = data.get(
            "tickets",
            {},
        ).get(
            str(
                interaction.channel.id
            )
        )

        opener = (
            interaction.guild.get_member(
                info["opener_id"]
            )
            if info
            else None
        )

        await interaction.response.send_modal(
            ReminderModal(
                interaction.channel,
                opener,
            )
        )


# ============================================================================
# HELPERS
# ============================================================================

def is_staff(
    member: discord.Member,
) -> bool:

    if member.guild_permissions.administrator:
        return True

    role = member.guild.get_role(
        STAFF_ROLE_ID
    )

    return bool(
        role
        and role in member.roles
    )


async def build_transcript(
    channel: discord.TextChannel,
    opener,
) -> bytes:

    messages = [
        message
        async for message in channel.history(
            limit=None,
            oldest_first=True,
        )
    ]

    rows = []

    for message in messages:

        content = discord.utils.escape_mentions(
            message.content or ""
        )

        attachments = " ".join(
            (
                f'<a href="{attachment.url}">'
                f"[{discord.utils.escape_html(attachment.filename)}]"
                "</a>"
            )
            for attachment in message.attachments
        )

        rows.append(
            f"""
            <div class="msg">
                <div class="name">
                    {discord.utils.escape_html(message.author.display_name)}
                </div>
                <div class="time">
                    {message.created_at.strftime("%Y-%m-%d %H:%M:%S UTC")}
                </div>
                <div class="content">
                    {content}
                    {attachments}
                </div>
            </div>
            """
        )

    html = f"""
<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<title>Transcript - {channel.name}</title>
<style>
body {{
    background:#111;
    color:#eee;
    font-family:Arial,sans-serif;
    padding:30px;
}}
.msg {{
    padding:12px;
    margin:8px 0;
    border-bottom:1px solid #333;
}}
.name {{
    font-weight:bold;
}}
.time {{
    color:#888;
    font-size:12px;
}}
.content {{
    margin-top:5px;
    white-space:pre-wrap;
}}
a {{
    color:#58a6ff;
}}
</style>
</head>
<body>
<h1>Ticket Transcript</h1>
<h2>#{channel.name}</h2>
<p>Opened by: {discord.utils.escape_html(str(opener))}</p>
<hr>
{''.join(rows)}
</body>
</html>
"""

    return html.encode(
        "utf-8"
    )


async def create_ticket(
    interaction: discord.Interaction,
    ticket_type: str,
):

    guild = interaction.guild
    member = interaction.user

    if guild is None:
        return

    data = load_data()

    tickets = data.setdefault(
        "tickets",
        {},
    )

    for channel_id, info in tickets.items():

        if info.get(
            "opener_id"
        ) != member.id:
            continue

        channel = guild.get_channel(
            int(channel_id)
        )

        if channel:

            await interaction.response.send_message(
                embed=discord.Embed(
                    description=(
                        f"⚠️ You already have an open ticket: "
                        f"{channel.mention}"
                    ),
                    color=C["warn"],
                ),
                ephemeral=True,
            )

            return

    tinfo = TICKET_TYPES.get(
        ticket_type
    )

    if not tinfo:

        await interaction.response.send_message(
            "❌ Invalid ticket type.",
            ephemeral=True,
        )

        return

    category = guild.get_channel(
        TICKET_CATEGORY_ID
    )

    if not isinstance(
        category,
        discord.CategoryChannel,
    ):
        category = None

    staff = guild.get_role(
        STAFF_ROLE_ID
    )

    exchanger = guild.get_role(
        EXCHANGER_ROLE_ID
    )

    overwrites = {
        guild.default_role: discord.PermissionOverwrite(
            view_channel=False
        ),
        member: discord.PermissionOverwrite(
            view_channel=True,
            send_messages=True,
            read_message_history=True,
        ),
    }

    if guild.me:

        overwrites[
            guild.me
        ] = discord.PermissionOverwrite(
            view_channel=True,
            send_messages=True,
            read_message_history=True,
            manage_channels=True,
            manage_messages=True,
        )

    if staff:

        overwrites[
            staff
        ] = discord.PermissionOverwrite(
            view_channel=True,
            send_messages=True,
            read_message_history=True,
        )

    if exchanger and ticket_type != "exchange":

        overwrites[
            exchanger
        ] = discord.PermissionOverwrite(
            view_channel=False
        )

    slug = (
        f"{tinfo.get('emoji', '🎫')}-"
        f"{tinfo.get('label', ticket_type)}-"
        f"{member.name}"
    )

    slug = re.sub(
        r"[^a-zA-Z0-9_-]",
        "-",
        slug.lower(),
    )

    slug = slug[:90]

    channel = await guild.create_text_channel(
        slug,
        category=category,
        overwrites=overwrites,
        topic=(
            f"{tinfo.get('emoji', '🎫')} "
            f"{tinfo.get('label', ticket_type)} · "
            f"{member} ({member.id})"
        ),
    )

    tickets[
        str(channel.id)
    ] = {
        "opener_id": member.id,
        "opener_name": str(member),
        "opened_at": datetime.datetime.now(
            datetime.timezone.utc
        ).isoformat(),
        "guild_id": guild.id,
        "type": ticket_type,
    }

    save_data(
        data
    )

    welcome_text = TICKET_WELCOME.get(
        ticket_type,
        "A member of our staff team will assist you shortly.",
    )

    embed = discord.Embed(
        title=(
            f"{tinfo.get('emoji', '🎫')}  "
            f"{tinfo.get('label', ticket_type).strip()} Ticket"
        ),
        description=(
            f"Welcome, {member.mention}!\n\n"
            f"{welcome_text}\n\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            "🔒 **Close Ticket** — closes & archives\n"
            "📋 **Transcript** — download full chat log\n"
            "➕ **Add User** — invite someone *(staff only)*\n"
            "⚡ **Claim** — staff takes ownership\n"
            "🔔 **Send Reminder** — DM + ping user *(staff only)*\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
        ),
        color=C["brand"],
        timestamp=datetime.datetime.now(
            datetime.timezone.utc
        ),
    )

    embed.set_author(
        name=(
            f"{guild.name}  ·  Support System"
        ),
        icon_url=(
            guild.icon.url
            if guild.icon
            else None
        ),
    )

    embed.set_thumbnail(
        url=member.display_avatar.url
    )

    embed.set_footer(
        text=footer(
            f"Ticket · {tinfo.get('label', ticket_type).strip()}"
        )
    )

    await channel.send(
        content=(
            f"{member.mention} "
            f"{staff.mention if staff else ''}"
        ),
        embed=embed,
        view=TicketControlView(),
    )

    await interaction.response.send_message(
        embed=discord.Embed(
            description=(
                f"✅ Your ticket is ready: "
                f"{channel.mention}"
            ),
            color=C["success"],
        ),
        ephemeral=True,
    )

    log_embed = discord.Embed(
        title="📂  Ticket Opened",
        color=C["success"],
        timestamp=datetime.datetime.now(
            datetime.timezone.utc
        ),
    )

    log_embed.add_field(
        name="User",
        value=f"{member} (`{member.id}`)",
    )

    log_embed.add_field(
        name="Type",
        value=tinfo.get(
            "label",
            ticket_type,
        ),
    )

    log_embed.add_field(
        name="Channel",
        value=channel.mention,
    )

    await send_log(
        guild,
        log_embed,
    )


async def create_exchange_ticket(
    guild: discord.Guild,
    member: discord.Member,
    session: dict,
):

    if guild is None:
        return None

    data = load_data()

    tickets = data.setdefault(
        "tickets",
        {},
    )

    for channel_id, info in tickets.items():

        if info.get(
            "opener_id"
        ) != member.id:
            continue

        channel = guild.get_channel(
            int(channel_id)
        )

        if channel:

            return channel

    category = guild.get_channel(
        TICKET_CATEGORY_ID
    )

    if not isinstance(
        category,
        discord.CategoryChannel,
    ):
        category = None

    staff = guild.get_role(
        STAFF_ROLE_ID
    )

    exchanger = guild.get_role(
        EXCHANGER_ROLE_ID
    )

    overwrites = {
        guild.default_role: discord.PermissionOverwrite(
            view_channel=False
        ),
        member: discord.PermissionOverwrite(
            view_channel=True,
            send_messages=True,
            read_message_history=True,
        ),
    }

    if guild.me:

        overwrites[
            guild.me
        ] = discord.PermissionOverwrite(
            view_channel=True,
            send_messages=True,
            read_message_history=True,
            manage_channels=True,
            manage_messages=True,
        )

    if staff:

        overwrites[
            staff
        ] = discord.PermissionOverwrite(
            view_channel=True,
            send_messages=True,
            read_message_history=True,
        )

    if exchanger:

        overwrites[
            exchanger
        ] = discord.PermissionOverwrite(
            view_channel=True,
            send_messages=True,
            read_message_history=True,
        )

    channel = await guild.create_text_channel(
        f"exchange-{member.name}"[:90],
        category=category,
        overwrites=overwrites,
        topic=(
            f"💱 Exchange · "
            f"{member} ({member.id})"
        ),
    )

    currency = session.get(
        "currency",
        "INR",
    )

    crypto = session.get(
        "crypto",
        "LTC",
    )

    direction = session.get(
        "direction",
        "FIAT_TO_CRYPTO",
    )

    fiat_amount = float(
        session.get(
            "amount",
            0,
        )
        or 0
    )

    rates = load_exchange_rates()

    rate_info = rates.get(
        currency,
        {},
    )

    rate = (
        rate_info.get(
            "buy"
            if direction == "FIAT_TO_CRYPTO"
            else "sell"
        )
        if isinstance(
            rate_info,
            dict,
        )
        else 0
    ) or 0

    usd_value = (
        fiat_amount / float(rate)
        if rate
        else 0
    )

    info = EXCHANGE_FIAT_INFO.get(
        currency,
        EXCHANGE_FIAT_INFO["INR"],
    )

    data = load_data()

    data.setdefault(
        "tickets",
        {},
    )[
        str(channel.id)
    ] = {
        "opener_id": member.id,
        "opener_name": str(member),
        "opened_at": datetime.datetime.now(
            datetime.timezone.utc
        ).isoformat(),
        "guild_id": guild.id,
        "type": "exchange",
        "ex_currency": currency,
        "ex_crypto": crypto,
        "ex_direction": direction,
        "ex_fiat_amt": fiat_amount,
        "ex_usd_value": usd_value,
        "ex_symbol": info["symbol"],
        "rate_used": rate,
        "claimed_by": None,
    }

    save_data(
        data
    )

    _ex_sessions[
        channel.id
    ] = {
        **session,
        "fiat_amount": fiat_amount,
        "usd_value": usd_value,
        "rate_used": rate,
        "symbol": info["symbol"],
    }

    direction_label = (
        "Fiat → Crypto"
        if direction == "FIAT_TO_CRYPTO"
        else "Crypto → Fiat"
    )

    embed = discord.Embed(
        title="💱  Exchange Ticket",
        description=(
            f"Welcome, {member.mention}!\n\n"
            "An exchanger will assist you shortly.\n\n"
            f"**Direction:** {direction_label}\n"
            f"**Fiat:** {info['label']}\n"
            f"**Crypto:** "
            f"{EXCHANGE_CRYPTO_EMOJI.get(crypto, '🪙')} {crypto}\n"
            f"**Amount:** `{info['symbol']}{fiat_amount:,.2f}`\n"
            f"**USD Value:** `${usd_value:,.2f}`\n"
            f"**Rate:** `{info['symbol']}{rate}/$`"
        ),
        color=C["teal"],
        timestamp=datetime.datetime.now(
            datetime.timezone.utc
        ),
    )

    embed.set_footer(
        text=footer(
            "Exchange Ticket"
        )
    )

    await channel.send(
        content=(
            f"{member.mention} "
            f"{exchanger.mention if exchanger else ''}"
        ),
        embed=embed,
        view=TicketControlView(),
    )

    log_embed = discord.Embed(
        title="💱  Exchange Ticket Opened",
        color=C["teal"],
        timestamp=datetime.datetime.now(
            datetime.timezone.utc
        ),
    )

    log_embed.add_field(
        name="User",
        value=f"{member} (`{member.id}`)",
    )

    log_embed.add_field(
        name="Direction",
        value=direction_label,
    )

    log_embed.add_field(
        name="Currency",
        value=f"{currency} / {crypto}",
    )

    log_embed.add_field(
        name="Amount",
        value=f"{info['symbol']}{fiat_amount:,.2f}",
    )

    log_embed.add_field(
        name="Channel",
        value=channel.mention,
    )

    await send_log(
        guild,
        log_embed,
    )

    return channel


# ============================================================================
# CLOSE TICKET
# ============================================================================

async def close_ticket(
    channel: discord.TextChannel,
    closed_by,
    guild: discord.Guild,
):

    data = load_data()

    info = data.get(
        "tickets",
        {},
    ).get(
        str(channel.id)
    )

    if not info:
        return

    opener = guild.get_member(
        info.get(
            "opener_id"
        )
    )

    html = await build_transcript(
        channel,
        opener or closed_by,
    )

    try:

        if opener:

            await opener.send(
                embed=discord.Embed(
                    title="🔒  Ticket Closed",
                    description=(
                        f"Your ticket **#{channel.name}** "
                        "has been closed."
                    ),
                    color=C["orange"],
                    timestamp=datetime.datetime.now(
                        datetime.timezone.utc
                    ),
                ),
                file=discord.File(
                    io.BytesIO(html),
                    filename=(
                        f"transcript-{channel.name}.html"
                    ),
                ),
            )

    except Exception:
        pass

    log_embed = discord.Embed(
        title="🔒  Ticket Closed",
        color=C["danger"],
        timestamp=datetime.datetime.now(
            datetime.timezone.utc
        ),
    )

    log_embed.add_field(
        name="Channel",
        value=channel.name,
    )

    log_embed.add_field(
        name="Closed By",
        value=str(
            closed_by
        ),
    )

    log_embed.add_field(
        name="Opened By",
        value=info.get(
            "opener_name",
            "?",
        ),
    )

    log_embed.set_footer(
        text=footer()
    )

    await send_log(
        guild,
        log_embed,
    )

    data[
        "tickets"
    ].pop(
        str(channel.id),
        None,
    )

    _ex_sessions.pop(
        channel.id,
        None,
    )

    save_data(
        data
    )

    try:

        await channel.delete(
            reason=(
                f"Ticket closed by {closed_by}"
            )
        )

    except discord.NotFound:
        pass

    except discord.Forbidden:
        pass


# ============================================================================
# COMMANDS
# ============================================================================

@commands.command(
    name="ticket"
)
@commands.has_permissions(
    administrator=True
)
async def ticket_panel_cmd(
    ctx,
):

    embed = discord.Embed(
        title=(
            "✦ ─────  ✧  𝗦𝗨𝗣𝗣𝗢𝗥𝗧  &  "
            "𝗦𝗘𝗥𝗩𝗜𝗖𝗘 𝗧𝗜𝗖𝗞𝗘𝗧𝗦  ✧  ───── ✦"
        ),
        description=(
            "**Welcome!** Need help, want to buy, "
            "exchange currency, or claim a reward?\n"
            "Pick a category from the **dropdown menu** below — "
            "a private channel will be created instantly, "
            "visible only to **you & our staff team**.\n\n"
            "╭─────────────  📂  𝗖𝗮𝘁𝗲𝗴𝗼𝗿𝗶𝗲𝘀  𝗔𝘃𝗮𝗶𝗹𝗮𝗯𝗹𝗲  ─────────────╮\n"
            "│ 🛒  **Purchase**             ›  Buy a product from our shop\n"
            "│ 🛠️  **Support**              ›  Help with an existing order\n"
            "│ 🚨  **Report**               ›  Report a user or an issue\n"
            "│ 🤝  **Partnership**          ›  Collab / partnership enquiry\n"
            "│ 💱  **Exchange Currency**    ›  Swap / convert currencies\n"
            "│ 🎁  **ID Claim Reward**      ›  Claim your prizes & rewards\n"
            "╰────────────────────────────────────────────────────────────╯\n\n"
            "⚡ **Fast Response**   •   🔒 **Private & Secure**   •   ⭐ **Trusted Staff**\n\n"
            "> ✨ *Select your category from the dropdown below to open a ticket* ✨"
        ),
        color=C["brand"],
        timestamp=datetime.datetime.now(
            datetime.timezone.utc
        ),
    )

    if ctx.guild.icon:

        embed.set_thumbnail(
            url=ctx.guild.icon.url
        )

        embed.set_author(
            name=(
                f"{ctx.guild.name}  ·  "
                "Official Ticket Panel"
            ),
            icon_url=ctx.guild.icon.url,
        )

    embed.set_footer(
        text=footer(
            "⚠️ One active ticket per user · Misuse may lead to a ban"
        )
    )

    embed.set_image(
        url="attachment://blood_oath.gif"
    )

    try:

        gif = discord.File(
            BANNER_GIF,
            filename="blood_oath.gif",
        )

        await ctx.send(
            embed=embed,
            view=TicketOpenView(),
            file=gif,
        )

    except (
        FileNotFoundError,
        OSError,
    ):

        embed.remove_image()

        await ctx.send(
            embed=embed,
            view=TicketOpenView(),
        )

    try:
        await ctx.message.delete()
    except (
        discord.Forbidden,
        discord.HTTPException,
    ):
        pass


@commands.command(
    name="close"
)
async def close_cmd(
    ctx,
):

    if str(
        ctx.channel.id
    ) not in load_data().get(
        "tickets",
        {},
    ):

        await ctx.send(
            embed=discord.Embed(
                description=(
                    "❌ Not a ticket channel."
                ),
                color=C["danger"],
            )
        )

        return

    info = load_data().get(
        "tickets",
        {}
    ).get(
        str(
            ctx.channel.id
        )
    )

    if (
        info
        and ctx.author.id
        != info.get(
            "opener_id"
        )
        and not is_staff(
            ctx.author
        )
    ):

        await ctx.send(
            embed=discord.Embed(
                description=(
                    "❌ Only the ticket opener or staff "
                    "can close this ticket."
                ),
                color=C["danger"],
            )
        )

        return

    await ctx.send(
        embed=discord.Embed(
            description=(
                "🔒 Closing in **5 seconds** …"
            ),
            color=C["danger"],
        )
    )

    await asyncio.sleep(
        5
    )

    await close_ticket(
        ctx.channel,
        ctx.author,
        ctx.guild,
    )


@commands.command(
    name="adduser"
)
@staff_check()
async def adduser_cmd(
    ctx,
    member: discord.Member,
):

    if str(
        ctx.channel.id
    ) not in load_data().get(
        "tickets",
        {},
    ):

        await ctx.send(
            embed=discord.Embed(
                description=(
                    "❌ Not a ticket channel."
                ),
                color=C["danger"],
            )
        )

        return

    await ctx.channel.set_permissions(
        member,
        view_channel=True,
        send_messages=True,
        read_message_history=True,
    )

    await ctx.send(
        embed=discord.Embed(
            description=(
                f"✅ {member.mention} added."
            ),
            color=C["success"],
        )
    )


@commands.command(
    name="removeuser"
)
@staff_check()
async def removeuser_cmd(
    ctx,
    member: discord.Member,
):

    if str(
        ctx.channel.id
    ) not in load_data().get(
        "tickets",
        {},
    ):

        await ctx.send(
            embed=discord.Embed(
                description=(
                    "❌ Not a ticket channel."
                ),
                color=C["danger"],
            )
        )

        return

    await ctx.channel.set_permissions(
        member,
        overwrite=None,
    )

    await ctx.send(
        embed=discord.Embed(
            description=(
                f"✅ {member.mention} removed."
            ),
            color=C["success"],
        )
    )


@commands.command(
    name="transcript"
)
@staff_check()
async def transcript_cmd(
    ctx,
):

    info = load_data().get(
        "tickets",
        {}
    ).get(
        str(
            ctx.channel.id
        )
    )

    if not info:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    "❌ Not a ticket channel."
                ),
                color=C["danger"],
            )
        )

        return

    opener = ctx.guild.get_member(
        info.get(
            "opener_id"
        )
    )

    html = await build_transcript(
        ctx.channel,
        opener or ctx.author,
    )

    await ctx.send(
        "📋 Transcript:",
        file=discord.File(
            io.BytesIO(html),
            f"transcript-{ctx.channel.name}.html",
        ),
    )


@commands.command(
    name="renameticket"
)
@staff_check()
async def renameticket_cmd(
    ctx,
    *,
    name: str,
):

    info = load_data().get(
        "tickets",
        {}
    ).get(
        str(
            ctx.channel.id
        )
    )

    if not info:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    "❌ Not a ticket channel."
                ),
                color=C["danger"],
            )
        )

        return

    safe_name = re.sub(
        r"[^a-zA-Z0-9_-]",
        "-",
        name.lower(),
    ).strip("-")

    if not safe_name:

        await ctx.send(
            "❌ Invalid ticket name.",
        )

        return

    safe_name = safe_name[:90]

    try:

        await ctx.channel.edit(
            name=safe_name,
            reason=(
                f"Ticket renamed by {ctx.author}"
            ),
        )

        await ctx.send(
            embed=discord.Embed(
                description=(
                    f"✅ Ticket renamed to "
                    f"`{safe_name}`."
                ),
                color=C["success"],
            )
        )

    except discord.Forbidden:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    "❌ I don't have permission to rename this channel."
                ),
                color=C["danger"],
            )
        )


# ============================================================================
# EXCHANGE COMMANDS
# ============================================================================

@commands.command(
    name="rates",
    aliases=[
        "exchangerates",
        "exrates",
    ],
)
async def rates_cmd(
    ctx,
):

    await ctx.send(
        embed=_ex_rate_embed(),
        view=ExchangeRatesView(),
    )


@commands.command(
    name="setrate",
    aliases=[
        "addrate",
        "editrate",
    ],
)
@commands.has_permissions(
    administrator=True
)
async def setrate_cmd(
    ctx,
    *,
    args: str = None,
):

    if not args:

        await ctx.send(
            embed=discord.Embed(
                title="💱  Set Exchange Rate — Usage",
                description=(
                    f"`{P}setrate 'CURRENCY1' TO 'CURRENCY2' 'Amount'`\n\n"
                    f"Example:\n"
                    f"`{P}setrate 'INR' TO 'CRYPTO' '103'`\n"
                    f"`{P}setrate 'CRYPTO' TO 'INR' '100'`"
                ),
                color=C["brand"],
            )
        )

        return

    cleaned = args.strip()

    parts = re.findall(
        r"""['"]?([^'"\s]+)['"]?""",
        cleaned,
    )

    if len(parts) < 4:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    "❌ Invalid format.\n"
                    f"Use `{P}setrate 'INR' TO 'CRYPTO' '103'`"
                ),
                color=C["danger"],
            )
        )

        return

    cur1 = parts[0].upper()
    direction = parts[1].upper()
    cur2 = parts[2].upper()

    try:

        amount = float(
            parts[3]
        )

        if amount <= 0:
            raise ValueError

    except ValueError:

        await ctx.send(
            "❌ Rate must be a positive number."
        )

        return

    if direction != "TO":

        await ctx.send(
            "❌ Expected `TO` between currencies."
        )

        return

    rates = load_exchange_rates()

    target = rates.setdefault(
        cur1,
        {},
    )

    if not isinstance(
        target,
        dict,
    ):
        target = {}
        rates[
            cur1
        ] = target

    if cur2 == "CRYPTO":

        target[
            "buy"
        ] = amount

    else:

        target[
            "sell"
        ] = amount

    target[
        "to"
    ] = cur2

    save_exchange_rates(
        rates
    )

    result_line = (
        f"{cur1} TO {cur2}: {amount}/$"
    )

    embed = discord.Embed(
        title="✅  Exchange Rate Set",
        description=(
            f"**{result_line}**\n\n"
            "Rate saved successfully."
        ),
        color=C["success"],
    )

    embed.set_footer(
        text=footer(
            f"Set by {ctx.author}"
        )
    )

    await ctx.send(
        embed=embed
    )


@commands.command(
    name="delrate",
    aliases=[
        "removerate",
        "rmrate",
    ],
)
@commands.has_permissions(
    administrator=True
)
async def delrate_cmd(
    ctx,
    currency: str = None,
):

    if not currency:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    f"Usage: `{P}delrate <CURRENCY>`"
                ),
                color=C["brand"],
            )
        )

        return

    currency = currency.strip().upper()

    rates = load_exchange_rates()

    if currency not in rates:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    f"❌ No rate found for **{currency}**."
                ),
                color=C["danger"],
            )
        )

        return

    del rates[
        currency
    ]

    save_exchange_rates(
        rates
    )

    await ctx.send(
        embed=discord.Embed(
            description=(
                f"✅ Rates for **{currency}** removed."
            ),
            color=C["success"],
        )
    )


@commands.command(
    name="done"
)
@staff_check()
async def done_cmd(
    ctx,
):

    data = load_data()

    tid = str(
        ctx.channel.id
    )

    info = data.get(
        "tickets",
        {},
    ).get(
        tid
    )

    if (
        not info
        or info.get(
            "type"
        ) != "exchange"
    ):

        await ctx.send(
            embed=discord.Embed(
                description=(
                    "❌ This command can only be used "
                    "inside an **exchange ticket**."
                ),
                color=C["danger"],
            )
        )

        return

    claimed_by = (
        info.get(
            "claimed_by"
        )
        or "@"
        + str(
            ctx.author
        )
    )

    data[
        "tickets"
    ][tid][
        "claimed_by"
    ] = claimed_by

    save_data(
        data
    )

    session = _ex_sessions.get(
        ctx.channel.id,
        {},
    )

    crypto = (
        info.get(
            "ex_crypto"
        )
        or session.get(
            "crypto",
            "?",
        )
    )

    currency = (
        info.get(
            "ex_currency"
        )
        or session.get(
            "currency",
            "INR",
        )
    )

    symbol = (
        info.get(
            "ex_symbol"
        )
        or session.get(
            "symbol",
            "₹",
        )
    )

    fiat_amount = (
        info.get(
            "ex_fiat_amt"
        )
        or session.get(
            "fiat_amount",
            0,
        )
    )

    usd_value = (
        info.get(
            "ex_usd_value"
        )
        or session.get(
            "usd_value",
            0,
        )
    )

    direction = (
        info.get(
            "ex_direction"
        )
        or session.get(
            "direction",
            "FIAT_TO_CRYPTO",
        )
    )

    upi_app = info.get(
        "ex_upi_app",
        "—",
    )

    if direction in (
        "FIAT_TO_CRYPTO",
        "INR_TO_CRYPTO",
        "INR TO CRYPTO",
    ):

        from_str = (
            f"{symbol}{fiat_amount:,.2f} "
            f"({currency})"
            if fiat_amount
            else "?"
        )

        to_str = (
            f"~${usd_value:.2f} worth of {crypto}"
            if usd_value
            else "?"
        )

        direction_label = (
            "Fiat → Crypto"
        )

    else:

        from_str = (
            f"~${usd_value:.2f} worth of {crypto}"
            if usd_value
            else "?"
        )

        to_str = (
            f"{symbol}{fiat_amount:,.2f} "
            f"({currency})"
            if fiat_amount
            else "?"
        )

        direction_label = (
            "Crypto → Fiat"
        )

    opener_id = info.get(
        "opener_id"
    )

    opener = (
        ctx.guild.get_member(
            opener_id
        )
        if opener_id
        else None
    )

    embed = discord.Embed(
        title="💸  Payment Confirmation",
        description=(
            f"{opener.mention if opener else 'Buyer'}, "
            "the exchanger has marked this deal as **complete**.\n\n"
            f"💱  **Direction:** {direction_label}\n"
            f"📱  **UPI / Pay App:** {upi_app}\n"
            f"📤  **Sent:** {from_str}\n"
            f"📥  **Received:** {to_str}\n\n"
            "Did you receive the payment as shown above?"
        ),
        color=C["gold"],
        timestamp=datetime.datetime.now(
            datetime.timezone.utc
        ),
    )

    embed.set_footer(
        text=footer(
            "Confirm below — ticket closes 30 s after your vouch"
        )
    )

    await ctx.send(
        content=(
            opener.mention
            if opener
            else ""
        ),
        embed=embed,
        view=ExchangeDoneConfirmView(),
    )

    try:
        await ctx.message.delete()
    except (
        discord.Forbidden,
        discord.HTTPException,
    ):
        pass


# ============================================================================
# EXCHANGE CONFIRM VIEW
# ============================================================================

class ExchangeDoneConfirmView(
    discord.ui.View
):

    def __init__(self):

        super().__init__(
            timeout=None
        )

    @discord.ui.button(
        label="✅  Yes — I Received the Payment",
        style=discord.ButtonStyle.success,
        custom_id="exdone:confirm",
    )
    async def confirm_btn(
        self,
        interaction,
        _,
    ):

        data = load_data()

        tid = str(
            interaction.channel.id
        )

        info = data.get(
            "tickets",
            {},
        ).get(
            tid,
            {},
        )

        opener_id = info.get(
            "opener_id"
        )

        if (
            opener_id
            and interaction.user.id
            != opener_id
        ):

            await interaction.response.send_message(
                embed=discord.Embed(
                    description=(
                        "❌ Only the ticket buyer "
                        "can confirm receipt."
                    ),
                    color=C["danger"],
                ),
                ephemeral=True,
            )

            return

        session = _ex_sessions.get(
            interaction.channel.id,
            {},
        )

        crypto = (
            info.get(
                "ex_crypto"
            )
            or session.get(
                "crypto",
                "?",
            )
        )

        currency = (
            info.get(
                "ex_currency"
            )
            or session.get(
                "currency",
                "INR",
            )
        )

        symbol = (
            info.get(
                "ex_symbol"
            )
            or session.get(
                "symbol",
                "₹",
            )
        )

        fiat_amount = (
            info.get(
                "ex_fiat_amt"
            )
            or session.get(
                "fiat_amount",
                0,
            )
        )

        usd_value = (
            info.get(
                "ex_usd_value"
            )
            or session.get(
                "usd_value",
                0,
            )
        )

        claimed_by = (
            info.get(
                "claimed_by"
            )
            or "@"
            + str(
                interaction.user
            )
        )

        direction = (
            info.get(
                "ex_direction"
            )
            or session.get(
                "direction",
                "FIAT_TO_CRYPTO",
            )
        )

        if direction == "FIAT_TO_CRYPTO":

            from_text = (
                f"{symbol}{fiat_amount:,.2f} "
                f"{currency}"
            )

            to_text = (
                f"~${usd_value:.2f} "
                f"{crypto}"
            )

        else:

            from_text = (
                f"~${usd_value:.2f} "
                f"{crypto}"
            )

            to_text = (
                f"{symbol}{fiat_amount:,.2f} "
                f"{currency}"
            )

        vouch_format = (
            f"+rep {claimed_by} "
            f"LEGIT EXCHANGED "
            f"{from_text} TO {to_text} "
            f"[{direction.replace('_', ' ')}] "
            f"{{LEGIT AND INSTANT}} || TYSM"
        )

        await interaction.response.send_message(
            embed=discord.Embed(
                title="⭐  Vouch",
                description=(
                    "Thank you for confirming!\n\n"
                    "Please post the following vouch:\n\n"
                    f"```text\n{vouch_format}\n```"
                ),
                color=C["success"],
            ),
            ephemeral=True,
        )

        data.setdefault(
            "exchange_confirmations",
            {},
        )[tid] = {
            "user_id": interaction.user.id,
            "confirmed_at": datetime.datetime.now(
                datetime.timezone.utc
            ).isoformat(),
            "vouch_format": vouch_format,
        }

        save_data(
            data
        )

    @discord.ui.button(
        label="❌  No — I Did Not Receive It",
        style=discord.ButtonStyle.danger,
        custom_id="exdone:reject",
    )
    async def reject_btn(
        self,
        interaction,
        _,
    ):

        data = load_data()

        info = data.get(
            "tickets",
            {},
        ).get(
            str(
                interaction.channel.id
            ),
            {},
        )

        opener_id = info.get(
            "opener_id"
        )

        if (
            opener_id
            and interaction.user.id
            != opener_id
        ):

            await interaction.response.send_message(
                "❌ Only the buyer can respond.",
                ephemeral=True,
            )

            return

        await interaction.response.send_message(
            embed=discord.Embed(
                title="⚠️  Payment Issue Reported",
                description=(
                    "Your response has been flagged for staff. "
                    "Please wait while an exchanger reviews the issue."
                ),
                color=C["warn"],
            )
        )

        await send_log(
            interaction.guild,
            discord.Embed(
                title="⚠️  Exchange Payment Dispute",
                description=(
                    f"Buyer {interaction.user.mention} "
                    "reported that they did not receive the payment."
                ),
                color=C["danger"],
                timestamp=datetime.datetime.now(
                    datetime.timezone.utc
                ),
            ),
        )


# ============================================================================
# TICKETS COG
# ============================================================================

class Tickets(
    commands.Cog
):

    def __init__(
        self,
        bot: commands.Bot,
    ):

        self.bot = bot


# ============================================================================
# SETUP
# ============================================================================

async def setup(
    bot: commands.Bot,
):

    await bot.add_cog(
        Tickets(bot)
    )

    register_module_commands(
        bot,
        globals(),
    )