import discord
from discord.ext import commands, tasks
import datetime
import io
import asyncio
import sqlite3
import json
import random
import string
import re
from config import (
    PREFIX, LOG_CH_ID, STAFF_ROLE_ID, AUTOBUY_STAFF_ROLE_ID,
    AUTOBUY_AUTHORIZED_GUILD_ID, PROOFS_CH_ID
)
from core.database import (
    load_data, save_data, load_stock, save_stock, load_orders, save_orders,
    _normalise_autobuy_product, _autobuy_products, _get_autobuy_seller_id,
    _autobuy_vouch_format, _autobuy_seller_setup_note, gen_pid, _accounts,
    _pending_vouches, _AUTOBUY_SHOP_VIEW_REGISTERED
)
from core.bot import close_ticket
from utils.cog_shared import (
    bot, C, P, footer, send_log, try_dm, staff_check, register_module_commands,
)

class AddProductModal(discord.ui.Modal, title="➕  Add New Product"):
    p_name  = discord.ui.TextInput(label="Product Name",        placeholder="e.g. Netflix 4K Account")
    p_desc  = discord.ui.TextInput(label="Description",
                                   style=discord.TextStyle.paragraph,
                                   placeholder="Short description shown in the shop panel")
    p_price = discord.ui.TextInput(label="Price (USD)  —  e.g.  4.99  or  0.5",
                                   placeholder="0.50")
    p_cat   = discord.ui.TextInput(label="Category",            placeholder="e.g. Accounts, Keys, Services")
    p_dtype = discord.ui.TextInput(label="Delivery Type (link/password/code/custom)",
                                   placeholder="link / password / mail / code / custom",
                                   default="custom")

    async def on_submit(self, i: discord.Interaction):
        raw_price = self.p_price.value.strip().lstrip("$").strip()
        try:
            price = float(raw_price)
            if price < 0:
                raise ValueError
        except ValueError:
            await i.response.send_message(embed=discord.Embed(
                description="❌  Invalid price — enter a number like `4.99` or `0.5`.",
                color=C["danger"]), ephemeral=True)
            return
        dtype = self.p_dtype.value.strip().lower() or "custom"
        if dtype not in DELIVERY_TYPES:
            dtype = "custom"
        pid = gen_pid()
        s   = load_stock()
        s[pid] = {
            "name":          self.p_name.value.strip(),
            "description":   self.p_desc.value.strip(),
            "price":         price,
            "category":      self.p_cat.value.strip(),
            "delivery_type": dtype,
            "stock":         [],
            "sold":          0,
            "hidden":        False,
            "created_by":    str(i.user),
            "created_at":    datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }
        save_stock(s)
        e = discord.Embed(
            title="✅  Product Created",
            description=(
                f"**{self.p_name.value.strip()}** has been added to the shop.\n"
                f"Use **📥 Add Stock** in the shop panel to load delivery keys."
            ),
            color=C["success"],
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        e.add_field(name="🆔 Product ID",    value=f"`{pid}`",              inline=True)
        e.add_field(name="💰 Price",          value=f"${price:.2f} USD",     inline=True)
        e.add_field(name="🚚 Delivery Type",  value=DELIVERY_TYPES[dtype],   inline=True)
        e.add_field(name="📂 Category",       value=self.p_cat.value.strip() or "—", inline=True)
        e.add_field(name="📦 Stock",          value="0  (none yet)",         inline=True)
        e.set_footer(text=footer(f"Created by {i.user.display_name}"))
        await i.response.send_message(embed=e, ephemeral=True)


class AddStockModal(discord.ui.Modal, title="📥  Add Stock / Delivery Keys"):
    """
    Uses add_item() in __init__ so the PID can be pre-filled per-instance
    without mutating the shared class-level TextInput descriptor.
    """

    def __init__(self, pid: str | None = None):
        super().__init__()
        self._pid_in = discord.ui.TextInput(
            label="Product ID",
            placeholder="e.g. AB12CD  —  use ,productlist to see IDs",
            default=pid or "",
            required=False,
        )
        self._keys = discord.ui.TextInput(
            label="Keys  (one per line or pipe | separated)",
            style=discord.TextStyle.paragraph,
            placeholder=(
                "user@example.com:password123\n"
                "https://drive.google.com/file/xyz\n"
                "ACTIVATION-KEY-XXXX-YYYY\n"
                "OR: key1 ||| key2 ||| key3"
            ),
        )
        self.add_item(self._pid_in)
        self.add_item(self._keys)

    async def on_submit(self, i: discord.Interaction):
        s   = load_stock()
        pid = (self._pid_in.value or "").strip().upper()
        if not pid:
            await i.response.send_message(embed=discord.Embed(
                description="❌  Product ID is required.",
                color=C["danger"]), ephemeral=True)
            return
        if pid not in s:
            await i.response.send_message(embed=discord.Embed(
                description=f"❌  Product `{pid}` not found.\nUse `,productlist` to see valid IDs.",
                color=C["danger"]), ephemeral=True)
            return
        raw   = self._keys.value
        # Split by ||| (triple-pipe) to allow single | characters inside keys
        items = [x.strip() for x in (raw.split("|||") if "|||" in raw else raw.splitlines()) if x.strip()]
        if not items:
            await i.response.send_message(embed=discord.Embed(
                description="❌  No valid keys found — put each key on its own line or separate with `|`.",
                color=C["danger"]), ephemeral=True)
            return
        s[pid].setdefault("stock", []).extend(items)
        save_stock(s)
        total_now = len(s[pid]["stock"])
        e = discord.Embed(
            title="✅  Stock Added",
            description=f"**{s[pid]['name']}** — {len(items)} new key{'s' if len(items) != 1 else ''} loaded.",
            color=C["success"],
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        e.add_field(name="🆔 Product ID",  value=f"`{pid}`",       inline=True)
        e.add_field(name="➕ Keys Added",  value=str(len(items)),  inline=True)
        e.add_field(name="📦 Total Stock", value=str(total_now),   inline=True)
        e.set_footer(text=footer(f"Added by {i.user.display_name}"))
        await i.response.send_message(embed=e, ephemeral=True)


class EditProductModal(discord.ui.Modal, title="✏️  Edit Product"):
    pid_in = discord.ui.TextInput(label="Product ID",    placeholder="e.g. AB12CD")
    field  = discord.ui.TextInput(label="Field to edit",
                                  placeholder="name / description / price / price_inr / category / delivery_type")
    value  = discord.ui.TextInput(label="New value", style=discord.TextStyle.paragraph)

    async def on_submit(self, i: discord.Interaction):
        s   = load_stock()
        pid = self.pid_in.value.strip().upper()
        fld = self.field.value.strip().lower()
        val = self.value.value.strip()
        if pid not in s:
            await i.response.send_message(embed=discord.Embed(
                description=f"❌  `{pid}` not found.", color=C["danger"]), ephemeral=True)
            return
        if fld not in {"name", "description", "price", "price_inr", "category", "delivery_type"}:
            await i.response.send_message(embed=discord.Embed(
                description="❌  Valid fields: `name` `description` `price` `category` `delivery_type`",
                color=C["danger"]), ephemeral=True)
            return
        if fld == "price":
            try:
                val = float(val.lstrip("$").strip())
                if val < 0:
                    raise ValueError
            except ValueError:
                await i.response.send_message(embed=discord.Embed(
                    description="❌  Price must be a number like `4.99` or `0.5`.",
                    color=C["danger"]), ephemeral=True)
                return
        if fld == "price_inr":
            if val.lower() in ("", "none", "remove", "clear", "0"):
                s[pid].pop("price_inr", None)
                save_stock(s)
                await i.response.send_message(embed=discord.Embed(
                    description=f"✅  INR price removed from `{pid}`. UPI will fall back to USD value.",
                    color=C["success"]), ephemeral=True)
                return
            try:
                val = float(val.lstrip("₹").strip())
                if val <= 0:
                    raise ValueError
            except ValueError:
                await i.response.send_message(embed=discord.Embed(
                    description="❌  INR price must be a positive number e.g. `499` or `99.50`.",
                    color=C["danger"]), ephemeral=True)
                return

        if fld == "delivery_type":
            val = val.lower()
            if val not in DELIVERY_TYPES:
                await i.response.send_message(embed=discord.Embed(
                    description=f"❌  Must be one of: {', '.join(DELIVERY_TYPES.keys())}",
                    color=C["danger"]), ephemeral=True)
                return
        s[pid][fld] = val
        save_stock(s)
        await i.response.send_message(embed=discord.Embed(
            description=f"✅  `{fld}` of `{pid}` → `{val}`",
            color=C["success"]), ephemeral=True)


class DeleteProductModal(discord.ui.Modal, title="🗑️  Delete Product"):
    pid_in  = discord.ui.TextInput(label="Product ID to DELETE", placeholder="e.g. AB12CD")
    confirm = discord.ui.TextInput(label="Type CONFIRM to delete", placeholder="CONFIRM")

    async def on_submit(self, i: discord.Interaction):
        if self.confirm.value.strip().upper() != "CONFIRM":
            await i.response.send_message(embed=discord.Embed(
                description="❌  Type `CONFIRM` exactly.", color=C["danger"]), ephemeral=True)
            return
        s   = load_stock()
        pid = self.pid_in.value.strip().upper()
        if pid not in s:
            await i.response.send_message(embed=discord.Embed(
                description=f"❌  `{pid}` not found.", color=C["danger"]), ephemeral=True)
            return
        name = s.pop(pid)["name"]
        save_stock(s)
        await i.response.send_message(embed=discord.Embed(
            description=f"🗑️  **{name}** (`{pid}`) deleted.",
            color=C["success"]), ephemeral=True)


# ── Payment helper buttons (QR resend + paste details) ────────────────────────

class PaymentInfoView(discord.ui.View):
    """Two helper buttons attached to every AutoBuy payment embed.

    Not persistent — lives for the 2-hour payment window only.
    """

    def __init__(self, addr: str, crypto_amt: float, sym: str, uri: str):
        super().__init__(timeout=7200)   # 2 hours — matches payment expiry
        self._addr       = addr
        self._crypto_amt = crypto_amt
        self._sym        = sym
        self._uri        = uri

    # ── helper: precision-formatted amount ───────────────────────────────────
    def _fmt_amt(self) -> str:
        if self._sym == "USDT":
            return f"{self._crypto_amt:.6f}"
        if self._sym == "SOL":
            return f"{self._crypto_amt:.9f}"
        return f"{self._crypto_amt:.8f}"

    # ── Button 1: resend the QR code as a standalone image ───────────────────
    @discord.ui.button(label="📱  Payment QR Code", style=discord.ButtonStyle.secondary, row=0)
    async def show_qr(self, i: discord.Interaction, _: discord.ui.Button):
        await i.response.defer(thinking=True)
        qr = make_qr(self._uri, f"{self._sym.lower()}_qr_popup.png")
        await i.followup.send(
            content=(
                f"📱  **Scan with your {self._sym} wallet app**\n"
                f"Amount: **{self._fmt_amt()} {self._sym}**"
            ),
            file=qr,
        )

    # ── Button 2: send address + amount as plain copyable text ───────────────
    @discord.ui.button(label="📋  Paste Details", style=discord.ButtonStyle.primary, row=0)
    async def paste_details(self, i: discord.Interaction, _: discord.ui.Button):
        await i.response.send_message(
            f"{self._addr}\n{self._fmt_amt()}",
        )


# ── AutoBuy payment view (currency picker + cancel) ───────────────────────────

class AutoBuyPayView(discord.ui.View):
    """Persistent view pinned in every AutoBuy ticket — no constructor args needed."""

    def __init__(self):
        super().__init__(timeout=None)

    async def _handle_currency(self, interaction: discord.Interaction, sym: str) -> None:
        # Find the pending order for this channel
        orders   = load_orders()
        order_id = None
        order    = None
        for oid, o in orders.items():
            if o.get("channel_id") == interaction.channel.id and o.get("status") == "pending":
                order_id = oid
                order    = o
                break

        if not order:
            await interaction.response.send_message(embed=discord.Embed(
                description="❌  No pending order found in this channel.",
                color=C["danger"]), ephemeral=True)
            return

        if interaction.user.id != order["buyer_id"]:
            await interaction.response.send_message(embed=discord.Embed(
                description="❌  This is not your order!", color=C["danger"]), ephemeral=True)
            return

        if order.get("currency"):
            await interaction.response.send_message(embed=discord.Embed(
                description=(
                    f"⚠️  Payment currency already set to **{order['currency']}**.\n"
                    f"Waiting for your **{order['expected_crypto']:.8f} {order['currency']}** payment…"
                ),
                color=C["warn"]), ephemeral=True)
            return

        await interaction.response.defer()

        prices = await _shop_prices()
        price  = prices.get(sym)
        if not price:
            await interaction.followup.send(embed=discord.Embed(
                description=f"❌  Could not fetch live {sym}/USD price. Please try again in a moment.",
                color=C["danger"]), ephemeral=True)
            return

        usd        = order["price_usd"]
        crypto_amt = _usd_to_crypto(usd, sym, prices)
        if not crypto_amt:
            await interaction.followup.send(embed=discord.Embed(
                description="❌  Price conversion failed. Try again.", color=C["danger"]),
                ephemeral=True)
            return

        winfo   = SHOP_WALLETS[sym]
        addr    = winfo["address"]
        expires = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=2)

        # Persist currency choice
        orders[order_id]["currency"]        = sym
        orders[order_id]["expected_crypto"] = crypto_amt
        orders[order_id]["expires_at"]      = expires.isoformat()
        save_orders(orders)

        # Build payment URI for QR code
        if sym == "USDT":
            usdt_contract = "0xdAC17F958D2ee523a2206206994597C13D831ec7"
            uri = f"ethereum:{usdt_contract}/transfer?address={addr}&uint256={int(crypto_amt * 1_000_000)}"
        elif sym == "SOL":
            uri = f"solana:{addr}?amount={crypto_amt:.9f}"
        elif sym == "LTC":
            uri = f"litecoin:{addr}?amount={crypto_amt:.8f}"
        else:  # BTC
            uri = f"bitcoin:{addr}?amount={crypto_amt:.8f}"

        qr_file = make_qr(uri, f"{sym.lower()}_pay.png")

        expire_ts_pay = int(expires.timestamp())

        pay_e = discord.Embed(
            title=f"{winfo['emoji']}  Payment Instructions  ·  {winfo['name']} ({sym})",
            description=(
                f"Send **exactly** the amount below to the wallet address shown.\n"
                f"Scan the QR code or copy manually. Payment is detected **automatically**."
            ),
            color=winfo["color"],
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        pay_e.add_field(
            name="💸  Amount to Send",
            value=f"```\n{crypto_amt:.8f} {sym}\n```",
            inline=False,
        )
        pay_e.add_field(
            name="📬  Wallet Address",
            value=f"```\n{addr}\n```",
            inline=False,
        )
        pay_e.add_field(name="💵  USD Value",  value=f"${usd:.2f}",            inline=True)
        pay_e.add_field(name="📈  Live Rate",  value=f"1 {sym} = ${price:,.4f}", inline=True)
        pay_e.add_field(name="⏰  Expires",    value=f"<t:{expire_ts_pay}:R>",  inline=True)
        pay_e.add_field(
            name="⚡  After Sending",
            value=(
                "Your payment is monitored in real-time.\n"
                "Product keys will arrive in your **DMs** the **instant** it confirms.\n"
                "🤖  No staff needed · No waiting · Fully automated"
            ),
            inline=False,
        )
        pay_e.set_image(url=f"attachment://{sym.lower()}_pay.png")
        pay_e.set_footer(text=footer("Real-Time Detection  ·  Auto-Delivery  ·  Zero Manual Steps"))
        await interaction.followup.send(
            embed=pay_e,
            file=qr_file,
            view=PaymentInfoView(addr, crypto_amt, sym, uri),
        )

    # ── currency buttons  (row 0: LTC + BTC  |  row 1: SOL + USDT) ──
    @discord.ui.button(label="🪙  Litecoin (LTC)",  style=discord.ButtonStyle.secondary,
                       custom_id="abpay:ltc",  row=0)
    async def ltc_btn(self, i: discord.Interaction, _):
        await self._handle_currency(i, "LTC")

    @discord.ui.button(label="₿  Bitcoin (BTC)",    style=discord.ButtonStyle.primary,
                       custom_id="abpay:btc",  row=0)
    async def btc_btn(self, i: discord.Interaction, _):
        await self._handle_currency(i, "BTC")

    @discord.ui.button(label="◎  Solana (SOL)",     style=discord.ButtonStyle.success,
                       custom_id="abpay:sol",  row=1)
    async def sol_btn(self, i: discord.Interaction, _):
        await self._handle_currency(i, "SOL")

    @discord.ui.button(label="💵  Tether (USDT)",   style=discord.ButtonStyle.success,
                       custom_id="abpay:usdt", row=1)
    async def usdt_btn(self, i: discord.Interaction, _):
        await self._handle_currency(i, "USDT")

    @discord.ui.button(label="💳  UPI Payment (Manual Delivery)",
                       style=discord.ButtonStyle.primary,
                       custom_id="abpay:upi", row=1)
    async def upi_btn(self, i: discord.Interaction, _):
        await self._handle_upi(i)

    async def _handle_upi(self, interaction: discord.Interaction) -> None:
        orders   = load_orders()
        order_id = None
        order    = None
        for oid, o in orders.items():
            if o.get("channel_id") == interaction.channel.id and o.get("status") == "pending":
                order_id = oid
                order    = o
                break

        if not order:
            await interaction.response.send_message(embed=discord.Embed(
                description="❌  No pending order found in this channel.",
                color=C["danger"]), ephemeral=True)
            return

        if interaction.user.id != order["buyer_id"]:
            await interaction.response.send_message(embed=discord.Embed(
                description="❌  This is not your order!", color=C["danger"]), ephemeral=True)
            return

        if order.get("currency"):
            await interaction.response.send_message(embed=discord.Embed(
                description=f"⚠️  Payment method already set to **{order['currency']}**. Waiting for delivery…",
                color=C["warn"]), ephemeral=True)
            return

        usd        = order["price_usd"]
        inr_amount = order.get("price_inr") or usd  # admin-set INR price; fallback = USD value
        upi_id     = "shoryaps2006@okhdfcbank"

        orders[order_id]["currency"]  = "UPI"
        orders[order_id]["status"]    = "pending_upi"
        orders[order_id]["price_inr"] = inr_amount   # snapshot at payment time
        save_orders(orders)

        upi_e = discord.Embed(
            title="💳  UPI Payment Instructions",
            description=(
                f"Send exactly **₹{inr_amount:.2f} INR**"
                + ("" if order.get("price_inr") else " *(approx.)*")
                + f" to the UPI ID below.\n\n"
                "After paying, share a **screenshot** here and staff will "
                "verify and **manually deliver** your product.\n"
                "⏳  Typical delivery: **under 5 minutes** after payment."
            ),
            color=0x1ABC9C,
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        upi_e.add_field(
            name="💳  UPI ID",
            value="```" + "\n" + upi_id + "\n" + "```",
            inline=False,
        )
        upi_e.add_field(name="💳  Amount (INR)", value=f"₹{inr_amount:.2f}",        inline=True)
        upi_e.add_field(name="💰  Amount (USD)", value=f"${usd:.2f}",               inline=True)
        upi_e.add_field(name="🛒  Product",      value=order.get("product_id", "?"), inline=True)
        upi_e.add_field(
            name="⚡  Steps",
            value=(
                "1️⃣  Open PhonePe / GPay / Paytm\n"
                "2️⃣  Send to the UPI ID above\n"
                "3️⃣  Screenshot the confirmation\n"
                "4️⃣  Share it here — staff will deliver shortly"
            ),
            inline=False,
        )
        upi_e.set_footer(text=footer("UPI  ·  Manual Delivery  ·  Staff will assist shortly"))
        await interaction.response.send_message(embed=upi_e)

        guild    = interaction.guild
        ab_staff      = guild.get_role(AUTOBUY_STAFF_ROLE_ID) if guild else None
        member        = guild.get_member(order["buyer_id"]) if guild else None
        buyer_mention = member.mention if member else f"<@{order['buyer_id']}>"
        notif_e  = discord.Embed(
            title="\U0001f514  UPI Order \u2014 Manual Delivery Needed",
            description=(
                f"{buyer_mention} "
                f"selected UPI for order `{order_id}`\n\n"
                "Verify their payment screenshot, then type `,deliver` in this channel — keys will be auto-delivered from stock instantly."
            ),
            color=C["warn"],
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        notif_e.add_field(name="🛒  Product",  value=order.get("product_id", "?"), inline=True)
        notif_e.add_field(name="💳  INR",      value=f"₹{inr_amount:.2f}",         inline=True)
        notif_e.add_field(name="💰  USD",      value=f"${usd:.2f}",                inline=True)
        notif_e.add_field(name="🆔  Order ID", value=f"`{order_id}`",               inline=True)
        notif_e.set_footer(text=footer("Type ,deliver once payment confirmed — auto-delivers from stock"))
        await interaction.channel.send(
            content=ab_staff.mention if ab_staff else "",
            embed=notif_e,
        )

    @discord.ui.button(label="✖️  Cancel Order",    style=discord.ButtonStyle.danger,
                       custom_id="abpay:cancel", row=2)
    async def cancel_btn(self, i: discord.Interaction, _):
        orders   = load_orders()
        order_id = None
        order    = None
        for oid, o in orders.items():
            if o.get("channel_id") == i.channel.id:
                order_id = oid
                order    = o
                break
        if order:
            if (i.user.id != order.get("buyer_id")
                    and not i.user.guild_permissions.manage_guild
                    and i.guild.get_role(STAFF_ROLE_ID) not in i.user.roles):
                await i.response.send_message(embed=discord.Embed(
                    description="❌  Only the buyer or staff can cancel this order.",
                    color=C["danger"]), ephemeral=True)
                return
            if order_id:
                orders[order_id]["status"] = "cancelled"
                save_orders(orders)
        await i.response.send_message(embed=discord.Embed(
            title="✖️  Order Cancelled",
            description="Your order has been cancelled. This ticket will close in **5 seconds**…",
            color=C["warn"]))
        await asyncio.sleep(5)
        await close_ticket(i.channel, i.user, i.guild)

    @discord.ui.button(label="🔒  Close Ticket",    style=discord.ButtonStyle.secondary,
                       custom_id="abpay:close", row=2)
    async def close_btn(self, i: discord.Interaction, _):
        await i.response.send_message(embed=discord.Embed(
            description="🔒  Closing this ticket in **5 seconds** …", color=C["warn"]))
        await asyncio.sleep(5)
        await close_ticket(i.channel, i.user, i.guild)


# ── AutoBuy Manual Delivery (UPI) — handled via ,deliver command ─────────────────

# ── AutoBuy ticket creation ───────────────────────────────────────────────────

async def create_autobuy_ticket(self, member: discord.Member, guild: discord.Guild,
                                pid: str, p: dict, qty: int = 1):
    cat   = discord.utils.get(guild.categories, name=TICKET_CATEGORY)
    slug  = f"buy-{pid.lower()}-{member.name.lower().replace(' ', '-')[:16]}"

    if discord.utils.get(guild.text_channels, name=slug):
        return None

    staff = guild.get_role(AUTOBUY_STAFF_ROLE_ID)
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

    ch = await guild.create_text_channel(
        slug, category=cat, overwrites=ow,
        topic=f"🤖 AutoBuy · {p['name']} · {member} ({member.id})")

    order_id = gen_pid()
    now      = datetime.datetime.now(datetime.timezone.utc)
    expires  = now + datetime.timedelta(hours=2)
    total       = p["price"] * qty
    inr_unit    = p.get("price_inr")
    total_inr   = round(inr_unit * qty, 2) if inr_unit else None

    # Persist order
    orders = load_orders()
    orders[order_id] = {
        "channel_id":      ch.id,
        "guild_id":        guild.id,
        "buyer_id":        member.id,
        "product_id":      pid,
        "qty":             qty,
        "price_inr":       total_inr,
        "price_usd":       total,
        "currency":        None,
        "expected_crypto": None,
        "created_at":      now.isoformat(),
        "expires_at":      expires.isoformat(),
        "status":          "pending",
        "payment_tx":      None,
    }
    save_orders(orders)

    # Also register in tickets dict
    data = load_data()
    data.setdefault("tickets", {})[str(ch.id)] = {
        "opener_id":   member.id,
        "opener_name": str(member),
        "opened_at":   now.isoformat(),
        "guild_id":    guild.id,
        "type":        "autobuy",
        "product_id":  pid,
        "order_id":    order_id,
        "qty":         qty,
    }
    save_data(data)

    dtype = DELIVERY_TYPES.get(p.get("delivery_type", "custom"), "📦 Custom")
    cnt   = len(p.get("stock", []))

    expire_ts = int(expires.timestamp())

    e = discord.Embed(
        title="🤖  AutoBuy Order Confirmed",
        description=(
            f"Welcome, {member.mention}! Your automated order has been created. 🎉\n\n"
            "**Select your payment currency using the buttons below.**\n"
            "You'll instantly receive the exact crypto amount, wallet address and a QR code.\n\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
        ),
        color=0xF1C40F,
        timestamp=now,
    )
    e.set_author(name=f"AutoBuy Shop  ·  {guild.name}",
                 icon_url=guild.icon.url if guild.icon else None)
    e.set_thumbnail(url=member.display_avatar.url)
    e.add_field(name="🛍️  Product",    value=p["name"],                inline=True)
    e.add_field(name="🔢  Quantity",   value=f"×{qty}",                inline=True)
    e.add_field(name="💵  Total",      value=f"**${total:.2f} USD**",  inline=True)
    e.add_field(name="🚚  Delivery",   value=dtype,                    inline=True)
    e.add_field(name="📦  In Stock",   value=f"{cnt} units",           inline=True)
    e.add_field(name="⏰  Expires",    value=f"<t:{expire_ts}:R>",     inline=True)
    e.add_field(name="🔑  Order ID",   value=f"`{order_id}`",          inline=False)
    e.add_field(
        name="⚡  How it works",
        value=(
            "1️⃣  Pick a currency below\n"
            "2️⃣  Send the exact crypto amount shown\n"
            "3️⃣  Payment is detected **automatically** in real-time\n"
            "4️⃣  Product keys land in your **DMs** the instant it confirms\n"
            "🤖  **Zero staff. Zero waiting. Fully automated.**"
        ),
        inline=False,
    )
    e.set_footer(text=footer(f"Order {order_id}  ·  Powered by AutoBuy"))
    e.set_image(url="attachment://blood_oath.gif")

    _gif = discord.File(BANNER_GIF, filename="blood_oath.gif")
    await ch.send(
        content=f"{member.mention} {staff.mention if staff else ''}",
        embed=e,
        view=AutoBuyPayView(),
        file=_gif,
    )

    log_e = discord.Embed(title="🤖  AutoBuy Order Created", color=C["gold"],
                          timestamp=now)
    log_e.add_field(name="Buyer",    value=f"{member} (`{member.id}`)")
    log_e.add_field(name="Product",  value=f"`{pid}` · {p['name']}")
    log_e.add_field(name="Qty",      value=str(qty))
    log_e.add_field(name="USD",      value=f"${total:.2f}")
    log_e.add_field(name="Order ID", value=f"`{order_id}`")
    log_e.add_field(name="Channel",  value=ch.mention)
    log_e.set_footer(text=footer())
    await send_log(guild, log_e)
    return ch


# ── AutoBuy quantity selection ─────────────────────────────────────────────────

class AutoBuyQtyModal(discord.ui.Modal, title="\U0001f6d2  How many units?"):
    """Pops up when a buyer clicks Buy Now — asks quantity, validates
    against live stock, then creates the AutoBuy ticket with the correct qty.
    """
    def __init__(self, pid: str, p: dict):
        super().__init__()
        self._pid = pid
        self._p   = p
        self._qty_in = discord.ui.TextInput(
            label=f"Quantity (max {len(p.get('stock', []))} in stock)",
            placeholder="e.g.  1",
            default="1",
            max_length=3,
            required=True,
        )
        self.add_item(self._qty_in)

    async def on_submit(self, i: discord.Interaction):
        try:
            qty = int(self._qty_in.value.strip())
            if qty < 1:
                raise ValueError
        except ValueError:
            await i.response.send_message(embed=discord.Embed(
                description="❌  Enter a whole number ≥ 1 (e.g. `1`, `2`).",
                color=C["danger"]), ephemeral=True)
            return

        # Re-read from disk so we always have the freshest stock count.
        s     = load_stock()
        p     = _normalise_autobuy_product(
            self._pid,
            s.get(self._pid, self._p) if isinstance(s, dict) else self._p,
        )
        avail = len(p.get("stock", []))

        if avail == 0:
            await i.response.send_message(embed=discord.Embed(
                title="❌  Out of Stock",
                description=f"**{p['name']}** just went out of stock. Try again later.",
                color=C["danger"]), ephemeral=True)
            return

        if qty > avail:
            await i.response.send_message(embed=discord.Embed(
                description=(
                    f"❌  Only **{avail}** unit{'s' if avail != 1 else ''} in stock — "
                    f"you requested **{qty}**. Lower your quantity."
                ),
                color=C["danger"]), ephemeral=True)
            return

        usd_total  = p["price"] * qty
        inr_unit   = p.get("price_inr")
        inr_total  = round(inr_unit * qty, 2) if inr_unit else None
        price_line = f"**${usd_total:.2f} USD**"
        if inr_total:
            price_line += f"  ·  **₹{inr_total:.2f} INR** *(UPI)*"

        await i.response.defer(ephemeral=True)

        ch = await create_autobuy_ticket(i.user, i.guild, self._pid, p, qty=qty)
        if ch is None:
            slug     = f"buy-{self._pid.lower()}-{i.user.name.lower().replace(' ', '-')[:16]}"
            existing = discord.utils.get(i.guild.text_channels, name=slug)
            await i.followup.send(embed=discord.Embed(
                title="⚠️  Existing Order",
                description=(
                    f"You already have an open ticket for **{p['name']}**.\n"
                    f"Go to {existing.mention if existing else '`your open ticket channel`'} "
                    "to complete or cancel it first."
                ),
                color=C["warn"]), ephemeral=True)
            return

        await i.followup.send(embed=discord.Embed(
            title="✅  Order Created!",
            description=(
                f"\U0001f6d2  **×{qty}  {p['name']}** · {price_line}\n\n"
                f"Your AutoBuy ticket is ready: {ch.mention}\n\n"
                "\U0001f4b3 **UPI** — pick UPI in the ticket then share your payment screenshot.\n"
                "\U0001fa99₿◎U0001f4b5 **Crypto** — instant automated delivery. \U0001f680"
            ),
            color=C["success"]), ephemeral=True)


# ── Shop panel view ───────────────────────────────────────────────────────────

def _admin_only(i: discord.Interaction) -> bool:
    guild = getattr(i, "guild", None)
    member = getattr(i, "user", None)
    if guild is None or member is None:
        return False
    if getattr(member.guild_permissions, "administrator", False):
        return True
    role = guild.get_role(AUTOBUY_STAFF_ROLE_ID)
    return bool(role and role in getattr(member, "roles", []))

class AutoBuyShopView(discord.ui.View):
    def __init__(self, products: list[tuple[str, dict]]):
        super().__init__(timeout=None)
        self.products = products
        self.idx      = 0

    def _reload(self):
        self.products = _autobuy_products()
        if self.products:
            self.idx = min(self.idx, len(self.products) - 1)
        else:
            self.idx = 0

    def _cur(self) -> tuple[str, dict] | None:
        if not self.products:
            return None
        return self.products[self.idx]

    async def _no_products(self, i: discord.Interaction) -> bool:
        if not self.products:
            await i.response.send_message(embed=discord.Embed(
                description="❌  No products in the shop yet. Add one with **➕ Add Product**.",
                color=C["danger"]), ephemeral=True)
            return True
        return False

    # ── Row 0: navigation ────────────────────────────────────────────────────
    @discord.ui.button(label="◀  Prev", style=discord.ButtonStyle.secondary,
                       custom_id="abshop:prev", row=0)
    async def prev_btn(self, i: discord.Interaction, _):
        self._reload()
        if await self._no_products(i):
            return
        self.idx = (self.idx - 1) % len(self.products)
        pid, p   = self._cur()
        await i.response.edit_message(
            embed=autobuy_product_embed(pid, p, self.idx, len(self.products)), view=self)

    @discord.ui.button(label="Next  ▶", style=discord.ButtonStyle.secondary,
                       custom_id="abshop:next", row=0)
    async def next_btn(self, i: discord.Interaction, _):
        self._reload()
        if await self._no_products(i):
            return
        self.idx = (self.idx + 1) % len(self.products)
        pid, p   = self._cur()
        await i.response.edit_message(
            embed=autobuy_product_embed(pid, p, self.idx, len(self.products)), view=self)

    @discord.ui.button(label="🔄  Refresh", style=discord.ButtonStyle.primary,
                       custom_id="abshop:refresh", row=0)
    async def refresh_btn(self, i: discord.Interaction, _):
        self._reload()
        if await self._no_products(i):
            return
        pid, p = self._cur()
        await i.response.edit_message(
            embed=autobuy_product_embed(pid, p, self.idx, len(self.products)), view=self)

    # ── Row 1: buy ────────────────────────────────────────────────────────────
    @discord.ui.button(label="🛒  Buy Now  —  Instant Auto-Delivery",
                       style=discord.ButtonStyle.success,
                       custom_id="abshop:buy", row=1)
    async def buy_btn(self, i: discord.Interaction, _):
        self._reload()
        if await self._no_products(i):
            return
        pid, p = self._cur()
        if not p.get("stock"):
            await i.response.send_message(embed=discord.Embed(
                title="❌  Out of Stock",
                description=(
                    f"**{p['name']}** is currently out of stock.\n"
                    "Please check back later or browse other products."
                ),
                color=C["danger"]), ephemeral=True)
            return
        # qty modal validates stock, calculates price, creates ticket
        await i.response.send_modal(AutoBuyQtyModal(pid, p))

    # ── Row 2: admin tools (left) ─────────────────────────────────────────────
    @discord.ui.button(label="➕  Add Product",   style=discord.ButtonStyle.secondary,
                       custom_id="abshop:add", row=2)
    async def add_btn(self, i: discord.Interaction, _):
        if not _admin_only(i):
            await i.response.send_message(embed=discord.Embed(
                description="❌  Administrator permission required.", color=C["danger"]),
                ephemeral=True)
            return
        await i.response.send_modal(AddProductModal())

    @discord.ui.button(label="📥  Add Stock",     style=discord.ButtonStyle.primary,
                       custom_id="abshop:stock", row=2)
    async def stock_btn(self, i: discord.Interaction, _):
        if not _admin_only(i):
            await i.response.send_message(embed=discord.Embed(
                description="❌  Administrator permission required.", color=C["danger"]),
                ephemeral=True)
            return
        # Pre-fill the Product ID from whichever product is currently displayed
        cur = self._cur()
        await i.response.send_modal(AddStockModal(pid=cur[0] if cur else None))

    @discord.ui.button(label="✏️  Edit",          style=discord.ButtonStyle.secondary,
                       custom_id="abshop:edit", row=2)
    async def edit_btn(self, i: discord.Interaction, _):
        if not _admin_only(i):
            await i.response.send_message(embed=discord.Embed(
                description="❌  Administrator permission required.", color=C["danger"]),
                ephemeral=True)
            return
        await i.response.send_modal(EditProductModal())

    @discord.ui.button(label="🗑️  Delete",        style=discord.ButtonStyle.danger,
                       custom_id="abshop:del", row=2)
    async def del_btn(self, i: discord.Interaction, _):
        if not _admin_only(i):
            await i.response.send_message(embed=discord.Embed(
                description="❌  Administrator permission required.", color=C["danger"]),
                ephemeral=True)
            return
        await i.response.send_modal(DeleteProductModal())


# ── Emoji / sticker stealing ─────────────────────────────────────────────────

_STEAL_EMOJI_URL_RE = re.compile(
    r"^https?://(?:cdn|media)\.discordapp\.com/emojis/"
    r"(?P<id>\d+)\.(?P<ext>png|gif|webp)(?:\?[^\s]*)?$",
    re.IGNORECASE,
)


def _steal_asset_name(name: str | None, fallback: str = "stolen_emoji") -> str:
    """Make a Discord-safe name for a copied emoji or sticker."""
    cleaned = re.sub(r"[^A-Za-z0-9_]", "_", name or "").strip("_")
    cleaned = cleaned[:32]
    if len(cleaned) < 2:
        cleaned = fallback
    return cleaned[:32]


async def _download_steal_source(self, raw_value: str) -> tuple[str, str, bool, bytes]:
    """Resolve a custom emoji or CDN URL and download its source bytes."""
    raw_value = raw_value.strip()
    url_match = _STEAL_EMOJI_URL_RE.fullmatch(raw_value)

    if url_match:
        emoji_id = int(url_match.group("id"))
        extension = url_match.group("ext").lower()
        source_name = f"stolen_{emoji_id}"
        animated = extension == "gif"
    else:
        parsed = discord.PartialEmoji.from_str(raw_value)
        if parsed.id is None:
            raise ValueError(
                "Send a custom Discord emoji such as `<:name:id>` or its Discord CDN URL."
            )
        emoji_id = int(parsed.id)
        source_name = parsed.name or f"stolen_{emoji_id}"
        animated = bool(parsed.animated)
        extension = "gif" if animated else "png"

    url = f"https://cdn.discordapp.com/emojis/{emoji_id}.{extension}?size=1024&quality=lossless"
    try:
        timeout = aiohttp.ClientTimeout(total=15)
        async with aiohttp.ClientSession(
            headers={"User-Agent": "AutoBuyBot/1.0"}
        ) as session:
            async with session.get(url, timeout=timeout) as response:
                if response.status != 200:
                    raise ValueError(
                        f"Discord CDN returned HTTP {response.status} for that emoji."
                    )
                data = await response.read()
    except aiohttp.ClientError as exc:
        raise ValueError("The emoji could not be downloaded from Discord.") from exc

    if not data:
        raise ValueError("Discord returned an empty emoji file.")
    if len(data) > 5 * 1024 * 1024:
        raise ValueError("That emoji file is too large to copy safely.")
    return _steal_asset_name(source_name), url, animated, data




class AutoBuy(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.payment_watcher.start()
        self.autobuy_vouch_reminder.start()

    def cog_unload(self):
        self.payment_watcher.cancel()
        self.autobuy_vouch_reminder.cancel()

@tasks.loop(seconds=30)
async def payment_watcher():
    orders = load_orders()
    now    = datetime.datetime.now(datetime.timezone.utc)

    # ── Collect ALL used tx hashes from the full order history ───────────
    # This is the first line of defence: any tx already assigned to any order
    # (pending, delivered, expired, cancelled, out_of_stock) is permanently
    # blocked from triggering a second delivery.
    used_hashes: set[str] = set(_seen_tx)
    for o in orders.values():
        tx = o.get("payment_tx")
        if tx:
            used_hashes.add(tx)
            _seen_tx.add(tx)   # keep in-memory set in sync

    # ── Bucket active orders by currency; collect expired ones ───────────
    by_sym: dict[str, list[tuple[str, float, str]]] = {s: [] for s in SHOP_WALLETS}
    to_expire: list[str] = []

    for oid, o in orders.items():
        if o.get("status") != "pending":
            continue
        if not o.get("currency"):          # buyer hasn't chosen currency yet
            continue
        sym = o["currency"]
        try:
            exp = datetime.datetime.fromisoformat(o["expires_at"])
        except (KeyError, ValueError):
            continue
        if now > exp:
            to_expire.append(oid)
            continue
        if sym in by_sym:
            by_sym[sym].append((oid, float(o["expected_crypto"]), o["created_at"]))

    # ── Handle expired orders ─────────────────────────────────────────────
    for oid in to_expire:
        orders[oid]["status"] = "expired"
        guild   = bot.get_guild(orders[oid]["guild_id"])
        channel = guild.get_channel(orders[oid]["channel_id"]) if guild else None
        if channel:
            try:
                await channel.send(embed=discord.Embed(
                    title="⏰  Order Expired",
                    description=(
                        "Your order expired (2 hours without confirmed payment).\n"
                        "Open a new ticket to try again. Closing this channel in 60 seconds."
                    ),
                    color=C["danger"],
                ))
                await asyncio.sleep(60)
                await close_ticket(channel, bot.user, guild)
            except Exception:
                pass
    if to_expire:
        save_orders(orders)

    # ── Poll blockchains for each active currency ─────────────────────────
    # LTC + SOL use the reliable verify helpers (litecoinspace/multi-RPC).
    # BTC + USDT keep the existing BlockCypher / Etherscan checkers.
    # all_hits carries (order_id, tx_hash, sym, received_crypto) so the
    # delivery function can display the actual received USD amount.
    all_hits: list[tuple[str, str, str, float]] = []  # (oid, tx_hash, sym, recv)

    def _order_ts(created_at_str: str) -> float:
        try:
            dt = datetime.datetime.fromisoformat(created_at_str)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=datetime.timezone.utc)
            return dt.timestamp()
        except Exception:
            return 0.0

    for sym, pending in by_sym.items():
        if not pending:
            continue
        addr = SHOP_WALLETS[sym]["address"]

        try:
            # ── LTC — litecoinspace primary, blockcypher fallback ──────────
            if sym == "LTC":
                raw_txs    = await _verify_ltc_txs(addr)
                oldest_ts  = min(_order_ts(p[2]) for p in pending)
                matched_tx: set[str] = set()

                for tx in raw_txs:
                    txid = tx.get("txid", "")
                    if not txid or txid in used_hashes or txid in matched_tx:
                        continue
                    recv  = tx.get("amount", 0.0)
                    tx_ts = tx.get("timestamp") or 0
                    if recv <= 0:
                        continue
                    if tx_ts and tx_ts < oldest_ts - 120:
                        continue  # older than every pending order

                    matched_oid = None
                    for oid, exp_amt, created_at_str in pending:
                        if tx_ts and tx_ts < _order_ts(created_at_str) - 120:
                            continue  # tx is before this specific order
                        tol = max(exp_amt * 0.03, 1e-8)
                        if abs(recv - exp_amt) <= tol:
                            matched_oid = oid
                            break

                    if matched_oid:
                        all_hits.append((matched_oid, txid, sym, recv))
                        matched_tx.add(txid)
                    else:
                        # Wrong amount — notify buyer once per tx
                        await _warn_wrong_amount(sym, txid, recv, pending, used_hashes)

            # ── SOL — multiple RPC fallback ────────────────────────────────
            elif sym == "SOL":
                oldest_ts = min(_order_ts(p[2]) for p in pending)
                raw_txs   = await _verify_sol_txs(addr, oldest_ts)
                matched_tx = set()

                for tx in raw_txs:
                    sig   = tx.get("sig", "")
                    if not sig or sig in used_hashes or sig in matched_tx:
                        continue
                    recv  = tx.get("amount", 0.0)
                    tx_ts = tx.get("timestamp") or 0
                    if recv <= 0:
                        continue

                    matched_oid = None
                    for oid, exp_amt, created_at_str in pending:
                        if tx_ts and tx_ts < _order_ts(created_at_str) - 120:
                            continue
                        tol = max(exp_amt * 0.03, 1e-9)
                        if abs(recv - exp_amt) <= tol:
                            matched_oid = oid
                            break

                    if matched_oid:
                        all_hits.append((matched_oid, sig, sym, recv))
                        matched_tx.add(sig)
                    else:
                        await _warn_wrong_amount(sym, sig, recv, pending, used_hashes)

            # ── BTC — BlockCypher — MANUAL VERIFY REQUIRED ────────────────
            elif sym == "BTC":
                hits_bc = await _check_blockcypher(sym, addr, pending, used_hashes)
                cur_orders = load_orders()
                for oid, tx_hash in hits_bc:
                    if tx_hash in _seen_tx:
                        continue
                    fresh_o = cur_orders.get(oid, {})
                    if fresh_o.get("status") not in ("pending",):
                        continue
                    _seen_tx.add(tx_hash)
                    used_hashes.add(tx_hash)
                    cur_orders[oid]["status"]     = "pending_verify"
                    cur_orders[oid]["payment_tx"] = tx_hash
                    save_orders(cur_orders)
                    _ch = bot.get_channel(fresh_o.get("channel_id", 0))
                    if _ch:
                        _staff = _ch.guild.get_role(AUTOBUY_STAFF_ROLE_ID) if _ch.guild else None
                        exp = float(fresh_o.get("expected_crypto") or 0)
                        try:
                            await _ch.send(
                                content=_staff.mention if _staff else "",
                                embed=discord.Embed(
                                    title="💰  BTC Payment Detected — Staff Verification Required",
                                    description=(
                                        f"A **BTC** payment of `{exp:.8f} BTC` was detected "
                                        f"(TX: `{tx_hash[:30]}…`).\n\n"
                                        "Please verify on the blockchain explorer, then type "
                                        "`,deliver` in this channel to release the keys."
                                    ),
                                    color=C["warn"],
                                    timestamp=datetime.datetime.now(datetime.timezone.utc),
                                )
                            )
                        except Exception:
                            pass

            # ── USDT — Etherscan — MANUAL VERIFY REQUIRED ─────────────────
            elif sym == "USDT":
                hits_usdt = await _check_usdt(addr, pending, used_hashes)
                cur_orders = load_orders()
                for oid, tx_hash in hits_usdt:
                    if tx_hash in _seen_tx:
                        continue
                    fresh_o = cur_orders.get(oid, {})
                    if fresh_o.get("status") not in ("pending",):
                        continue
                    _seen_tx.add(tx_hash)
                    used_hashes.add(tx_hash)
                    cur_orders[oid]["status"]     = "pending_verify"
                    cur_orders[oid]["payment_tx"] = tx_hash
                    save_orders(cur_orders)
                    _ch = bot.get_channel(fresh_o.get("channel_id", 0))
                    if _ch:
                        _staff = _ch.guild.get_role(AUTOBUY_STAFF_ROLE_ID) if _ch.guild else None
                        exp = float(fresh_o.get("expected_crypto") or 0)
                        try:
                            await _ch.send(
                                content=_staff.mention if _staff else "",
                                embed=discord.Embed(
                                    title="💰  USDT Payment Detected — Staff Verification Required",
                                    description=(
                                        f"A **USDT** payment of `{exp:.8f} USDT` was detected "
                                        f"(TX: `{tx_hash[:30]}…`).\n\n"
                                        "Please verify on the blockchain explorer, then type "
                                        "`,deliver` in this channel to release the keys."
                                    ),
                                    color=C["warn"],
                                    timestamp=datetime.datetime.now(datetime.timezone.utc),
                                )
                            )
                        except Exception:
                            pass

        except Exception as exc:
            print(f"⚠️  payment_watcher {sym} check error: {exc!r}")

    # ── Deliver matching payments ─────────────────────────────────────────
    # Triple-guard: used_hashes check (above in checkers) + _seen_tx check +
    # live order status re-check to handle race conditions between polls.
    for oid, tx_hash, sym, recv_crypto in all_hits:
        if tx_hash in _seen_tx:
            continue
        # Re-read order from disk to catch any status change since loop started
        fresh = load_orders().get(oid, {})
        if fresh.get("status") != "pending":
            continue
        # Final guard: ensure no other order already has this tx hash
        all_orders_fresh = load_orders()
        if any(o.get("payment_tx") == tx_hash
               for o in all_orders_fresh.values()):
            _seen_tx.add(tx_hash)
            continue
        _seen_tx.add(tx_hash)
        used_hashes.add(tx_hash)
        task = asyncio.create_task(_auto_deliver(oid, tx_hash, sym, recv_crypto))
        def _log_deliver_exc(t, _oid=oid):
            if not t.cancelled() and t.exception():
                import traceback
                print(f"⚠️  _auto_deliver({_oid}) raised: {t.exception()!r}")
                traceback.print_exception(type(t.exception()), t.exception(), t.exception().__traceback__)
        task.add_done_callback(_log_deliver_exc)


@payment_watcher.before_loop
async def _before_payment_watcher():
    """Pre-populate _seen_tx from all existing orders before first poll.
    This ensures bot restarts cannot re-use transaction hashes from old orders.
    """
    await bot.wait_until_ready()
    _load_seen_tx_from_orders()


@payment_watcher.error
async def _payment_watcher_error(exc: BaseException):
    print(f"⚠️  payment_watcher crashed: {exc!r} — restarting in 10 s")
    await asyncio.sleep(10)
    if not payment_watcher.is_running():
        payment_watcher.restart()


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  PAYMENT WEBHOOK SERVER  (Flask — runs in a background daemon thread)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#
#  Why a thread instead of running inside asyncio?
#  ─────────────────────────────────────────────────
#  Flask is a synchronous WSGI framework.  Calling app.run() inside the
#  bot's async event loop would block it completely, freezing the bot.
#  Running Flask in a daemon thread lets it handle HTTP requests
#  independently while the bot keeps running on the main asyncio loop.
#  asyncio.run_coroutine_threadsafe() safely bridges the two worlds when
#  the webhook needs to trigger a Discord action (e.g. order delivery).
#
#  POST  /payment-webhook
#  Headers: X-Webhook-Secret: <WEBHOOK_SECRET>   (or put it in the body)
#  Body (JSON):
#    {
#      "tx_hash":  "abc123...",          ← transaction hash
#      "amount":   0.05,                 ← crypto amount received
#      "coin":     "LTC",                ← "LTC" or "SOL"
#      "address":  "LTC_WALLET_ADDR",    ← receiving wallet address
#      "secret":   "CHANGE_THIS..."      ← same as WEBHOOK_SECRET (alt to header)
#    }
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

async def _webhook_no_order_alert(self, coin: str, amount: float, address: str, tx_hash: str) -> None:
    """Log-channel alert when a webhook payment arrives but no pending order matches."""
    ch = bot.get_channel(LOG_CH_ID)
    if not ch:
        return
    e = discord.Embed(
        title="⚡  Webhook Payment — No Matching Order",
        description=(
            f"A payment arrived via webhook but matched **no pending order**.\n\n"
            f"**Coin:**    `{coin}`\n"
            f"**Amount:**  `{amount}`\n"
            f"**Address:** `{address}`\n"
            f"**TX Hash:** `{tx_hash}`\n\n"
            "Check the orders manually or re-run `/verify` for this address."
        ),
        color=C["warn"],
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    e.set_author(name="BOS Bot  ·  Webhook System", icon_url=_bot_icon() if callable(_bot_icon) else "")
    e.set_footer(text="Webhook  ·  No matching order found")
    try:
        await ch.send(embed=e)
    except Exception:
        pass




@tasks.loop(minutes=30)
async def autobuy_vouch_reminder():
    """Every 30 minutes, DM every AutoBuy buyer who still has a pending vouch."""
    now = datetime.datetime.now(datetime.timezone.utc)
    for cid, v in list(_pending_vouches.items()):
        if not v.get("is_autobuy"):
            continue
        buyer_id = v.get("buyer_id")
        guild_id = v.get("guild_id")
        if not buyer_id or not guild_id:
            continue
        # If the ticket channel is gone the vouch is moot — clean up
        _g = bot.get_guild(guild_id)
        if not _g:
            continue
        ticket_ch = _g.get_channel(cid)
        if not ticket_ch:
            _pending_vouches.pop(cid, None)
            continue
        # Send (or re-send) the reminder DM
        try:
            buyer = _g.get_member(buyer_id) or await bot.fetch_user(buyer_id)
            vouch_ch  = _g.get_channel(VOUCH_CHANNEL_ID)
            ch_link   = vouch_ch.jump_url if vouch_ch else f"<#{VOUCH_CHANNEL_ID}>"
            vouch_fmt = v.get("format", "")
            await buyer.send(
                f"⭐ **Vouch Reminder** — you haven't left a vouch yet!\n\n"
                f"Please copy the message below and paste it in {ch_link}:\n\n"
                f"`{vouch_fmt}`\n\n"
                f"Your AutoBuy ticket will close automatically once you vouch. "
                f"Thank you! 🙏"
            )
            v["last_reminded"] = now.isoformat()
        except Exception:
            pass


@autobuy_vouch_reminder.before_loop
async def _before_autobuy_vouch_reminder():
    await bot.wait_until_ready()


@autobuy_vouch_reminder.error
async def _autobuy_vouch_reminder_error(exc: BaseException):
    print(f"⚠️  autobuy_vouch_reminder crashed: {exc!r} — restarting in 60 s")
    await asyncio.sleep(60)
    if not autobuy_vouch_reminder.is_running():
        autobuy_vouch_reminder.restart()


# ── Loop watchdog — revives any stopped loop every 60 seconds ──────────────

_MANAGED_LOOPS = []  # populated in on_ready after loops are defined




@commands.command(name="stockcheck")
async def cmd_stockcheck(ctx, product_id: str = ""):
    """,stockcheck [product_id] — list in-stock keys (autobuy staff only)."""
    if not _require_autobuy_staff(ctx):
        await ctx.send(embed=discord.Embed(
            description="\U0001f512  Autobuy staff only.", color=C["danger"]))
        return
    s = load_stock()
    if not s:
        await ctx.send(embed=discord.Embed(
            description="❌  No products found in stock.", color=C["warn"]))
        return
    if product_id:
        # Single product
        product_id = product_id.upper()
        p = s.get(product_id)
        if not p:
            await ctx.send(embed=discord.Embed(
                description=f"❌  Product `{product_id}` not found.", color=C["danger"]))
            return
        keys   = p.get("stock", [])
        inr    = p.get("price_inr")
        price  = f"${p['price']:.2f} USD" + (f"  /  ₹{inr:.2f} INR" if inr else "")
        listed = "\n".join(f"`[{idx + 1}]`  {k}" for idx, k in enumerate(keys)) or "*no keys*"
        e = discord.Embed(
            title=f"\U0001f4e6  {p['name']} ({product_id})",
            description=f"**Price:** {price}\n**In stock:** {len(keys)}\n\n{listed}",
            color=C["brand"],
        )
        await ctx.send(embed=e)
    else:
        # All products summary
        lines = []
        for pid, p in s.items():
            cnt  = len(p.get("stock", []))
            sold = p.get("sold", 0)
            inr  = p.get("price_inr")
            inr_txt = f"  /  ₹{inr:.2f} INR" if inr else ""
            lines.append(
                f"**{p['name']}** `{pid}` — **{cnt}** in stock, {sold} sold "
                f"(${p['price']:.2f} USD{inr_txt})"
            )
        e = discord.Embed(
            title="\U0001f4e6  Stock Summary",
            description="\n".join(lines) or "*empty*",
            color=C["brand"],
        )
        await ctx.send(embed=e)


@commands.command(name="editkey")
async def cmd_editkey(ctx, product_id: str, index: str, *, new_key: str):
    """,editkey <product_id> <index> <new_key> — replace one stock key by 1-based position."""
    if not _require_autobuy_staff(ctx):
        await ctx.send(embed=discord.Embed(
            description="\U0001f512  Autobuy staff only.", color=C["danger"]))
        return
    product_id = product_id.upper()
    try:
        num = int(index)
        if num < 1:
            raise ValueError
    except ValueError:
        await ctx.send(embed=discord.Embed(
            description="❌  Index must be a positive integer (use `,stockcheck` to see positions).",
            color=C["danger"]))
        return
    s = load_stock()
    p = s.get(product_id)
    if not p:
        await ctx.send(embed=discord.Embed(
            description=f"❌  Product `{product_id}` not found.", color=C["danger"]))
        return
    keys = p.get("stock", [])
    if num > len(keys):
        await ctx.send(embed=discord.Embed(
            description=f"❌  Only **{len(keys)}** key(s) in stock. Index `{num}` out of range.",
            color=C["danger"]))
        return
    old_key = keys[num - 1]
    s[product_id]["stock"][num - 1] = new_key.strip()
    save_stock(s)
    e = discord.Embed(
        title="✏️  Key Updated",
        description=(
            f"**Product:** {p['name']} `{product_id}`\n"
            f"**Position:** `[{num}]`\n"
            f"**Old:** ||`{old_key}`||\n"
            f"**New:** `{new_key.strip()}`"
        ),
        color=C["success"],
    )
    await ctx.send(embed=e)


@commands.command(name="removekey")
async def cmd_removekey(ctx, product_id: str, index: str):
    """,removekey <product_id> <index> — permanently delete one stock key by 1-based position."""
    if not _require_autobuy_staff(ctx):
        await ctx.send(embed=discord.Embed(
            description="\U0001f512  Autobuy staff only.", color=C["danger"]))
        return
    product_id = product_id.upper()
    try:
        num = int(index)
        if num < 1:
            raise ValueError
    except ValueError:
        await ctx.send(embed=discord.Embed(
            description="❌  Index must be a positive integer (use `,stockcheck` to see positions).",
            color=C["danger"]))
        return
    s = load_stock()
    p = s.get(product_id)
    if not p:
        await ctx.send(embed=discord.Embed(
            description=f"❌  Product `{product_id}` not found.", color=C["danger"]))
        return
    keys = p.get("stock", [])
    if num > len(keys):
        await ctx.send(embed=discord.Embed(
            description=f"❌  Only **{len(keys)}** key(s) in stock. Index `{num}` out of range.",
            color=C["danger"]))
        return
    removed = s[product_id]["stock"].pop(num - 1)
    save_stock(s)
    e = discord.Embed(
        title="\U0001f5d1️  Key Removed",
        description=(
            f"**Product:** {p['name']} `{product_id}`\n"
            f"**Position:** `[{num}]` (now deleted)\n"
            f"**Key:** ||`{removed}`||"
        ),
        color=C["success"],
    )
    await ctx.send(embed=e)


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  AutoBuy: DM proof system  (image sent directly in DM, no URL modal)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━



@commands.command(name="shoppanel", aliases=["autobuyshop", "shop"])
@_autobuy_manage_check()
async def shoppanel_cmd(ctx):
    """,shoppanel — post the live AutoBuy shop panel.
    Customers browse products and click 🛒 Buy to open a private AutoBuy ticket.
    They choose LTC / BTC / SOL / USDT, pay the exact crypto amount, and their
    product is delivered automatically — no staff needed.
    """
    # ── AutoBuy guild restriction ────────────────────────────────────────────
    if AUTOBUY_AUTHORIZED_GUILD_ID and ctx.guild and ctx.guild.id != AUTOBUY_AUTHORIZED_GUILD_ID:
        await ctx.send(embed=discord.Embed(
            description=(
                "❌  AutoBuy is restricted to its authorized server.\n"
                "Set `AUTOBUY_AUTHORIZED_GUILD_ID = 0` to enable it everywhere."
            ),
            color=C["danger"]))
        return
    prods = _autobuy_products()
    # Deleting the command is cosmetic. Do not let missing Manage Messages
    # permission prevent the actual shop panel from being posted.
    try:
        await ctx.message.delete()
    except (discord.Forbidden, discord.HTTPException):
        pass

    if not prods:
        empty = discord.Embed(
            title="🛍️   AutoBuy Shop  ·  No Products Yet",
            description=(
                "No products yet — click **➕ Add Product** to create your first one.\n"
                "Then click **📥 Add Stock** to load delivery keys.\n\n"
                "Customers browse here and click **🛒 Buy Now** — an AutoBuy ticket is\n"
                "created automatically. They choose a crypto currency and payment is\n"
                "detected in real-time. **Fully automated. No staff needed.**\n\n"
                "💳 **Accepted:** 🪙 LTC  ₿ BTC  ◎ SOL  💵 USDT"
            ),
            color=C["warn"],
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        empty.set_footer(text=footer("Admin: use the buttons below to manage your shop"))
        empty.set_image(url="attachment://blood_oath.gif")
        posted = await _send_autobuy_panel(
            ctx,
            empty,
            AutoBuyShopView([]),
        )
    else:
        pid, p = prods[0]
        posted = await _send_autobuy_panel(
            ctx,
            autobuy_product_embed(pid, p, 0, len(prods)),
            AutoBuyShopView(prods),
        )

    if not posted:
        missing, context = _autobuy_channel_permissions(ctx)
        missing_text = ", ".join(missing) if missing else "none detected"
        await ctx.send(embed=discord.Embed(
            description=(
                "❌  Discord rejected every shop-panel format.\n"
                f"**Missing at channel level:** `{missing_text}`\n"
                f"**Check:** {context}\n\n"
                "Also check the bot's role is above any channel-overwrite role "
                "and that the bot is not timed out."
            ),
            color=C["danger"]))


@commands.command(name="topselling")
async def topselling_cmd(ctx):
    """,topselling — show top 10 best-selling products."""
    s = load_stock()
    if not s:
        await ctx.send(embed=discord.Embed(
            description=f"❌  No products yet. Use `{P}shoppanel` to add one.",
            color=C["danger"]))
        return
    ranked = sorted(s.items(), key=lambda x: x[1].get("sold", 0), reverse=True)
    medals = ["🥇", "🥈", "🥉"]
    e = discord.Embed(title="🏆  Top Selling Products", color=C["gold"],
                      timestamp=datetime.datetime.now(datetime.timezone.utc))
    for i, (pid, p) in enumerate(ranked[:10], 1):
        lbl = medals[i - 1] if i <= 3 else f"#{i}"
        e.add_field(
            name=f"{lbl}  {p['name']}",
            value=(f"Sold: **{p.get('sold', 0)}**  ·  "
                   f"Revenue: ${p.get('sold', 0) * p['price']:.2f}  ·  "
                   f"Stock: {len(p.get('stock', []))}"),
            inline=False,
        )
    e.set_footer(text=footer())
    await ctx.send(embed=e)


@commands.command(name="addstock", aliases=["stockadd", "loadstock"])
@commands.has_permissions(administrator=True)
async def addstock_cmd(ctx, pid: str = None, *, keys: str = None):
    """,addstock <PID> <key1 ∆∆ key2 ∆∆ key3 ...>  — add delivery keys to a product.
    Keys are separated by ∆∆ — each key can span multiple lines or contain spaces.
    """
    if not pid or not keys:
        await ctx.send(embed=discord.Embed(
            title="📥  Add Stock — Usage",
            description=(
                f"`{P}addstock <PID> <key1 ∆∆ key2 ∆∆ key3 ...>`\n\n"
                "Keys are separated by **`∆∆`** (double delta).\n"
                "Each key can contain spaces, newlines, or pipes — only `∆∆` ends a key.\n\n"
                f"**Example:**\n"
                f"`{P}addstock AB12CD user:pass1\nline2 ∆∆ user:pass2 ∆∆ user:pass3`"
            ),
            color=C["danger"]))
        return
    s   = load_stock()
    pid = pid.strip().upper()
    if pid not in s:
        await ctx.send(embed=discord.Embed(
            description=(f"❌  Product `{pid}` not found.\n"
                         f"Use `{P}shoppanel` → **➕ Add Product** to create one first, "
                         f"or `{P}productlist` to see existing IDs."),
            color=C["danger"]))
        return
    raw   = keys
    # Keys are separated by "∆∆" — each key can contain spaces, newlines, or
    # pipes without being split. Only "∆∆" ends a key.
    items = [x.strip() for x in raw.split("∆∆") if x.strip()]
    if not items:
        await ctx.send(embed=discord.Embed(
            description="❌  No valid keys provided.", color=C["danger"]))
        return
    s[pid].setdefault("stock", []).extend(items)
    save_stock(s)
    e = discord.Embed(title="✅  Stock Added", color=C["success"],
                      timestamp=datetime.datetime.now(datetime.timezone.utc))
    e.add_field(name="Product",     value=f"`{pid}` · {s[pid]['name']}", inline=False)
    e.add_field(name="Items Added", value=str(len(items)),               inline=True)
    e.add_field(name="Total Stock", value=str(len(s[pid]["stock"])),     inline=True)
    e.set_footer(text=footer(f"By {ctx.author.display_name}"))
    await ctx.send(embed=e)


@commands.command(name="productlist", aliases=["products", "stocklist"])
@commands.has_permissions(administrator=True)
async def productlist_cmd(ctx):
    """,productlist — list all products with their IDs and stock counts."""
    s = load_stock()
    if not s:
        await ctx.send(embed=discord.Embed(
            description=f"❌  No products yet. Use `{P}shoppanel` to add one.",
            color=C["danger"]))
        return
    e = discord.Embed(title="📦  Product List", color=C["brand"],
                      timestamp=datetime.datetime.now(datetime.timezone.utc))
    for pid, p in s.items():
        e.add_field(
            name=f"`{pid}` · {p.get('name', '—')}",
            value=(f"Price: **${p.get('price', 0):.2f}**  ·  "
                   f"Stock: **{len(p.get('stock', []))}**  ·  "
                   f"Sold: {p.get('sold', 0)}  ·  "
                   f"{'🟢' if len(p.get('stock',[])) else '🔴'}"),
            inline=False,
        )
    e.set_footer(text=footer(f"{len(s)} product(s)"))
    await ctx.send(embed=e)



async def _do_upi_delivery(self, order_id: str, keys_raw: str,
                           actor: discord.Member, guild: discord.Guild) -> None:
    """Execute UPI delivery: mark delivered, DM buyer, post in ticket, log, start vouch.
    Pure async function — no buttons, no modals, no interaction dependency.
    """
    orders = load_orders()
    order  = orders.get(order_id)
    if not order:
        return
    items = [x.strip() for x in keys_raw.splitlines() if x.strip()]
    if not items:
        return
    pid       = order.get("product_id", "?")
    qty       = order.get("qty", 1)
    total_usd = order.get("price_usd", 0.0)
    inr_amt   = order.get("price_inr") or total_usd
    s         = load_stock()
    p         = s.get(pid, {})
    dtype     = DELIVERY_TYPES.get(p.get("delivery_type", "custom"), "\U0001f4e6 Custom")
    channel   = guild.get_channel(order["channel_id"]) if guild else None
    member    = guild.get_member(order["buyer_id"])    if guild else None
    # Mark delivered
    orders[order_id]["status"]     = "delivered"
    orders[order_id]["payment_tx"] = "UPI-MANUAL"
    save_orders(orders)
    s[pid]["sold"] = s[pid].get("sold", 0) + qty
    save_stock(s)
    # DM buyer — plain text
    dm_lines = [
        f"🎉 **Order Delivered — {p.get('name', pid)}**",
        "Thank you for your UPI payment!",
        "",
        f"✅ Payment Verified & Delivered · ₹{inr_amt:.2f} INR",
        f"💵 USD Value: ${total_usd:.2f}",
        "",
    ]
    for idx, item in enumerate(items, 1):
        dm_lines.append(f"📦 Item #{idx}:")
        dm_lines.append(f"```\n{item}\n```")
    dm_lines.append("Store safely · Open a support ticket for any issues")
    dm_content = "\n".join(dm_lines)
    dm_sent = await try_dm(member, content=dm_content) if member else False
    # Post in ticket channel — keys are in DM + logs only
    if channel:
        ch_e = discord.Embed(
            title=f"✅  UPI Payment Verified + Delivered · {p.get('name', pid)}",
            description=(
                f"💳 **Paid:** ₹{inr_amt:.2f} INR · ${total_usd:.2f} USD\n"
                f"🧾 **Verified by:** {actor.mention}\n\n"
                f"📩 **Keys sent to DM.** "
                f"{'✅ sent' if dm_sent else '❌  DMs closed — contact staff for keys'}"
            ),
            color=C["success"],
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        ch_e.add_field(name="🛒 Buyer", value=member.mention if member else f"<@{order['buyer_id']}>", inline=True)
        ch_e.add_field(name="📦 Qty",   value=str(qty),       inline=True)
        ch_e.add_field(name="💳 Via",   value="UPI (Manual)", inline=True)
        ch_e.set_footer(text=footer("UPI Manual Delivery · Staff Verified"))
        try:
            await channel.send(content=member.mention if member else "", embed=ch_e)
        except Exception:
            pass
    # Sold log
    d = load_data()
    d.setdefault("sold_log", []).append({
        "product_id":     pid,          "product_name":   p.get("name", pid),
        "buyer_id":       order["buyer_id"],
        "buyer_name":     str(member) if member else str(order["buyer_id"]),
        "items":          items,        "quantity":       qty,
        "price":          total_usd,    "currency":       "UPI",
        "crypto_paid":    None,         "usd_received":   total_usd,
        "tx_hash":        "UPI-MANUAL", "sold_by":        str(actor),
        "at":             datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "ticket_channel": channel.name if channel else "?",
        "via":            "upi_manual",
    })
    save_data(d)
    # ── Full delivery log with keys → AUTO BUY LOGS channel ─────────────────
    log_e = discord.Embed(
        title="💸  UPI MANUAL DELIVERED  💳",
        color=C["success"],
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    log_e.add_field(name="Product",      value=f"`{pid}` · {p.get('name', pid)}", inline=True)
    log_e.add_field(name="Buyer",        value=(
        f"{member} (`{order['buyer_id']}`)" if member else str(order["buyer_id"])), inline=True)
    log_e.add_field(name="INR",          value=f"₹{inr_amt:.2f}", inline=True)
    log_e.add_field(name="USD",          value=f"${total_usd:.2f}", inline=True)
    log_e.add_field(name="Delivered by", value=str(actor), inline=True)
    log_e.add_field(name="DM Sent",      value="✅" if dm_sent else "❌", inline=True)
    for idx, item in enumerate(items, 1):
        log_e.add_field(name=f"📦 Key #{idx}", value=f"||`{item}`||", inline=False)
    log_e.set_footer(text=footer("UPI Manual Delivery · Keys logged here only"))
    log_ch = bot.get_channel(LOG_CH_ID)
    if log_ch:
        try:
            await log_ch.send(embed=log_e)
        except Exception:
            pass
    for g in bot.guilds:
        await send_log(g, log_e)
    # Vouch flow
    if member and channel:
        vouch_fmt, seller_id = _autobuy_vouch_format(
            guild, p.get("name", pid), qty, total_usd)
        _pending_vouches[channel.id] = {
            "format":        vouch_fmt,
            "seller":        f"<@{seller_id}>" if seller_id else "@seller",
            "seller_id":     seller_id,
            "client_id":     member.id,
            "is_autobuy":    True,
            "buyer_id":      member.id,
            "guild_id":      guild.id,
            "channel_id":    channel.id,
            "last_reminded": None,
            "created_at":    datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }
        vouch_e = discord.Embed(
            title="\u2b50  Please Leave a Vouch!",
            description=(
                "Your order has been delivered! \U0001f389\n\n"
                "Click **\u2b50 Vouch Now** below to get access to the vouch channel, "
                "then paste the message there.\n\n"
                f"**Your vouch message:**\n`{vouch_fmt}`\n\n"
                "\u2705 This ticket closes **automatically after you vouch**.\n"
                "\u23f0 If you forget, the bot will **DM you every 30 minutes** as a reminder."
                f"{_autobuy_seller_setup_note(seller_id)}"
            ),
            color=C["gold"],
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        vouch_e.set_footer(text=footer("Vouch System  \u00b7  Takes 30 seconds!"))
        try:
            await channel.send(content=member.mention, embed=vouch_e, view=VouchClientView())
        except Exception:
            pass

    # ── Ask buyer to submit delivery proof via DM (optional) ─────────────
    if member:
        _pending_proof[member.id] = {
            "product_name": p.get("name", pid),
            "pid":          pid,
            "qty":          qty,
            "waiting":      False,
        }
        try:
            await member.send(
                f"📸 **Got your delivery?** Tap **Submit Proof** to send a screenshot — or skip it. *(Optional)*",
                view=_ProofRequestView(member.id, p.get("name", pid), pid, qty),
            )
        except Exception:
            pass


@commands.command(name="deliver", aliases=["manualdeliver"])
async def deliver_cmd(ctx, order_id: str = ""):
    """,deliver [order_id] — AutoBuy staff: confirm a pending UPI payment.

    Keys are pulled automatically from stock — no manual key entry needed.

    Flow:
      1. Bot auto-detects the pending UPI order in this channel (or use ,deliver <id>).
      2. Bot checks stock for the product, pops the right number of keys automatically.
      3. Keys delivered to buyer DM + ticket + auto-vouch started.
    """
    if not _require_autobuy_staff(ctx):
        await ctx.send(embed=discord.Embed(
            description="\U0001f512  AutoBuy staff only.", color=C["danger"]))
        return

    orders = load_orders()

    # Auto-detect order from this channel
    if not order_id:
        for oid, o in orders.items():
            if (o.get("channel_id") == ctx.channel.id
                    and o.get("status") in ("pending_upi", "pending")):
                order_id = oid
                break

    if not order_id:
        await ctx.send(embed=discord.Embed(
            description=(
                "\u274c  No pending UPI order found in this channel.\n\n"
                "Specify the order ID directly: `,deliver <order_id>`"
            ), color=C["danger"]))
        return

    order_id = order_id.upper()
    order    = orders.get(order_id)
    if not order:
        await ctx.send(embed=discord.Embed(
            description=f"\u274c  Order `{order_id}` not found.", color=C["danger"]))
        return

    if order.get("status") not in ("pending_upi", "pending", "pending_verify"):
        st = order.get("status", "?")
        await ctx.send(embed=discord.Embed(
            description=f"\u26a0\ufe0f  Order `{order_id}` is `{st}` \u2014 cannot deliver.",
            color=C["warn"]))
        return

    guild  = ctx.guild
    member = guild.get_member(order["buyer_id"]) if guild else None
    pid    = order.get("product_id", "?")
    inr    = order.get("price_inr") or order.get("price_usd", 0.0)
    usd    = order.get("price_usd", 0.0)
    buyer_str = member.mention if member else f"<@{order['buyer_id']}>" 

    try:
        await ctx.message.delete()
    except discord.Forbidden:
        pass

    # Auto-pop keys from stock — no manual key entry needed
    s         = load_stock()
    p_data    = s.get(pid, {})
    qty       = order.get("qty", 1)
    available = p_data.get("stock", [])

    if len(available) < qty:
        await ctx.send(embed=discord.Embed(
            title="\u274c  Insufficient Stock",
            description=(
                f"Order `{order_id}` needs **{qty}** key(s) for `{pid}` "
                f"but only **{len(available)}** in stock.\n\n"
                f"Add more with `,addstock {pid} <key1 ||| key2 ...>` then run `,deliver` again."
            ),
            color=C["danger"],
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        ))
        return

    # Pop exactly qty keys from the front of stock
    keys_to_deliver  = available[:qty]
    s[pid]["stock"]  = available[qty:]
    save_stock(s)

    keys_raw   = "\n".join(keys_to_deliver)
    status_msg = await ctx.send(embed=discord.Embed(
        description=f"\u23f3  Delivering **{qty}** key(s) from stock…", color=C["warn"]))
    await _do_upi_delivery(order_id, keys_raw, ctx.author, ctx.guild)
    await status_msg.edit(embed=discord.Embed(
        title="\u2705  Delivery Complete",
        description=(
            f"**{qty}** key(s) auto-delivered to {buyer_str} from stock.\n"
            f"DM {chr(9989) + ' sent' if member else chr(10060) + ' (DMs may be closed)'}. "
            "Vouch flow started."
        ),
        color=C["success"],
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    ))


@commands.command(name="orderlist", aliases=["pendingorders", "orders"])
@staff_check()
async def orderlist_cmd(ctx, status: str = "pending"):
    """,orderlist [pending|all] — show AutoBuy orders."""
    orders = load_orders()
    if not orders:
        await ctx.send(embed=discord.Embed(description="❌  No orders yet.", color=C["danger"]))
        return
    filtered = {oid: o for oid, o in orders.items()
                if status == "all" or o.get("status") == status}
    if not filtered:
        await ctx.send(embed=discord.Embed(
            description=f"❌  No `{status}` orders.", color=C["danger"]))
        return
    e = discord.Embed(title=f"📋  Orders  ·  {status.title()}",
                      description=f"Showing {min(len(filtered), 15)} of {len(filtered)}",
                      color=C["brand"], timestamp=datetime.datetime.now(datetime.timezone.utc))
    for oid, o in list(filtered.items())[-15:][::-1]:
        sym   = o.get("currency") or "not chosen"
        amt   = f"{o.get('expected_crypto', 0):.8f} {sym}" if o.get("currency") else "—"
        buyer = f"<@{o['buyer_id']}>"
        e.add_field(
            name=f"`{oid}` · {o.get('status','?').upper()} · {o['created_at'][:10]}",
            value=(f"Buyer: {buyer}  ·  Product: `{o.get('product_id', '—')}`\n"
                   f"USD: ${o.get('price_usd', 0):.2f}  ·  Crypto: {amt}"),
            inline=False,
        )
    e.set_footer(text=footer(f"{len(filtered)} order(s) matched"))
    await ctx.send(embed=e)





async def setup(bot: commands.Bot):
    await bot.add_cog(AutoBuy(bot))
    register_module_commands(bot, globals())
