import discord
from discord.ext import commands
import datetime
import io
import asyncio
import sqlite3
import json
import re
import aiohttp
from config import (
    PREFIX, TRANSCRIPT_CH_ID, STAFF_ROLE_ID, EXCHANGER_ROLE_ID,
    TICKET_CATEGORY, LOG_CH_ID, TICKET_TYPES, TICKET_WELCOME, BANNER_GIF, P,
)
from core.database import (
    load_data, save_data, load_exchange_rates, save_exchange_rates,
    _accounts, _find_account, _set_account, _remove_account, _ltc_usd_price,
    _pending_vouches, C,
)
from core.bot import close_ticket, build_transcript, send_log, try_dm, footer
from utils.cog_shared import staff_check, mod_embed, register_module_commands

class AddUserModal(discord.ui.Modal, title="Add Member to Ticket"):
    uid = discord.ui.TextInput(label="User ID", placeholder="Right-click a user → Copy ID")

    def __init__(self, ch: discord.TextChannel):
        super().__init__()
        self.ch = ch

    async def on_submit(self, i: discord.Interaction):
        raw = self.uid.value.strip().replace("<@", "").replace("!", "").replace(">", "")
        try:
            m = i.guild.get_member(int(raw)) or await i.guild.fetch_member(int(raw))
            await self.ch.set_permissions(
                m, view_channel=True, send_messages=True, read_message_history=True)
            await i.response.send_message(embed=discord.Embed(
                description=f"✅  {m.mention} has been added to this ticket.", color=C["success"]))
        except Exception:
            await i.response.send_message(embed=discord.Embed(
                description="❌  Could not find that user.", color=C["danger"]), ephemeral=True)


class ReminderModal(discord.ui.Modal, title="Send Deal Reminder"):
    note = discord.ui.TextInput(
        label="Custom Note (optional)",
        placeholder="e.g. Please confirm your payment method to proceed.",
        required=False,
        style=discord.TextStyle.paragraph,
        max_length=500,
    )

    def __init__(self, channel: discord.TextChannel, opener: discord.Member | None):
        super().__init__()
        self.channel = channel
        self.opener  = opener

    async def on_submit(self, i: discord.Interaction):
        custom = self.note.value.strip()

        # ── DM the opener ──────────────────────────────────────────────────
        dm_e = discord.Embed(
            title="🔔  Action Required  ·  Your Ticket Is Waiting",
            color=C["pink"],
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        dm_e.description = (
            f"Hey **{self.opener.display_name if self.opener else 'there'}**!\n\n"
            "You have an **open ticket** that is waiting for you to complete your deal.\n\n"
            + (f"📝 **Staff Note:**\n> {custom}\n\n" if custom else "")
            + f"Please return to the ticket channel to continue: **#{self.channel.name}**\n\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━\n"
            "*If you no longer need this ticket, you may close it with the 🔒 button.*"
        )
        dm_e.set_footer(text=footer("Deal Reminder"))

        dm_sent = False
        if self.opener:
            dm_sent = await try_dm(self.opener, embed=dm_e)

        # ── ping in channel ─────────────────────────────────────────────────
        ping_e = discord.Embed(
            title="🔔  Deal Reminder Sent",
            color=C["pink"],
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        ping_e.description = (
            f"{self.opener.mention if self.opener else 'Unknown user'}, **please complete your deal!**\n\n"
            + (f"📝 **Note:** {custom}\n\n" if custom else "")
            + f"A DM reminder has also been sent. {'✅' if dm_sent else '❌ (DMs closed)'}"
        )
        ping_e.set_footer(text=footer(f"Sent by {i.user.display_name}"))

        await self.channel.send(
            content=self.opener.mention if self.opener else "",
            embed=ping_e,
        )
        await i.response.send_message(
            embed=discord.Embed(description="✅  Reminder sent.", color=C["success"]),
            ephemeral=True,
        )

        # log
        log_e = discord.Embed(title="🔔  Reminder Sent", color=C["pink"],
                              timestamp=datetime.datetime.now(datetime.timezone.utc))
        log_e.add_field(name="Ticket",   value=f"#{self.channel.name}")
        log_e.add_field(name="To",       value=str(self.opener) if self.opener else "?")
        log_e.add_field(name="By",       value=str(i.user))
        log_e.add_field(name="DM Sent",  value="✅" if dm_sent else "❌")
        log_e.add_field(name="Note",     value=custom or "—", inline=False)
        log_e.set_footer(text=footer())
        await send_log(i.guild, log_e)


class TicketControlView(discord.ui.View):
    """Persistent view pinned in every ticket channel."""

    def __init__(self):
        super().__init__(timeout=None)

    # ── row 0 ──────────────────────────────────────────────────────────────
    @discord.ui.button(label="Close Ticket", emoji="🔒",
                       style=discord.ButtonStyle.danger,    custom_id="t:close", row=0)
    async def close_btn(self, i: discord.Interaction, _):
        await i.response.send_message(embed=discord.Embed(
            description="🔒  Closing in **5 seconds** …", color=C["danger"]))
        await asyncio.sleep(5)
        await close_ticket(i.channel, i.user, i.guild)

    @discord.ui.button(label="Transcript",   emoji="📋",
                       style=discord.ButtonStyle.secondary, custom_id="t:tr",    row=0)
    async def tr_btn(self, i: discord.Interaction, _):
        await i.response.defer(ephemeral=True)
        info   = load_data().get("tickets", {}).get(str(i.channel.id))
        opener = i.guild.get_member(info["opener_id"]) if info else i.user
        html   = await build_transcript(i.channel, opener or i.user)
        await i.followup.send(
            "📋  Transcript ready:",
            file=discord.File(io.BytesIO(html), f"transcript-{i.channel.name}.html"),
            ephemeral=True,
        )

    @discord.ui.button(label="Add User",     emoji="➕",
                       style=discord.ButtonStyle.primary,   custom_id="t:add",   row=0)
    async def add_btn(self, i: discord.Interaction, _):
        role = i.guild.get_role(STAFF_ROLE_ID)
        if role not in i.user.roles and not i.user.guild_permissions.administrator:
            await i.response.send_message(embed=discord.Embed(
                description="❌  Only staff can add users.", color=C["danger"]), ephemeral=True)
            return
        await i.response.send_modal(AddUserModal(i.channel))

    @discord.ui.button(label="Claim",        emoji="⚡",
                       style=discord.ButtonStyle.success,   custom_id="t:claim", row=0)
    async def claim_btn(self, i: discord.Interaction, _):
        role = i.guild.get_role(STAFF_ROLE_ID)
        if role not in i.user.roles and not i.user.guild_permissions.administrator:
            await i.response.send_message(embed=discord.Embed(
                description="❌  Staff only.", color=C["danger"]), ephemeral=True)
            return
        data = load_data()
        tid  = str(i.channel.id)
        if tid in data.get("tickets", {}):
            data["tickets"][tid]["claimed_by"] = "@" + str(i.user)
            save_data(data)
        await i.response.send_message(embed=discord.Embed(
            description=f"⚡  Ticket claimed by {i.user.mention}.", color=C["success"]))

    # ── row 1 ──────────────────────────────────────────────────────────────
    @discord.ui.button(label="Send Reminder", emoji="🔔",
                       style=discord.ButtonStyle.secondary, custom_id="t:remind", row=1)
    async def remind_btn(self, i: discord.Interaction, _):
        role = i.guild.get_role(STAFF_ROLE_ID)
        if role not in i.user.roles and not i.user.guild_permissions.administrator:
            await i.response.send_message(embed=discord.Embed(
                description="❌  Only staff can send reminders.", color=C["danger"]), ephemeral=True)
            return
        data   = load_data()
        info   = data.get("tickets", {}).get(str(i.channel.id))
        opener = i.guild.get_member(info["opener_id"]) if info else None
        await i.response.send_modal(ReminderModal(i.channel, opener))


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  EXCHANGE SYSTEM — pre-ticket wizard, rate display, post-ticket flow
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

# Post-ticket session state keyed by channel ID
_ex_sessions: dict = {}

# Pre-ticket wizard sessions keyed by user ID
_ex_presessions: dict = {}

EXCHANGE_CRYPTO_EMOJI = {"LTC": "🪙", "SOL": "◎", "USDT": "💵", "BTC": "₿"}

# Known fiat currencies and their display info
EXCHANGE_FIAT_INFO = {
    "INR": {"symbol": "₹",  "label": "₹ INR",  "name": "INR EXCHANGES"},
    "NPR": {"symbol": "Rs", "label": "Rs NPR", "name": "NPR EXCHANGES"},
    "BDT": {"symbol": "৳", "label": "৳ BDT", "name": "BDT EXCHANGES"},
    "PKR": {"symbol": "Rs", "label": "Rs PKR", "name": "PKR EXCHANGES"},
}


def _ex_rate_embed() -> discord.Embed:
    rates = load_exchange_rates()
    if not rates:
        body = (
            "No rates set yet.\n"
            "Admin: `,setrate 'CURRENCY' TO 'CRYPTO' 'Amount'`\n"
            "Example: `,setrate 'INR' TO 'CRYPTO' '103'`"
        )
    else:
        sections = []
        for cur, info in EXCHANGE_FIAT_INFO.items():
            if cur not in rates:
                continue
            r    = rates[cur]
            buy  = r.get("buy",  "?")
            sell = r.get("sell", "?")
            sym  = info["symbol"]
            nm   = info["name"]
            sections.append(
                f"**{sym} {nm}**\n"
                f"{cur} TO CRYPTO: {sym}{buy}/$\n"
                f"CRYPTO TO {cur}: {sym}{sell}/$"
            )
        for cur, r in rates.items():
            if cur in EXCHANGE_FIAT_INFO:
                continue
            buy  = r.get("buy",  "?") if isinstance(r, dict) else r
            sell = r.get("sell", "?") if isinstance(r, dict) else r
            sections.append(
                f"**{cur} EXCHANGES**\n"
                f"{cur} TO CRYPTO: {buy}/$\n"
                f"CRYPTO TO {cur}: {sell}/$"
            )
        body = "\n\n".join(sections) if sections else "No rates set yet."
    e = discord.Embed(
        title="💱  Exchange Rates",
        description=body,
        color=C["teal"],
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    e.set_footer(text=footer("Rates per $1 USD · set by staff  ·  Press 🔄 to refresh"))
    return e


# ── Exchange Rates display view ────────────────────────────────────────────

class ExchangeRatesView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=120)

    @discord.ui.button(label="🔄  Refresh Rates", style=discord.ButtonStyle.secondary)
    async def refresh_btn(self, i: discord.Interaction, _: discord.ui.Button):
        await i.response.edit_message(embed=_ex_rate_embed(), view=self)


# ── Wizard Step 1: TOS (ephemeral, before ticket is created) ──────────────

class ExchangeWizardTOSView(discord.ui.View):
    def __init__(self, user_id: int):
        super().__init__(timeout=300)
        self._uid = user_id

    @discord.ui.button(label="✅  I Agree — Continue", style=discord.ButtonStyle.success, row=0)
    async def agree_btn(self, i: discord.Interaction, _: discord.ui.Button):
        if i.user.id != self._uid:
            await i.response.send_message("❌  Not your wizard.", ephemeral=True)
            return
        _ex_presessions[self._uid] = {"guild_id": i.guild.id, "input": ""}
        e = discord.Embed(
            title="💱  Step 1 of 5 — Exchange Direction",
            description=(
                "Which direction would you like to exchange?\n\n"
                "💸  **Fiat → Crypto** — send fiat (INR / NPR / BDT / PKR), receive crypto\n"
                "🔄  **Crypto → Fiat** — send crypto, receive fiat"
            ),
            color=C["teal"],
        )
        e.set_footer(text=footer("Step 1 / 5"))
        await i.response.edit_message(embed=e, view=ExchangeWizardDirectionView(self._uid))

    @discord.ui.button(label="✖️  Cancel", style=discord.ButtonStyle.danger, row=0)
    async def cancel_btn(self, i: discord.Interaction, _: discord.ui.Button):
        _ex_presessions.pop(i.user.id, None)
        await i.response.edit_message(embed=discord.Embed(
            description="✖️  Cancelled.", color=C["warn"]), view=None)


# ── Wizard Step 2: Direction ──────────────────────────────────────────────

class ExchangeWizardDirectionView(discord.ui.View):
    def __init__(self, user_id: int):
        super().__init__(timeout=300)
        self._uid = user_id

    async def _pick(self, i: discord.Interaction, direction: str):
        if i.user.id != self._uid:
            await i.response.send_message("❌  Not your wizard.", ephemeral=True)
            return
        _ex_presessions.setdefault(self._uid, {})["direction"] = direction
        rates  = load_exchange_rates()
        avail  = []
        for cur, info in EXCHANGE_FIAT_INFO.items():
            if cur not in rates:
                continue
            r   = rates[cur]
            sym = info["symbol"]
            rv  = r.get("buy") if direction == "FIAT_TO_CRYPTO" else r.get("sell")
            avail.append(f"  • **{cur}** — {sym}{rv}/$")
        e = discord.Embed(
            title="💱  Step 2 of 5 — Fiat Currency",
            description="Which currency are you exchanging?",
            color=C["teal"],
        )
        if avail:
            key = "To Crypto rate" if direction == "FIAT_TO_CRYPTO" else "To Fiat rate"
            e.add_field(name=f"Available ({key})", value="\n".join(avail), inline=False)
        e.set_footer(text=footer("Step 2 / 5"))
        await i.response.edit_message(embed=e, view=ExchangeWizardCurrencyView(self._uid, direction))

    @discord.ui.button(label="💸  Fiat → Crypto", style=discord.ButtonStyle.primary, row=0)
    async def fiat_to_crypto(self, i, _): await self._pick(i, "FIAT_TO_CRYPTO")

    @discord.ui.button(label="🔄  Crypto → Fiat", style=discord.ButtonStyle.success, row=0)
    async def crypto_to_fiat(self, i, _): await self._pick(i, "CRYPTO_TO_FIAT")

    @discord.ui.button(label="✖️  Cancel", style=discord.ButtonStyle.danger, row=0)
    async def cancel_btn(self, i, _):
        _ex_presessions.pop(i.user.id, None)
        await i.response.edit_message(embed=discord.Embed(
            description="✖️  Cancelled.", color=C["warn"]), view=None)


# ── Wizard Step 3: Fiat currency ──────────────────────────────────────────

class ExchangeWizardCurrencyView(discord.ui.View):
    def __init__(self, user_id: int, direction: str):
        super().__init__(timeout=300)
        self._uid = user_id
        self._dir = direction

    async def _pick(self, i: discord.Interaction, cur: str):
        if i.user.id != self._uid:
            await i.response.send_message("❌  Not your wizard.", ephemeral=True)
            return
        rates = load_exchange_rates()
        if cur not in rates:
            await i.response.send_message(ephemeral=True, embed=discord.Embed(
                description=(
                    f"❌  No rate set for **{cur}** yet.\n"
                    f"Ask an admin to run:\n"
                    f"  `,setrate '{cur}' TO 'CRYPTO' '<rate>'`  or\n"
                    f"  `,setrate 'CRYPTO' TO '{cur}' '<rate>'`"
                ),
                color=C["danger"]))
            return
        r        = rates[cur]
        sym      = EXCHANGE_FIAT_INFO.get(cur, {}).get("symbol", cur)
        rate_val = r.get("buy") if self._dir == "FIAT_TO_CRYPTO" else r.get("sell")
        _ex_presessions.setdefault(self._uid, {}).update({
            "currency":  cur,
            "symbol":    sym,
            "rate_used": rate_val,
            "buy_rate":  r.get("buy"),
            "sell_rate": r.get("sell"),
        })
        e = discord.Embed(
            title="💱  Step 3 of 5 — UPI / Payment App",
            description=(
                "Which UPI or payment app will be used for the **fiat transfer**?\n\n"
                "*(This tells staff how to send or receive the fiat payment)*"
            ),
            color=C["teal"],
        )
        e.set_footer(text=footer("Step 3 / 5"))
        await i.response.edit_message(embed=e, view=ExchangeWizardUPIView(self._uid, self._dir))

    @discord.ui.button(label="₹ INR",  style=discord.ButtonStyle.secondary, row=0)
    async def inr(self, i, _): await self._pick(i, "INR")
    @discord.ui.button(label="Rs NPR", style=discord.ButtonStyle.secondary, row=0)
    async def npr(self, i, _): await self._pick(i, "NPR")
    @discord.ui.button(label="৳ BDT", style=discord.ButtonStyle.secondary, row=0)
    async def bdt(self, i, _): await self._pick(i, "BDT")
    @discord.ui.button(label="Rs PKR", style=discord.ButtonStyle.secondary, row=0)
    async def pkr(self, i, _): await self._pick(i, "PKR")

    @discord.ui.button(label="✖️  Cancel", style=discord.ButtonStyle.danger, row=1)
    async def cancel_btn(self, i, _):
        _ex_presessions.pop(i.user.id, None)
        await i.response.edit_message(embed=discord.Embed(
            description="✖️  Cancelled.", color=C["warn"]), view=None)


# ── Wizard Step 4: UPI / payment app ─────────────────────────────────────

class ExchangeWizardUPIView(discord.ui.View):
    def __init__(self, user_id: int, direction: str):
        super().__init__(timeout=300)
        self._uid = user_id
        self._dir = direction

    async def _pick(self, i: discord.Interaction, app: str):
        if i.user.id != self._uid:
            await i.response.send_message("❌  Not your wizard.", ephemeral=True)
            return
        _ex_presessions.setdefault(self._uid, {})["upi_app"] = app
        e = discord.Embed(
            title="💱  Step 4 of 5 — Cryptocurrency",
            description=(
                "Which cryptocurrency would you like to exchange?\n\n"
                "🪙 **LTC** · ◎ **SOL** · 💵 **USDT** · ₿ **BTC**"
            ),
            color=C["teal"],
        )
        e.set_footer(text=footer("Step 4 / 5"))
        await i.response.edit_message(embed=e, view=ExchangeWizardCryptoView(self._uid, self._dir))

    @discord.ui.button(label="📱  PhonePe",       style=discord.ButtonStyle.secondary, row=0)
    async def phonepay(self, i, _): await self._pick(i, "PhonePe")
    @discord.ui.button(label="🅖  Google Pay",    style=discord.ButtonStyle.secondary, row=0)
    async def gpay(self, i, _):     await self._pick(i, "Google Pay")
    @discord.ui.button(label="📲  Paytm",         style=discord.ButtonStyle.secondary, row=0)
    async def paytm(self, i, _):    await self._pick(i, "Paytm")
    @discord.ui.button(label="🏦  Bank Transfer", style=discord.ButtonStyle.secondary, row=1)
    async def bank(self, i, _):     await self._pick(i, "Bank Transfer")
    @discord.ui.button(label="🔗  Other",          style=discord.ButtonStyle.secondary, row=1)
    async def other(self, i, _):    await self._pick(i, "Other")

    @discord.ui.button(label="✖️  Cancel", style=discord.ButtonStyle.danger, row=1)
    async def cancel_btn(self, i, _):
        _ex_presessions.pop(i.user.id, None)
        await i.response.edit_message(embed=discord.Embed(
            description="✖️  Cancelled.", color=C["warn"]), view=None)


# ── Wizard Step 5a: Crypto picker ─────────────────────────────────────────

class ExchangeWizardCryptoView(discord.ui.View):
    def __init__(self, user_id: int, direction: str):
        super().__init__(timeout=300)
        self._uid = user_id
        self._dir = direction

    async def _pick(self, i: discord.Interaction, coin: str):
        if i.user.id != self._uid:
            await i.response.send_message("❌  Not your wizard.", ephemeral=True)
            return
        sess     = _ex_presessions.setdefault(self._uid, {})
        sess["crypto"] = coin
        sess["input"]  = ""
        cur     = sess.get("currency", "INR")
        sym     = sess.get("symbol", "₹")
        rate    = sess.get("rate_used", 0)
        emoji   = EXCHANGE_CRYPTO_EMOJI.get(coin, "🪙")
        dir_lbl = "Fiat → Crypto" if self._dir == "FIAT_TO_CRYPTO" else "Crypto → Fiat"
        if self._dir == "FIAT_TO_CRYPTO":
            prompt  = f"Enter the **{cur} amount** you want to convert to {coin}"
            ex_hint = f"e.g. `5000` → {sym}5,000 → ~${5000/rate:.2f} of {coin}" if rate else ""
        else:
            prompt  = f"Enter the **{cur} amount** you want to receive"
            ex_hint = f"e.g. `5000` → {sym}5,000 → send ~${5000/rate:.2f} of {coin}" if rate else ""
        e = discord.Embed(
            title=f"💱  Step 5 of 5 — Enter Amount  ·  {dir_lbl}",
            description=f"{prompt}\n\n{emoji}  Rate: **{sym}{rate}/$**\n{ex_hint}",
            color=C["teal"],
        )
        e.add_field(name=f"{'You Send' if self._dir=='FIAT_TO_CRYPTO' else 'You Receive'}", value=f"**`{sym}0`**", inline=True)
        e.add_field(name="≈ USD Value", value="**—**", inline=True)
        e.set_footer(text=footer("Step 5 / 5 — use the number buttons below"))
        await i.response.edit_message(embed=e, view=ExchangeWizardNumPad(self._uid, coin, self._dir))

    @discord.ui.button(label="🪙  LTC",  style=discord.ButtonStyle.secondary, row=0)
    async def ltc(self, i, _): await self._pick(i, "LTC")
    @discord.ui.button(label="◎  SOL",  style=discord.ButtonStyle.secondary, row=0)
    async def sol(self, i, _): await self._pick(i, "SOL")
    @discord.ui.button(label="💵  USDT", style=discord.ButtonStyle.secondary, row=0)
    async def usdt(self, i, _): await self._pick(i, "USDT")
    @discord.ui.button(label="₿  BTC",  style=discord.ButtonStyle.secondary, row=0)
    async def btc(self, i, _): await self._pick(i, "BTC")

    @discord.ui.button(label="✖️  Cancel", style=discord.ButtonStyle.danger, row=1)
    async def cancel_btn(self, i, _):
        _ex_presessions.pop(i.user.id, None)
        await i.response.edit_message(embed=discord.Embed(
            description="✖️  Cancelled.", color=C["warn"]), view=None)


# ── Wizard Step 5b: Amount numpad (ephemeral) ─────────────────────────────

class ExchangeWizardNumPad(discord.ui.View):
    """Ephemeral numpad — auto-calculates USD value from fiat amount entered."""

    def __init__(self, user_id: int, coin: str, direction: str):
        super().__init__(timeout=300)
        self._uid  = user_id
        self._coin = coin
        self._dir  = direction

    async def _push(self, i: discord.Interaction, char: str):
        if i.user.id != self._uid:
            await i.response.send_message("❌  Not your wizard.", ephemeral=True)
            return
        sess = _ex_presessions.setdefault(self._uid, {})
        cur  = sess.get("input", "")
        if char == "⌫":
            cur = cur[:-1]
        elif char == ".":
            if "." not in cur:
                cur = (cur or "0") + "."
        elif char == "0":
            cur = cur + "0" if cur not in ("", "0") else "0"
        else:
            cur = char if cur == "0" else cur + char
        cur = cur[:12]
        sess["input"] = cur
        display   = cur or "0"
        rate      = sess.get("rate_used", 0)
        sym       = sess.get("symbol", "₹")
        cur_fiat  = sess.get("currency", "INR")
        emoji     = EXCHANGE_CRYPTO_EMOJI.get(self._coin, "🪙")
        dir_lbl   = "Fiat → Crypto" if self._dir == "FIAT_TO_CRYPTO" else "Crypto → Fiat"
        try:
            val     = float(cur) if cur not in ("", ".") else 0.0
            usd_val = val / rate if rate else 0.0
            usd_str = f"~**${usd_val:,.2f}**" if val > 0 else "—"
        except ValueError:
            usd_str = "—"
        lbl = "You Send" if self._dir == "FIAT_TO_CRYPTO" else "You Receive"
        e = discord.Embed(
            title=f"💱  Enter Amount  ·  {dir_lbl}",
            description=f"{emoji}  Rate: **{sym}{rate}/$**",
            color=C["teal"],
        )
        e.add_field(name=lbl,          value=f"**`{sym}{display}`**", inline=True)
        e.add_field(name="≈ USD Value", value=usd_str,                inline=True)
        e.set_footer(text=footer("Press ✅ Confirm Amount when done"))
        await i.response.edit_message(embed=e, view=self)

    async def _confirm(self, i: discord.Interaction):
        if i.user.id != self._uid:
            await i.response.send_message("❌  Not your wizard.", ephemeral=True)
            return
        sess = _ex_presessions.get(self._uid, {})
        cur  = sess.get("input", "")
        try:
            val = float(cur)
            if val <= 0:
                raise ValueError
        except (ValueError, TypeError):
            await i.response.send_message(ephemeral=True, embed=discord.Embed(
                description="❌  Enter a valid amount greater than 0.", color=C["danger"]))
            return
        rate      = sess.get("rate_used", 0)
        sym       = sess.get("symbol", "₹")
        cur_fiat  = sess.get("currency", "INR")
        usd_val   = val / rate if rate else 0.0
        sess["fiat_amount"] = val
        sess["usd_value"]   = usd_val
        emoji    = EXCHANGE_CRYPTO_EMOJI.get(self._coin, "🪙")
        dir_lbl  = "Fiat → Crypto" if self._dir == "FIAT_TO_CRYPTO" else "Crypto → Fiat"
        if self._dir == "FIAT_TO_CRYPTO":
            you_send = f"{sym}{val:,.2f} ({cur_fiat})"
            you_get  = f"~${usd_val:,.2f} worth of {self._coin}"
        else:
            you_send = f"~${usd_val:,.2f} worth of {self._coin}"
            you_get  = f"{sym}{val:,.2f} ({cur_fiat})"
        e = discord.Embed(
            title="📋  Exchange Summary — Review & Confirm",
            description=(
                "Please review all your exchange details below.\n"
                "Once confirmed, your private ticket will be created."
            ),
            color=C["gold"],
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        e.add_field(name="💱  Direction",    value=dir_lbl,                         inline=True)
        e.add_field(name="🏦  Currency",     value=f"{cur_fiat} ({sym})",           inline=True)
        e.add_field(name="📱  UPI/Pay App",  value=sess.get("upi_app", "—"),        inline=True)
        e.add_field(name=f"{emoji}  Crypto", value=self._coin,                      inline=True)
        e.add_field(name="📤  You Send",     value=f"**{you_send}**",               inline=True)
        e.add_field(name="📥  You Receive",  value=f"**{you_get}**",                inline=True)
        e.add_field(name="📊  Rate Used",    value=f"{sym}{rate}/$ ({dir_lbl})",    inline=True)
        e.add_field(
            name="⚠️  Important",
            value="**Do NOT send any payment until staff claims the ticket and instructs you!**",
            inline=False,
        )
        e.set_footer(text=footer("✅ Confirm to open ticket · ✏️ Edit to change amount · ✖️ Cancel"))
        await i.response.edit_message(embed=e, view=ExchangeWizardSummaryView(self._uid, self._coin, self._dir))

    # Row 0
    @discord.ui.button(label="1", style=discord.ButtonStyle.secondary, row=0)
    async def d1(self, i, _): await self._push(i, "1")
    @discord.ui.button(label="2", style=discord.ButtonStyle.secondary, row=0)
    async def d2(self, i, _): await self._push(i, "2")
    @discord.ui.button(label="3", style=discord.ButtonStyle.secondary, row=0)
    async def d3(self, i, _): await self._push(i, "3")
    @discord.ui.button(label="⌫", style=discord.ButtonStyle.danger, row=0)
    async def bk(self, i, _): await self._push(i, "⌫")
    # Row 1
    @discord.ui.button(label="4", style=discord.ButtonStyle.secondary, row=1)
    async def d4(self, i, _): await self._push(i, "4")
    @discord.ui.button(label="5", style=discord.ButtonStyle.secondary, row=1)
    async def d5(self, i, _): await self._push(i, "5")
    @discord.ui.button(label="6", style=discord.ButtonStyle.secondary, row=1)
    async def d6(self, i, _): await self._push(i, "6")
    @discord.ui.button(label=".", style=discord.ButtonStyle.secondary, row=1)
    async def dot(self, i, _): await self._push(i, ".")
    # Row 2
    @discord.ui.button(label="7", style=discord.ButtonStyle.secondary, row=2)
    async def d7(self, i, _): await self._push(i, "7")
    @discord.ui.button(label="8", style=discord.ButtonStyle.secondary, row=2)
    async def d8(self, i, _): await self._push(i, "8")
    @discord.ui.button(label="9", style=discord.ButtonStyle.secondary, row=2)
    async def d9(self, i, _): await self._push(i, "9")
    @discord.ui.button(label="0", style=discord.ButtonStyle.secondary, row=2)
    async def d0(self, i, _): await self._push(i, "0")
    # Row 3
    @discord.ui.button(label="✅  Confirm Amount", style=discord.ButtonStyle.success, row=3)
    async def confirm_btn(self, i, _): await self._confirm(i)


# ── Wizard Final: Summary + ticket creation ───────────────────────────────

class ExchangeWizardSummaryView(discord.ui.View):
    def __init__(self, user_id: int, coin: str, direction: str):
        super().__init__(timeout=300)
        self._uid  = user_id
        self._coin = coin
        self._dir  = direction

    @discord.ui.button(label="✅  Confirm — Open Ticket", style=discord.ButtonStyle.success, row=0)
    async def confirm_btn(self, i: discord.Interaction, _: discord.ui.Button):
        if i.user.id != self._uid:
            await i.response.send_message("❌  Not your wizard.", ephemeral=True)
            return
        sess   = _ex_presessions.pop(self._uid, {})
        guild  = i.guild
        member = i.user
        ex_slug  = f"exchange-{member.name.lower().replace(' ', '-')}"
        existing = discord.utils.get(guild.text_channels, name=ex_slug)
        if existing:
            await i.response.edit_message(embed=discord.Embed(
                description=f"⚠️  You already have an open exchange ticket: {existing.mention}",
                color=C["warn"]), view=None)
            return
        cat_ex    = guild.get_channel(EXCHANGE_CATEGORY_ID)
        exchanger = guild.get_role(EXCHANGER_ROLE_ID)
        seller    = guild.get_role(STAFF_ROLE_ID)
        ow_ex  = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            member:             discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True),
            guild.me:           discord.PermissionOverwrite(
                view_channel=True, send_messages=True, manage_channels=True),
        }
        if exchanger:
            ow_ex[exchanger] = discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True)
        if seller:
            ow_ex[seller] = discord.PermissionOverwrite(view_channel=False)
        cur       = sess.get("currency",    "INR")
        sym       = sess.get("symbol",      "₹")
        upi_app   = sess.get("upi_app",     "—")
        fiat_amt  = sess.get("fiat_amount", 0)
        usd_val   = sess.get("usd_value",   0)
        rate_used = sess.get("rate_used",   0)
        dir_lbl   = "Fiat → Crypto" if self._dir == "FIAT_TO_CRYPTO" else "Crypto → Fiat"
        ch_ex = await guild.create_text_channel(
            ex_slug, category=cat_ex, overwrites=ow_ex,
            topic=f"💱 Exchange · {dir_lbl} · {cur}↔{self._coin} · {member} ({member.id})")
        data = load_data()
        data.setdefault("tickets", {})[str(ch_ex.id)] = {
            "opener_id":    member.id,
            "opener_name":  str(member),
            "opened_at":    datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "guild_id":     guild.id,
            "type":         "exchange",
            "ex_direction": self._dir,
            "ex_currency":  cur,
            "ex_symbol":    sym,
            "ex_upi_app":   upi_app,
            "ex_crypto":    self._coin,
            "ex_fiat_amt":  fiat_amt,
            "ex_usd_value": usd_val,
            "ex_rate_used": rate_used,
            "ex_buy_rate":  sess.get("buy_rate"),
            "ex_sell_rate": sess.get("sell_rate"),
            "ex_status":    "pending_claim",
        }
        save_data(data)
        _ex_sessions[ch_ex.id] = {
            "opener_id":   member.id,
            "crypto":      self._coin,
            "currency":    cur,
            "symbol":      sym,
            "direction":   self._dir,
            "fiat_amount": fiat_amt,
            "usd_value":   usd_val,
            "rate_used":   rate_used,
        }
        emoji = EXCHANGE_CRYPTO_EMOJI.get(self._coin, "🪙")
        if self._dir == "FIAT_TO_CRYPTO":
            you_send = f"{sym}{fiat_amt:,.2f} ({cur})"
            you_get  = f"~${usd_val:,.2f} worth of {self._coin}"
        else:
            you_send = f"~${usd_val:,.2f} worth of {self._coin}"
            you_get  = f"{sym}{fiat_amt:,.2f} ({cur})"
        ctrl_ex = discord.Embed(
            title=f"💱  Exchange Ticket  ·  {dir_lbl}",
            description=(
                f"Welcome, {member.mention}! 👋\n\n"
                "🔒 **Close** — close & archive\n"
                "📋 **Transcript** — download chat log\n"
                "➕ **Add User** — invite someone *(staff only)*\n"
                "⚡ **Claim** — staff takes ownership\n"
                "🔔 **Reminder** — DM + ping user *(staff only)*"
            ),
            color=C["teal"],
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        ctrl_ex.set_author(name=f"{guild.name}  ·  Exchange",
                           icon_url=guild.icon.url if guild.icon else None)
        ctrl_ex.set_thumbnail(url=member.display_avatar.url)
        ctrl_ex.set_footer(text=footer("Exchange Ticket"))
        await ch_ex.send(
            content=f"{member.mention} {exchanger.mention if exchanger else ''}",
            embed=ctrl_ex, view=TicketControlView())
        det_e = discord.Embed(
            title="📋  Exchange Request Details",
            description=(
                f"{member.mention} has submitted an exchange request. "
                "**⚡ A staff member will claim this ticket and guide you.**\n\n"
                "⚠️  **Do NOT send any payment until staff instructs you to!**"
            ),
            color=C["gold"],
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        det_e.add_field(name="💱  Direction",    value=dir_lbl,               inline=True)
        det_e.add_field(name="🏦  Currency",     value=f"{cur} ({sym})",      inline=True)
        det_e.add_field(name="📱  UPI/Pay App",  value=upi_app,               inline=True)
        det_e.add_field(name=f"{emoji}  Crypto", value=self._coin,            inline=True)
        det_e.add_field(name="📤  Sending",      value=f"**{you_send}**",     inline=True)
        det_e.add_field(name="📥  Receiving",    value=f"**{you_get}**",      inline=True)
        det_e.add_field(name="📊  Rate Used",    value=f"{sym}{rate_used}/$ ({dir_lbl})", inline=True)
        det_e.set_footer(text=footer("Staff: run ,done when payment is sent"))
        await ch_ex.send(embed=det_e)
        log_ex = discord.Embed(title="💱  Exchange Ticket Opened", color=C["teal"],
                               timestamp=datetime.datetime.now(datetime.timezone.utc))
        log_ex.add_field(name="User",      value=f"{member} (`{member.id}`)")
        log_ex.add_field(name="Direction", value=dir_lbl)
        log_ex.add_field(name="Currency",  value=cur)
        log_ex.add_field(name="Crypto",    value=self._coin)
        log_ex.add_field(name="Amount",    value=f"{sym}{fiat_amt:,.2f}")
        log_ex.add_field(name="Channel",   value=ch_ex.mention)
        log_ex.set_footer(text=footer())
        await send_log(guild, log_ex)
        await i.response.edit_message(embed=discord.Embed(
            description=(
                f"✅  Your exchange ticket is ready: {ch_ex.mention}\n\n"
                "A staff member will be with you shortly. "
                "**Do NOT pay anyone until staff claims the ticket.**"
            ),
            color=C["success"]), view=None)

    @discord.ui.button(label="✏️  Edit Amount", style=discord.ButtonStyle.secondary, row=0)
    async def edit_btn(self, i: discord.Interaction, _: discord.ui.Button):
        if i.user.id != self._uid:
            await i.response.send_message("❌  Not your wizard.", ephemeral=True)
            return
        sess     = _ex_presessions.get(self._uid, {})
        sess["input"] = ""
        sym      = sess.get("symbol", "₹")
        rate     = sess.get("rate_used", 0)
        cur_fiat = sess.get("currency", "INR")
        emoji    = EXCHANGE_CRYPTO_EMOJI.get(self._coin, "🪙")
        dir_lbl  = "Fiat → Crypto" if self._dir == "FIAT_TO_CRYPTO" else "Crypto → Fiat"
        prompt   = (f"Enter the **{cur_fiat} amount** to convert"
                    if self._dir == "FIAT_TO_CRYPTO"
                    else f"Enter the **{cur_fiat} amount** you want to receive")
        e = discord.Embed(
            title=f"💱  Enter Amount  ·  {dir_lbl}",
            description=f"{prompt}\n\n{emoji}  Rate: **{sym}{rate}/$**",
            color=C["teal"],
        )
        e.add_field(name="Your Input",  value=f"**`{sym}0`**", inline=True)
        e.add_field(name="≈ USD Value", value="**—**",         inline=True)
        e.set_footer(text=footer("Use buttons to enter amount"))
        await i.response.edit_message(embed=e, view=ExchangeWizardNumPad(self._uid, self._coin, self._dir))

    @discord.ui.button(label="✖️  Cancel", style=discord.ButtonStyle.danger, row=0)
    async def cancel_btn(self, i, _):
        _ex_presessions.pop(i.user.id, None)
        await i.response.edit_message(embed=discord.Embed(
            description="✖️  Cancelled.", color=C["warn"]), view=None)


# ── ,done confirm view (persistent — survives restarts) ──────────────────

class ExchangeDoneConfirmView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="✅  Yes — I Received the Payment",
                       style=discord.ButtonStyle.success,
                       custom_id="exdone:confirm", row=0)
    async def confirm_btn(self, i: discord.Interaction, _: discord.ui.Button):
        data = load_data()
        tid  = str(i.channel.id)
        info = data.get("tickets", {}).get(tid, {})
        opener_id = info.get("opener_id")
        if opener_id and i.user.id != opener_id:
            await i.response.send_message(ephemeral=True, embed=discord.Embed(
                description="❌  Only the ticket buyer can confirm receipt.", color=C["danger"]))
            return

        sess      = _ex_sessions.get(i.channel.id, {})
        crypto    = info.get("ex_crypto")    or sess.get("crypto",       "?")
        cur       = info.get("ex_currency")  or sess.get("currency",     "INR")
        sym       = info.get("ex_symbol")    or sess.get("symbol",       "₹")
        fiat_amt  = info.get("ex_fiat_amt")  or sess.get("fiat_amount",  0)
        usd_val   = info.get("ex_usd_value") or sess.get("usd_value",    0)
        dir_tag   = info.get("ex_direction") or sess.get("direction",    "FIAT_TO_CRYPTO")
        claimer   = info.get("claimed_by", "@exchanger")
        if claimer and not claimer.startswith("@"):
            claimer = "@" + claimer

        if dir_tag in ("FIAT_TO_CRYPTO", "INR_TO_CRYPTO", "INR TO CRYPTO"):
            from_str = f"{sym}{fiat_amt:,.2f} ({cur})" if fiat_amt else "?"
            to_str   = f"~${usd_val:.2f} worth of {crypto}" if usd_val else "?"
            bracket  = "[FIAT TO CRYPTO]"
        else:
            from_str = f"~${usd_val:.2f} worth of {crypto}" if usd_val else "?"
            to_str   = f"{sym}{fiat_amt:,.2f} ({cur})" if fiat_amt else "?"
            bracket  = "[CRYPTO TO FIAT]"

        vouch_fmt = (
            f"+rep {claimer} LEGIT EXCHANGED {from_str} TO {to_str} "
            f"{bracket} {{LEGIT AND INSTANT}} || TYSM"
        )

        vouch_role = await _ensure_vouch_role(i.guild)
        if vouch_role:
            try:
                await i.user.add_roles(vouch_role, reason="Exchange vouch")
            except discord.Forbidden:
                pass

        _pending_vouches[i.channel.id] = {
            "format":      vouch_fmt,
            "seller":      claimer,
            "seller_id":   None,
            "client_id":   i.user.id,
            "is_autobuy":  False,
            "is_exchange": True,
            "buyer_id":    i.user.id,
            "guild_id":    i.guild.id,
            "channel_id":  i.channel.id,
        }

        vouch_ch = i.guild.get_channel(VOUCH_CHANNEL_ID)
        ch_link  = vouch_ch.jump_url if vouch_ch else f"<#{VOUCH_CHANNEL_ID}>"

        vouch_e = discord.Embed(
            title="⭐  Please Leave a Vouch!",
            description=(
                f"Thank you {i.user.mention}! 🎉\n\n"
                f"Click **⭐ Vouch Now** to get access to the vouch channel, then paste:\n\n"
                f"`{vouch_fmt}`\n\n"
                f"➡️  [**Open Vouch Channel**]({ch_link})\n\n"
                "✅  This ticket will close automatically **30 seconds** after you vouch."
            ),
            color=C["gold"],
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        vouch_e.set_footer(text=footer("Takes 30 seconds · Vouch = Ticket Close"))
        await i.response.edit_message(embed=vouch_e, view=None)
        await i.channel.send(content=i.user.mention, embed=vouch_e, view=VouchClientView())

    @discord.ui.button(label="❌  No — Payment NOT Received",
                       style=discord.ButtonStyle.danger,
                       custom_id="exdone:deny", row=0)
    async def deny_btn(self, i: discord.Interaction, _: discord.ui.Button):
        staff = i.guild.get_role(STAFF_ROLE_ID)
        if staff not in i.user.roles and not i.user.guild_permissions.administrator:
            await i.response.send_message(ephemeral=True, embed=discord.Embed(
                description="❌  Staff only.", color=C["danger"]))
            return
        await i.response.edit_message(embed=discord.Embed(
            description="⚠️  Noted — payment NOT received. Please resolve with the user.",
            color=C["danger"]), view=None)


class TicketTypeSelect(discord.ui.Select):
    def __init__(self):
        opts = [
            discord.SelectOption(
                label=v["label"], value=k, description=v["desc"], emoji=v["emoji"]
            )
            for k, v in TICKET_TYPES.items()
        ]
        super().__init__(
            placeholder="Choose your ticket type …",
            options=opts,
            custom_id="t:type",
            min_values=1, max_values=1,
        )

    async def callback(self, i: discord.Interaction):
        guild  = i.guild
        member = i.user
        ttype  = self.values[0]
        tinfo  = TICKET_TYPES[ttype]
        cat    = discord.utils.get(guild.categories, name=TICKET_CATEGORY)
        slug   = f"{ttype}-{member.name.lower().replace(' ', '-')}"

        # ── Exchange tickets: ephemeral wizard (all info filled before ticket) ──
        if ttype == "exchange":
            tos_e = discord.Embed(
                title="📜  Exchange — Terms of Service",
                description=(
                    "**By using this exchange service you agree to the following:**\n\n"
                    "⚠️  **DO NOT** send any payment before a staff member officially "
                    "**claims** the ticket and instructs you to send.\n\n"
                    "⚠️  We are **not responsible** for payments made to unverified users.\n\n"
                    "✅  All exchanges are processed only by verified staff.\n"
                    "✅  Rates are fixed at time of deal, not when ticket is opened.\n"
                    "✅  Refunds only if a staff error is confirmed.\n\n"
                    "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                    "Click **✅ I Agree** to fill in your exchange details.\n"
                    "*Your ticket will be created after you complete all 5 steps.*"
                ),
                color=C["warn"],
            )
            tos_e.set_footer(text=footer("All info collected before ticket opens — 5 quick steps"))
            await i.response.send_message(embed=tos_e,
                                          view=ExchangeWizardTOSView(member.id),
                                          ephemeral=True)
            return
        # ────────────────────────────────────────────────────────────────────

        if discord.utils.get(guild.text_channels, name=slug):
            ex = discord.utils.get(guild.text_channels, name=slug)
            await i.response.send_message(embed=discord.Embed(
                description=f"⚠️  You already have an open ticket: {ex.mention}", color=C["warn"]),
                ephemeral=True)
            return

        staff     = guild.get_role(STAFF_ROLE_ID)
        exchanger = guild.get_role(EXCHANGER_ROLE_ID)
        ow = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            member:             discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True),
            guild.me:           discord.PermissionOverwrite(
                view_channel=True, send_messages=True, manage_channels=True),
        }
        if staff:
            ow[staff] = discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True)
        if exchanger:
            ow[exchanger] = discord.PermissionOverwrite(view_channel=False)

        ch = await guild.create_text_channel(
            slug, category=cat, overwrites=ow,
            topic=f"{tinfo['emoji']} {tinfo['label'].strip()} · {member} ({member.id})")

        data = load_data()
        data.setdefault("tickets", {})[str(ch.id)] = {
            "opener_id":   member.id,
            "opener_name": str(member),
            "opened_at":   datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "guild_id":    guild.id,
            "type":        ttype,
        }
        save_data(data)

        wel = discord.Embed(
            title=f"{tinfo['emoji']}  {tinfo['label'].strip()} Ticket",
            description=(
                f"Welcome, {member.mention}!\n\n"
                f"{TICKET_WELCOME[ttype]}\n\n"
                "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                "🔒 **Close Ticket** — closes & archives the ticket\n"
                "📋 **Transcript** — download full chat log\n"
                "➕ **Add User** — invite someone in *(staff only)*\n"
                "⚡ **Claim** — staff takes ownership\n"
                "🔔 **Send Reminder** — DM + ping user to act *(staff only)*\n"
                "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
            ),
            color=C["brand"],
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        wel.set_author(
            name=f"{guild.name}  ·  Support System",
            icon_url=guild.icon.url if guild.icon else None,
        )
        wel.set_thumbnail(url=member.display_avatar.url)
        wel.set_footer(text=footer(f"Ticket · {tinfo['label'].strip()}"))

        await ch.send(
            content=f"{member.mention} {staff.mention if staff else ''}",
            embed=wel,
            view=TicketControlView(),
        )
        await i.response.send_message(embed=discord.Embed(
            description=f"✅  Your ticket is ready: {ch.mention}", color=C["success"]),
            ephemeral=True)

        log_e = discord.Embed(title="📂  Ticket Opened", color=C["success"],
                              timestamp=datetime.datetime.now(datetime.timezone.utc))
        log_e.add_field(name="User",    value=f"{member} (`{member.id}`)")
        log_e.add_field(name="Channel", value=ch.mention)
        log_e.add_field(name="Type",    value=tinfo["label"].strip())
        log_e.set_footer(text=footer())
        await send_log(guild, log_e)


class TicketOpenView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(TicketTypeSelect())

    @discord.ui.button(label="💱  Exchange Rates", style=discord.ButtonStyle.secondary,
                       custom_id="tp:exrates", row=1)
    async def exchange_rates_btn(self, i: discord.Interaction, _: discord.ui.Button):
        await i.response.send_message(embed=_ex_rate_embed(), view=ExchangeRatesView(), ephemeral=True)

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  INVITE TRACKING
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

async def cache_invites(self, guild: discord.Guild) -> None:
    try:
        invs = await guild.invites()
        invite_cache[guild.id] = {inv.code: inv.uses for inv in invs}
    except discord.Forbidden:
        pass

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  PAYMENT QR
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def make_qr(content: str, fname="qr.png") -> discord.File:
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_H,
        box_size=10, border=4,
    )
    qr.add_data(content)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return discord.File(buf, fname)

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  SHOP WALLET ADDRESSES  (edit once here to update everywhere)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

SHOP_WALLETS: dict = {
    "LTC": {
        "address":  "LW4VRWVkK95NWhaGNmDPcv35NWNMfG9u8G",
        "emoji":    "🪙",
        "name":     "Litecoin",
        "color":    0xB8B8B8,
        "explorer": "https://live.blockcypher.com/ltc/tx/{}/",
    },
    "BTC": {
        "address":  "bc1q9nvlzv887fd2undwy52vcvmyj05d7e8dde0lj8",
        "emoji":    "₿",
        "name":     "Bitcoin",
        "color":    0xF7931A,
        "explorer": "https://live.blockcypher.com/btc/tx/{}/",
    },
    "SOL": {
        "address":  "EVfks1cD8HsnJiTpL3wQrrysr4jmnNpSTxrzhqbk1vi",
        "emoji":    "◎",
        "name":     "Solana",
        "color":    0x9945FF,
        "explorer": "https://solscan.io/tx/{}",
    },
    "USDT": {
        "address":  "0x11702E198ef9554299dA23a0B6703198a4d7f62c",
        "emoji":    "💵",
        "name":     "Tether USD",
        "color":    0x26A17B,
        "explorer": "https://etherscan.io/tx/{}",
    },
}

ORDERS_FILE    = "orders.json"
USER_DATA_FILE = "user_data.json"

def load_orders() -> dict:
    return _load(ORDERS_FILE)

def save_orders(d: dict) -> None:
    _save(ORDERS_FILE, d)

def load_exchange_rates() -> dict:
    return _load(EXCHANGE_RATES_FILE)

def save_exchange_rates(d: dict) -> None:
    _save(EXCHANGE_RATES_FILE, d)

def load_user_data() -> dict:
    return _load(USER_DATA_FILE)

def save_user_data(d: dict) -> None:
    _save(USER_DATA_FILE, d)

USDT_NETWORK_INFO: dict = {
    "ERC20": {
        "name": "Ethereum (ERC-20)", "emoji": "⟠", "color": 0x627EEA,
        "contract": "0xdAC17F958D2ee523a2206206994597C13D831ec7",
        "api_url": "https://api.etherscan.io/api",
        "explorer_tx": "https://etherscan.io/tx/{}",
        "decimals": 6,
    },
    "TRC20": {
        "name": "Tron (TRC-20)", "emoji": "🔴", "color": 0xFF0013,
        "contract": "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t",
        "api_url": "https://apilist.tronscanapi.com/api",
        "explorer_tx": "https://tronscan.org/#/transaction/{}",
        "decimals": 6,
    },
    "POL": {
        "name": "Polygon (POL)", "emoji": "🟣", "color": 0x8247E5,
        "contract": "0xc2132D05D31c914a87C6611C10748AEb04B58e8F",
        "api_url": "https://api.polygonscan.com/api",
        "explorer_tx": "https://polygonscan.com/tx/{}",
        "decimals": 6,
    },
}

# ── Live price fetching ───────────────────────────────────────────────────────
async def _shop_prices() -> dict:
    """Return live USD prices for LTC, BTC, SOL; USDT is always 1.0."""
    url = (
        "https://api.coingecko.com/api/v3/simple/price"
        "?ids=litecoin,bitcoin,solana&vs_currencies=usd"
    )
    try:
        async with aiohttp.ClientSession() as sess:
            async with sess.get(url, timeout=aiohttp.ClientTimeout(total=10)) as r:
                j = await r.json()
        return {
            "LTC":  float(j.get("litecoin", {}).get("usd") or 0),
            "BTC":  float(j.get("bitcoin",  {}).get("usd") or 0),
            "SOL":  float(j.get("solana",   {}).get("usd") or 0),
            "USDT": 1.0,
        }
    except Exception:
        return {}


def _usd_to_crypto(usd: float, sym: str, prices: dict) -> float | None:
    price = prices.get(sym)
    if not price:
        return None
    return round(usd / price, 8)

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  AUTOBUY SHOP PANEL  ·  Products + buy-via-button (creates ticket)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

DELIVERY_TYPES = {
    "link":     "🔗 Link",
    "password": "🔑 Password",
    "mail":     "📧 Mail / Account",
    "code":     "🎟️ Code / Key",
    "custom":   "📦 Custom",
}


def autobuy_product_embed(pid: str, p: dict, idx: int, total: int) -> discord.Embed:
    p     = _normalise_autobuy_product(pid, p)
    cnt   = len(p.get("stock", []))
    dtype = DELIVERY_TYPES.get(p.get("delivery_type", "custom"), "📦 Custom")
    name  = _autobuy_text(p.get("name"), pid, 256)
    desc  = _autobuy_text(p.get("description"), "—", 3800)
    category = _autobuy_text(p.get("category"), "—", 256)

    # Stock indicator — emoji dots instead of ASCII bar
    if cnt >= 8:
        dots = "🟩🟩🟩🟩🟩"
    elif cnt >= 5:
        dots = "🟩🟩🟩🟩⬛"
    elif cnt >= 3:
        dots = "🟩🟩🟩⬛⬛"
    elif cnt >= 1:
        dots = "🟨🟨⬛⬛⬛"
    else:
        dots = "🟥🟥🟥🟥🟥"
    stock_line   = f"{dots}  **{cnt}** unit{'s' if cnt != 1 else ''}"
    status_badge = "🟢  **IN STOCK**" if cnt else "🔴  **OUT OF STOCK**"

    sold  = p.get("sold", 0)
    price = p["price"]

    e = discord.Embed(
        title=_autobuy_text(f"🛍️  {name}", "🛍️  AutoBuy Shop", 256),
        description=(
            f"```\n{desc}\n```\n"
            f"{status_badge}\n"
            f"{stock_line}"
        ),
        color=0x2ECC71 if cnt else 0xE74C3C,
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    e.add_field(name="💰  Price",       value=f"**${price:.2f} USD**",    inline=True)
    e.add_field(name="🚚  Delivery",    value=dtype,                       inline=True)
    e.add_field(name="📂  Category",    value=category,                     inline=True)
    e.add_field(name="📈  Units Sold",  value=f"**{sold}**",               inline=True)
    e.add_field(name="💵  Revenue",     value=f"${sold * price:.2f}",      inline=True)
    e.add_field(name="🆔  Product ID",  value=f"`{pid}`",                  inline=True)
    e.add_field(
        name="💳  Payment Methods",
        value=(
            "🪙 **LTC**  ·  ₿ **BTC**  ·  ◎ **SOL**  ·  💵 **USDT**"
            + (f"  ·  💳 **UPI** *(₹{p['price_inr']:.2f} INR)*" if p.get("price_inr") else "  ·  💳 **UPI** *(manual delivery)*")
            + "\n⚡ Crypto: auto-detected  ·  UPI: manual staff delivery"
        ),
        inline=False,
    )
    # Show INR price line separately if set
    if p.get("price_inr"):
        e.add_field(name="💳  UPI Price (INR)", value=f"**₹{p['price_inr']:.2f}**", inline=True)
    e.set_footer(text=footer(f"Product {idx + 1} of {total}  ·  Fully Automated Shop"))
    e.set_image(url="attachment://blood_oath.gif")
    return e


# ── Product management modals ─────────────────────────────────────────────────



class Tickets(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

@commands.command(name="ticket")
@commands.has_permissions(administrator=True)
async def ticket_panel_cmd(ctx):
    e = discord.Embed(
        title="✦ ─────  ✧  𝗦𝗨𝗣𝗣𝗢𝗥𝗧  &  𝗦𝗘𝗥𝗩𝗜𝗖𝗘  𝗧𝗜𝗖𝗞𝗘𝗧𝗦  ✧  ───── ✦",
        description=(
            "**Welcome!** Need help, want to buy, exchange currency, or claim a reward?\n"
            "Pick a category from the **dropdown menu** below — a private channel will be\n"
            "created instantly, visible only to **you & our staff team**.\n\n"
            "╭─────────────  📂  𝗖𝗮𝘁𝗲𝗴𝗼𝗿𝗶𝗲𝘀  𝗔𝘃𝗮𝗶𝗹𝗮𝗯𝗹𝗲  ─────────────╮\n"
            "│                                                                                                                  │\n"
            "│   🛒  **Purchase**             ›  Buy a product from our shop                          │\n"
            "│   🛠️  **Support**               ›  Help with an existing order                            │\n"
            "│   🚨  **Report**                 ›  Report a user or an issue                                │\n"
            "│   🤝  **Partnership**       ›  Collab / partnership enquiry                       │\n"
            "│   💱  **Exchange Currency**  ›  Swap / convert currencies                  │\n"
            "│   🎁  **ID Claim Reward**     ›  Claim your prizes & rewards                 │\n"
            "│                                                                                                                  │\n"
            "╰────────────────────────────────────────────────────╯\n\n"
            "⚡ **Fast Response**   •   🔒 **Private & Secure**   •   ⭐ **Trusted Staff**\n\n"
            "> ✨  *Select your category from the dropdown below to open a ticket*  ✨"
        ),
        color=C["brand"],
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    if ctx.guild.icon:
        e.set_thumbnail(url=ctx.guild.icon.url)
    e.set_author(name=f"{ctx.guild.name}  ·  Official Ticket Panel",
                 icon_url=ctx.guild.icon.url if ctx.guild.icon else None)
    e.set_footer(text=footer("⚠️  One active ticket per user  ·  Misuse may lead to a ban"))
    e.set_image(url="attachment://blood_oath.gif")
    _gif = discord.File(BANNER_GIF, filename="blood_oath.gif")
    await ctx.send(embed=e, view=TicketOpenView(), file=_gif)
    await ctx.message.delete()


@commands.command(name="close")
async def close_cmd(ctx):
    if str(ctx.channel.id) not in load_data().get("tickets", {}):
        await ctx.send(embed=discord.Embed(description="❌  Not a ticket channel.", color=C["danger"]))
        return
    await ctx.send(embed=discord.Embed(description="🔒  Closing in **5 seconds** …", color=C["danger"]))
    await asyncio.sleep(5)
    await close_ticket(ctx.channel, ctx.author, ctx.guild)


# ── Exchange rate admin commands (per $ format) ───────────────────────────

@commands.command(name="setrate", aliases=["addrate", "editrate"])
@commands.has_permissions(administrator=True)
async def setrate_cmd(ctx, *, args: str = None):
    """,setrate 'CURRENCY1' TO 'CURRENCY2' 'Amount'  — set a directional exchange rate."""
    CRYPTO_KEYWORDS = {"CRYPTO", "LTC", "SOL", "USDT", "BTC", "ETH", "TRX", "XRP", "BNB"}

    def _usage_embed():
        return discord.Embed(
            title="💱  Set Exchange Rate — Usage",
            description=(
                f"`{P}setrate 'CURRENCY1' TO 'CURRENCY2' 'Amount'`\n\n"
                "**Rates are per $1 USD — set each direction separately:**\n"
                f"`{P}setrate 'INR' TO 'CRYPTO' '103'`  →  INR TO CRYPTO: ₹103/$\n"
                f"`{P}setrate 'CRYPTO' TO 'INR' '100'`  →  CRYPTO TO INR: ₹100/$\n"
                f"`{P}setrate 'NPR' TO 'CRYPTO' '180'`  →  NPR TO CRYPTO: Rs180/$\n"
                f"`{P}setrate 'CRYPTO' TO 'NPR' '130'`  →  CRYPTO TO NPR: Rs130/$\n"
                f"`{P}setrate 'BDT' TO 'CRYPTO' '135'`  →  BDT TO CRYPTO: ৳135/$\n"
                f"`{P}setrate 'PKR' TO 'CRYPTO' '315'`  →  PKR TO CRYPTO: Rs315/$\n\n"
                "The amount can optionally include /$ at the end."
            ),
            color=C["brand"])

    if not args:
        await ctx.send(embed=_usage_embed())
        return

    m = re.match(
        r"""['"]?(\w+)['"]?\s+TO\s+['"]?(\w+)['"]?\s+['"]?([\d.,]+)\s*(?:/\s*\$)?['"]?""",
        args.strip(), re.IGNORECASE
    )
    if not m:
        await ctx.send(embed=_usage_embed())
        return

    cur1       = m.group(1).strip().upper()
    cur2       = m.group(2).strip().upper()
    amount_str = m.group(3).strip().replace(",", "")

    try:
        amount = float(amount_str)
        if amount <= 0:
            raise ValueError
    except ValueError:
        await ctx.send(embed=discord.Embed(
            description="❌  Invalid amount. Enter a positive number (fiat per $1 USD).",
            color=C["danger"]))
        return

    rates = load_exchange_rates()

    if cur2 in CRYPTO_KEYWORDS:
        fiat_cur = cur1
        entry = rates.get(fiat_cur, {})
        if not isinstance(entry, dict):
            entry = {"buy": entry, "sell": entry}
        entry["buy"] = amount
        rates[fiat_cur] = entry
        finfo = EXCHANGE_FIAT_INFO.get(fiat_cur, {})
        sym   = finfo.get("symbol", "")
        result_line = f"{cur1} TO {cur2}: {sym}{amount}/$"
    elif cur1 in CRYPTO_KEYWORDS:
        fiat_cur = cur2
        entry = rates.get(fiat_cur, {})
        if not isinstance(entry, dict):
            entry = {"buy": entry, "sell": entry}
        entry["sell"] = amount
        rates[fiat_cur] = entry
        finfo = EXCHANGE_FIAT_INFO.get(fiat_cur, {})
        sym   = finfo.get("symbol", "")
        result_line = f"{cur1} TO {cur2}: {sym}{amount}/$"
    else:
        key = f"{cur1}_TO_{cur2}"
        rates[key] = {"buy": amount, "sell": amount}
        result_line = f"{cur1} TO {cur2}: {amount}/$"

    save_exchange_rates(rates)

    e = discord.Embed(
        title="✅  Exchange Rate Set",
        description=f"**{result_line}**\n\nRate saved successfully.",
        color=C["success"],
    )
    e.set_footer(text=footer(f"Set by {ctx.author}"))
    await ctx.send(embed=e)


@commands.command(name="delrate", aliases=["removerate", "rmrate"])
@commands.has_permissions(administrator=True)
async def delrate_cmd(ctx, currency: str = None):
    """,delrate <CURRENCY>  — remove exchange rates for a currency."""
    if not currency:
        await ctx.send(embed=discord.Embed(
            description=f"Usage: `{P}delrate <CURRENCY>`  e.g. `{P}delrate INR`",
            color=C["brand"]))
        return
    currency = currency.strip().upper()
    rates = load_exchange_rates()
    if currency not in rates:
        await ctx.send(embed=discord.Embed(
            description=f"❌  No rate found for **{currency}**.",
            color=C["danger"]))
        return
    del rates[currency]
    save_exchange_rates(rates)
    await ctx.send(embed=discord.Embed(
        description=f"✅  Rates for **{currency}** removed.",
        color=C["success"]))


@commands.command(name="rates", aliases=["exchangerates", "exrates"])
async def rates_cmd(ctx):
    """,rates  — show current exchange rates (per $1 USD)."""
    await ctx.send(embed=_ex_rate_embed(), view=ExchangeRatesView())


# ── ,done — staff confirms exchange payment sent ──────────────────────────

@commands.command(name="done")
@staff_check()
async def done_cmd(ctx):
    """,done  — (exchange ticket) ask buyer to confirm they received the payment."""
    data = load_data()
    tid  = str(ctx.channel.id)
    info = data.get("tickets", {}).get(tid)
    if not info or info.get("type") != "exchange":
        await ctx.send(embed=discord.Embed(
            description="❌  This command can only be used inside an **exchange ticket**.",
            color=C["danger"]))
        return

    # record claimer for vouch format
    claimed_by = info.get("claimed_by") or ("@" + str(ctx.author))
    data["tickets"][tid]["claimed_by"] = claimed_by
    save_data(data)

    sess      = _ex_sessions.get(ctx.channel.id, {})
    crypto    = info.get("ex_crypto")    or sess.get("crypto",       "?")
    cur       = info.get("ex_currency")  or sess.get("currency",     "INR")
    sym       = info.get("ex_symbol")    or sess.get("symbol",       "₹")
    fiat_amt  = info.get("ex_fiat_amt")  or sess.get("fiat_amount",  0)
    usd_val   = info.get("ex_usd_value") or sess.get("usd_value",    0)
    dir_tag   = info.get("ex_direction") or sess.get("direction",    "FIAT_TO_CRYPTO")
    upi_app   = info.get("ex_upi_app",   "—")

    if dir_tag in ("FIAT_TO_CRYPTO", "INR_TO_CRYPTO", "INR TO CRYPTO"):
        from_str = f"{sym}{fiat_amt:,.2f} ({cur})" if fiat_amt else "?"
        to_str   = f"~${usd_val:.2f} worth of {crypto}" if usd_val else "?"
        dir_label = "Fiat → Crypto"
    else:
        from_str = f"~${usd_val:.2f} worth of {crypto}" if usd_val else "?"
        to_str   = f"{sym}{fiat_amt:,.2f} ({cur})" if fiat_amt else "?"
        dir_label = "Crypto → Fiat"

    opener_id = info.get("opener_id")
    opener    = ctx.guild.get_member(opener_id) if opener_id else None

    e = discord.Embed(
        title="💸  Payment Confirmation",
        description=(
            f"{opener.mention if opener else 'Buyer'}, the exchanger has marked this deal as **complete**.\n\n"
            f"💱  **Direction:** {dir_label}\n"
            f"📱  **UPI / Pay App:** {upi_app}\n"
            f"📤  **Sent:** {from_str}\n"
            f"📥  **Received:** {to_str}\n\n"
            "Did you receive the payment as shown above?"
        ),
        color=C["gold"],
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    e.set_footer(text=footer("Confirm below — ticket closes 30 s after your vouch"))
    await ctx.send(
        content=opener.mention if opener else "",
        embed=e,
        view=ExchangeDoneConfirmView(),
    )
    try:
        await ctx.message.delete()
    except discord.Forbidden:
        pass


@commands.command(name="adduser")
@staff_check()
async def adduser_cmd(ctx, member: discord.Member):
    if str(ctx.channel.id) not in load_data().get("tickets", {}):
        await ctx.send(embed=discord.Embed(description="❌  Not a ticket channel.", color=C["danger"]))
        return
    await ctx.channel.set_permissions(
        member, view_channel=True, send_messages=True, read_message_history=True)
    await ctx.send(embed=discord.Embed(description=f"✅  {member.mention} added.", color=C["success"]))


@commands.command(name="removeuser")
@staff_check()
async def removeuser_cmd(ctx, member: discord.Member):
    if str(ctx.channel.id) not in load_data().get("tickets", {}):
        await ctx.send(embed=discord.Embed(description="❌  Not a ticket channel.", color=C["danger"]))
        return
    await ctx.channel.set_permissions(member, overwrite=None)
    await ctx.send(embed=discord.Embed(description=f"✅  {member.mention} removed.", color=C["success"]))


@commands.command(name="transcript")
@staff_check()
async def transcript_cmd(ctx):
    info = load_data().get("tickets", {}).get(str(ctx.channel.id))
    if not info:
        await ctx.send(embed=discord.Embed(description="❌  Not a ticket channel.", color=C["danger"]))
        return
    opener = ctx.guild.get_member(info["opener_id"])
    html   = await build_transcript(ctx.channel, opener or ctx.author)
    await ctx.send("📋  Transcript:",
                   file=discord.File(io.BytesIO(html), f"transcript-{ctx.channel.name}.html"))

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  MODERATION
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def mod_embed(title: str, color: int, **fields) -> discord.Embed:
    e = discord.Embed(title=title, color=color, timestamp=datetime.datetime.now(datetime.timezone.utc))
    for k, v in fields.items():
        e.add_field(name=k, value=v)
    e.set_footer(text=footer())
    return e




@commands.command(name="renameticket", aliases=["rename"])
@staff_check()
async def renameticket_cmd(ctx, *, new_name: str):
    """,renameticket <new_name>  — rename current ticket channel (staff only)."""
    if str(ctx.channel.id) not in load_data().get("tickets", {}):
        await ctx.send(embed=discord.Embed(description="❌  Not a ticket channel.", color=C["danger"]))
        return
    clean = re.sub(r"[^a-zA-Z0-9\-]+", "-", new_name.strip().lower()).strip("-")[:90]
    if not clean:
        await ctx.send(embed=discord.Embed(description="❌  Invalid name.", color=C["danger"]))
        return
    old = ctx.channel.name
    try:
        await ctx.channel.edit(name=clean, reason=f"Renamed by {ctx.author}")
    except discord.Forbidden:
        await ctx.send(embed=discord.Embed(description="❌  Missing permission.", color=C["danger"]))
        return
    e = discord.Embed(title="✏️  Ticket Renamed", color=C["brand"], timestamp=datetime.datetime.now(datetime.timezone.utc))
    e.add_field(name="Old", value=f"`#{old}`")
    e.add_field(name="New", value=f"`#{clean}`")
    e.add_field(name="By",  value=ctx.author.mention)
    e.set_footer(text=footer())
    await ctx.send(embed=e); await send_log(ctx.guild, e)


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  AUTOBUY SYSTEM
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#
# ,autobuy <product_id> [quantity]
#   • opens an "AutoBuy-…" channel in the same TICKET_CATEGORY
#   • posts product info + a live LTC payment QR (USD → LTC at live rate)
#   • waits for the LTC watcher to detect a confirmed payment to the same
#     address matching the USD amount (±3% tolerance)
#   • on payment → auto-delivers the product (DM + ticket post)
#
# Storage: data["autobuys"] = { ticket_channel_id: {...pending order...} }

AUTOBUY_TOLERANCE = 0.03  # ±3% on the USD amount


async def _autobuy_deliver_order(self, order: dict, paid_tx: str, paid_usd: float, paid_ltc: float):
    """Deliver a pending autobuy order. Mutates stock/data and notifies channel + buyer."""
    s   = load_stock()
    pid = order["product_id"]
    qty = order.get("quantity", 1)
    if pid not in s:
        return
    p = s[pid]
    if len(p["stock"]) < qty:
        # refund / notify
        guild = bot.get_guild(order["guild_id"])
        if guild:
            ch = guild.get_channel(order["channel_id"])
            if ch:
                await ch.send(embed=discord.Embed(
                    title="⚠️  Auto-Delivery Failed — Out of Stock",
                    description=("Your payment was received but the product is now out of stock.\n"
                                 "A staff member will assist you with a refund or replacement."),
                    color=C["danger"]))
        return

    delivered      = [p["stock"].pop(0) for _ in range(qty)]
    p["sold"]      = p.get("sold", 0) + qty
    save_stock(s)
    total = p["price"] * qty

    guild = bot.get_guild(order["guild_id"])
    if not guild:
        return
    channel = guild.get_channel(order["channel_id"])
    buyer   = guild.get_member(order["buyer_id"]) or await guild.fetch_member(order["buyer_id"])

    # buyer DM
    buyer_e = discord.Embed(title=f"🎉  Auto-Delivery — {p['name']}",
                            description=(f"Your **automatic** purchase from **{guild.name}** is complete!\n\n"
                                         f"💸 Paid: **{paid_ltc:.8f} LTC**  ≈  **${paid_usd:.2f}**"),
                            color=C["success"], timestamp=datetime.datetime.now(datetime.timezone.utc))
    for i, item in enumerate(delivered, 1):
        buyer_e.add_field(name=f"Item #{i}", value=f"```{item}```", inline=False)
    buyer_e.add_field(name="Product", value=p["name"],     inline=True)
    buyer_e.add_field(name="Qty",     value=str(qty),      inline=True)
    buyer_e.add_field(name="TX",      value=f"`{paid_tx[:18]}…`", inline=False)
    buyer_e.set_footer(text="Store this safely. Open a new ticket for any issues.")
    dm_sent = False
    if buyer:
        dm_sent = await try_dm(buyer, embed=buyer_e)

    # channel post
    if channel:
        ch_e = discord.Embed(title=f"✅  AutoBuy Delivered — {p['name']}",
                             color=C["success"], timestamp=datetime.datetime.now(datetime.timezone.utc))
        for i, item in enumerate(delivered, 1):
            ch_e.add_field(name=f"Item #{i}", value=f"```{item}```", inline=False)
        ch_e.add_field(name="Buyer",   value=buyer.mention if buyer else f"<@{order['buyer_id']}>")
        ch_e.add_field(name="Qty",     value=str(qty))
        ch_e.add_field(name="Paid",    value=f"{paid_ltc:.8f} LTC (≈ ${paid_usd:.2f})")
        ch_e.add_field(name="TX Hash", value=f"`{paid_tx}`", inline=False)
        ch_e.set_footer(text=footer(f"AutoBuy  ·  DM: {'✅' if dm_sent else '❌'}"))
        try:
            await channel.send(content=(buyer.mention if buyer else ""), embed=ch_e)
        except discord.Forbidden:
            pass

    # logs / sale entry
    d = load_data()
    d.setdefault("sold_log", []).append({
        "product_id":   pid, "product_name": p["name"],
        "buyer_id":     order["buyer_id"],   "buyer_name": order.get("buyer_name", "?"),
        "items":        delivered, "quantity": qty, "price": total,
        "sold_by":      "AutoBuy", "at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "ticket_channel": channel.name if channel else "?",
        "ltc_tx":       paid_tx, "paid_usd": paid_usd, "paid_ltc": paid_ltc,
    })
    d.setdefault("transactions", {}).setdefault(str(order["buyer_id"]), []).append({
        "amount": total, "note": f"AutoBuy: {p['name']} x{qty}",
        "by": "AutoBuy", "at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    })
    # mark order delivered + remove from active autobuys
    d.setdefault("autobuys", {}).pop(str(order["channel_id"]), None)
    d.setdefault("autobuy_log", []).append({**order,
                                            "delivered_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                                            "tx": paid_tx, "paid_usd": paid_usd, "paid_ltc": paid_ltc})
    save_data(d)

    log_ch = guild.get_channel(LOG_CH_ID)
    if log_ch:
        log_e = discord.Embed(title="🤖  AutoBuy Sale", color=C["success"], timestamp=datetime.datetime.now(datetime.timezone.utc))
        log_e.add_field(name="Product", value=f"`{pid}`  ·  {p['name']}")
        log_e.add_field(name="Buyer",   value=f"<@{order['buyer_id']}>")
        log_e.add_field(name="Qty",     value=str(qty))
        log_e.add_field(name="Revenue", value=f"${paid_usd:.2f} (≈ ₹{total:.2f})")
        log_e.add_field(name="TX",      value=f"`{paid_tx}`", inline=False)
        log_e.set_footer(text=footer())
        try: await log_ch.send(embed=log_e)
        except discord.Forbidden: pass



# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  LEVELING / XP SYSTEM
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

XP_COOLDOWN_SEC = 60
XP_PER_MSG_MIN  = 15
XP_PER_MSG_MAX  = 25

# In-memory cooldown cache {user_id: last_xp_ts}
_xp_cd: dict[int, float] = {}

def xp_needed(level: int) -> int:
    # Mee6-like curve: 5 * (lvl^2) + 50 * lvl + 100
    return 5 * (level * level) + 50 * level + 100

def total_xp_for_level(level: int) -> int:
    return sum(xp_needed(l) for l in range(level))



async def setup(bot: commands.Bot):
    await bot.add_cog(Tickets(bot))
    register_module_commands(bot, globals())
