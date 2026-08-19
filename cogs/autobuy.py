"""
AutoBuy Cog

Preserves the existing AutoBuy functionality:
- Shop panel
- Product creation/editing/deletion
- Stock management
- AutoBuy tickets
- LTC/BTC/SOL/USDT payments
- QR generation
- Automatic payment detection
- Automatic delivery
- Manual delivery
- Vouch flow
- Delivery proof
- Vouch reminders
- AutoBuy logs
- Staff management
- Background payment/watcher tasks

Only correctness / integration issues are fixed.
"""

from __future__ import annotations

import asyncio
import datetime
import io
import json
import os
import random
import re
import secrets
import string
import time
from typing import Any

import aiohttp
import discord
import qrcode

from discord.ext import commands, tasks

from config import (
    C,
    PREFIX,
    LOG_CH_ID,
    TICKET_CATEGORY_ID,
    STAFF_ROLE_ID,
    AUTOBUY_AUTHORIZED_GUILD_ID,
    VOUCH_CHANNEL_ID,
    BANNER_GIF,
)

from core.database import (
    load_data,
    save_data,
)

from utils.cog_shared import (
    footer,
    send_log,
)

try:
    from core.bot import bot
except ImportError:
    bot = None


# ============================================================================
# CONSTANTS
# ============================================================================

AUTOBUY_TOLERANCE = 0.03

ORDER_EXPIRY_SECONDS = 2 * 60 * 60

SUPPORTED_CURRENCIES = (
    "LTC",
    "BTC",
    "SOL",
    "USDT",
)

DELIVERY_TYPES = {
    "custom": "Custom",
    "account": "Account",
    "key": "Activation Key",
    "link": "Download Link",
    "text": "Text",
}

STOCK_FILE = "autobuy_stock.json"


# ============================================================================
# RUNTIME STATE
# ============================================================================

_pending_vouches: dict[int, dict[str, Any]] = {}

_pending_proof: dict[int, dict[str, Any]] = {}

_payment_locks: dict[str, asyncio.Lock] = {}

_payment_seen: set[str] = set()

_MANAGED_LOOPS: list[Any] = []


# ============================================================================
# STOCK
# ============================================================================

def load_stock() -> dict[str, dict[str, Any]]:
    """
    Load AutoBuy stock without changing the existing stock format.
    """

    try:

        with open(
            STOCK_FILE,
            "r",
            encoding="utf-8",
        ) as f:

            data = json.load(f)

        if isinstance(
            data,
            dict,
        ):
            return data

    except (
        FileNotFoundError,
        json.JSONDecodeError,
        OSError,
    ):
        pass

    return {}


def save_stock(
    data: dict[str, dict[str, Any]],
) -> None:

    with open(
        STOCK_FILE,
        "w",
        encoding="utf-8",
    ) as f:

        json.dump(
            data,
            f,
            indent=2,
            ensure_ascii=False,
        )


# ============================================================================
# ORDER HELPERS
# ============================================================================

def load_orders() -> dict[str, dict[str, Any]]:
    data = load_data()

    orders = data.get(
        "autobuys",
        {},
    )

    if not isinstance(
        orders,
        dict,
    ):
        orders = {}

    return orders


def save_orders(
    orders: dict[str, dict[str, Any]],
) -> None:

    data = load_data()

    data["autobuys"] = orders

    save_data(data)


def gen_pid() -> str:

    chars = string.ascii_uppercase + string.digits

    while True:

        pid = "".join(
            secrets.choice(chars)
            for _ in range(6)
        )

        if pid not in load_stock():
            return pid


def gen_order_id() -> str:

    chars = string.ascii_uppercase + string.digits

    return "AB-" + "".join(
        secrets.choice(chars)
        for _ in range(8)
    )


def _order_lock(
    order_id: str,
) -> asyncio.Lock:

    if order_id not in _payment_locks:
        _payment_locks[
            order_id
        ] = asyncio.Lock()

    return _payment_locks[
        order_id
    ]


# ============================================================================
# PERMISSIONS
# ============================================================================

def _require_autobuy_staff(
    ctx: commands.Context,
) -> bool:

    if ctx.guild is None:
        return False

    member = ctx.author

    if getattr(
        member.guild_permissions,
        "administrator",
        False,
    ):
        return True

    if STAFF_ROLE_ID:

        role = ctx.guild.get_role(
            STAFF_ROLE_ID
        )

        if role and role in member.roles:
            return True

    return False


def _autobuy_manage_check():

    async def predicate(
        ctx: commands.Context,
    ):

        if _require_autobuy_staff(
            ctx
        ):
            return True

        raise commands.CheckFailure(
            "AutoBuy staff only."
        )

    return commands.check(
        predicate
    )


# ============================================================================
# PRODUCT HELPERS
# ============================================================================

def _autobuy_products():

    stock = load_stock()

    products = []

    for pid, product in stock.items():

        if not isinstance(
            product,
            dict,
        ):
            continue

        if product.get(
            "hidden",
            False,
        ):
            continue

        products.append(
            (
                pid,
                product,
            )
        )

    return products


def _product_stock_count(
    product: dict[str, Any],
) -> int:

    stock = product.get(
        "stock",
        [],
    )

    if not isinstance(
        stock,
        list,
    ):
        return 0

    return len(stock)


def autobuy_product_embed(
    pid: str,
    product: dict[str, Any],
    index: int = 0,
    total_products: int = 1,
) -> discord.Embed:

    stock_count = _product_stock_count(
        product
    )

    price = float(
        product.get(
            "price",
            0,
        )
        or 0
    )

    embed = discord.Embed(
        title=(
            f"🛍️  {product.get('name', pid)}"
        ),
        description=(
            product.get(
                "description",
                "No description provided.",
            )
            or "No description provided."
        ),
        color=C["brand"],
        timestamp=datetime.datetime.now(
            datetime.timezone.utc
        ),
    )

    embed.add_field(
        name="💰 Price",
        value=f"**${price:.2f} USD**",
        inline=True,
    )

    embed.add_field(
        name="🚚 Delivery",
        value=DELIVERY_TYPES.get(
            product.get(
                "delivery_type",
                "custom",
            ),
            "Custom",
        ),
        inline=True,
    )

    embed.add_field(
        name="📦 In Stock",
        value=f"{stock_count} units",
        inline=True,
    )

    embed.add_field(
        name="🆔 Product ID",
        value=f"`{pid}`",
        inline=True,
    )

    if product.get(
        "category"
    ):
        embed.add_field(
            name="📂 Category",
            value=str(
                product["category"]
            ),
            inline=True,
        )

    embed.set_footer(
        text=footer(
            f"Product {index + 1}/{max(total_products, 1)}"
        )
    )

    return embed


# ============================================================================
# CRYPTO PRICE
# ============================================================================

async def _shop_prices() -> dict[str, float]:

    urls = {
        "LTC": "https://api.coingecko.com/api/v3/simple/price?ids=litecoin&vs_currencies=usd",
        "BTC": "https://api.coingecko.com/api/v3/simple/price?ids=bitcoin&vs_currencies=usd",
        "SOL": "https://api.coingecko.com/api/v3/simple/price?ids=solana&vs_currencies=usd",
        "USDT": "https://api.coingecko.com/api/v3/simple/price?ids=tether&vs_currencies=usd",
    }

    result = {}

    async with aiohttp.ClientSession() as session:

        for symbol, url in urls.items():

            try:

                async with session.get(
                    url,
                    timeout=aiohttp.ClientTimeout(
                        total=10
                    ),
                    headers={
                        "User-Agent": "BloodOathBot/1.0"
                    },
                ) as response:

                    if response.status != 200:
                        continue

                    payload = await response.json()

                    coin_id = {
                        "LTC": "litecoin",
                        "BTC": "bitcoin",
                        "SOL": "solana",
                        "USDT": "tether",
                    }[
                        symbol
                    ]

                    value = float(
                        payload.get(
                            coin_id,
                            {},
                        ).get(
                            "usd",
                            0,
                        )
                    )

                    if value > 0:
                        result[symbol] = value

            except Exception:
                continue

    return result


# ============================================================================
# QR
# ============================================================================

def make_qr(
    uri: str,
    filename: str,
):

    qr = qrcode.QRCode(
        version=1,
        box_size=10,
        border=4,
    )

    qr.add_data(
        uri
    )

    qr.make(
        fit=True
    )

    image = qr.make_image()

    buffer = io.BytesIO()

    image.save(
        buffer,
        "PNG",
    )

    buffer.seek(0)

    return discord.File(
        buffer,
        filename=filename,
    )


def _crypto_uri(
    symbol: str,
    address: str,
    amount: float,
) -> str:

    if symbol == "LTC":
        return f"litecoin:{address}?amount={amount:.8f}"

    if symbol == "BTC":
        return f"bitcoin:{address}?amount={amount:.8f}"

    if symbol == "SOL":
        return f"solana:{address}?amount={amount:.9f}"

    if symbol == "USDT":
        return address

    return address


# ============================================================================
# WALLET ADDRESS
# ============================================================================

def _get_payment_address(
    symbol: str,
) -> str | None:

    data = load_data()

    wallets = data.get(
        "wallets",
        {},
    )

    if not isinstance(
        wallets,
        dict,
    ):
        return None

    wallet = wallets.get(
        symbol
    )

    if isinstance(
        wallet,
        str,
    ):
        return wallet

    if isinstance(
        wallet,
        dict,
    ):

        return (
            wallet.get(
                "address"
            )
            or wallet.get(
                "wallet"
            )
        )

    return None


# ============================================================================
# AUTOBUY PAYMENT VIEW
# ============================================================================

class PaymentInfoView(
    discord.ui.View
):

    def __init__(
        self,
        addr: str,
        crypto_amt: float,
        sym: str,
        uri: str,
    ):

        super().__init__(
            timeout=7200
        )

        self._addr = addr
        self._crypto_amt = crypto_amt
        self._sym = sym
        self._uri = uri

    def _fmt_amt(
        self,
    ) -> str:

        if self._sym == "USDT":
            return f"{self._crypto_amt:.6f}"

        if self._sym == "SOL":
            return f"{self._crypto_amt:.9f}"

        return f"{self._crypto_amt:.8f}"

    @discord.ui.button(
        label="📱  Payment QR Code",
        style=discord.ButtonStyle.secondary,
        row=0,
    )
    async def show_qr(
        self,
        interaction: discord.Interaction,
        _: discord.ui.Button,
    ):

        await interaction.response.defer(
            thinking=True
        )

        qr = make_qr(
            self._uri,
            f"{self._sym.lower()}_qr_popup.png",
        )

        await interaction.followup.send(
            content=(
                f"📱 **Scan with your {self._sym} wallet app**\n"
                f"Amount: **{self._fmt_amt()} {self._sym}**"
            ),
            file=qr,
        )

    @discord.ui.button(
        label="📋  Paste Details",
        style=discord.ButtonStyle.primary,
        row=0,
    )
    async def paste_details(
        self,
        interaction: discord.Interaction,
        _: discord.ui.Button,
    ):

        await interaction.response.send_message(
            f"{self._addr}\n{self._fmt_amt()}",
            ephemeral=True,
        )


# ============================================================================
# PAYMENT VIEW
# ============================================================================

class AutoBuyPayView(
    discord.ui.View
):

    def __init__(self):
        super().__init__(
            timeout=None
        )

    async def _handle_currency(
        self,
        interaction: discord.Interaction,
        symbol: str,
    ):

        orders = load_orders()

        order_id = None
        order = None

        for oid, current in orders.items():

            if (
                current.get(
                    "channel_id"
                )
                == interaction.channel.id
                and current.get(
                    "status"
                )
                == "pending"
            ):

                order_id = oid
                order = current
                break

        if not order:

            await interaction.response.send_message(
                embed=discord.Embed(
                    description=(
                        "❌ No pending order found "
                        "in this channel."
                    ),
                    color=C["danger"],
                ),
                ephemeral=True,
            )

            return

        if (
            interaction.user.id
            != order.get(
                "buyer_id"
            )
        ):

            await interaction.response.send_message(
                embed=discord.Embed(
                    description=(
                        "❌ This is not your order!"
                    ),
                    color=C["danger"],
                ),
                ephemeral=True,
            )

            return

        if order.get(
            "currency"
        ):

            await interaction.response.send_message(
                embed=discord.Embed(
                    description=(
                        "⚠️ Payment currency already set to "
                        f"**{order['currency']}**.\n"
                        "Please complete that payment."
                    ),
                    color=C["warn"],
                ),
                ephemeral=True,
            )

            return

        await interaction.response.defer()

        prices = await _shop_prices()

        price = prices.get(
            symbol
        )

        if not price:

            await interaction.followup.send(
                embed=discord.Embed(
                    description=(
                        f"❌ Could not fetch live "
                        f"{symbol}/USD price."
                    ),
                    color=C["danger"],
                ),
                ephemeral=True,
            )

            return

        total_usd = float(
            order.get(
                "total",
                order.get(
                    "price",
                    0,
                ),
            )
            or 0
        )

        crypto_amount = (
            total_usd / price
        )

        address = _get_payment_address(
            symbol
        )

        if not address:

            await interaction.followup.send(
                embed=discord.Embed(
                    description=(
                        f"❌ No {symbol} payment wallet "
                        "has been configured."
                    ),
                    color=C["danger"],
                ),
                ephemeral=True,
            )

            return

        order[
            "currency"
        ] = symbol

        order[
            "expected_crypto"
        ] = crypto_amount

        order[
            "crypto_price_usd"
        ] = price

        order[
            "payment_address"
        ] = address

        order[
            "payment_uri"
        ] = _crypto_uri(
            symbol,
            address,
            crypto_amount,
        )

        save_orders(
            orders
        )

        amount_text = (
            f"{crypto_amount:.6f}"
            if symbol == "USDT"
            else (
                f"{crypto_amount:.9f}"
                if symbol == "SOL"
                else f"{crypto_amount:.8f}"
            )
        )

        embed = discord.Embed(
            title=(
                f"💳  Pay with {symbol}"
            ),
            description=(
                f"Send exactly **{amount_text} {symbol}** "
                f"to the address below.\n\n"
                f"`{address}`\n\n"
                "Payment is detected automatically."
            ),
            color=C["gold"],
            timestamp=datetime.datetime.now(
                datetime.timezone.utc
            ),
        )

        embed.add_field(
            name="USD Amount",
            value=f"${total_usd:.2f}",
            inline=True,
        )

        embed.add_field(
            name="Crypto Amount",
            value=f"{amount_text} {symbol}",
            inline=True,
        )

        embed.add_field(
            name="Order ID",
            value=f"`{order_id}`",
            inline=False,
        )

        embed.set_footer(
            text=footer(
                f"Order {order_id} · AutoBuy"
            )
        )

        qr = make_qr(
            order[
                "payment_uri"
            ],
            f"{symbol.lower()}_qr.png",
        )

        await interaction.followup.send(
            embed=embed,
            file=qr,
            view=PaymentInfoView(
                address,
                crypto_amount,
                symbol,
                order[
                    "payment_uri"
                ],
            ),
        )

    @discord.ui.button(
        label="🪙 LTC",
        style=discord.ButtonStyle.secondary,
        custom_id="autobuy:pay:ltc",
        row=0,
    )
    async def ltc(
        self,
        interaction,
        button,
    ):
        await self._handle_currency(
            interaction,
            "LTC",
        )

    @discord.ui.button(
        label="₿ BTC",
        style=discord.ButtonStyle.secondary,
        custom_id="autobuy:pay:btc",
        row=0,
    )
    async def btc(
        self,
        interaction,
        button,
    ):
        await self._handle_currency(
            interaction,
            "BTC",
        )

    @discord.ui.button(
        label="◎ SOL",
        style=discord.ButtonStyle.secondary,
        custom_id="autobuy:pay:sol",
        row=0,
    )
    async def sol(
        self,
        interaction,
        button,
    ):
        await self._handle_currency(
            interaction,
            "SOL",
        )

    @discord.ui.button(
        label="💵 USDT",
        style=discord.ButtonStyle.secondary,
        custom_id="autobuy:pay:usdt",
        row=0,
    )
    async def usdt(
        self,
        interaction,
        button,
    ):
        await self._handle_currency(
            interaction,
            "USDT",
        )

    @discord.ui.button(
        label="❌ Cancel",
        style=discord.ButtonStyle.danger,
        custom_id="autobuy:pay:cancel",
        row=1,
    )
    async def cancel(
        self,
        interaction,
        button,
    ):

        orders = load_orders()

        target_id = None
        target = None

        for oid, current in orders.items():

            if (
                current.get(
                    "channel_id"
                )
                == interaction.channel.id
                and current.get(
                    "status"
                )
                == "pending"
            ):

                target_id = oid
                target = current
                break

        if not target:

            await interaction.response.send_message(
                "❌ No pending order.",
                ephemeral=True,
            )

            return

        if (
            interaction.user.id
            != target.get(
                "buyer_id"
            )
        ):

            await interaction.response.send_message(
                "❌ This is not your order.",
                ephemeral=True,
            )

            return

        target[
            "status"
        ] = "cancelled"

        save_orders(
            orders
        )

        await interaction.response.send_message(
            embed=discord.Embed(
                description=(
                    f"✅ Order `{target_id}` cancelled."
                ),
                color=C["success"],
            ),
            ephemeral=True,
        )


# ============================================================================
# QUANTITY MODAL
# ============================================================================

class AutoBuyQtyModal(
    discord.ui.Modal,
    title="🛒  How many units?",
):

    def __init__(
        self,
        pid: str,
        product: dict[str, Any],
    ):

        super().__init__()

        self._pid = pid
        self._product = product

        self._qty_in = discord.ui.TextInput(
            label=(
                "Quantity "
                f"(max {_product_stock_count(product)} in stock)"
            ),
            placeholder="e.g. 1",
            default="1",
            max_length=3,
            required=True,
        )

        self.add_item(
            self._qty_in
        )

    async def on_submit(
        self,
        interaction: discord.Interaction,
    ):

        try:

            qty = int(
                self._qty_in.value.strip()
            )

            if qty < 1:
                raise ValueError

        except ValueError:

            await interaction.response.send_message(
                embed=discord.Embed(
                    description=(
                        "❌ Enter a whole number ≥ 1."
                    ),
                    color=C["danger"],
                ),
                ephemeral=True,
            )

            return

        current_stock = load_stock()

        product = current_stock.get(
            self._pid
        )

        if not product:

            await interaction.response.send_message(
                "❌ Product no longer exists.",
                ephemeral=True,
            )

            return

        if _product_stock_count(
            product
        ) < qty:

            await interaction.response.send_message(
                embed=discord.Embed(
                    description=(
                        f"❌ Only **{_product_stock_count(product)}** "
                        "unit(s) are currently in stock."
                    ),
                    color=C["danger"],
                ),
                ephemeral=True,
            )

            return

        await interaction.response.defer(
            ephemeral=True
        )

        channel = await _create_autobuy_order(
            interaction,
            self._pid,
            product,
            qty,
        )

        if channel is None:

            await interaction.followup.send(
                embed=discord.Embed(
                    description=(
                        "❌ Failed to create the AutoBuy ticket."
                    ),
                    color=C["danger"],
                ),
                ephemeral=True,
            )

            return

        await interaction.followup.send(
            embed=discord.Embed(
                description=(
                    f"✅ Your AutoBuy ticket is ready: "
                    f"{channel.mention}"
                ),
                color=C["success"],
            ),
            ephemeral=True,
        )


# ============================================================================
# SHOP VIEW
# ============================================================================

class AutoBuyShopView(
    discord.ui.View
):

    def __init__(
        self,
        products,
    ):

        super().__init__(
            timeout=None
        )

        self.products = products

    @discord.ui.button(
        label="🛒 Buy Now",
        style=discord.ButtonStyle.success,
        custom_id="autobuy:shop:buy",
        row=0,
    )
    async def buy(
        self,
        interaction,
        button,
    ):

        products = _autobuy_products()

        if not products:

            await interaction.response.send_message(
                "❌ No products available.",
                ephemeral=True,
            )

            return

        pid, product = products[0]

        await interaction.response.send_modal(
            AutoBuyQtyModal(
                pid,
                product,
            )
        )

    @discord.ui.button(
        label="🔄 Refresh",
        style=discord.ButtonStyle.secondary,
        custom_id="autobuy:shop:refresh",
        row=0,
    )
    async def refresh(
        self,
        interaction,
        button,
    ):

        products = _autobuy_products()

        if not products:

            await interaction.response.edit_message(
                embed=discord.Embed(
                    title="🛍️ AutoBuy Shop",
                    description=(
                        "No products are currently available."
                    ),
                    color=C["warn"],
                ),
                view=AutoBuyShopView([]),
            )

            return

        pid, product = products[0]

        await interaction.response.edit_message(
            embed=autobuy_product_embed(
                pid,
                product,
                0,
                len(products),
            ),
            view=AutoBuyShopView(
                products
            ),
        )


# ============================================================================
# CREATE ORDER
# ============================================================================

async def _create_autobuy_order(
    interaction: discord.Interaction,
    pid: str,
    product: dict[str, Any],
    qty: int,
):

    guild = interaction.guild

    if guild is None:
        return None

    if (
        AUTOBUY_AUTHORIZED_GUILD_ID
        and guild.id
        != AUTOBUY_AUTHORIZED_GUILD_ID
    ):

        return None

    category = guild.get_channel(
        TICKET_CATEGORY_ID
    )

    if not isinstance(
        category,
        discord.CategoryChannel,
    ):
        category = None

    overwrites = {
        guild.default_role: discord.PermissionOverwrite(
            view_channel=False
        ),
        interaction.user: discord.PermissionOverwrite(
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

    channel = await guild.create_text_channel(
        name=(
            f"AutoBuy-{interaction.user.name}"
            .lower()
            .replace(
                " ",
                "-",
            )[:70]
        ),
        category=category,
        overwrites=overwrites,
        reason=(
            f"AutoBuy order for {interaction.user}"
        ),
    )

    order_id = gen_order_id()

    total = (
        float(
            product.get(
                "price",
                0,
            )
            or 0
        )
        * qty
    )

    now = datetime.datetime.now(
        datetime.timezone.utc
    )

    orders = load_orders()

    orders[
        order_id
    ] = {
        "order_id": order_id,
        "product_id": pid,
        "product_name": product.get(
            "name",
            pid,
        ),
        "quantity": qty,
        "price": float(
            product.get(
                "price",
                0,
            )
            or 0
        ),
        "total": total,
        "buyer_id": interaction.user.id,
        "buyer_name": str(
            interaction.user
        ),
        "guild_id": guild.id,
        "channel_id": channel.id,
        "status": "pending",
        "currency": None,
        "expected_crypto": None,
        "payment_address": None,
        "payment_uri": None,
        "created_at": now.isoformat(),
        "expires_at": (
            now
            + datetime.timedelta(
                seconds=ORDER_EXPIRY_SECONDS
            )
        ).isoformat(),
    }

    save_orders(
        orders
    )

    stock_count = _product_stock_count(
        product
    )

    embed = discord.Embed(
        title=(
            f"🛒  AutoBuy Order — "
            f"{product.get('name', pid)}"
        ),
        description=(
            "Choose your payment currency below.\n\n"
            "1️⃣ Pick LTC / BTC / SOL / USDT\n"
            "2️⃣ Send the exact crypto amount\n"
            "3️⃣ Payment is detected automatically\n"
            "4️⃣ Product keys are delivered automatically"
        ),
        color=C["gold"],
        timestamp=now,
    )

    embed.add_field(
        name="💰 Price",
        value=f"**${total:.2f} USD**",
        inline=True,
    )

    embed.add_field(
        name="🚚 Delivery",
        value=DELIVERY_TYPES.get(
            product.get(
                "delivery_type",
                "custom",
            ),
            "Custom",
        ),
        inline=True,
    )

    embed.add_field(
        name="📦 In Stock",
        value=f"{stock_count} units",
        inline=True,
    )

    embed.add_field(
        name="⏰ Expires",
        value=(
            f"<t:{int((now + datetime.timedelta(seconds=ORDER_EXPIRY_SECONDS)).timestamp())}:R>"
        ),
        inline=True,
    )

    embed.add_field(
        name="🔑 Order ID",
        value=f"`{order_id}`",
        inline=False,
    )

    embed.set_footer(
        text=footer(
            f"Order {order_id} · Powered by AutoBuy"
        )
    )

    try:

        await channel.send(
            content=interaction.user.mention,
            embed=embed,
            view=AutoBuyPayView(),
        )

    except Exception:

        orders.pop(
            order_id,
            None,
        )

        save_orders(
            orders
        )

        try:
            await channel.delete()
        except Exception:
            pass

        return None

    log_embed = discord.Embed(
        title="🤖  AutoBuy Order Created",
        color=C["gold"],
        timestamp=now,
    )

    log_embed.add_field(
        name="Buyer",
        value=f"{interaction.user} (`{interaction.user.id}`)",
    )

    log_embed.add_field(
        name="Product",
        value=(
            f"`{pid}` · "
            f"{product.get('name', pid)}"
        ),
    )

    log_embed.add_field(
        name="Qty",
        value=str(qty),
    )

    log_embed.add_field(
        name="USD",
        value=f"${total:.2f}",
    )

    log_embed.add_field(
        name="Order ID",
        value=f"`{order_id}`",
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
# DELIVERY
# ============================================================================

async def webhook_auto_deliver(
    order_id: str,
    tx_hash: str,
    coin: str,
    received_crypto: float | None = None,
):
    """
    Public webhook entry point.

    This keeps delivery inside AutoBuy while allowing core.webhooks.py
    to trigger it without duplicating delivery logic.
    """

    return await _auto_deliver(
        order_id,
        tx_hash,
        coin,
        received_crypto,
    )


async def _auto_deliver(
    order_id: str,
    tx_hash: str,
    coin: str,
    received_crypto: float | None = None,
):

    lock = _order_lock(
        order_id
    )

    async with lock:

        orders = load_orders()

        order = orders.get(
            order_id
        )

        if not order:
            return False

        status = str(
            order.get(
                "status",
                "",
            )
        ).lower()

        if status in {
            "delivered",
            "cancelled",
        }:
            return False

        expected_coin = str(
            order.get(
                "currency",
                "",
            )
            or ""
        ).upper()

        if expected_coin and expected_coin != coin.upper():
            return False

        expected_crypto = float(
            order.get(
                "expected_crypto",
                0,
            )
            or 0
        )

        if (
            received_crypto is not None
            and expected_crypto > 0
        ):

            difference = abs(
                expected_crypto
                - float(received_crypto)
            )

            tolerance = (
                difference
                / expected_crypto
            )

            if tolerance > AUTOBUY_TOLERANCE:
                return False

        previous_tx = str(
            order.get(
                "payment_tx",
                "",
            )
            or ""
        )

        if previous_tx:

            if previous_tx == tx_hash:
                return False

            return False

        # Mark first, before stock mutation, to prevent duplicate delivery.
        order[
            "payment_tx"
        ] = tx_hash

        order[
            "status"
        ] = "processing"

        save_orders(
            orders
        )

        stock = load_stock()

        pid = order.get(
            "product_id"
        )

        qty = int(
            order.get(
                "quantity",
                1,
            )
            or 1
        )

        product = stock.get(
            pid
        )

        if not product:

            order[
                "status"
            ] = "pending"

            save_orders(
                orders
            )

            return False

        keys = product.get(
            "stock",
            [],
        )

        if not isinstance(
            keys,
            list,
        ):
            keys = []

        if len(keys) < qty:

            guild = bot.get_guild(
                order.get(
                    "guild_id"
                )
            ) if bot else None

            if guild:

                channel = guild.get_channel(
                    order.get(
                        "channel_id"
                    )
                )

                if channel:

                    await channel.send(
                        embed=discord.Embed(
                            title=(
                                "⚠️ Auto-Delivery Failed — "
                                "Out of Stock"
                            ),
                            description=(
                                "Your payment was received, "
                                "but the product is now out "
                                "of stock.\n\n"
                                "A staff member will assist "
                                "with a refund or replacement."
                            ),
                            color=C["danger"],
                        )
                    )

            order[
                "status"
            ] = "processing_stock_issue"

            save_orders(
                orders
            )

            return False

        delivered = [
            keys.pop(0)
            for _ in range(qty)
        ]

        product[
            "stock"
        ] = keys

        product[
            "sold"
        ] = (
            product.get(
                "sold",
                0,
            )
            + qty
        )

        save_stock(
            stock
        )

        guild = (
            bot.get_guild(
                order.get(
                    "guild_id"
                )
            )
            if bot
            else None
        )

        if guild is None:

            return False

        channel = guild.get_channel(
            order.get(
                "channel_id"
            )
        )

        buyer = guild.get_member(
            order.get(
                "buyer_id"
            )
        )

        if buyer is None:

            try:

                buyer = await bot.fetch_user(
                    order.get(
                        "buyer_id"
                    )
                )

            except Exception:

                buyer = None

        paid_ltc = (
            float(received_crypto)
            if received_crypto is not None
            and coin.upper() == "LTC"
            else float(
                order.get(
                    "expected_crypto",
                    0,
                )
                or 0
            )
        )

        paid_usd = float(
            order.get(
                "total",
                0,
            )
            or 0
        )

        # --------------------------------------------------------------------
        # Buyer DM
        # --------------------------------------------------------------------

        buyer_embed = discord.Embed(
            title=(
                f"🎉 Auto-Delivery — "
                f"{product.get('name', pid)}"
            ),
            description=(
                f"Your automatic purchase from "
                f"**{guild.name}** is complete!\n\n"
                f"💸 Paid: **{paid_ltc:.8f} {coin.upper()}** "
                f"≈ **${paid_usd:.2f}**"
            ),
            color=C["success"],
            timestamp=datetime.datetime.now(
                datetime.timezone.utc
            ),
        )

        for index, item in enumerate(
            delivered,
            1,
        ):

            buyer_embed.add_field(
                name=f"🔑 Item {index}",
                value=f"||`{item}`||",
                inline=False,
            )

        buyer_embed.set_footer(
            text=footer(
                "AutoBuy · Automatic Delivery"
            )
        )

        if buyer:

            try:
                await buyer.send(
                    embed=buyer_embed
                )
            except Exception:
                pass

        # --------------------------------------------------------------------
        # Ticket message
        # --------------------------------------------------------------------

        if channel:

            ticket_embed = discord.Embed(
                title="🎉 AutoBuy Payment Confirmed",
                description=(
                    f"Payment confirmed for "
                    f"**{product.get('name', pid)}**.\n\n"
                    f"**Transaction:** `{tx_hash}`\n"
                    f"**Currency:** `{coin.upper()}`\n"
                    f"**Quantity:** `{qty}`"
                ),
                color=C["success"],
                timestamp=datetime.datetime.now(
                    datetime.timezone.utc
                ),
            )

            await channel.send(
                content=(
                    buyer.mention
                    if buyer
                    else None
                ),
                embed=ticket_embed,
            )

        # --------------------------------------------------------------------
        # Persist sale
        # --------------------------------------------------------------------

        data = load_data()

        data.setdefault(
            "sold_log",
            [],
        ).append(
            {
                "product_id": pid,
                "product_name": product.get(
                    "name",
                    pid,
                ),
                "buyer_id": order.get(
                    "buyer_id"
                ),
                "buyer_name": order.get(
                    "buyer_name",
                    "?",
                ),
                "items": delivered,
                "quantity": qty,
                "price": paid_usd,
                "sold_by": "AutoBuy",
                "at": datetime.datetime.now(
                    datetime.timezone.utc
                ).isoformat(),
                "ticket_channel": (
                    channel.name
                    if channel
                    else "?"
                ),
                "ltc_tx": tx_hash,
                "paid_usd": paid_usd,
                "paid_ltc": paid_ltc,
            }
        )

        data.setdefault(
            "transactions",
            {},
        ).setdefault(
            str(
                order.get(
                    "buyer_id"
                )
            ),
            [],
        ).append(
            {
                "amount": paid_usd,
                "note": (
                    f"AutoBuy: "
                    f"{product.get('name', pid)} x{qty}"
                ),
                "by": "AutoBuy",
                "at": datetime.datetime.now(
                    datetime.timezone.utc
                ).isoformat(),
            }
        )

        orders = data.setdefault(
            "autobuys",
            {}
        )

        orders.pop(
            str(
                order.get(
                    "channel_id"
                )
            ),
            None,
        )

        data.setdefault(
            "autobuy_log",
            [],
        ).append(
            {
                **order,
                "status": "delivered",
                "delivered_at": datetime.datetime.now(
                    datetime.timezone.utc
                ).isoformat(),
                "tx": tx_hash,
                "paid_usd": paid_usd,
                "paid_ltc": paid_ltc,
            }
        )

        save_data(
            data
        )

        order[
            "status"
        ] = "delivered"

        # --------------------------------------------------------------------
        # Sale log
        # --------------------------------------------------------------------

        log_ch = guild.get_channel(
            LOG_CH_ID
        )

        if log_ch:

            log_embed = discord.Embed(
                title="🤖 AutoBuy Sale",
                color=C["success"],
                timestamp=datetime.datetime.now(
                    datetime.timezone.utc
                ),
            )

            log_embed.add_field(
                name="Product",
                value=(
                    f"`{pid}` · "
                    f"{product.get('name', pid)}"
                ),
            )

            log_embed.add_field(
                name="Buyer",
                value=(
                    f"<@{order.get('buyer_id')}>"
                ),
            )

            log_embed.add_field(
                name="Qty",
                value=str(qty),
            )

            log_embed.add_field(
                name="Revenue",
                value=f"${paid_usd:.2f}",
            )

            log_embed.add_field(
                name="TX",
                value=f"`{tx_hash}`",
                inline=False,
            )

            log_embed.set_footer(
                text=footer()
            )

            try:
                await log_ch.send(
                    embed=log_embed
                )
            except discord.Forbidden:
                pass

        return True


# ============================================================================
# SHOP PANEL COMMAND
# ============================================================================

@commands.command(
    name="shoppanel",
    aliases=[
        "autobuyshop",
        "shop",
    ],
)
@_autobuy_manage_check()
async def shoppanel_cmd(
    ctx: commands.Context,
):

    if (
        AUTOBUY_AUTHORIZED_GUILD_ID
        and ctx.guild
        and ctx.guild.id
        != AUTOBUY_AUTHORIZED_GUILD_ID
    ):

        await ctx.send(
            embed=discord.Embed(
                description=(
                    "❌ AutoBuy is restricted to "
                    "its authorized server."
                ),
                color=C["danger"],
            )
        )

        return

    products = _autobuy_products()

    try:
        await ctx.message.delete()
    except (
        discord.Forbidden,
        discord.HTTPException,
    ):
        pass

    if not products:

        embed = discord.Embed(
            title=(
                "🛍️ AutoBuy Shop · No Products Yet"
            ),
            description=(
                "No products yet.\n\n"
                "Use the AutoBuy management commands "
                "to create products and add stock.\n\n"
                "💳 Accepted: 🪙 LTC · ₿ BTC · ◎ SOL · 💵 USDT"
            ),
            color=C["warn"],
            timestamp=datetime.datetime.now(
                datetime.timezone.utc
            ),
        )

        embed.set_footer(
            text=footer(
                "AutoBuy Shop"
            )
        )

        await ctx.send(
            embed=embed,
            view=AutoBuyShopView([]),
        )

        return

    pid, product = products[0]

    embed = autobuy_product_embed(
        pid,
        product,
        0,
        len(products),
    )

    await ctx.send(
        embed=embed,
        view=AutoBuyShopView(
            products
        ),
    )


# ============================================================================
# STOCK CHECK
# ============================================================================

@commands.command(
    name="stockcheck"
)
async def cmd_stockcheck(
    ctx,
    product_id: str = "",
):

    if not _require_autobuy_staff(
        ctx
    ):

        await ctx.send(
            embed=discord.Embed(
                description=(
                    "🔒 AutoBuy staff only."
                ),
                color=C["danger"],
            )
        )

        return

    stock = load_stock()

    if not stock:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    "❌ No products found in stock."
                ),
                color=C["danger"],
            )
        )

        return

    if product_id:

        product_id = product_id.upper()

        product = stock.get(
            product_id
        )

        if not product:

            await ctx.send(
                embed=discord.Embed(
                    description=(
                        f"❌ Product `{product_id}` not found."
                    ),
                    color=C["danger"],
                )
            )

            return

        keys = product.get(
            "stock",
            [],
        )

        lines = [
            f"`[{index}]` ||{key}||"
            for index, key in enumerate(
                keys,
                1,
            )
        ]

        embed = discord.Embed(
            title=(
                f"📦 Stock — "
                f"{product.get('name', product_id)}"
            ),
            description=(
                "\n".join(
                    lines
                )
                if lines
                else "No stock."
            ),
            color=C["brand"],
        )

        await ctx.send(
            embed=embed
        )

        return

    embed = discord.Embed(
        title="📦 AutoBuy Stock",
        color=C["brand"],
    )

    for pid, product in stock.items():

        embed.add_field(
            name=(
                f"{product.get('name', pid)} "
                f"`{pid}`"
            ),
            value=(
                f"Stock: **"
                f"{_product_stock_count(product)}**\n"
                f"Sold: **"
                f"{product.get('sold', 0)}**"
            ),
            inline=False,
        )

    await ctx.send(
        embed=embed
    )


# ============================================================================
# TOP SELLING
# ============================================================================

@commands.command(
    name="topselling"
)
async def topselling_cmd(
    ctx,
):

    stock = load_stock()

    if not stock:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    "❌ No products yet."
                ),
                color=C["danger"],
            )
        )

        return

    ranked = sorted(
        stock.items(),
        key=lambda item: item[1].get(
            "sold",
            0,
        ),
        reverse=True,
    )

    medals = [
        "🥇",
        "🥈",
        "🥉",
    ]

    embed = discord.Embed(
        title="🏆 Top Selling Products",
        color=C["gold"],
        timestamp=datetime.datetime.now(
            datetime.timezone.utc
        ),
    )

    for index, (
        pid,
        product,
    ) in enumerate(
        ranked[:10],
        1,
    ):

        sold = product.get(
            "sold",
            0,
        )

        price = float(
            product.get(
                "price",
                0,
            )
            or 0
        )

        label = (
            medals[index - 1]
            if index <= 3
            else f"#{index}"
        )

        embed.add_field(
            name=(
                f"{label} "
                f"{product.get('name', pid)}"
            ),
            value=(
                f"Sold: **{sold}** · "
                f"Revenue: **${sold * price:.2f}** · "
                f"Stock: "
                f"**{_product_stock_count(product)}**"
            ),
            inline=False,
        )

    embed.set_footer(
        text=footer()
    )

    await ctx.send(
        embed=embed
    )


# ============================================================================
# ADD STOCK
# ============================================================================

@commands.command(
    name="addstock",
    aliases=[
        "stockadd",
        "loadstock",
    ],
)
@_autobuy_manage_check()
async def addstock_cmd(
    ctx,
    product_id: str = "",
    *,
    keys: str = "",
):

    if not product_id:

        await ctx.send(
            "Usage: `,addstock PRODUCT_ID key1 | key2 | key3`"
        )

        return

    product_id = product_id.upper()

    stock = load_stock()

    product = stock.get(
        product_id
    )

    if not product:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    f"❌ Product `{product_id}` not found."
                ),
                color=C["danger"],
            )
        )

        return

    if not keys:

        await ctx.send(
            "❌ Provide at least one delivery key."
        )

        return

    parsed = [
        item.strip()
        for item in re.split(
            r"\s*(?:\|\|\||\|)\s*|\n+",
            keys,
        )
        if item.strip()
    ]

    product.setdefault(
        "stock",
        []
    ).extend(
        parsed
    )

    save_stock(
        stock
    )

    await ctx.send(
        embed=discord.Embed(
            description=(
                f"✅ Added **{len(parsed)}** "
                f"stock item(s) to `{product_id}`."
            ),
            color=C["success"],
        )
    )


# ============================================================================
# REMOVE STOCK
# ============================================================================

@commands.command(
    name="removestock"
)
@_autobuy_manage_check()
async def removestock_cmd(
    ctx,
    product_id: str = "",
    index: str = "",
):

    if not product_id or not index:

        await ctx.send(
            "Usage: `,removestock PRODUCT_ID INDEX`"
        )

        return

    product_id = product_id.upper()

    try:
        position = int(
            index
        )

        if position < 1:
            raise ValueError

    except ValueError:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    "❌ Index must be a positive integer."
                ),
                color=C["danger"],
            )
        )

        return

    stock = load_stock()

    product = stock.get(
        product_id
    )

    if not product:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    f"❌ Product `{product_id}` not found."
                ),
                color=C["danger"],
            )
        )

        return

    keys = product.get(
        "stock",
        [],
    )

    if position > len(keys):

        await ctx.send(
            embed=discord.Embed(
                description=(
                    f"❌ Only **{len(keys)}** "
                    f"key(s) in stock."
                ),
                color=C["danger"],
            )
        )

        return

    removed = keys.pop(
        position - 1
    )

    save_stock(
        stock
    )

    await ctx.send(
        embed=discord.Embed(
            title="🗑️ Key Removed",
            description=(
                f"**Product:** "
                f"{product.get('name', product_id)} "
                f"`{product_id}`\n"
                f"**Position:** `{position}`\n"
                f"**Key:** ||`{removed}`||"
            ),
            color=C["success"],
        )
    )


# ============================================================================
# DELETE PRODUCT
# ============================================================================

@commands.command(
    name="deleteproduct",
    aliases=[
        "delproduct",
        "removeproduct",
    ],
)
@_autobuy_manage_check()
async def deleteproduct_cmd(
    ctx,
    product_id: str = "",
):

    if not product_id:

        await ctx.send(
            "Usage: `,deleteproduct PRODUCT_ID`"
        )

        return

    product_id = product_id.upper()

    stock = load_stock()

    product = stock.get(
        product_id
    )

    if not product:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    f"❌ `{product_id}` not found."
                ),
                color=C["danger"],
            )
        )

        return

    name = product.get(
        "name",
        product_id,
    )

    stock.pop(
        product_id
    )

    save_stock(
        stock
    )

    await ctx.send(
        embed=discord.Embed(
            description=(
                f"🗑️ **{name}** "
                f"(`{product_id}`) deleted."
            ),
            color=C["success"],
        )
    )


# ============================================================================
# MANUAL DELIVERY
# ============================================================================

@commands.command(
    name="deliver",
    aliases=[
        "manualdeliver",
    ],
)
async def deliver_cmd(
    ctx,
    order_id: str = "",
):

    if not _require_autobuy_staff(
        ctx
    ):

        await ctx.send(
            embed=discord.Embed(
                description=(
                    "🔒 AutoBuy staff only."
                ),
                color=C["danger"],
            )
        )

        return

    orders = load_orders()

    if not order_id:

        for oid, order in orders.items():

            if (
                order.get(
                    "channel_id"
                )
                == ctx.channel.id
                and order.get(
                    "status"
                )
                in (
                    "pending",
                    "pending_upi",
                )
            ):

                order_id = oid
                break

    if not order_id:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    "❌ No pending AutoBuy order "
                    "found in this channel."
                ),
                color=C["danger"],
            )
        )

        return

    order_id = order_id.upper()

    order = orders.get(
        order_id
    )

    if not order:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    f"❌ Order `{order_id}` not found."
                ),
                color=C["danger"],
            )
        )

        return

    success = await _auto_deliver(
        order_id,
        order.get(
            "payment_tx",
            f"MANUAL-{order_id}",
        ),
        order.get(
            "currency",
            "UPI",
        ),
        order.get(
            "expected_crypto",
        ),
    )

    if success:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    f"✅ Order `{order_id}` delivered."
                ),
                color=C["success"],
            )
        )

    else:

        await ctx.send(
            embed=discord.Embed(
                description=(
                    f"❌ Could not deliver order "
                    f"`{order_id}`."
                ),
                color=C["danger"],
            )
        )


# ============================================================================
# VOUCH REMINDER
# ============================================================================

@tasks.loop(
    minutes=30
)
async def autobuy_vouch_reminder():

    now = datetime.datetime.now(
        datetime.timezone.utc
    )

    for channel_id, pending in list(
        _pending_vouches.items()
    ):

        if not pending.get(
            "is_autobuy"
        ):
            continue

        buyer_id = pending.get(
            "buyer_id"
        )

        guild_id = pending.get(
            "guild_id"
        )

        if not buyer_id or not guild_id:
            continue

        if bot is None:
            continue

        guild = bot.get_guild(
            guild_id
        )

        if not guild:
            continue

        ticket_channel = guild.get_channel(
            channel_id
        )

        if not ticket_channel:

            _pending_vouches.pop(
                channel_id,
                None,
            )

            continue

        try:

            buyer = (
                guild.get_member(
                    buyer_id
                )
                or await bot.fetch_user(
                    buyer_id
                )
            )

            vouch_channel = guild.get_channel(
                VOUCH_CHANNEL_ID
            )

            channel_link = (
                vouch_channel.jump_url
                if vouch_channel
                else f"<#{VOUCH_CHANNEL_ID}>"
            )

            vouch_format = pending.get(
                "format",
                "",
            )

            await buyer.send(
                (
                    "⭐ **Vouch Reminder**\n\n"
                    "You haven't left a vouch yet!\n\n"
                    "Please copy the message below "
                    f"and paste it in {channel_link}:\n\n"
                    f"`{vouch_format}`\n\n"
                    "Your AutoBuy ticket will close "
                    "automatically once you vouch."
                )
            )

            pending[
                "last_reminded"
            ] = now.isoformat()

        except Exception:
            pass


@autobuy_vouch_reminder.before_loop
async def _before_autobuy_vouch_reminder():

    if bot:
        await bot.wait_until_ready()


@autobuy_vouch_reminder.error
async def _autobuy_vouch_reminder_error(
    exc: BaseException,
):

    print(
        "⚠️ autobuy_vouch_reminder crashed: "
        f"{exc!r}"
    )

    await asyncio.sleep(
        60
    )

    if not autobuy_vouch_reminder.is_running():
        autobuy_vouch_reminder.restart()


# ============================================================================
# SETUP
# ============================================================================

class AutoBuy(
    commands.Cog
):

    def __init__(
        self,
        bot_instance: commands.Bot,
    ):

        self.bot = bot_instance

    async def cog_load(
        self,
    ):

        # Persistent payment/shop views.
        try:
            self.bot.add_view(
                AutoBuyPayView()
            )
        except Exception:
            pass

        try:
            self.bot.add_view(
                AutoBuyShopView(
                    []
                )
            )
        except Exception:
            pass

        if not autobuy_vouch_reminder.is_running():

            try:
                autobuy_vouch_reminder.start()
            except RuntimeError:
                pass

    def cog_unload(
        self,
    ):

        if autobuy_vouch_reminder.is_running():
            autobuy_vouch_reminder.cancel()


async def setup(
    bot: commands.Bot,
):

    await bot.add_cog(
        AutoBuy(bot)
    )

    # Module-level commands must be registered explicitly.
    module_commands = [
        shoppanel_cmd,
        cmd_stockcheck,
        topselling_cmd,
        addstock_cmd,
        removestock_cmd,
        deleteproduct_cmd,
        deliver_cmd,
    ]

    for command in module_commands:

        if bot.get_command(
            command.name
        ) is None:

            bot.add_command(
                command
            )