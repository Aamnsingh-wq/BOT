import discord
from discord import app_commands
from discord.ext import commands, tasks
import datetime
import io
import asyncio
import sqlite3
import json
import qrcode
import aiohttp
from config import PREFIX, LOG_CH_ID, STAFF_ROLE_ID
from core.database import (
    load_data,
    save_data,
    load_user_data,
    save_user_data,
    _accounts,
    _find_account,
    _set_account,
    _remove_account,
    _ltc_usd_price,
    _get_autobuy_seller_id,
    WALLETS,
    CURRENCY_INFO,
    C,
)
from config import (
    PREFIX,
    LOG_CH_ID,
    STAFF_ROLE_ID,
    VOUCH_CH_ID,
)
from utils.cog_shared import (
    bot,
    P,
    footer,
    send_log,
    register_module_commands,
    register_module_app_commands,
)
async def _build_wallet_embed(wallet: str) -> discord.Embed:
    """
    Build the wallet information embed.

    `wallet` is the wallet/currency key used by the existing
    wallet views and commands.
    """

    wallet = str(wallet).upper()

    info = CURRENCY_INFO.get(
        wallet,
        {},
    )

    name = info.get(
        "name",
        wallet,
    )

    emoji = info.get(
        "emoji",
        "💰",
    )

    color = info.get(
        "color",
        C.get("teal", 0x2F80ED),
    )

    embed = discord.Embed(
        title=f"{emoji} {name} Wallet",
        color=color,
        timestamp=datetime.datetime.now(
            datetime.timezone.utc
        ),
    )

    # --------------------------------------------------------
    # Wallet information
    # --------------------------------------------------------

    addresses = WALLETS.get(
        wallet,
        {},
    )

    if isinstance(addresses, dict):

        for network, address in addresses.items():

            if not address:
                continue

            embed.add_field(
                name=f"📍 {network}",
                value=f"`{address}`",
                inline=False,
            )

    elif addresses:

        embed.add_field(
            name="📍 Address",
            value=f"`{addresses}`",
            inline=False,
        )

    embed.set_footer(
        text=footer(
            "Blood Oath Wallet"
        )
    )

    return embed

class WalletDetailView(discord.ui.View):
    """Row 0: Copy LTC / BTC / USDT / SOL  |  Row 1: Switch wallet + Refresh."""

    def __init__(self, wallet_name: str):
        super().__init__(timeout=300)
        self.wallet_name = wallet_name

    # ── Copy buttons ────────────────────────────────────────────────
    @discord.ui.button(label="📋 Copy LTC",  style=discord.ButtonStyle.secondary, row=0)
    async def copy_ltc(self, i: discord.Interaction, btn: discord.ui.Button):
        await i.response.send_message(WALLETS[self.wallet_name]["LTC"], ephemeral=True)

    @discord.ui.button(label="📋 Copy BTC",  style=discord.ButtonStyle.secondary, row=0)
    async def copy_btc(self, i: discord.Interaction, btn: discord.ui.Button):
        await i.response.send_message(WALLETS[self.wallet_name]["BTC"], ephemeral=True)

    @discord.ui.button(label="📋 Copy USDT", style=discord.ButtonStyle.secondary, row=0)
    async def copy_usdt(self, i: discord.Interaction, btn: discord.ui.Button):
        await i.response.send_message(WALLETS[self.wallet_name]["USDT"], ephemeral=True)

    @discord.ui.button(label="📋 Copy SOL",  style=discord.ButtonStyle.secondary, row=0)
    async def copy_sol(self, i: discord.Interaction, btn: discord.ui.Button):
        await i.response.send_message(WALLETS[self.wallet_name]["SOL"], ephemeral=True)

    # ── Switch / Refresh ────────────────────────────────────────────
    @discord.ui.button(label="🔄 Switch Wallet", style=discord.ButtonStyle.primary, row=1)
    async def switch_wallet(self, i: discord.Interaction, btn: discord.ui.Button):
        other = "ishu" if self.wallet_name == "sp" else "sp"
        await i.response.defer()
        embed = await _build_wallet_embed(other)
        await i.message.edit(embed=embed, view=WalletDetailView(other))

    @discord.ui.button(label="🔁 Refresh", style=discord.ButtonStyle.secondary, row=1)
    async def refresh_bal(self, i: discord.Interaction, btn: discord.ui.Button):
        await i.response.defer()
        embed = await _build_wallet_embed(self.wallet_name)
        await i.message.edit(embed=embed, view=WalletDetailView(self.wallet_name))


class WalletPickerView(discord.ui.View):
    """Initial picker: choose sp or ishu wallet."""

    def __init__(self):
        super().__init__(timeout=120)

    @discord.ui.button(label="👑 sp Wallet",   style=discord.ButtonStyle.primary, row=0)
    async def pick_sp(self, i: discord.Interaction, btn: discord.ui.Button):
        await i.response.defer()
        embed = await _build_wallet_embed("sp")
        await i.message.edit(embed=embed, view=WalletDetailView("sp"))

    @discord.ui.button(label="🤝 ishu Wallet", style=discord.ButtonStyle.success, row=0)
    async def pick_ishu(self, i: discord.Interaction, btn: discord.ui.Button):
        await i.response.defer()
        embed = await _build_wallet_embed("ishu")
        await i.message.edit(embed=embed, view=WalletDetailView("ishu"))


class CurrencySelect(discord.ui.Select):
    def __init__(self):
        opts = [
            discord.SelectOption(
                label=f"{info['emoji']}  {info['name']} ({sym})",
                value=sym,
                description=f"Address: {info['address'][:32]}…",
            )
            for sym, info in CURRENCY_INFO.items()
        ]
        super().__init__(placeholder="💱  Choose a currency to pay with …",
                         options=opts, custom_id="pay:currency:select")

    async def callback(self, i: discord.Interaction):
        sym  = self.values[0]
        info = CURRENCY_INFO[sym]
        addr = info["address"]
        e = discord.Embed(
            title=f"{info['emoji']}  Pay with {info['name']} ({sym})",
            color=info["color"],
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        e.add_field(name="📬 Wallet Address", value=f"```{addr}```", inline=False)
        e.add_field(
            name="📋 How to Pay",
            value=(
                f"**1.** Copy the address above\n"
                f"**2.** Send your {sym} from any wallet app\n"
                f"**3.** Screenshot the TX and share it in the ticket\n\n"
                f"Or scan the QR code below with your wallet app."
            ),
            inline=False,
        )
        qr_file = make_qr(addr, f"{sym.lower()}_addr_qr.png")
        e.set_image(url=f"attachment://{sym.lower()}_addr_qr.png")
        e.set_footer(text=footer("Scan the QR or copy the address above"))
        await i.response.send_message(embed=e, file=qr_file, ephemeral=True)


class PaymentMenuView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=180)
        self.add_item(CurrencySelect())


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  SLASH COMMANDS  ·  User-installable  ·  Works in servers, DMs & user DMs
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

_IA = discord.app_commands.allowed_installs(guilds=True, users=True)
_IC = discord.app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)

# ── /pay  UI  ─────────────────────────────────────────────────────────────

class _USDTNetworkPaySelect(discord.ui.Select):
    def __init__(self, uid: str):
        self._uid = uid
        super().__init__(
            placeholder="Select USDT network…", min_values=1, max_values=1,
            options=[
                discord.SelectOption(label="⟠ Ethereum (ERC-20)",        value="ERC20"),
                discord.SelectOption(label="🔴 Tron (TRC-20)", value="TRC20"),
                discord.SelectOption(label="🟣 Polygon (POL)", value="POL"),
            ],
        )

    async def callback(self, interaction: discord.Interaction):
        net_key  = self.values[0]
        rec      = load_user_data().get(self._uid, {})
        usdt_d   = rec.get("usdt")
        net_info = USDT_NETWORK_INFO[net_key]

        addr = _usdt_get_addr(usdt_d, net_key) if usdt_d else None

        if not addr:
            await interaction.response.send_message(
                content=(
                    f"❌ No USDT address saved for **{net_info['name']}**.\n"
                    f"Use `/setusdt` and pick **{net_info['name']}** to save one."
                ),
                ephemeral=True)
            return

        await interaction.response.send_message(
            content=(
                f"💵 **USDT Payment ({net_info['name']})**\n"
                f"Send your payment to:\n\n"
                f"`{addr}`\n\n"
                f"📋 **Tap to copy the address**\n"
                f"📸 **Send a screenshot after payment is done**\n\n"
                f"⚠️ Make sure you send on the **{net_info['name']}** network!"
            ),
            ephemeral=True,
        )


class _USDTNetworkPayView(discord.ui.View):
    def __init__(self, uid: str):
        super().__init__(timeout=60)
        self.add_item(_USDTNetworkPaySelect(uid))


class _PayMethodSelect(discord.ui.Select):
    def __init__(self, uid: str):
        self._uid = uid
        super().__init__(
            placeholder="Choose payment method…", min_values=1, max_values=1,
            options=[
                discord.SelectOption(label="🪙 Litecoin (LTC)",       value="LTC"),
                discord.SelectOption(label="◎  Solana (SOL)",          value="SOL"),
                discord.SelectOption(label="💵 Tether USD (USDT)",     value="USDT"),
                discord.SelectOption(label="📲 UPI",                    value="UPI"),
            ],
        )

    async def callback(self, interaction: discord.Interaction):
        choice = self.values[0]
        rec    = load_user_data().get(self._uid, {})

        if choice == "USDT":
            await interaction.response.send_message(
                content="💵 **USDT** — Select the network you want to pay on:",
                view=_USDTNetworkPayView(self._uid), ephemeral=True,
            )
            return

        labels = {"LTC": ("🪙", "Litecoin (LTC)"), "SOL": ("◎", "Solana (SOL)"), "UPI": ("📲", "UPI")}
        emoji, label = labels[choice]
        addr_key = choice.lower()
        addr = rec.get(addr_key)

        if not addr:
            await interaction.response.send_message(
                content=f"❌ No **{label}** address saved. Use `/set{addr_key}` first.",
                ephemeral=True,
            )
            return

        await interaction.response.send_message(
            content=(
                f"{emoji} **Payment via {label}**\n"
                f"Send your payment to:\n\n"
                f"`{addr}`\n\n"
                f"📋 **Tap to copy the address**\n"
                f"📸 **Send a screenshot after payment is done**"
            ),
            ephemeral=True,
        )


class _PayView(discord.ui.View):
    def __init__(self, uid: str):
        super().__init__(timeout=120)
        self.add_item(_PayMethodSelect(uid))


# ── loading embed helper ───────────────────────────────────────────────────

LOADING_GIF = "https://media.tenor.com/On7kvXhzml4AAAAM/loading.gif"

_COIN_LOGOS = {
    # Animated GIFs — spinning/glowing coin logos for richer embeds
    "LTC":  "https://media.tenor.com/GSScrv5MmLkAAAAM/ltc-litecoin.gif",
    "SOL":  "https://media.tenor.com/OZXOSTQFGYwAAAAM/solana-sol.gif",
    "USDT": "https://media.tenor.com/EzCJDVPD_RQAAAAM/tether-usdt.gif",
    "BTC":  "https://media.tenor.com/Jdkb5v0n0hUAAAAM/bitcoin-btc.gif",
    "ERC20":"https://media.tenor.com/ZbVMriMEcCYAAAAM/ethereum-eth.gif",
    "TRC20":"https://media.tenor.com/gkJ3RbLDxCcAAAAM/tron-trx.gif",
    "POL":  "https://media.tenor.com/JZB7B0gBpDQAAAAM/polygon-matic.gif",
    "UPI":  "https://media.tenor.com/uXSMniPHWvUAAAAM/upi-payment.gif",
    # Static fallbacks (used automatically by Discord if GIF fails to load)
    "_static_LTC":  "https://cryptologos.cc/logos/litecoin-ltc-logo.png",
    "_static_SOL":  "https://cryptologos.cc/logos/solana-sol-logo.png",
    "_static_USDT": "https://cryptologos.cc/logos/tether-usdt-logo.png",
    "_static_BTC":  "https://cryptologos.cc/logos/bitcoin-btc-logo.png",
    "_static_ERC20":"https://cryptologos.cc/logos/ethereum-eth-logo.png",
    "_static_TRC20":"https://cryptologos.cc/logos/tron-trx-logo.png",
    "_static_POL":  "https://cryptologos.cc/logos/polygon-matic-logo.png",
    "_static_UPI":  "https://upload.wikimedia.org/wikipedia/commons/thumb/e/e1/UPI-Logo-vector.svg/1200px-UPI-Logo-vector.svg.png",
}

def _bot_icon() -> str:
    """Return the bot's avatar URL (Discord CDN) for use in embed author/footer icons."""
    try:
        return bot.user.display_avatar.url
    except Exception:
        return ""


def _loading_embed(title: str = "Loading…", subtitle: str = "Connecting to the blockchain…") -> discord.Embed:
    e = discord.Embed(
        title=f"⏳  {title}",
        description=(
            f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"> 🔍  **{subtitle}**\n"
            f"> *Hang tight — this takes just a moment…*\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
        ),
        color=0x5865F2,
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    e.set_author(name="Blood Oath Bot", icon_url=_bot_icon())
    e.set_image(url=LOADING_GIF)
    e.set_footer(text="⏳  Blood Oath Bot  ·  Live blockchain data", icon_url=_bot_icon())
    return e


def _err_embed(desc: str) -> discord.Embed:
    e = discord.Embed(
        title="❌  Request Failed",
        description=(
            f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"{desc}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
        ),
        color=0xFF4444,
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    e.set_author(name="Blood Oath Bot", icon_url=_bot_icon())
    e.set_footer(text="💡  Multiple API sources are retried automatically — try again in a moment.", icon_url=_bot_icon())
    return e

# ── address management ─────────────────────────────────────────────────────

def _usdt_get_addr(usdt_d: dict, network: str) -> str | None:
    """Resolve a USDT address for a specific network, handling both storage formats.

    New multi-network format : {"ERC20": "0x…", "TRC20": "T…", "POL": "0x…"}
    Old single-network format: {"address": "0x…", "network": "ERC20"}  (legacy)
    """
    if not usdt_d:
        return None
    addr = usdt_d.get(network)
    if addr:
        return addr
    # legacy single-network format — match only if the saved network matches
    if usdt_d.get("network") == network:
        return usdt_d.get("address") or None
    return None





# ============================================================
# WALLET-LOCAL SHARED HELPERS
# ============================================================

import time as _time


_API_FAIL_COUNT: dict[str, int] = {}
_API_DEAD_UNTIL: dict[str, float] = {}
_CIRCUIT_COOLDOWN = 60.0
_CIRCUIT_THRESHOLD = 3


def _circuit_ok(name: str) -> bool:
    until = _API_DEAD_UNTIL.get(name, 0.0)
    if until == 0.0:
        return True
    if _time.time() > until:
        _API_DEAD_UNTIL.pop(name, None)
        _API_FAIL_COUNT.pop(name, None)
        return True
    return False


def _circuit_fail(name: str) -> None:
    count = _API_FAIL_COUNT.get(name, 0) + 1
    _API_FAIL_COUNT[name] = count
    if count >= _CIRCUIT_THRESHOLD:
        _API_DEAD_UNTIL[name] = _time.time() + _CIRCUIT_COOLDOWN


def _circuit_success(name: str) -> None:
    _API_FAIL_COUNT.pop(name, None)
    _API_DEAD_UNTIL.pop(name, None)


def ts() -> str:
    return datetime.datetime.now(
        datetime.timezone.utc
    ).strftime("%d %b %Y · %H:%M UTC")


def make_qr(content: str, fname: str = "qr.png") -> discord.File:
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_H,
        box_size=10,
        border=4,
    )
    qr.add_data(content)
    qr.make(fit=True)
    img = qr.make_image(
        fill_color="black",
        back_color="white",
    )
    buf = io.BytesIO()
    img.save(buf, "PNG")
    buf.seek(0)
    return discord.File(buf, fname)


USDT_NETWORK_INFO: dict = {
    "ERC20": {
        "name": "Ethereum (ERC-20)",
        "emoji": "⟠",
        "color": 0x627EEA,
        "contract": "0xdAC17F958D2ee523a2206206994597C13D831ec7",
        "api_url": "https://api.etherscan.io/api",
        "explorer_tx": "https://etherscan.io/tx/{}",
        "decimals": 6,
    },
    "TRC20": {
        "name": "Tron (TRC-20)",
        "emoji": "🔴",
        "color": 0xFF0013,
        "contract": "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t",
        "api_url": "https://apilist.tronscanapi.com/api",
        "explorer_tx": "https://tronscan.org/#/transaction/{}",
        "decimals": 6,
    },
    "POL": {
        "name": "Polygon (POL)",
        "emoji": "🟣",
        "color": 0x8247E5,
        "contract": "0xc2132D05D31c914a87C6611C10748AEb04B58e8F",
        "api_url": "https://api.polygonscan.com/api",
        "explorer_tx": "https://polygonscan.com/tx/{}",
        "decimals": 6,
    },
}


async def _usdt_balance_multinet(
    addr: str,
    network: str,
) -> dict | None:
    """Fetch a USDT balance for ERC20/TRC20/POL without requiring another cog."""
    network = network.upper()

    try:
        if network == "TRC20":
            url = (
                "https://apilist.tronscanapi.com/api/account"
                f"?address={addr}"
            )
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    url,
                    timeout=aiohttp.ClientTimeout(total=12),
                ) as response:
                    if response.status != 200:
                        return None
                    data = await response.json()

            for token in data.get("trc20token_balances", []):
                if token.get("tokenAbbr", "").upper() == "USDT":
                    raw = float(token.get("balance", 0))
                    decimals = int(token.get("tokenDecimal", 6))
                    return {
                        "balance": raw / (10 ** decimals),
                        "network": network,
                    }

            return {
                "balance": 0.0,
                "network": network,
            }

        if network == "POL":
            url = (
                "https://api.polygonscan.com/api"
                "?module=account&action=tokenbalance"
                f"&contractaddress={USDT_NETWORK_INFO['POL']['contract']}"
                f"&address={addr}&tag=latest"
            )
        else:
            url = (
                "https://api.etherscan.io/api"
                "?module=account&action=tokenbalance"
                f"&contractaddress={USDT_NETWORK_INFO['ERC20']['contract']}"
                f"&address={addr}&tag=latest"
            )

        async with aiohttp.ClientSession() as session:
            async with session.get(
                url,
                timeout=aiohttp.ClientTimeout(total=12),
            ) as response:
                if response.status != 200:
                    return None
                data = await response.json()

        result = data.get("result")
        if result is None:
            return None

        return {
            "balance": int(result) / 1e6,
            "network": network,
        }

    except Exception:
        return None


async def _lookup_txid_ltc(txid: str) -> dict | None:
    """Look up a Litecoin transaction using public explorers."""
    try:
        url = f"https://api.blockcypher.com/v1/ltc/main/txs/{txid}"
        async with aiohttp.ClientSession() as session:
            async with session.get(
                url,
                timeout=aiohttp.ClientTimeout(total=12),
            ) as response:
                if response.status != 200:
                    return None
                data = await response.json()

        return {
            "hash": data.get("hash", txid),
            "confirmed": data.get("confirmed"),
            "confirmations": data.get("confirmations", 0),
            "block_height": data.get("block_height"),
            "total": data.get("total", 0) / 1e8,
            "fees": data.get("fees", 0) / 1e8,
            "explorer": f"https://live.blockcypher.com/ltc/tx/{txid}/",
        }

    except Exception:
        return None


async def _lookup_txid_sol(txid: str) -> dict | None:
    """Look up a Solana transaction using Solscan's public API."""
    try:
        url = f"https://public-api.solscan.io/transaction/detail?tx={txid}"
        async with aiohttp.ClientSession() as session:
            async with session.get(
                url,
                headers={"User-Agent": "BloodOathBot/1.0"},
                timeout=aiohttp.ClientTimeout(total=12),
            ) as response:
                if response.status != 200:
                    return None
                data = await response.json()

        return {
            "hash": txid,
            "status": data.get("status"),
            "block_time": data.get("blockTime"),
            "fee": data.get("fee"),
            "explorer": f"https://solscan.io/tx/{txid}",
        }

    except Exception:
        return None


async def _lookup_txid_usdt(
    txid: str,
    network: str,
) -> dict | None:
    """Return a useful explorer record for a USDT transaction."""
    network = network.upper()

    info = USDT_NETWORK_INFO.get(network)
    if not info:
        return None

    return {
        "hash": txid,
        "network": network,
        "explorer": info["explorer_tx"].format(txid),
    }


# ============================================================
# BLOCKCHAIN HELPERS COPIED FROM THE PROJECT'S VOUCH MODULE
# ============================================================

async def _btc_tx_history(addr: str, limit: int = 8) -> list:
    """Fetch recent BTC transactions via BlockCypher."""
    url = f"https://api.blockcypher.com/v1/btc/main/addrs/{addr}/full?limit={limit}"
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(url, timeout=aiohttp.ClientTimeout(total=15)) as r:
                if r.status != 200:
                    return []
                j = await r.json()
        txs = []
        for tx in j.get("txs", []):
            outs_to  = sum(o["value"] for o in tx.get("outputs", []) if addr in o.get("addresses", []))
            ins_from = sum(inp.get("output_value", 0) for inp in tx.get("inputs", [])
                          if addr in (inp.get("addresses") or []))
            direction = "in" if outs_to > ins_from else "out"
            amt = abs(outs_to - ins_from) / 1e8
            txs.append({
                "hash":          tx.get("hash", "?"),
                "direction":     direction,
                "amount":        amt,
                "confirmations": tx.get("confirmations", 0),
                "at":            tx.get("received", "")[:19].replace("T", " "),
            })
        return txs
    except Exception:
        return []


async def _ltc_tx_history(addr: str, limit: int = 8) -> list:
    """Fetch recent LTC transactions.
    Primary: BlockCypher.  Fallback 1: Blockchair.  Fallback 2: SoChain.
    All three guarded by the circuit breaker.
    """
    headers = {"User-Agent": "Mozilla/5.0 BloodOathBot/1.0"}

    def _parse_blockcypher(j: dict) -> list:
        txs = []
        for tx in j.get("txs", []):
            outs_to  = sum(o["value"] for o in tx.get("outputs", []) if addr in o.get("addresses", []))
            ins_from = sum(inp.get("output_value", 0) for inp in tx.get("inputs", [])
                          if addr in (inp.get("addresses") or []))
            direction = "in" if outs_to > ins_from else "out"
            amt = abs(outs_to - ins_from) / 1e8
            txs.append({
                "hash":          tx.get("hash", "?"),
                "direction":     direction,
                "amount":        amt,
                "confirmations": tx.get("confirmations", 0),
                "at":            tx.get("received", "")[:19].replace("T", " "),
            })
        return txs

    # ── Primary: BlockCypher ────────────────────────────────────────────────
    if _circuit_ok("blockcypher_ltc_tx"):
        try:
            url = f"https://api.blockcypher.com/v1/ltc/main/addrs/{addr}/full?limit={limit}"
            async with aiohttp.ClientSession(headers=headers) as s:
                async with s.get(url, timeout=aiohttp.ClientTimeout(total=15)) as r:
                    if r.status == 429:
                        _circuit_fail("blockcypher_ltc_tx")
                    elif r.status == 200:
                        j = await r.json()
                        result = _parse_blockcypher(j)
                        if result:
                            _circuit_success("blockcypher_ltc_tx")
                            return result
                    else:
                        _circuit_fail("blockcypher_ltc_tx")
        except Exception:
            _circuit_fail("blockcypher_ltc_tx")

    # ── Fallback 1: Blockchair ───────────────────────────────────────────────
    if _circuit_ok("blockchair_ltc_tx"):
        try:
            url2 = (f"https://api.blockchair.com/litecoin/dashboards/address/{addr}"
                    f"?transaction_details=true&limit={limit}")
            async with aiohttp.ClientSession(headers=headers) as s:
                async with s.get(url2, timeout=aiohttp.ClientTimeout(total=15)) as r:
                    if r.status == 429 or r.status == 402:
                        _circuit_fail("blockchair_ltc_tx")
                    elif r.status == 200:
                        j    = await r.json()
                        data = (j.get("data") or {}).get(addr, {})
                        txs  = []
                        for tx in (data.get("transactions") or [])[:limit]:
                            delta     = tx.get("balance_change", 0)
                            amt       = abs(delta) / 1e8
                            direction = "in" if delta > 0 else "out"
                            ts_raw    = tx.get("time", "")[:19].replace("T", " ")
                            txs.append({
                                "hash":          tx.get("hash", "?"),
                                "direction":     direction,
                                "amount":        amt,
                                "confirmations": 1 if tx.get("block_id") else 0,
                                "at":            ts_raw,
                            })
                        if txs:
                            _circuit_success("blockchair_ltc_tx")
                            return txs
                    else:
                        _circuit_fail("blockchair_ltc_tx")
        except Exception:
            _circuit_fail("blockchair_ltc_tx")

    # ── Fallback 2: LitecoinSpace (mempool.space fork, free, no key) ────────
    if _circuit_ok("litecoinspace_ltc_tx"):
        try:
            url3 = f"https://litecoinspace.org/api/address/{addr}/txs"
            async with aiohttp.ClientSession(headers=headers) as s:
                async with s.get(url3, timeout=aiohttp.ClientTimeout(total=15)) as r:
                    if r.status == 200:
                        raw_txs = await r.json()
                        _circuit_success("litecoinspace_ltc_tx")
                        txs = []
                        for tx in (raw_txs or [])[:limit]:
                            # vout: sum outputs whose scriptpubkey_address matches our addr
                            received = sum(
                                v.get("value", 0) for v in tx.get("vout", [])
                                if v.get("scriptpubkey_address") == addr
                            )
                            # vin: sum inputs where prevout belonged to our addr
                            spent = sum(
                                inp.get("prevout", {}).get("value", 0)
                                for inp in tx.get("vin", [])
                                if inp.get("prevout", {}).get("scriptpubkey_address") == addr
                            )
                            net   = received - spent
                            confs = tx.get("status", {}).get("block_height", None)
                            txs.append({
                                "hash":          tx.get("txid", "?"),
                                "direction":     "in" if net > 0 else "out",
                                "amount":        abs(net) / 1e8,
                                "confirmations": 1 if confs else 0,
                                "at":            "",
                            })
                        if txs:
                            return txs
                    else:
                        _circuit_fail("litecoinspace_ltc_tx")
        except Exception:
            _circuit_fail("litecoinspace_ltc_tx")

    return []


async def _usdt_erc20_tx_history(addr: str, limit: int = 8) -> list:
    """Fetch recent USDT ERC-20 transactions via Etherscan (direction/at format).
    NOTE: renamed from _usdt_tx_history to avoid shadowing the 3-arg version at
    line ~1997 which is used by /txh and returns {hash, amount, time, label, explorer}.
    """
    usdt_contract = "0xdAC17F958D2ee523a2206206994597C13D831ec7"
    url = (
        f"https://api.etherscan.io/api?module=account&action=tokentx"
        f"&contractaddress={usdt_contract}&address={addr}"
        f"&sort=desc&offset={limit}&page=1"
    )
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(url, timeout=aiohttp.ClientTimeout(total=15)) as r:
                if r.status != 200:
                    return []
                j = await r.json()
        if j.get("status") != "1":
            return []
        txs = []
        for tx in j.get("result", [])[:limit]:
            direction = "in" if tx.get("to", "").lower() == addr.lower() else "out"
            decimals  = int(tx.get("tokenDecimal", 6))
            amt       = int(tx.get("value", 0)) / (10 ** decimals)
            ts_str    = datetime.datetime.utcfromtimestamp(int(tx.get("timeStamp", 0))).strftime("%Y-%m-%d %H:%M")
            txs.append({
                "hash":          tx.get("hash", "?"),
                "direction":     direction,
                "amount":        amt,
                "confirmations": int(tx.get("confirmations", 0)),
                "at":            ts_str,
            })
        return txs
    except Exception:
        return []


async def _sol_tx_history(addr: str, limit: int = 8) -> list:
    """Fetch recent Solana transactions with real SOL amounts via mainnet-beta RPC.
    Step 1: getSignaturesForAddress  →  get list of sigs.
    Step 2: concurrent getTransaction for each sig  →  pre/post balances → actual amount.
    """
    rpc = "https://api.mainnet-beta.solana.com"
    try:
        async with aiohttp.ClientSession() as s:
            # ── Step 1: get signatures ────────────────────────────────────────
            async with s.post(
                rpc,
                json={"jsonrpc": "2.0", "id": 1, "method": "getSignaturesForAddress",
                      "params": [addr, {"limit": limit}]},
                timeout=aiohttp.ClientTimeout(total=15),
            ) as r:
                if r.status != 200:
                    return []
                j = await r.json()
            sig_infos = j.get("result", [])
            if not sig_infos:
                return []

            # ── Step 2: fetch all TX details concurrently ─────────────────────
            async def _fetch_tx(sig_info: dict) -> dict:
                sig     = sig_info.get("signature", "?")
                ts_unix = sig_info.get("blockTime")
                ts_str  = (datetime.datetime.utcfromtimestamp(ts_unix).strftime("%Y-%m-%d %H:%M")
                           if ts_unix else "?")
                err     = sig_info.get("err")
                amount  = None
                direction = "?"
                try:
                    async with s.post(
                        rpc,
                        json={"jsonrpc": "2.0", "id": 2, "method": "getTransaction",
                              "params": [sig, {"encoding": "json",
                                               "maxSupportedTransactionVersion": 0}]},
                        timeout=aiohttp.ClientTimeout(total=10),
                    ) as r2:
                        td = await r2.json()
                    res  = td.get("result") or {}
                    meta = res.get("meta") or {}
                    pre_bals  = meta.get("preBalances", [])
                    post_bals = meta.get("postBalances", [])
                    msg_data  = (res.get("transaction") or {}).get("message") or {}
                    accounts  = msg_data.get("accountKeys") or []
                    for idx, acct in enumerate(accounts):
                        acct_key = acct if isinstance(acct, str) else (acct.get("pubkey") or "")
                        if acct_key == addr:
                            if idx < len(pre_bals) and idx < len(post_bals):
                                diff  = post_bals[idx] - pre_bals[idx]
                                fee   = meta.get("fee", 0) if idx == 0 else 0
                                amount = abs(diff + fee) / 1e9   # exclude fee for sender
                                direction = "in" if diff > 0 else "out"
                            break
                except Exception:
                    pass
                return {"hash": sig, "direction": direction, "amount": amount,
                        "confirmations": 0 if err else 1, "at": ts_str, "err": err}

            tasks = [_fetch_tx(si) for si in sig_infos]
            results = await asyncio.gather(*tasks)
            return list(results)
    except Exception:
        return []


async def _sol_balance(addr: str) -> dict | None:
    """Fetch SOL balance with both finalized (confirmed) and processed (pending) amounts."""
    url = "https://api.mainnet-beta.solana.com"
    try:
        async with aiohttp.ClientSession() as s:
            async with s.post(
                url,
                json={"jsonrpc": "2.0", "id": 1, "method": "getBalance",
                      "params": [addr, {"commitment": "finalized"}]},
                timeout=aiohttp.ClientTimeout(total=12),
            ) as r:
                j_fin = await r.json()
            async with s.post(
                url,
                json={"jsonrpc": "2.0", "id": 2, "method": "getBalance",
                      "params": [addr, {"commitment": "processed"}]},
                timeout=aiohttp.ClientTimeout(total=12),
            ) as r:
                j_proc = await r.json()
        confirmed = j_fin.get("result", {}).get("value")
        processed = j_proc.get("result", {}).get("value")
        if confirmed is None:
            return None
        return {
            "confirmed": confirmed / 1e9,
            "processed": processed / 1e9 if processed is not None else confirmed / 1e9,
        }
    except Exception:
        return None


async def _sol_get_sigs(addr: str, limit: int = 10) -> list[str]:
    """Lightweight: fetch only transaction signatures for an address (no per-tx RPC calls)."""
    url = "https://api.mainnet-beta.solana.com"
    try:
        async with aiohttp.ClientSession() as s:
            async with s.post(
                url,
                json={
                    "jsonrpc": "2.0", "id": 1,
                    "method": "getSignaturesForAddress",
                    "params": [addr, {"limit": limit, "commitment": "confirmed"}],
                },
                timeout=aiohttp.ClientTimeout(total=12),
            ) as r:
                j = await r.json()
        return [item["signature"] for item in (j.get("result") or [])]
    except Exception:
        return []


async def _eth_balance(addr: str) -> dict | None:
    """Fetch ETH balance (confirmed + pending) and confirmed USDT ERC-20 balance via Etherscan."""
    USDT_CONTRACT = "0xdAC17F958D2ee523a2206206994597C13D831ec7"
    base = "https://api.etherscan.io/api"
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                f"{base}?module=account&action=balance&address={addr}&tag=latest",
                timeout=aiohttp.ClientTimeout(total=12),
            ) as r:
                j_conf = await r.json()
            async with s.get(
                f"{base}?module=account&action=balance&address={addr}&tag=pending",
                timeout=aiohttp.ClientTimeout(total=12),
            ) as r:
                j_pend = await r.json()
            async with s.get(
                f"{base}?module=account&action=tokenbalance"
                f"&contractaddress={USDT_CONTRACT}&address={addr}&tag=latest",
                timeout=aiohttp.ClientTimeout(total=12),
            ) as r:
                j_usdt = await r.json()
        conf_eth = int(j_conf["result"]) / 1e18 if j_conf.get("status") == "1" else None
        pend_eth = int(j_pend["result"]) / 1e18 if j_pend.get("status") == "1" else conf_eth
        usdt_bal = int(j_usdt["result"]) / 1e6  if j_usdt.get("status") == "1" else None
        return {
            "confirmed_eth": conf_eth,
            "pending_eth":   pend_eth,
            "usdt":          usdt_bal,
        }
    except Exception:
        return None


async def _btc_balance(addr: str) -> dict | None:
    """Fetch BTC balance including confirmed + unconfirmed.
    Three sources with circuit-breaker protection:
      1. BlockCypher   — fast, rate-limited
      2. Blockchair    — generous free tier
      3. mempool.space — always free, no rate limit for address stats
    """
    headers = {"User-Agent": "Mozilla/5.0 BloodOathBot/1.0"}

    # ── Primary: BlockCypher ────────────────────────────────────────────────
    if _circuit_ok("blockcypher_btc_bal"):
        try:
            url = f"https://api.blockcypher.com/v1/btc/main/addrs/{addr}/balance"
            async with aiohttp.ClientSession(headers=headers) as s:
                async with s.get(url, timeout=aiohttp.ClientTimeout(total=12)) as r:
                    if r.status == 429:
                        _circuit_fail("blockcypher_btc_bal")
                    elif r.status == 200:
                        j = await r.json()
                        _circuit_success("blockcypher_btc_bal")
                        return {
                            "balance_btc":      j.get("balance", 0) / 1e8,
                            "unconfirmed_btc":  j.get("unconfirmed_balance", 0) / 1e8,
                            "total_received":   j.get("total_received", 0) / 1e8,
                            "total_sent":       j.get("total_sent", 0) / 1e8,
                            "n_tx":             j.get("n_tx", 0),
                            "unconfirmed_n_tx": j.get("unconfirmed_n_txs", 0),
                        }
                    else:
                        _circuit_fail("blockcypher_btc_bal")
        except Exception:
            _circuit_fail("blockcypher_btc_bal")

    # ── Fallback 1: Blockchair ───────────────────────────────────────────────
    if _circuit_ok("blockchair_btc_bal"):
        try:
            url2 = f"https://api.blockchair.com/bitcoin/dashboards/address/{addr}"
            async with aiohttp.ClientSession(headers=headers) as s:
                async with s.get(url2, timeout=aiohttp.ClientTimeout(total=15)) as r:
                    if r.status in (429, 402):
                        _circuit_fail("blockchair_btc_bal")
                    elif r.status == 200:
                        j    = await r.json()
                        row  = ((j.get("data") or {}).get(addr)
                                or (j.get("data") or {}).get(addr.lower()) or {})
                        data = row.get("address", {})
                        _circuit_success("blockchair_btc_bal")
                        confirmed   = int(data.get("balance", 0))             / 1e8
                        unconfirmed = int(data.get("unconfirmed_balance", 0)) / 1e8
                        return {
                            "balance_btc":      confirmed,
                            "unconfirmed_btc":  unconfirmed,
                            "total_received":   int(data.get("received", 0)) / 1e8,
                            "total_sent":       int(data.get("spent", 0))    / 1e8,
                            "n_tx":             int(data.get("transaction_count", 0)),
                            "unconfirmed_n_tx": int(data.get("unconfirmed_transaction_count", 0)),
                        }
                    else:
                        _circuit_fail("blockchair_btc_bal")
        except Exception:
            _circuit_fail("blockchair_btc_bal")

    # ── Fallback 2: mempool.space ────────────────────────────────────────────
    if _circuit_ok("mempoolspace_btc_bal"):
        try:
            url3 = f"https://mempool.space/api/address/{addr}"
            async with aiohttp.ClientSession(headers=headers) as s:
                async with s.get(url3, timeout=aiohttp.ClientTimeout(total=15)) as r:
                    if r.status == 429:
                        _circuit_fail("mempoolspace_btc_bal")
                    elif r.status == 200:
                        j       = await r.json()
                        chain   = j.get("chain_stats",  {})
                        mempool = j.get("mempool_stats", {})
                        _circuit_success("mempoolspace_btc_bal")
                        confirmed   = (chain.get("funded_txo_sum", 0) - chain.get("spent_txo_sum", 0)) / 1e8
                        unconfirmed = (mempool.get("funded_txo_sum", 0) - mempool.get("spent_txo_sum", 0)) / 1e8
                        return {
                            "balance_btc":      confirmed,
                            "unconfirmed_btc":  unconfirmed,
                            "total_received":   chain.get("funded_txo_sum", 0) / 1e8,
                            "total_sent":       chain.get("spent_txo_sum", 0)  / 1e8,
                            "n_tx":             chain.get("tx_count", 0),
                            "unconfirmed_n_tx": mempool.get("tx_count", 0),
                        }
                    else:
                        _circuit_fail("mempoolspace_btc_bal")
        except Exception:
            _circuit_fail("mempoolspace_btc_bal")

    return None


async def _crypto_prices(self) -> dict:
    """Fetch live USD prices for LTC, BTC, SOL.
    Primary: CoinGecko (with proper User-Agent to avoid 403/429).
    Fallback: CoinCap (no key, generous rate limit).
    """
    headers = {"User-Agent": "Mozilla/5.0 BloodOathBot/1.0", "Accept": "application/json"}

    # ── Primary: CoinGecko ──────────────────────────────────────────────────
    url = "https://api.coingecko.com/api/v3/simple/price?ids=litecoin,bitcoin,solana&vs_currencies=usd"
    try:
        async with aiohttp.ClientSession(headers=headers) as s:
            async with s.get(url, timeout=aiohttp.ClientTimeout(total=10)) as r:
                if r.status == 200:
                    j = await r.json()
                    ltc = j.get("litecoin", {}).get("usd")
                    btc = j.get("bitcoin",  {}).get("usd")
                    sol = j.get("solana",   {}).get("usd")
                    if ltc and btc and sol:
                        return {"LTC": float(ltc), "BTC": float(btc), "SOL": float(sol), "USDT": 1.0}
    except Exception:
        pass

    # ── Fallback: CoinCap v2 ────────────────────────────────────────────────
    try:
        url2 = "https://api.coincap.io/v2/assets?ids=litecoin,bitcoin,solana"
        async with aiohttp.ClientSession(headers=headers) as s:
            async with s.get(url2, timeout=aiohttp.ClientTimeout(total=10)) as r:
                if r.status == 200:
                    j = await r.json()
                    prices = {"USDT": 1.0}
                    for asset in j.get("data", []):
                        aid = asset.get("id", "").lower()
                        p   = float(asset.get("priceUsd") or 0)
                        if aid == "litecoin":  prices["LTC"] = p
                        elif aid == "bitcoin":  prices["BTC"] = p
                        elif aid == "solana":   prices["SOL"] = p
                    return prices
    except Exception:
        pass

    return {"USDT": 1.0}




class Wallet(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def cog_unload(self):
        if api_health_monitor.is_running():
            api_health_monitor.cancel()


@tasks.loop(minutes=5)
async def api_health_monitor():
    """Periodically probe blockchain APIs and reset recovered circuit breakers."""
    headers = {"User-Agent": "Mozilla/5.0 BloodOathBot/1.0"}
    probes: dict[str, str] = {
        "blockcypher_ltc_bal": "https://api.blockcypher.com/v1/ltc/main",
        "blockchair_ltc_bal": "https://api.blockchair.com/litecoin/stats",
        "litecoinspace_ltc_bal": "https://litecoinspace.org/api/blocks/tip/height",
        "blockcypher_ltc_tx": "https://api.blockcypher.com/v1/ltc/main",
        "blockchair_ltc_tx": "https://api.blockchair.com/litecoin/stats",
        "litecoinspace_ltc_tx": "https://litecoinspace.org/api/blocks/tip/height",
    }

    results: list[str] = []

    try:
        async with aiohttp.ClientSession(headers=headers) as session:
            for name, url in probes.items():
                if _circuit_ok(name):
                    results.append(f"✅  {name}")
                    continue

                try:
                    async with session.get(
                        url,
                        timeout=aiohttp.ClientTimeout(total=8),
                    ) as response:
                        if response.status == 200:
                            _circuit_success(name)
                            results.append(
                                f"♻️  {name}  ← recovered, circuit reset"
                            )
                        else:
                            results.append(
                                f"⛔  {name}  (HTTP {response.status})"
                            )
                except Exception as exc:
                    results.append(
                        f"⛔  {name}  ({type(exc).__name__})"
                    )
    except Exception as exc:
        results.append(
            f"⛔ monitor ({type(exc).__name__})"
        )

    print(
        "🔍  API Health Monitor:\n  "
        + "\n  ".join(results)
    )


@api_health_monitor.before_loop
async def _before_api_health_monitor():
    await bot.wait_until_ready()


@api_health_monitor.error
async def _api_health_monitor_error(exc: BaseException):
    print(
        f"⚠️ api_health_monitor crashed: {exc!r}"
    )
    await asyncio.sleep(30)

    if not api_health_monitor.is_running():
        api_health_monitor.restart()


# ── AutoBuy vouch reminder — DMs buyers every 30 min if they haven't vouched ─



@app_commands.command(name="setltc", description="Save your Litecoin (LTC) wallet address")
@_IA
@_IC
@discord.app_commands.describe(address="Your LTC wallet address")
async def slash_setltc(i: discord.Interaction, address: str):
    uid = str(i.user.id)
    d   = load_user_data()
    d.setdefault(uid, {})["ltc"] = address.strip()
    save_user_data(d)
    e = discord.Embed(
        title="🪙  LTC Address Saved",
        description=(
            f"Your Litecoin wallet has been saved successfully!\n\n"
            f"📬  **Address**\n```{address.strip()}```\n"
            f"You can now use `/mybal` to check your balance\n"
            f"and `/verify` to watch for incoming payments."
        ),
        color=0xA6A9AA,
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    e.set_thumbnail(url=_COIN_LOGOS["LTC"])
    e.set_author(name="Blood Oath Bot", icon_url=_bot_icon())
    e.set_footer(text="✅ Saved  ·  Use /mybal LTC to check your balance", icon_url=_bot_icon())
    await i.response.send_message(embed=e, ephemeral=True)


@app_commands.command(name="setsol", description="Save your Solana (SOL) wallet address")
@_IA
@_IC
@discord.app_commands.describe(address="Your SOL wallet address")
async def slash_setsol(i: discord.Interaction, address: str):
    uid = str(i.user.id)
    d   = load_user_data()
    d.setdefault(uid, {})["sol"] = address.strip()
    save_user_data(d)
    e = discord.Embed(
        title="◎  SOL Address Saved",
        description=(
            f"Your Solana wallet has been saved successfully!\n\n"
            f"📬  **Address**\n```{address.strip()}```\n"
            f"You can now use `/mybal` to check your balance\n"
            f"and `/verify` to watch for incoming payments."
        ),
        color=0x9945FF,
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    e.set_thumbnail(url=_COIN_LOGOS["SOL"])
    e.set_author(name="Blood Oath Bot", icon_url=_bot_icon())
    e.set_footer(text="✅ Saved  ·  Use /mybal SOL to check your balance", icon_url=_bot_icon())
    await i.response.send_message(embed=e, ephemeral=True)


@app_commands.command(name="setusdt", description="Save your USDT wallet address (choose the network)")
@_IA
@_IC
@discord.app_commands.describe(address="Your USDT wallet address", network="Which network?")
@discord.app_commands.choices(network=[
    discord.app_commands.Choice(name="⟠ Ethereum (ERC-20)", value="ERC20"),
    discord.app_commands.Choice(name="🔴 Tron (TRC-20)",    value="TRC20"),
    discord.app_commands.Choice(name="🟣 Polygon (POL)",    value="POL"),
])
async def slash_setusdt(i: discord.Interaction, address: str, network: str):
    uid   = str(i.user.id)
    net_n = USDT_NETWORK_INFO[network]["name"]
    d     = load_user_data()
    existing = d.setdefault(uid, {}).get("usdt", {})
    if isinstance(existing, dict) and "address" in existing and "network" in existing:
        old_net  = existing.get("network")
        old_addr = existing.get("address", "")
        existing = {old_net: old_addr} if old_net and old_addr else {}
    existing[network] = address.strip()
    d[uid]["usdt"] = existing
    save_user_data(d)
    NET_LABELS = {"ERC20": "⟠ ERC-20", "TRC20": "🔴 TRC-20", "POL": "🟣 POL"}
    NET_COLORS = {"ERC20": 0x627EEA, "TRC20": 0xEB0029, "POL": 0x8247E5}
    lines = [f"> {NET_LABELS[n]}  ·  `{existing[n]}`" for n in ("ERC20", "TRC20", "POL") if existing.get(n)]
    e = discord.Embed(
        title=f"💵  USDT Address Saved  ·  {net_n}",
        description=(
            f"Your USDT **{net_n}** wallet has been saved!\n\n"
            f"📬  **Address**\n```{address.strip()}```\n"
            f"**All Saved USDT Networks:**\n" + "\n".join(lines)
        ),
        color=NET_COLORS.get(network, 0x26A17B),
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    e.set_thumbnail(url=_COIN_LOGOS.get(network, _COIN_LOGOS["USDT"]))
    e.set_author(name="Blood Oath Bot", icon_url=_bot_icon())
    e.set_footer(text="✅ Saved  ·  Use /mybal USDT to check your balance", icon_url=_bot_icon())
    await i.response.send_message(embed=e, ephemeral=True)


@app_commands.command(name="setupi", description="Save your UPI ID for receiving payments")
@_IA
@_IC
@discord.app_commands.describe(upi_id="Your UPI ID (e.g. name@bank)")
async def slash_setupi(i: discord.Interaction, upi_id: str):
    uid = str(i.user.id)
    d   = load_user_data()
    d.setdefault(uid, {})["upi"] = upi_id.strip()
    save_user_data(d)
    e = discord.Embed(
        title="📲  UPI ID Saved",
        description=(
            f"Your UPI ID has been saved successfully!\n\n"
            f"🏷️  **UPI ID**\n```{upi_id.strip()}```\n"
            f"Others can now send payments to you via UPI.\n"
            f"Use `/pay` to share your payment details."
        ),
        color=0x00B9F1,
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    e.set_author(name="Blood Oath Bot", icon_url=_bot_icon())
    e.set_footer(text="✅ Saved  ·  Use /pay to share your payment info", icon_url=_bot_icon())
    await i.response.send_message(embed=e, ephemeral=True)


@app_commands.command(name="removeltc", description="Remove your saved LTC address")
@_IA
@_IC
async def slash_removeltc(i: discord.Interaction):
    uid = str(i.user.id)
    d   = load_user_data()
    had = bool(d.get(uid, {}).get("ltc"))
    d.get(uid, {}).pop("ltc", None)
    save_user_data(d)
    e = discord.Embed(
        title="🗑️  LTC Address Removed" if had else "ℹ️  Nothing to Remove",
        description=(
            "Your saved Litecoin address has been deleted.\n\n"
            "Use `/setltc` to save a new one anytime."
            if had else
            "You don't have a saved LTC address."
        ),
        color=0x95A5A6 if had else 0xFF4444,
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    e.set_thumbnail(url=_COIN_LOGOS["LTC"])
    e.set_author(name="Blood Oath Bot", icon_url=_bot_icon())
    e.set_footer(text="LTC address management", icon_url=_bot_icon())
    await i.response.send_message(embed=e, ephemeral=True)


@app_commands.command(name="removesol", description="Remove your saved SOL address")
@_IA
@_IC
async def slash_removesol(i: discord.Interaction):
    uid = str(i.user.id)
    d   = load_user_data()
    had = bool(d.get(uid, {}).get("sol"))
    d.get(uid, {}).pop("sol", None)
    save_user_data(d)
    e = discord.Embed(
        title="🗑️  SOL Address Removed" if had else "ℹ️  Nothing to Remove",
        description=(
            "Your saved Solana address has been deleted.\n\n"
            "Use `/setsol` to save a new one anytime."
            if had else
            "You don't have a saved SOL address."
        ),
        color=0x95A5A6 if had else 0xFF4444,
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    e.set_thumbnail(url=_COIN_LOGOS["SOL"])
    e.set_author(name="Blood Oath Bot", icon_url=_bot_icon())
    e.set_footer(text="SOL address management", icon_url=_bot_icon())
    await i.response.send_message(embed=e, ephemeral=True)


class _RemoveUSDTSelect(discord.ui.Select):
    _NET_LABELS = {"ERC20": "⟠ Ethereum ERC-20", "TRC20": "🔴 Tron TRC-20", "POL": "🟣 Polygon POL"}

    def __init__(self, uid: str, saved_nets: list):
        self._uid = uid
        options = [
            discord.SelectOption(
                label=self._NET_LABELS.get(n, n),
                description="Remove this network's USDT address",
                value=n,
            )
            for n in saved_nets
        ]
        if len(saved_nets) > 1:
            options.append(discord.SelectOption(
                label="🗑️ Remove ALL networks",
                description="Delete every saved USDT address",
                value="ALL",
            ))
        super().__init__(placeholder="Which USDT network to remove?",
                         min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        choice = self.values[0]
        d      = load_user_data()
        usdt_d = d.get(self._uid, {}).get("usdt", {})

        if choice == "ALL":
            d.get(self._uid, {}).pop("usdt", None)
            msg = "🗑️ All USDT addresses removed."
        else:
            usdt_d.pop(choice, None)
            if usdt_d:
                d.setdefault(self._uid, {})["usdt"] = usdt_d
            else:
                d.get(self._uid, {}).pop("usdt", None)
            NET_N = {"ERC20": "ERC-20", "TRC20": "TRC-20", "POL": "Polygon POL"}
            msg = f"🗑️ USDT **{NET_N.get(choice, choice)}** address removed."

        save_user_data(d)
        await interaction.response.edit_message(content=msg, view=None)


class _RemoveUSDTView(discord.ui.View):
    def __init__(self, uid: str, saved_nets: list):
        super().__init__(timeout=60)
        self.add_item(_RemoveUSDTSelect(uid, saved_nets))


@app_commands.command(name="removeusdt", description="Remove one or all of your saved USDT addresses")
@_IA
@_IC
async def slash_removeusdt(i: discord.Interaction):
    uid    = str(i.user.id)
    rec    = load_user_data().get(uid, {})
    usdt_d = rec.get("usdt")

    saved_nets = [n for n in ("ERC20", "TRC20", "POL") if _usdt_get_addr(usdt_d, n)] if usdt_d else []

    if not saved_nets:
        await i.response.send_message(
            embed=discord.Embed(description="❌ No USDT addresses are currently saved.", color=0xFF4444),
            ephemeral=True)
        return

    await i.response.send_message(
        content="🗑️ Which USDT network address would you like to remove?",
        view=_RemoveUSDTView(uid, saved_nets),
        ephemeral=True)


@app_commands.command(name="removeupi", description="Remove your saved UPI ID")
@_IA
@_IC
async def slash_removeupi(i: discord.Interaction):
    uid = str(i.user.id)
    d   = load_user_data()
    had = bool(d.get(uid, {}).get("upi"))
    d.get(uid, {}).pop("upi", None)
    save_user_data(d)
    e = discord.Embed(
        title="🗑️  UPI ID Removed" if had else "ℹ️  Nothing to Remove",
        description=(
            "Your saved UPI ID has been deleted.\n\n"
            "Use `/setupi` to save a new one anytime."
            if had else
            "You don't have a saved UPI ID."
        ),
        color=0x95A5A6 if had else 0xFF4444,
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    e.set_author(name="Blood Oath Bot", icon_url=_bot_icon())
    e.set_footer(text="UPI ID management", icon_url=_bot_icon())
    await i.response.send_message(embed=e, ephemeral=True)


# ── /mybal ─────────────────────────────────────────────────────────────────

@app_commands.command(name="mybal", description="Check the live balance of your saved crypto address")
@_IA
@_IC
@discord.app_commands.describe(
    currency="Which currency?",
    usdt_network="Required when currency = USDT",
)
@discord.app_commands.choices(
    currency=[
        discord.app_commands.Choice(name="🪙 Litecoin (LTC)", value="LTC"),
        discord.app_commands.Choice(name="₿  Bitcoin (BTC)",  value="BTC"),
        discord.app_commands.Choice(name="◎  Solana (SOL)",   value="SOL"),
        discord.app_commands.Choice(name="💵 USDT",            value="USDT"),
    ],
    usdt_network=[
        discord.app_commands.Choice(name="⟠ Ethereum (ERC-20)", value="ERC20"),
        discord.app_commands.Choice(name="🔴 Tron (TRC-20)",    value="TRC20"),
        discord.app_commands.Choice(name="🟣 Polygon (POL)",    value="POL"),
    ],
)
async def slash_mybal(i: discord.Interaction, currency: str, usdt_network: str = "ERC20"):
    await i.response.defer()
    sym = currency.upper()

    # Show animated loading GIF while fetching
    lm = await i.followup.send(
        embed=discord.Embed(
            title=f"⏳  Fetching {sym} Balance…",
            description="Querying the blockchain — this takes just a moment.",
            color=0x2C2F33,
        ).set_image(url=LOADING_GIF),
        wait=True,
    )
    rec = load_user_data().get(str(i.user.id), {})

    def _no_addr_embed(sym_: str, cmd: str) -> discord.Embed:
        return discord.Embed(
            title=f"❌  No {sym_} Address Saved",
            description=(
                f"You haven't saved a {sym_} address yet.\n\n"
                f"Use `/{cmd}` to save your wallet address, then try again."
            ),
            color=0xFF4444,
        )

    try:
        # ── LTC ─────────────────────────────────────────────────────────────
        if sym == "LTC":
            addr = rec.get("ltc")
            if not addr:
                await lm.edit(embed=_no_addr_embed("LTC", "setltc"))
                return
            prices, bal = await asyncio.gather(_crypto_prices(), _ltc_address_balance(addr))
            if not bal:
                await lm.edit(embed=_err_embed("Could not retrieve LTC balance. Check your address and try again."))
                return
            p          = prices.get("LTC") or 0
            conf       = bal["balance_ltc"]
            unconf     = bal["unconfirmed_ltc"]
            conf_usd   = conf * p
            unconf_usd = abs(unconf) * p
            total_usd  = (conf + max(unconf, 0)) * p

            e = discord.Embed(
                title="🪙  Litecoin (LTC)  ·  Wallet Balance",
                description=(
                    f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                    f"💰  **Total Value**\n"
                    f"> **`{conf:.8f} LTC`**\n"
                    f"> 💵 **≈ ${total_usd:,.2f} USD**\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
                ),
                color=0xA6A9AA,
                timestamp=datetime.datetime.now(datetime.timezone.utc),
            )
            e.set_thumbnail(url=_COIN_LOGOS["LTC"])
            e.set_image(url=_COIN_LOGOS["LTC"])
            e.add_field(name="📬  Wallet Address", value=f"```{addr}```", inline=False)
            e.add_field(
                name="✅  Confirmed",
                value=f"> `{conf:.8f} LTC`\n> 💵 **${conf_usd:,.2f} USD**",
                inline=True,
            )
            e.add_field(
                name="⏳  Pending (Mempool)",
                value=(
                    f"> `{unconf:+.8f} LTC`\n> 💵 **≈ ${unconf_usd:,.2f} USD**"
                    if unconf != 0 else "> `0.00000000 LTC`\n> *(none pending)*"
                ),
                inline=True,
            )
            e.add_field(
                name="📊  On-Chain Activity",
                value=f"**{bal['n_tx']}** confirmed txs\n**{bal['unconfirmed_n_tx']}** pending",
                inline=True,
            )
            if p:
                e.add_field(
                    name="💱  Live LTC/USD Rate",
                    value=f"> 1 LTC = **${p:,.4f} USD**  ·  via CoinGecko",
                    inline=False,
                )
            e.set_author(name="Blood Oath Bot", icon_url=_bot_icon())
            e.set_footer(text="⚡ Powered by BlockCypher · Blockchair · LitecoinSpace  ·  Live balance", icon_url=_bot_icon())
            await lm.edit(embed=e)

        # ── BTC ─────────────────────────────────────────────────────────────
        elif sym == "BTC":
            addr = rec.get("btc")
            if not addr:
                await lm.edit(embed=_no_addr_embed("BTC", "setbtc"))
                return
            prices, bal = await asyncio.gather(_crypto_prices(), _btc_balance(addr))
            if not bal:
                await lm.edit(embed=_err_embed("Could not retrieve BTC balance. Check your address and try again."))
                return
            p          = prices.get("BTC") or 0
            conf       = bal["balance_btc"]
            unconf     = bal["unconfirmed_btc"]
            conf_usd   = conf * p
            unconf_usd = abs(unconf) * p
            total_usd  = (conf + max(unconf, 0)) * p

            e = discord.Embed(
                title="₿  Bitcoin (BTC)  ·  Wallet Balance",
                description=(
                    f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                    f"💰  **Total Value**\n"
                    f"> **`{conf:.8f} BTC`**\n"
                    f"> 💵 **≈ ${total_usd:,.2f} USD**\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
                ),
                color=0xF7931A,
                timestamp=datetime.datetime.now(datetime.timezone.utc),
            )
            e.set_thumbnail(url=_COIN_LOGOS["BTC"])
            e.set_image(url=_COIN_LOGOS["BTC"])
            e.add_field(name="📬  Wallet Address", value=f"```{addr}```", inline=False)
            e.add_field(
                name="✅  Confirmed",
                value=f"> `{conf:.8f} BTC`\n> 💵 **${conf_usd:,.2f} USD**",
                inline=True,
            )
            e.add_field(
                name="⏳  Pending (Mempool)",
                value=(
                    f"> `{unconf:+.8f} BTC`\n> 💵 **≈ ${unconf_usd:,.2f} USD**"
                    if unconf != 0 else "> `0.00000000 BTC`\n> *(none pending)*"
                ),
                inline=True,
            )
            e.add_field(
                name="📊  On-Chain Activity",
                value=f"**{bal['n_tx']}** confirmed txs\n**{bal['unconfirmed_n_tx']}** pending",
                inline=True,
            )
            if p:
                e.add_field(
                    name="💱  Live BTC/USD Rate",
                    value=f"> 1 BTC = **${p:,.2f} USD**  ·  via CoinGecko",
                    inline=False,
                )
            e.set_author(name="Blood Oath Bot", icon_url=_bot_icon())
            e.set_footer(text="⚡ Powered by BlockCypher · Blockchair · mempool.space  ·  Live balance", icon_url=_bot_icon())
            await lm.edit(embed=e)

        # ── SOL ─────────────────────────────────────────────────────────────
        elif sym == "SOL":
            addr = rec.get("sol")
            if not addr:
                await lm.edit(embed=_no_addr_embed("SOL", "setsol"))
                return
            prices, sol_bal = await asyncio.gather(_crypto_prices(), _sol_balance(addr))
            if sol_bal is None:
                await lm.edit(embed=_err_embed("Could not retrieve SOL balance. Please try again."))
                return
            p          = prices.get("SOL") or 0
            conf       = sol_bal["confirmed"]
            diff       = sol_bal["processed"] - sol_bal["confirmed"]
            conf_usd   = conf * p
            diff_usd   = abs(diff) * p
            total_usd  = (conf + max(diff, 0)) * p

            e = discord.Embed(
                title="◎  Solana (SOL)  ·  Wallet Balance",
                description=(
                    f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                    f"💰  **Total Value**\n"
                    f"> **`{conf:.6f} SOL`**\n"
                    f"> 💵 **≈ ${total_usd:,.2f} USD**\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
                ),
                color=0x9945FF,
                timestamp=datetime.datetime.now(datetime.timezone.utc),
            )
            e.set_thumbnail(url=_COIN_LOGOS["SOL"])
            e.set_image(url=_COIN_LOGOS["SOL"])
            e.add_field(name="📬  Wallet Address", value=f"```{addr}```", inline=False)
            e.add_field(
                name="✅  Confirmed",
                value=f"> `{conf:.6f} SOL`\n> 💵 **${conf_usd:,.2f} USD**",
                inline=True,
            )
            e.add_field(
                name="⏳  Processing",
                value=(
                    f"> `{diff:+.6f} SOL`\n> 💵 **≈ ${diff_usd:,.2f} USD**"
                    if diff != 0 else "> `0.000000 SOL`\n> *(none pending)*"
                ),
                inline=True,
            )
            if p:
                e.add_field(
                    name="💱  Live SOL/USD Rate",
                    value=f"> 1 SOL = **${p:,.4f} USD**  ·  via CoinGecko",
                    inline=False,
                )
            e.set_author(name="Blood Oath Bot", icon_url=_bot_icon())
            e.set_footer(text="⚡ Powered by Solana RPC  ·  Live balance", icon_url=_bot_icon())
            await lm.edit(embed=e)

        # ── USDT ────────────────────────────────────────────────────────────
        elif sym == "USDT":
            usdt_d   = rec.get("usdt")
            addr     = _usdt_get_addr(usdt_d, usdt_network) if usdt_d else None
            net_info = USDT_NETWORK_INFO[usdt_network]
            logo_key = usdt_network
            if not addr:
                await lm.edit(embed=discord.Embed(
                    title="❌  No USDT Address Saved",
                    description=(
                        f"No USDT address saved for **{net_info['name']}**.\n\n"
                        f"Use `/setusdt` and choose **{net_info['name']}** to save one."
                    ),
                    color=0xFF4444))
                return
            balance = await _usdt_balance_multinet(addr, usdt_network)
            if balance is None:
                await lm.edit(embed=_err_embed(
                    f"Could not retrieve USDT balance on **{net_info['name']}**. Please try again."))
                return
            gif = _COIN_LOGOS.get(logo_key, _COIN_LOGOS["USDT"])
            e = discord.Embed(
                title=f"💵  USDT  ·  {net_info['name']}  ·  Wallet Balance",
                description=(
                    f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                    f"💰  **Total Value**\n"
                    f"> **`{balance:,.4f} USDT`**\n"
                    f"> 💵 **≈ ${balance:,.2f} USD** *(1 : 1 peg)*\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
                ),
                color=net_info["color"],
                timestamp=datetime.datetime.now(datetime.timezone.utc),
            )
            e.set_thumbnail(url=gif)
            e.set_image(url=gif)
            e.add_field(name="📬  Wallet Address", value=f"```{addr}```", inline=False)
            e.add_field(
                name="✅  Balance",
                value=f"> `{balance:,.4f} USDT`\n> 💵 **${balance:,.2f} USD**",
                inline=True,
            )
            e.add_field(
                name="🌐  Network",
                value=f"**{net_info['name']}**\n> Stablecoin · 1 : 1 USD peg",
                inline=True,
            )
            e.set_author(name="Blood Oath Bot", icon_url=_bot_icon())
            e.set_footer(text=f"⚡ Powered by {usdt_network} explorer  ·  Live balance", icon_url=_bot_icon())
            await lm.edit(embed=e)

    except Exception as ex:
        try:
            await lm.edit(embed=_err_embed(f"`{type(ex).__name__}: {ex}`"))
        except Exception:
            pass


# ── /txh helpers ───────────────────────────────────────────────────────────

def _make_copy_callback(txhash: str):
    """Return an async button callback that sends the full TX hash ephemerally."""
    async def _cb(self, interaction: discord.Interaction):
        await interaction.response.send_message(
            content=(
                f"📋 **Full Transaction ID:**\n```\n{txhash}\n```\n"
                f"*Tap-and-hold (mobile) or triple-click (desktop) to select, then copy.*"
            ),
            ephemeral=True,
        )
    return _cb


class _TxCopyView(discord.ui.View):
    """Attaches one 'Copy TX ID' button per transaction (max 7, across 2 rows)."""
    def __init__(self, tx_list: list):
        # tx_list: [(button_label, full_hash), …]
        super().__init__(timeout=300)
        for idx, (label, txhash) in enumerate(tx_list):
            btn = discord.ui.Button(
                label=label,
                style=discord.ButtonStyle.secondary,
                emoji="📋",
                custom_id=f"txcopy:{idx}:{txhash[:12]}",
                row=idx // 5,
            )
            btn.callback = _make_copy_callback(txhash)
            self.add_item(btn)


# ── /txh ───────────────────────────────────────────────────────────────────

@app_commands.command(name="txh", description="View last 7 transactions with USD value for your saved address")
@_IA
@_IC
@discord.app_commands.describe(
    currency="Which currency?",
    usdt_network="Required when currency = USDT — pick the network your address is on",
)
@discord.app_commands.choices(
    currency=[
        discord.app_commands.Choice(name="🪙 Litecoin (LTC)", value="LTC"),
        discord.app_commands.Choice(name="◎  Solana (SOL)",   value="SOL"),
        discord.app_commands.Choice(name="💵 USDT",            value="USDT"),
    ],
    usdt_network=[
        discord.app_commands.Choice(name="⟠ Ethereum (ERC-20)", value="ERC20"),
        discord.app_commands.Choice(name="🔴 Tron (TRC-20)",    value="TRC20"),
        discord.app_commands.Choice(name="🟣 Polygon (POL)",    value="POL"),
    ],
)
async def slash_txh(i: discord.Interaction, currency: str, usdt_network: str = "ERC20"):
    await i.response.defer()
    sym = currency.upper()
    lm  = await i.followup.send(
        embed=_loading_embed("Fetching Transactions", f"Pulling the latest {sym} transaction history…"),
        wait=True,
    )
    rec = load_user_data().get(str(i.user.id), {})

    try:
        prices = await _crypto_prices()

        if sym == "LTC":
            addr = rec.get("ltc")
            if not addr:
                await lm.edit(embed=_err_embed("No LTC address saved. Use `/setltc` first."))
                return
            txs   = await _ltc_tx_history(addr, 7)
            price = prices.get("LTC") or 0
            e     = discord.Embed(
                title="🪙  Litecoin — Last 7 Transactions",
                color=0xA6A9AA,
                timestamp=datetime.datetime.now(datetime.timezone.utc),
            )
            e.set_thumbnail(url=_COIN_LOGOS["LTC"])
            e.add_field(name="📬  Wallet Address", value=f"```{addr}```", inline=False)
            if not txs:
                e.add_field(name="📭  No Transactions", value="No transactions found for this address.", inline=False)
            copy_list = []
            for idx, tx in enumerate(txs, 1):
                arrow    = "📥 Received" if tx.get("direction") == "in" else "📤 Sent"
                confs    = tx.get("confirmations", 0)
                conf_tag = f"✅ {confs} conf" if confs else "⏳ Unconfirmed"
                amt      = tx["amount"]
                usd_val  = f"${amt * price:,.2f} USD" if price else "—"
                e.add_field(
                    name=f"{arrow}  ·  #{idx}  ·  {tx.get('at', '?')}",
                    value=(
                        f"> **`{amt:.8f} LTC`**  ·  💵 **{usd_val}**\n"
                        f"> {conf_tag}\n"
                        f"> 🔗 TX ID:\n```\n{tx['hash']}\n```"
                    ),
                    inline=False,
                )
                copy_list.append((f"#{idx} Copy TX", tx["hash"]))
            rate_tag = f"1 LTC = ${price:,.2f}  ·  " if price else ""
            e.set_author(name="Blood Oath Bot", icon_url=_bot_icon())
            e.set_footer(text=f"⚡ {rate_tag}Use 📋 buttons to copy full TX IDs", icon_url=_bot_icon())
            await lm.edit(embed=e, view=_TxCopyView(copy_list) if copy_list else None)

        elif sym == "SOL":
            addr = rec.get("sol")
            if not addr:
                await lm.edit(embed=_err_embed("No SOL address saved. Use `/setsol` first."))
                return
            txs   = await _sol_tx_history(addr, 7)
            price = prices.get("SOL") or 0
            e     = discord.Embed(
                title="◎  Solana — Last 7 Transactions",
                color=0x9945FF,
                timestamp=datetime.datetime.now(datetime.timezone.utc),
            )
            e.set_thumbnail(url=_COIN_LOGOS["SOL"])
            e.add_field(name="📬  Wallet Address", value=f"```{addr}```", inline=False)
            if not txs:
                e.add_field(name="📭  No Transactions", value="No transactions found for this address.", inline=False)
            copy_list = []
            for idx, tx in enumerate(txs, 1):
                status    = "❌ Failed" if tx.get("err") else "✅ Success"
                arrow     = "📥 Received" if tx.get("direction") == "in" else ("📤 Sent" if tx.get("direction") == "out" else "🔄")
                amt       = tx.get("amount")
                if amt is not None and price:
                    amt_line = f"> **`{amt:.6f} SOL`**  ·  💵 **${amt * price:,.2f} USD**\n"
                elif amt is not None:
                    amt_line = f"> **`{amt:.6f} SOL`**\n"
                else:
                    amt_line = ""
                e.add_field(
                    name=f"{arrow}  ·  #{idx}  ·  {tx.get('at', '?')}  ·  {status}",
                    value=(
                        amt_line +
                        f"> 🔗 TX Signature:\n```\n{tx['hash']}\n```"
                    ),
                    inline=False,
                )
                copy_list.append((f"#{idx} Copy TX", tx["hash"]))
            sol_rate = f"1 SOL = ${price:,.2f}  ·  " if price else ""
            e.set_author(name="Blood Oath Bot", icon_url=_bot_icon())
            e.set_footer(text=f"⚡ Solana RPC  ·  {sol_rate}Use 📋 buttons to copy full signatures", icon_url=_bot_icon())
            await lm.edit(embed=e, view=_TxCopyView(copy_list) if copy_list else None)

        elif sym == "USDT":
            usdt_d   = rec.get("usdt")
            addr     = _usdt_get_addr(usdt_d, usdt_network) if usdt_d else None
            net_info = USDT_NETWORK_INFO[usdt_network]
            if not addr:
                await lm.edit(embed=_err_embed(
                    f"No USDT address saved for **{net_info['name']}**.\n"
                    f"Use `/setusdt` and pick **{net_info['name']}** to save one."))
                return
            #txs = await _usdt_tx_history(addr, usdt_network, 7)
            e   = discord.Embed(
                title=f"💵  USDT ({net_info['name']}) — Last 7 Transactions",
                color=net_info["color"],
                timestamp=datetime.datetime.now(datetime.timezone.utc),
            )
            e.set_thumbnail(url=_COIN_LOGOS.get(usdt_network, _COIN_LOGOS["USDT"]))
            e.add_field(name="📬  Wallet Address", value=f"```{addr}```", inline=False)
            if not txs:
                e.add_field(name="📭  No Transactions", value="No transactions found for this address.", inline=False)
            copy_list = []
            for idx, tx in enumerate(txs, 1):
                amt = tx["amount"]
                e.add_field(
                    name=f"{tx['label']}  ·  #{idx}  ·  {tx['time']}",
                    value=(
                        f"> 💵 **${amt:,.4f} USD** (USDT)\n"
                        f"> [Explorer ↗]({tx['explorer']})\n"
                        f"> 🔗 TX ID:\n```\n{tx['hash']}\n```"
                    ),
                    inline=False,
                )
                copy_list.append((f"#{idx} TX ID", tx["hash"]))
            e.set_author(name="Blood Oath Bot", icon_url=_bot_icon())
            e.set_footer(text=f"⚡ {usdt_network} explorer  ·  USDT ≈ $1.00 USD", icon_url=_bot_icon())
            await lm.edit(embed=e, view=_TxCopyView(copy_list) if copy_list else None)

    except Exception as ex:
        try:
            await lm.edit(embed=_err_embed(f"`{type(ex).__name__}: {ex}`"))
        except Exception:
            pass


# ── /txid ──────────────────────────────────────────────────────────────────

@app_commands.command(name="txid", description="Look up any transaction by its ID / hash")
@_IA
@_IC
@discord.app_commands.describe(
    transaction_id="The TX hash or signature to look up",
    currency="Which blockchain?",
    usdt_network="Required when currency = USDT",
)
@discord.app_commands.choices(
    currency=[
        discord.app_commands.Choice(name="🪙 Litecoin (LTC)", value="LTC"),
        discord.app_commands.Choice(name="◎  Solana (SOL)",   value="SOL"),
        discord.app_commands.Choice(name="💵 USDT",            value="USDT"),
    ],
    usdt_network=[
        discord.app_commands.Choice(name="⟠ Ethereum (ERC-20)", value="ERC20"),
        discord.app_commands.Choice(name="🔴 Tron (TRC-20)",    value="TRC20"),
        discord.app_commands.Choice(name="🟣 Polygon (POL)",    value="POL"),
    ],
)
async def slash_txid(i: discord.Interaction, transaction_id: str,
                     currency: str, usdt_network: str = "ERC20"):
    await i.response.defer()
    txid = transaction_id.strip()
    sym  = currency.upper()
    lm   = await i.followup.send(
        embed=_loading_embed("Looking Up Transaction", f"Querying {sym} blockchain for TX `{txid[:18]}…`"),
        wait=True,
    )

    try:
        if sym == "LTC":
            data = await _lookup_txid_ltc(txid)
            if not data:
                await lm.edit(embed=_err_embed("TX not found on the LTC blockchain."))
                return
            total_out = sum(o.get("value", 0) for o in data.get("outputs", [])) / 1e8
            raw_t     = data.get("confirmed") or data.get("received", "")
            dt_str    = ""
            if raw_t:
                try:
                    dt_str = datetime.datetime.fromisoformat(raw_t.replace("Z", "+00:00")).strftime("%Y-%m-%d %H:%M UTC")
                except Exception:
                    dt_str = str(raw_t)[:16]
            e = discord.Embed(
                title="🪙  Litecoin Transaction",
                color=0xA6A9AA,
                timestamp=datetime.datetime.now(datetime.timezone.utc),
            )
            e.set_thumbnail(url=_COIN_LOGOS["LTC"])
            e.add_field(name="🔗  TX Hash",        value=f"```{txid}```",                         inline=False)
            e.add_field(name="📤  Total Output",   value=f"**`{total_out:.8f} LTC`**",            inline=True)
            e.add_field(name="✅  Confirmations",  value=f"**{data.get('confirmations', 0)}**",   inline=True)
            e.add_field(name="🕐  Time",           value=dt_str or "unknown",                     inline=True)
            e.add_field(name="🔍  Explorer",
                        value=f"[View on Chainz ↗](https://chainz.cryptoid.info/ltc/tx.dws?{txid}.htm)",
                        inline=False)
            e.set_author(name="Blood Oath Bot", icon_url=_bot_icon())
            e.set_footer(text="⚡ Powered by BlockCypher  ·  Litecoin mainnet", icon_url=_bot_icon())
            await lm.edit(embed=e)

        elif sym == "SOL":
            result = await _lookup_txid_sol(txid)
            if not result:
                await lm.edit(embed=_err_embed("TX not found on the Solana network."))
                return
            bt     = result.get("blockTime")
            dt_str = (datetime.datetime.fromtimestamp(bt, tz=datetime.timezone.utc)
                      .strftime("%Y-%m-%d %H:%M UTC")) if bt else "unknown"
            fee    = result.get("meta", {}).get("fee", 0)
            err    = result.get("meta", {}).get("err")
            status_str = "✅  Success" if not err else "❌  Failed"
            e = discord.Embed(
                title="◎  Solana Transaction",
                color=0x9945FF,
                timestamp=datetime.datetime.now(datetime.timezone.utc),
            )
            e.set_thumbnail(url=_COIN_LOGOS["SOL"])
            e.add_field(name="🔗  Signature",  value=f"```{txid[:48]}…```",            inline=False)
            e.add_field(name="📊  Status",     value=status_str,                        inline=True)
            e.add_field(name="⛽  Fee",        value=f"**`{fee / 1e9:.6f} SOL`**",     inline=True)
            e.add_field(name="🕐  Time",       value=dt_str,                            inline=True)
            e.add_field(name="🔍  Explorer",
                        value=f"[Solscan ↗](https://solscan.io/tx/{txid})",
                        inline=False)
            e.set_author(name="Blood Oath Bot", icon_url=_bot_icon())
            e.set_footer(text="⚡ Powered by Solana RPC  ·  Solana mainnet", icon_url=_bot_icon())
            await lm.edit(embed=e)

        elif sym == "USDT":
            net_info = USDT_NETWORK_INFO[usdt_network]
            result   = await _lookup_txid_usdt(txid, usdt_network)
            if not result:
                await lm.edit(embed=_err_embed(f"TX not found on {net_info['name']}."))
                return
            block_hex = result.get("blockNumber", "0x0")
            try:
                block_n = int(block_hex, 16)
            except Exception:
                block_n = 0
            e = discord.Embed(
                title=f"💵  USDT Transaction  ·  {net_info['name']}",
                color=net_info["color"],
                timestamp=datetime.datetime.now(datetime.timezone.utc),
            )
            e.set_thumbnail(url=_COIN_LOGOS.get(usdt_network, _COIN_LOGOS["USDT"]))
            e.add_field(name="🔗  TX Hash", value=f"```{txid}```",                              inline=False)
            e.add_field(name="📦  Block",   value=f"**{block_n:,}**",                           inline=True)
            e.add_field(name="📤  From",    value=f"`{result.get('from','?')[:20]}…`",          inline=True)
            e.add_field(name="📥  To",      value=f"`{result.get('to','?')[:20]}…`",            inline=True)
            e.add_field(name="🔍  Explorer",
                        value=f"[View TX ↗]({net_info['explorer_tx'].format(txid)})",
                        inline=False)
            e.set_author(name="Blood Oath Bot", icon_url=_bot_icon())
            e.set_footer(text=f"⚡ {net_info['name']} explorer  ·  USDT mainnet", icon_url=_bot_icon())
            await lm.edit(embed=e)

    except Exception as ex:
        try:
            await lm.edit(embed=_err_embed(f"`{type(ex).__name__}: {ex}`"))
        except Exception:
            pass


# ── /verify ────────────────────────────────────────────────────────────────
#  Implemented as VerifyCog — see verify_cog.py (loaded via on_ready)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━


# ── /pay ───────────────────────────────────────────────────────────────────

@app_commands.command(name="pay", description="Show your payment address — choose LTC, SOL, USDT or UPI")
@_IA
@_IC
async def slash_pay(i: discord.Interaction):
    uid = str(i.user.id)
    rec = load_user_data().get(uid, {})
    _NET_EMO = {"ERC20": "⟠  ERC-20", "TRC20": "🔴  TRC-20", "POL": "🟣  Polygon"}
    usdt_d    = rec.get("usdt")
    usdt_nets = [n for n in ("ERC20", "TRC20", "POL") if _usdt_get_addr(usdt_d, n)] if usdt_d else []
    now = datetime.datetime.now(datetime.timezone.utc)

    def _tick(val) -> str:
        return "✅  Address saved — ready to receive" if val else "❌  Not set  ·  use `/set…` to save"

    # ── Header embed ───────────────────────────────────────────────────────
    header = discord.Embed(
        title="💳  Payment Request",
        description=(
            "Select a payment method from the **dropdown below**.\n"
            "Your saved address will appear so the payer can copy it.\n\n"
            "*Coin logos are shown below for each network.*"
        ),
        color=0xF1C40F,
        timestamp=now,
    )
    header.set_author(name="Blood Oath Bot", icon_url=_bot_icon())
    header.set_footer(text="Use /setltc  /setsol  /setusdt  /setupi  to save missing addresses", icon_url=_bot_icon())

    # ── LTC card ───────────────────────────────────────────────────────────
    ltc_e = discord.Embed(color=0xA6A9AA)
    ltc_e.set_author(
        name="Litecoin  (LTC)",
        icon_url="https://cryptologos.cc/logos/litecoin-ltc-logo.png",
    )
    ltc_e.add_field(name="Status", value=_tick(rec.get("ltc")), inline=False)
    ltc_e.set_thumbnail(url="https://cryptologos.cc/logos/litecoin-ltc-logo.png")

    # ── SOL card ───────────────────────────────────────────────────────────
    sol_e = discord.Embed(color=0x9945FF)
    sol_e.set_author(
        name="Solana  (SOL)",
        icon_url="https://cryptologos.cc/logos/solana-sol-logo.png",
    )
    sol_e.add_field(name="Status", value=_tick(rec.get("sol")), inline=False)
    sol_e.set_thumbnail(url="https://cryptologos.cc/logos/solana-sol-logo.png")

    # ── USDT card ──────────────────────────────────────────────────────────
    usdt_status = (
        "✅  Saved on:  " + "  ·  ".join(_NET_EMO[n] for n in usdt_nets)
        if usdt_nets else "❌  Not set  ·  use `/setusdt` to save"
    )
    usdt_e = discord.Embed(color=0x26A17B)
    usdt_e.set_author(
        name="Tether USD  (USDT)",
        icon_url="https://cryptologos.cc/logos/tether-usdt-logo.png",
    )
    usdt_e.add_field(name="Status", value=usdt_status, inline=False)
    usdt_e.set_thumbnail(url="https://cryptologos.cc/logos/tether-usdt-logo.png")

    # ── UPI card ───────────────────────────────────────────────────────────
    upi_e = discord.Embed(
        color=0x00B9F1,
        description="**₹**  Indian Rupee  ·  Instant bank-to-bank transfer",
    )
    upi_e.set_author(
        name="₹  UPI  —  Unified Payments Interface",
        icon_url="https://upload.wikimedia.org/wikipedia/commons/thumb/e/e1/UPI-Logo-vector.svg/1200px-UPI-Logo-vector.svg.png",
    )
    upi_e.set_thumbnail(
        url="https://upload.wikimedia.org/wikipedia/commons/thumb/e/e1/UPI-Logo-vector.svg/1200px-UPI-Logo-vector.svg.png",
    )
    upi_e.add_field(name="Status", value=_tick(rec.get("upi")), inline=False)

    await i.response.send_message(
        embeds=[header, ltc_e, sol_e, usdt_e, upi_e],
        view=_PayView(uid),
    )


# ── /payqr ─────────────────────────────────────────────────────────────────

@app_commands.command(name="payqr", description="Generate a payment QR for your saved address with a specific amount")
@_IA
@_IC
@discord.app_commands.describe(
    currency="Which currency / payment method?",
    amount="Amount to request — USD for crypto (LTC/SOL/USDT), INR (₹) for UPI",
    usdt_network="Required when currency = USDT — which network is your saved address on?",
)
@discord.app_commands.choices(
    currency=[
        discord.app_commands.Choice(name="🪙 Litecoin (LTC)",  value="LTC"),
        discord.app_commands.Choice(name="◎  Solana (SOL)",    value="SOL"),
        discord.app_commands.Choice(name="💵 USDT",             value="USDT"),
        discord.app_commands.Choice(name="₹  UPI (INR)",        value="UPI"),
    ],
    usdt_network=[
        discord.app_commands.Choice(name="⟠ Ethereum (ERC-20)", value="ERC20"),
        discord.app_commands.Choice(name="🔴 Tron (TRC-20)",    value="TRC20"),
        discord.app_commands.Choice(name="🟣 Polygon (POL)",    value="POL"),
    ],
)
async def slash_payqr(i: discord.Interaction, currency: str, amount: float, usdt_network: str = "ERC20"):
    await i.response.defer()
    uid = str(i.user.id)
    sym = currency.upper()
    rec = load_user_data().get(uid, {})

    if amount <= 0:
        await i.followup.send(embed=_err_embed("Amount must be greater than 0."), ephemeral=True)
        return

    addr = label = qr_content = net_note = rate_line = amount_line = ""
    color = C["gold"]
    logo  = _bot_icon()
    fname = f"qr_{sym.lower()}.png"

    try:
        # ── LTC ───────────────────────────────────────────────────────────
        if sym == "LTC":
            addr = rec.get("ltc")
            if not addr:
                await i.followup.send(embed=_err_embed(
                    "No LTC address saved.\nUse `/setltc` to save your address first."
                ), ephemeral=True)
                return
            prices = await _crypto_prices()
            price  = prices.get("LTC") or await _ltc_usd_price()
            if not price:
                await i.followup.send(embed=_err_embed(
                    "Could not fetch live LTC price. Try again shortly."
                ), ephemeral=True)
                return
            ltc_amt    = amount / price
            qr_content = f"litecoin:{addr}?amount={ltc_amt:.8f}"
            label      = "🪙  Litecoin (LTC)"
            color      = 0xA6A9AA
            logo       = _COIN_LOGOS["LTC"]
            rate_line  = f"💱 1 LTC = **${price:,.2f} USD**"
            amount_line = f"**Request:** `${amount:,.2f} USD` → **`{ltc_amt:.8f} LTC`**"
            net_note   = ""
            fname      = "qr_ltc.png"

        # ── SOL ───────────────────────────────────────────────────────────
        elif sym == "SOL":
            addr = rec.get("sol")
            if not addr:
                await i.followup.send(embed=_err_embed(
                    "No SOL address saved.\nUse `/setsol` to save your address first."
                ), ephemeral=True)
                return
            prices = await _crypto_prices()
            price  = prices.get("SOL", 0)
            if not price:
                await i.followup.send(embed=_err_embed(
                    "Could not fetch live SOL price. Try again shortly."
                ), ephemeral=True)
                return
            sol_amt    = amount / price
            qr_content = f"solana:{addr}?amount={sol_amt:.6f}"
            label      = "◎  Solana (SOL)"
            color      = 0x9945FF
            logo       = _COIN_LOGOS["SOL"]
            rate_line  = f"💱 1 SOL = **${price:,.2f} USD**"
            amount_line = f"**Request:** `${amount:,.2f} USD` → **`{sol_amt:.6f} SOL`**"
            net_note   = ""
            fname      = "qr_sol.png"

        # ── USDT (ERC-20 / TRC-20 / POL) ─────────────────────────────────
        elif sym == "USDT":
            net_info = USDT_NETWORK_INFO[usdt_network]
            usdt_d   = rec.get("usdt")
            addr     = _usdt_get_addr(usdt_d, usdt_network) if usdt_d else None
            if not addr:
                await i.followup.send(embed=_err_embed(
                    f"No USDT address saved for **{net_info['name']}**.\n"
                    f"Use `/setusdt` and pick **{net_info['name']}** to save one."
                ), ephemeral=True)
                return
            if usdt_network == "TRC20":
                qr_content = f"tron:{addr}?amount={amount:.2f}&token={net_info['contract']}"
            elif usdt_network == "POL":
                qr_content = f"polygon:{addr}?value={amount:.2f}&token={net_info['contract']}"
            else:  # ERC20
                qr_content = f"ethereum:{addr}?value={amount:.2f}&token={net_info['contract']}"
            label       = f"💵  USDT  ·  {net_info['name']}"
            color       = net_info["color"]
            logo        = _COIN_LOGOS.get(usdt_network, _COIN_LOGOS["USDT"])
            rate_line   = "💵 1 USDT ≈ **$1.00 USD**"
            amount_line = f"**Request:** **`{amount:,.2f} USDT`** (≈ ${amount:,.2f} USD)"
            net_note    = f"\n> 🌐  Network: **{net_info['name']}**"
            fname       = f"qr_usdt_{usdt_network.lower()}.png"

        # ── UPI (INR) ─────────────────────────────────────────────────────
        else:  # UPI
            addr = rec.get("upi")
            if not addr:
                await i.followup.send(embed=_err_embed(
                    "No UPI ID saved.\nUse `/setupi` to save your UPI ID first."
                ), ephemeral=True)
                return
            qr_content  = f"upi://pay?pa={addr}&am={amount:.2f}&cu=INR"
            label       = "₹  UPI"
            color       = 0x00B9F1
            logo        = "https://upload.wikimedia.org/wikipedia/commons/thumb/e/e1/UPI-Logo-vector.svg/1200px-UPI-Logo-vector.svg.png"
            amount_line = f"**Request:** **`₹{amount:,.2f} INR`**"
            net_note    = ""
            fname       = "qr_upi.png"

        # ── generate QR ───────────────────────────────────────────────────
        qr_file = make_qr(qr_content, fname=fname)

        # ── build embed ───────────────────────────────────────────────────
        desc = (
            f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"{amount_line}\n"
            f"> 📬  **Address / ID:**\n```{addr}```"
            f"{net_note}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
        )
        e = discord.Embed(
            title=f"💳  Payment QR  ·  {label}",
            description=desc,
            color=color,
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        e.set_thumbnail(url=logo)
        if rate_line:
            e.add_field(name="📈 Live Rate", value=rate_line, inline=True)
        e.add_field(
            name="📌 How to Pay",
            value=(
                "> 1️⃣  Open your wallet / UPI app\n"
                "> 2️⃣  Tap **Scan QR** and point at the code below\n"
                "> 3️⃣  Amount is **pre-filled** — just confirm & send ✅"
            ),
            inline=False,
        )
        e.set_image(url=f"attachment://{fname}")
        e.set_author(
            name=f"{i.user.display_name} · Payment Request",
            icon_url=i.user.display_avatar.url if i.user.display_avatar else _bot_icon(),
        )
        e.set_footer(text="💳 Blood Oath Bot  ·  Amount is encoded in the QR", icon_url=_bot_icon())

        # ── send directly in the channel ─────────────────────────────────
        await i.followup.send(embed=e, file=qr_file)

    except Exception as ex:
        await i.followup.send(embed=_err_embed(f"QR generation failed: `{type(ex).__name__}: {ex}`"), ephemeral=True)


# ── /say ───────────────────────────────────────────────────────────────────



@commands.command(name="payqr")
async def payqr_cmd(ctx, currency: str = None, amount: str = None, network: str = "ERC20"):
    """
    ,payqr ltc   <$amt>                 — LTC QR  (USD → LTC live rate, your saved address)
    ,payqr btc   <$amt>                 — BTC QR  (USD → BTC live rate, your saved address)
    ,payqr sol   <$amt>                 — SOL QR  (USD → SOL live rate, your saved address)
    ,payqr usdt  <$amt> [ERC20|TRC20|POL] — USDT QR (exact amount, your saved address)
    ,payqr upi   <₹amt>                 — UPI QR  (INR amount, your saved UPI ID)
    """
    if not currency or not amount:
        e = discord.Embed(
            title="💳  Payment QR — Usage",
            description=(
                "Generates a QR code using **your own saved address** for the requested amount.\n"
                "Crypto amounts are auto-converted from **USD** at live rates.\n"
                "UPI amounts are in **INR** (₹).\n\n"
                "**Syntax:** `,payqr <currency> <amount> [usdt_network]`\n\n"
                "```\n"
                ",payqr ltc   50             LTC QR for $50 USD\n"
                ",payqr btc   25             BTC QR for $25 USD\n"
                ",payqr sol   20             SOL QR for $20 USD\n"
                ",payqr usdt  100            USDT QR for $100 (ERC-20, default)\n"
                ",payqr usdt  100 TRC20      USDT QR for $100 (Tron / TRC-20)\n"
                ",payqr usdt  100 POL        USDT QR for $100 (Polygon)\n"
                ",payqr upi   500            UPI QR for ₹500 INR\n"
                "```\n"
                "Save your addresses first with: `,setltc` · `,setsol` · `,setusdt` · `,setupi`"
            ),
            color=C["gold"],
        )
        await ctx.send(embed=e)
        return

    method_l = currency.lower()

    try:
        amt = float(amount)
    except ValueError:
        await ctx.send(embed=discord.Embed(
            description="❌  Invalid amount — must be a number (e.g. `49.99`).",
            color=C["danger"]))
        return

    if amt <= 0:
        await ctx.send(embed=discord.Embed(
            description="❌  Amount must be greater than 0.",
            color=C["danger"]))
        return

    rec     = load_user_data().get(str(ctx.author.id), {})
    waiting = await ctx.send(embed=discord.Embed(
        description="⏳  Fetching live rates and generating your payment QR…", color=C["dark"]))

    uri = label = extra = fname = logo = ""
    color     = C["gold"]
    rate_line = ""

    try:
        # ── LTC ──────────────────────────────────────────────────────────
        if method_l in ("ltc", "litecoin"):
            addr = rec.get("ltc")
            if not addr:
                await waiting.edit(embed=discord.Embed(
                    description="❌  No LTC address saved. Use `,setltc <address>` first.",
                    color=C["danger"]))
                return
            prices = await _crypto_prices()
            price  = prices.get("LTC") or await _ltc_usd_price()
            if not price:
                await waiting.edit(embed=discord.Embed(
                    description="❌  Could not fetch live LTC price. Try again shortly.",
                    color=C["danger"]))
                return
            ltc_amt   = amt / price
            uri       = f"litecoin:{addr}?amount={ltc_amt:.8f}"
            fname     = "payment_qr_ltc.png"
            label     = "🪙  Litecoin (LTC)"
            logo      = _COIN_LOGOS["LTC"]
            extra     = (
                f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"> 💵  **Request:** `${amt:,.2f} USD`\n"
                f"> 🪙  **LTC Amount:** `{ltc_amt:.8f} LTC`\n"
                f"> 📬  **Address:**\n```{addr}```"
            )
            rate_line = f"💱  1 LTC = **${price:,.2f} USD**"
            color     = 0xB8B8B8

        # ── BTC ──────────────────────────────────────────────────────────
        elif method_l in ("btc", "bitcoin"):
            addr = rec.get("btc")
            if not addr:
                await waiting.edit(embed=discord.Embed(
                    description="❌  No BTC address saved. Use `,setbtc <address>` first.",
                    color=C["danger"]))
                return
            prices = await _crypto_prices()
            price  = prices.get("BTC", 0)
            if not price:
                await waiting.edit(embed=discord.Embed(
                    description="❌  Could not fetch live BTC price. Try again shortly.",
                    color=C["danger"]))
                return
            btc_amt   = amt / price
            uri       = f"bitcoin:{addr}?amount={btc_amt:.8f}"
            fname     = "payment_qr_btc.png"
            label     = "₿  Bitcoin (BTC)"
            logo      = _COIN_LOGOS["BTC"]
            extra     = (
                f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"> 💵  **Request:** `${amt:,.2f} USD`\n"
                f"> ₿  **BTC Amount:** `{btc_amt:.8f} BTC`\n"
                f"> 📬  **Address:**\n```{addr}```"
            )
            rate_line = f"💱  1 BTC = **${price:,.2f} USD**"
            color     = 0xF7931A

        # ── SOL ──────────────────────────────────────────────────────────
        elif method_l in ("sol", "solana"):
            addr = rec.get("sol")
            if not addr:
                await waiting.edit(embed=discord.Embed(
                    description="❌  No SOL address saved. Use `,setsol <address>` first.",
                    color=C["danger"]))
                return
            prices = await _crypto_prices()
            price  = prices.get("SOL", 0)
            if not price:
                await waiting.edit(embed=discord.Embed(
                    description="❌  Could not fetch live SOL price. Try again shortly.",
                    color=C["danger"]))
                return
            sol_amt   = amt / price
            uri       = f"solana:{addr}?amount={sol_amt:.6f}"
            fname     = "payment_qr_sol.png"
            label     = "◎  Solana (SOL)"
            logo      = _COIN_LOGOS["SOL"]
            extra     = (
                f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"> 💵  **Request:** `${amt:,.2f} USD`\n"
                f"> ◎  **SOL Amount:** `{sol_amt:.6f} SOL`\n"
                f"> 📬  **Address:**\n```{addr}```"
            )
            rate_line = f"💱  1 SOL = **${price:,.2f} USD**"
            color     = 0x9945FF

        # ── USDT (ERC-20 / TRC-20 / POL) ─────────────────────────────────
        elif method_l in ("usdt", "tether"):
            net_key  = network.upper() if network.upper() in USDT_NETWORK_INFO else "ERC20"
            net_info = USDT_NETWORK_INFO[net_key]
            usdt_d   = rec.get("usdt")
            addr     = _usdt_get_addr(usdt_d, net_key) if usdt_d else None
            if not addr:
                await waiting.edit(embed=discord.Embed(
                    description=(
                        f"❌  No USDT address saved for **{net_info['name']}**.\n"
                        f"Use `,setusdt` and pick **{net_info['name']}** to save one."
                    ),
                    color=C["danger"]))
                return
            if net_key == "TRC20":
                uri = f"tron:{addr}?amount={amt:.2f}&token={net_info['contract']}"
            elif net_key == "POL":
                uri = f"polygon:{addr}?value={amt:.2f}&token={net_info['contract']}"
            else:
                uri = f"ethereum:{addr}?value={amt:.2f}&token={net_info['contract']}"
            fname     = f"payment_qr_usdt_{net_key.lower()}.png"
            label     = f"💵  USDT  ·  {net_info['name']}"
            logo      = _COIN_LOGOS.get(net_key, _COIN_LOGOS["USDT"])
            extra     = (
                f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"> 💵  **Request:** `{amt:,.2f} USDT` (≈ ${amt:,.2f} USD)\n"
                f"> 🌐  **Network:** {net_info['emoji']}  {net_info['name']}\n"
                f"> 📬  **Address:**\n```{addr}```"
            )
            rate_line = "💵  1 USDT ≈ **$1.00 USD**"
            color     = net_info["color"]

        # ── UPI (INR) ─────────────────────────────────────────────────────
        elif method_l == "upi":
            addr = rec.get("upi")
            if not addr:
                await waiting.edit(embed=discord.Embed(
                    description="❌  No UPI ID saved. Use `,setupi <upi_id>` first.",
                    color=C["danger"]))
                return
            uri   = f"upi://pay?pa={addr}&am={amt:.2f}&cu=INR"
            fname = "payment_qr_upi.png"
            label = "₹  UPI"
            logo  = _COIN_LOGOS.get("UPI", _COIN_LOGOS["_static_UPI"])
            extra = (
                f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"> ₹  **Request:** `₹{amt:,.2f} INR`\n"
                f"> 📲  **UPI ID:**\n```{addr}```"
            )
            color = 0x00B9F1

        # ── Unknown ───────────────────────────────────────────────────────
        else:
            await waiting.edit(embed=discord.Embed(
                description=(
                    f"❌  Unknown currency `{method_l.upper()}`.\n"
                    "Supported: `ltc` · `btc` · `sol` · `usdt` · `upi`"
                ),
                color=C["danger"]))
            return

        qr_file = make_qr(uri, fname=fname)
        e = discord.Embed(
            title=f"💳  Payment QR  ·  {label}",
            description=extra,
            color=color,
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        e.set_thumbnail(url=logo)
        if rate_line:
            e.add_field(name="📈 Live Rate", value=rate_line, inline=True)
        e.add_field(
            name="📌 How to Pay",
            value=(
                "> 1️⃣  Open your wallet / UPI app\n"
                "> 2️⃣  Tap **Scan QR** and scan below\n"
                "> 3️⃣  Amount is **pre-filled** — just confirm & send"
            ),
            inline=False,
        )
        e.set_image(url=f"attachment://{fname}")
        e.set_author(name="Blood Oath Bot", icon_url=_bot_icon())
        e.set_footer(
            text=f"Requested by {ctx.author.display_name}  ·  {ts()}",
            icon_url=ctx.author.display_avatar.url if ctx.author.display_avatar else _bot_icon(),
        )
        await waiting.delete()
        await ctx.send(embed=e, file=qr_file)

    except Exception as ex:
        await waiting.edit(embed=discord.Embed(
            description=f"❌  Failed to generate QR: `{type(ex).__name__}: {ex}`",
            color=C["danger"]))


@commands.command(name="saveupi")
@commands.has_permissions(administrator=True)
async def saveupi_cmd(ctx, name: str, *, uid: str):
    """(Deprecated — addresses are now hardcoded. Use ,payment to view them.)"""
    await ctx.send(embed=discord.Embed(
        description="ℹ️  Addresses are now hardcoded. Use `,payment` to view all wallets.",
        color=C["brand"]))


@commands.command(name="payment", aliases=["pay", "payinfo"])
async def payment_cmd(ctx, wallet: str = None):
    """
    ,payment        — picker: choose sp or ishu payment wallet
    ,payment sp     — sp's addresses + live balances + copy buttons
    ,payment ishu   — ishu's addresses + live balances + copy buttons
    Generate QR: ,payqr <ltc|btc|usdt|sol> <USD amt> [sp|ishu]
    """
    wallet = (wallet or "").lower().strip()

    if wallet in ("sp", "ishu"):
        msg = await ctx.send(embed=discord.Embed(
            description=f"⏳  Fetching **[{wallet}]** payment addresses + live balances…",
            color=C["dark"]))
        embed = await _build_wallet_embed(wallet)
        embed.title = f"💳  [{wallet}] Payment Addresses — Live Balances"
        embed.description = (
            f"Copy an address with the buttons below, or generate a QR:\n"
            f"`{P}payqr <ltc|btc|usdt|sol> <USD amount> {wallet}`"
        )
        await msg.edit(embed=embed, view=WalletDetailView(wallet))
        return

    # No wallet specified — show picker
    picker_embed = discord.Embed(
        title="💳  Payment Addresses — sp & ishu",
        description=(
            "Choose a wallet to view its payment addresses and live balances.\n"
            "Each address has a **📋 Copy** button for easy pasting.\n\n"
            "**👑 sp** — LTC · BTC · USDT · SOL\n"
            "**🤝 ishu** — LTC · BTC · USDT · SOL\n\n"
            f"*Or go direct:* `{P}payment sp` · `{P}payment ishu`\n"
            f"*Generate QR:* `{P}payqr ltc 50` · `{P}payqr btc 25 ishu`"
        ),
        color=C["gold"],
    )
    await ctx.send(embed=picker_embed, view=WalletPickerView())



async def _ltc_address_balance(self, addr: str) -> dict | None:
    """Return LTC balance info including confirmed + unconfirmed, or None.
    Three sources tried in order with circuit-breaker protection:
      1. BlockCypher     — fast, rate-limited (200 req/hr free)
      2. Blockchair      — generous free tier, no key needed
      3. LitecoinSpace   — mempool.space fork for LTC, always free, no key
    """
    headers = {"User-Agent": "Mozilla/5.0 BloodOathBot/1.0"}

    # ── Primary: BlockCypher ────────────────────────────────────────────────
    if _circuit_ok("blockcypher_ltc_bal"):
        url = f"https://api.blockcypher.com/v1/ltc/main/addrs/{addr}/balance"
        try:
            async with aiohttp.ClientSession(headers=headers) as s:
                async with s.get(url, timeout=aiohttp.ClientTimeout(total=12)) as r:
                    if r.status == 429:
                        _circuit_fail("blockcypher_ltc_bal")   # rate-limited
                    elif r.status == 200:
                        j = await r.json()
                        _circuit_success("blockcypher_ltc_bal")
                        return {
                            "balance_ltc":      j.get("balance", 0) / 1e8,
                            "unconfirmed_ltc":  j.get("unconfirmed_balance", 0) / 1e8,
                            "total_received":   j.get("total_received", 0) / 1e8,
                            "total_sent":       j.get("total_sent", 0) / 1e8,
                            "n_tx":             j.get("n_tx", 0),
                            "unconfirmed_n_tx": j.get("unconfirmed_n_txs", 0),
                        }
                    else:
                        _circuit_fail("blockcypher_ltc_bal")
        except Exception:
            _circuit_fail("blockcypher_ltc_bal")

    # ── Fallback 1: Blockchair ───────────────────────────────────────────────
    if _circuit_ok("blockchair_ltc_bal"):
        try:
            url2 = f"https://api.blockchair.com/litecoin/dashboards/address/{addr}"
            async with aiohttp.ClientSession(headers=headers) as s:
                async with s.get(url2, timeout=aiohttp.ClientTimeout(total=15)) as r:
                    if r.status in (429, 402):
                        _circuit_fail("blockchair_ltc_bal")
                    elif r.status == 200:
                        j = await r.json()
                        # Blockchair keys by the address string — try both cases
                        addr_data = (j.get("data") or {})
                        row = (addr_data.get(addr)
                               or addr_data.get(addr.lower())
                               or addr_data.get(addr.upper())
                               or {})
                        data = row.get("address", {})
                        # Mark circuit healthy whether the address has txs or not
                        _circuit_success("blockchair_ltc_bal")
                        confirmed   = int(data.get("balance", 0))             / 1e8
                        unconfirmed = int(data.get("unconfirmed_balance", 0)) / 1e8
                        return {
                            "balance_ltc":      confirmed,
                            "unconfirmed_ltc":  unconfirmed,
                            "total_received":   int(data.get("received", 0)) / 1e8,
                            "total_sent":       int(data.get("spent", 0))    / 1e8,
                            "n_tx":             int(data.get("transaction_count", 0)),
                            "unconfirmed_n_tx": int(data.get("unconfirmed_transaction_count", 0)),
                        }
                    else:
                        _circuit_fail("blockchair_ltc_bal")
        except Exception:
            _circuit_fail("blockchair_ltc_bal")

    # ── Fallback 2: LitecoinSpace (mempool.space fork, free, no key) ────────
    # API docs: https://litecoinspace.org/api
    if _circuit_ok("litecoinspace_ltc_bal"):
        try:
            url3 = f"https://litecoinspace.org/api/address/{addr}"
            async with aiohttp.ClientSession(headers=headers) as s:
                async with s.get(url3, timeout=aiohttp.ClientTimeout(total=15)) as r:
                    if r.status == 200:
                        j = await r.json()
                        # Response shape mirrors mempool.space
                        funded  = j.get("chain_stats", {})
                        mempool = j.get("mempool_stats", {})
                        _circuit_success("litecoinspace_ltc_bal")
                        confirmed   = (funded.get("funded_txo_sum", 0)
                                       - funded.get("spent_txo_sum", 0)) / 1e8
                        unconfirmed = (mempool.get("funded_txo_sum", 0)
                                       - mempool.get("spent_txo_sum", 0)) / 1e8
                        return {
                            "balance_ltc":      confirmed,
                            "unconfirmed_ltc":  unconfirmed,
                            "total_received":   funded.get("funded_txo_sum", 0) / 1e8,
                            "total_sent":       funded.get("spent_txo_sum", 0)  / 1e8,
                            "n_tx":             funded.get("tx_count", 0),
                            "unconfirmed_n_tx": mempool.get("tx_count", 0),
                        }
                    else:
                        _circuit_fail("litecoinspace_ltc_bal")
        except Exception:
            _circuit_fail("litecoinspace_ltc_bal")

    return None


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  ,bal — CHECK BALANCE OF ANY LTC / SOL ADDRESS
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

@commands.command(name="bal")
async def bal_cmd(ctx, coin: str = None, *, address: str = None):
    """
    ,bal ltc <address>  — LTC confirmed + unconfirmed balance + last 3 TXs
    ,bal sol <address>  — SOL confirmed + unconfirmed balance + last 3 TXs
    """
    coin_l = (coin or "").lower().strip()
    if coin_l not in ("ltc", "sol") or not address:
        e = discord.Embed(
            title="💰  Balance Checker  ·  ,bal",
            description=(
                "Check the live balance and last 3 transactions for **any** LTC or SOL address.\n\n"
                "**Usage:**\n"
                f"`{P}bal ltc <address>` — Litecoin balance + last 3 TXs\n"
                f"`{P}bal sol <address>` — Solana balance + last 3 TXs\n\n"
                "**Examples:**\n"
                f"`{P}bal ltc LdP8Qox1VAhCzLnqQDt5KMEEyFa2oNjex`\n"
                f"`{P}bal sol 9WzDXwBbmkg8ZTbNMqUxvQRAyrZzDsGYdLVL9zYtAWWM`"
            ),
            color=C["brand"],
        )
        await ctx.send(embed=e)
        return

    address = address.strip()
    msg = await ctx.send(embed=discord.Embed(
        description=f"⏳  Fetching **{coin_l.upper()}** balance for `{address[:24]}…`",
        color=C["dark"],
    ))

    try:
        if coin_l == "ltc":
            bal, txs = await asyncio.gather(
                _ltc_address_balance(address),
                _ltc_tx_history(address, 3),
            )
            if bal is None:
                await msg.edit(embed=discord.Embed(
                    description="❌  Could not fetch LTC balance. Check the address and try again.",
                    color=C["danger"],
                ))
                return

            unconf = bal["unconfirmed_ltc"]
            e = discord.Embed(
                title="🪙  Litecoin (LTC) — Address Balance",
                color=0xA6A9AA,
                timestamp=datetime.datetime.now(datetime.timezone.utc),
            )
            e.add_field(name="📬 Address",     value=f"`{address}`",                    inline=False)
            e.add_field(name="✅ Confirmed",    value=f"`{bal['balance_ltc']:.8f} LTC`", inline=True)
            e.add_field(
                name="⏳ Unconfirmed",
                value=f"`{unconf:+.8f} LTC`" if unconf != 0 else "`—`",
                inline=True,
            )
            e.add_field(name="📊 Total TXs",   value=str(bal["n_tx"]),                  inline=True)

            if txs:
                tx_lines = []
                for idx, tx in enumerate(txs[:3], 1):
                    arrow    = "📥" if tx["direction"] == "in" else "📤"
                    confs    = tx.get("confirmations", 0)
                    conf_tag = "✅ confirmed" if confs >= 1 else "⏳ unconfirmed"
                    tx_lines.append(
                        f"**#{idx}** {arrow} `{tx['amount']:.8f} LTC`  ·  {conf_tag}\n"
                        f"└ `{tx['hash'][:30]}…`  ·  {tx['at']}"
                    )
                e.add_field(
                    name="🕒 Last 3 Transactions",
                    value="\n\n".join(tx_lines),
                    inline=False,
                )
            else:
                e.add_field(name="🕒 Last 3 Transactions", value="No transactions found.", inline=False)

            e.set_footer(text="Powered by BlockCypher")

        else:  # sol
            bal, txs = await asyncio.gather(
                _sol_balance(address),
                _sol_tx_history(address, 3),
            )
            if bal is None:
                await msg.edit(embed=discord.Embed(
                    description="❌  Could not fetch SOL balance. Check the address and try again.",
                    color=C["danger"],
                ))
                return

            unconf = bal["processed"] - bal["confirmed"]
            e = discord.Embed(
                title="◎  Solana (SOL) — Address Balance",
                color=0x9945FF,
                timestamp=datetime.datetime.now(datetime.timezone.utc),
            )
            e.add_field(name="📬 Address",  value=f"`{address}`",              inline=False)
            e.add_field(name="✅ Confirmed", value=f"`{bal['confirmed']:.6f} SOL`", inline=True)
            e.add_field(
                name="⏳ Unconfirmed",
                value=f"`{unconf:+.6f} SOL`" if abs(unconf) > 0.000001 else "`—`",
                inline=True,
            )

            if txs:
                tx_lines = []
                for idx, tx in enumerate(txs[:3], 1):
                    status = "❌ Failed" if tx.get("err") else "✅ Success"
                    tx_lines.append(
                        f"**#{idx}** {status}  ·  {tx['at']}\n"
                        f"└ `{tx['hash'][:30]}…`"
                    )
                e.add_field(
                    name="🕒 Last 3 Transactions",
                    value="\n\n".join(tx_lines),
                    inline=False,
                )
            else:
                e.add_field(name="🕒 Last 3 Transactions", value="No transactions found.", inline=False)

            e.set_footer(text="Powered by Solana RPC")

        await msg.edit(embed=e)

    except Exception as ex:
        await msg.edit(embed=discord.Embed(
            description=f"❌  Error: `{type(ex).__name__}: {ex}`",
            color=C["danger"],
        ))


@commands.command(name="mybal", aliases=["mywallet", "wallets", "spbal"])
async def mybal_cmd(ctx, wallet: str = None):
    """
    ,mybal          — picker: choose sp or ishu wallet
    ,mybal sp       — sp's live balances + copy buttons directly
    ,mybal ishu     — ishu's live balances + copy buttons directly
    """
    wallet = (wallet or "").lower().strip()

    if wallet in ("sp", "ishu"):
        # Go straight to that wallet
        msg = await ctx.send(embed=discord.Embed(
            description=f"⏳  Fetching **[{wallet}]** live balances for all 4 currencies…",
            color=C["dark"]))
        embed = await _build_wallet_embed(wallet)
        await msg.edit(embed=embed, view=WalletDetailView(wallet))
    else:
        # Show picker buttons first
        picker_embed = discord.Embed(
            title="💼  Wallet Live Balances",
            description=(
                "Choose a wallet to view confirmed + unconfirmed balances "
                "and copy address buttons.\n\n"
                "**👑 sp** — LTC · BTC · USDT · SOL\n"
                "**🤝 ishu** — LTC · BTC · USDT · SOL\n\n"
                f"*Or go direct:* `{P}mybal sp` · `{P}mybal ishu`"
            ),
            color=C["gold"],
        )
        await ctx.send(embed=picker_embed, view=WalletPickerView())


@commands.command(name="ishubal", aliases=["ishuwallet", "ishu"])
async def ishubal_cmd(ctx):
    """,ishubal  — ishu's live wallet balances with copy buttons."""
    msg = await ctx.send(embed=discord.Embed(
        description="⏳  Fetching **[ishu]** live balances for all 4 currencies…",
        color=C["dark"]))
    embed = await _build_wallet_embed("ishu")
    await msg.edit(embed=embed, view=WalletDetailView("ishu"))


@commands.command(name="addtx")
@commands.has_permissions(administrator=True)
async def addtx_cmd(ctx, member: discord.Member, amount: float, *, note: str = "Manual entry"):
    """,addtx @user <amount> [note]  — log a manual transaction for a member."""
    if amount <= 0:
        await ctx.send(embed=discord.Embed(
            description="❌  Amount must be greater than 0.", color=C["danger"]))
        return
    d  = load_data()
    tx = {"amount": amount, "note": note, "by": str(ctx.author),
          "at": datetime.datetime.now(datetime.timezone.utc).isoformat()}
    d.setdefault("transactions", {}).setdefault(str(member.id), []).append(tx)
    save_data(d)
    txs   = d["transactions"][str(member.id)]
    total = sum(t["amount"] for t in txs)
    e = discord.Embed(title="🧾  Transaction Logged", color=C["brand"],
                      timestamp=datetime.datetime.now(datetime.timezone.utc))
    e.set_thumbnail(url=member.display_avatar.url)
    e.add_field(name="👤 User",          value=member.mention,            inline=True)
    e.add_field(name="➕ Amount",        value=f"₹{amount:.2f}",          inline=True)
    e.add_field(name="📊 Total Spent",   value=f"₹{total:.2f} ({len(txs)} txs)", inline=True)
    e.add_field(name="📝 Note",          value=note,                       inline=False)
    e.set_footer(text=footer(f"By {ctx.author.display_name}"))
    await ctx.send(embed=e)
    await send_log(ctx.guild, e)


@commands.command(name="removetx")
@commands.has_permissions(administrator=True)
async def removetx_cmd(ctx, member: discord.Member, index: int):
    """,removetx @user <#>  — remove transaction #N from a member's log (use ,txhistory to find the number)."""
    d   = load_data()
    txs = d.get("transactions", {}).get(str(member.id), [])
    if not txs:
        await ctx.send(embed=discord.Embed(
            description=f"❌  No transactions for {member.mention}.", color=C["danger"]))
        return
    if index < 1 or index > len(txs):
        await ctx.send(embed=discord.Embed(
            description=f"❌  Index out of range. Must be 1–{len(txs)}.", color=C["danger"]))
        return
    removed = txs.pop(index - 1)
    d["transactions"][str(member.id)] = txs
    save_data(d)
    e = discord.Embed(title="🗑️  Transaction Removed", color=C["warn"],
                      timestamp=datetime.datetime.now(datetime.timezone.utc))
    e.add_field(name="👤 User",    value=member.mention,         inline=True)
    e.add_field(name="🔢 #",       value=str(index),             inline=True)
    e.add_field(name="₹ Amount",   value=f"₹{removed['amount']:.2f}", inline=True)
    e.add_field(name="📝 Note",    value=removed["note"],        inline=False)
    e.add_field(name="Remaining",  value=f"{len(txs)} transactions", inline=False)
    e.set_footer(text=footer(f"By {ctx.author.display_name}"))
    await ctx.send(embed=e)


@commands.command(name="cleartx")
@commands.has_permissions(administrator=True)
async def cleartx_cmd(ctx, member: discord.Member):
    """,cleartx @user  — wipe all transactions for a member (irreversible)."""
    d   = load_data()
    txs = d.get("transactions", {}).get(str(member.id), [])
    if not txs:
        await ctx.send(embed=discord.Embed(
            description=f"❌  No transactions to clear for {member.mention}.", color=C["danger"]))
        return
    count = len(txs)
    total = sum(t["amount"] for t in txs)
    d.setdefault("transactions", {})[str(member.id)] = []
    save_data(d)
    e = discord.Embed(title="🗑️  Transactions Cleared", color=C["danger"],
                      timestamp=datetime.datetime.now(datetime.timezone.utc))
    e.add_field(name="👤 User",    value=member.mention,     inline=True)
    e.add_field(name="🗑️ Cleared", value=f"{count} entries", inline=True)
    e.add_field(name="₹ Wiped",   value=f"₹{total:.2f}",    inline=True)
    e.set_footer(text=footer(f"By {ctx.author.display_name}"))
    await ctx.send(embed=e)
    await send_log(ctx.guild, e)


@commands.command(name="txhistory", aliases=["txs", "transactions"])
async def txhistory_cmd(ctx, member: discord.Member = None):
    """,txhistory [@user]  — full transaction log with stats summary."""
    member = member or ctx.author
    txs    = load_data().get("transactions", {}).get(str(member.id), [])
    if not txs:
        await ctx.send(embed=discord.Embed(
            description=f"❌  No transactions found for {member.mention}.", color=C["danger"]))
        return
    total  = sum(t["amount"] for t in txs)
    avg    = total / len(txs)
    largest = max(txs, key=lambda t: t["amount"])
    first_date = txs[0]["at"][:10] if txs else "—"
    last_date  = txs[-1]["at"][:10] if txs else "—"

    e = discord.Embed(
        title=f"🧾  Transaction History  ·  {member.display_name}",
        color=C["brand"],
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    e.set_thumbnail(url=member.display_avatar.url)
    e.add_field(name="💰 Total Spent",   value=f"₹{total:.2f}",      inline=True)
    e.add_field(name="📊 Count",         value=str(len(txs)),         inline=True)
    e.add_field(name="📈 Avg per Tx",    value=f"₹{avg:.2f}",        inline=True)
    e.add_field(name="🔝 Largest",       value=f"₹{largest['amount']:.2f}  ·  {largest['note'][:30]}", inline=True)
    e.add_field(name="📅 Date Range",    value=f"{first_date} → {last_date}", inline=True)
    e.add_field(name="\u200b",           value="\u200b",              inline=True)

    # last 20 transactions
    show = txs[-20:][::-1]
    for idx, t in enumerate(show, 1):
        real_idx = len(txs) - idx + 1
        e.add_field(
            name=f"#{real_idx}  ·  {t['at'][:10]}",
            value=f"**₹{t['amount']:.2f}**  ·  {t['note']}\n*By {t['by']}*",
            inline=False,
        )
    e.set_footer(text=footer(f"Showing last {len(show)} of {len(txs)}  ·  Use {P}txstats for analytics"))
    await ctx.send(embed=e)


@commands.command(name="txstats")
async def txstats_cmd(ctx, member: discord.Member = None):
    """,txstats [@user]  — analytics card: total, average, biggest tx, monthly breakdown."""
    member = member or ctx.author
    txs    = load_data().get("transactions", {}).get(str(member.id), [])
    if not txs:
        await ctx.send(embed=discord.Embed(
            description=f"❌  No transactions for {member.mention}.", color=C["danger"]))
        return

    total   = sum(t["amount"] for t in txs)
    avg     = total / len(txs)
    largest = max(txs, key=lambda t: t["amount"])
    smallest = min(txs, key=lambda t: t["amount"])

    # monthly breakdown (last 6 months)
    monthly: dict = {}
    for t in txs:
        month = t["at"][:7]  # "YYYY-MM"
        monthly[month] = monthly.get(month, 0) + t["amount"]
    recent_months = sorted(monthly.keys())[-6:]

    e = discord.Embed(
        title=f"📊  Transaction Analytics  ·  {member.display_name}",
        color=C["purple"],
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    e.set_thumbnail(url=member.display_avatar.url)
    e.add_field(name="💰 Total Spent",   value=f"₹{total:.2f}",             inline=True)
    e.add_field(name="📑 Transactions",  value=str(len(txs)),                inline=True)
    e.add_field(name="📈 Average",       value=f"₹{avg:.2f}",               inline=True)
    e.add_field(name="🔝 Largest",
                value=f"₹{largest['amount']:.2f}  ·  {largest['note'][:25]}  ·  `{largest['at'][:10]}`",
                inline=False)
    e.add_field(name="🔻 Smallest",
                value=f"₹{smallest['amount']:.2f}  ·  {smallest['note'][:25]}  ·  `{smallest['at'][:10]}`",
                inline=False)
    if recent_months:
        month_lines = "\n".join(
            f"`{m}` — ₹{monthly[m]:.2f}" for m in recent_months
        )
        e.add_field(name="🗓️  Monthly (last 6)", value=month_lines, inline=False)
    e.set_footer(text=footer())
    await ctx.send(embed=e)


@commands.command(name="settxlimit")
@commands.has_permissions(administrator=True)
async def settxlimit_cmd(ctx, amount: float):
    """,settxlimit <amount>  — set the maximum single-transaction limit (₹)."""
    if amount <= 0:
        await ctx.send(embed=discord.Embed(
            description="❌  Limit must be greater than 0.", color=C["danger"]))
        return
    d = load_data(); d.setdefault("settings", {})["tx_limit"] = amount; save_data(d)
    e = discord.Embed(title="⚙️  Transaction Limit Set", color=C["success"],
                      timestamp=datetime.datetime.now(datetime.timezone.utc))
    e.add_field(name="💰 New Limit", value=f"**₹{amount:.2f}**", inline=True)
    e.set_footer(text=footer(f"By {ctx.author.display_name}"))
    await ctx.send(embed=e)


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  VOUCH
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━


@commands.command(name="slr")
@commands.has_permissions(administrator=True)
async def autobuy_seller_cmd(ctx, seller: discord.Member = None):
    """,slr @seller — set the seller mention used by all future AutoBuy vouches."""
    if not ctx.guild:
        await ctx.send(embed=discord.Embed(
            description="❌ This command can only be used inside a server.",
            color=C["danger"]))
        return

    if seller is None:
        current_id = _get_autobuy_seller_id(ctx.guild.id)
        current = f"<@{current_id}>" if current_id else "not configured"
        await ctx.send(embed=discord.Embed(
            title="⚙️ AutoBuy Seller",
            description=(
                f"**Usage:** `{P}slr @seller`\n"
                f"**Current seller:** {current}\n\n"
                "The selected seller will be properly mentioned in every new "
                "AutoBuy vouch."
            ),
            color=C["brand"]))
        return

    data = load_data()
    guild_settings = data.setdefault("autobuy_settings", {}).setdefault("guilds", {})
    guild_settings[str(ctx.guild.id)] = {
        "seller_id": seller.id,
        "seller_mention": seller.mention,
    }
    save_data(data)

    await ctx.send(embed=discord.Embed(
        title="✅ AutoBuy Seller Updated",
        description=(
            f"Future AutoBuy vouches will mention {seller.mention}.\n\n"
            "The product name and total price will be bold, while the quantity "
            "and all other parts will be filled automatically from each order."
        ),
        color=C["success"],
        timestamp=datetime.datetime.now(datetime.timezone.utc)))


@commands.command(name="vouch")
async def vouch_cmd(ctx, user: discord.Member = None, product: str = None,
                    product_amount: str = None, *, product_price: str = None):
    """,vouch @seller <product> <amount> <price>  — generate a tap-to-copy vouch message."""
    if not user or not product or not product_amount or not product_price:
        e = discord.Embed(
            title="⭐  Vouch Generator — Usage",
            description=(
                f"**Syntax:** `{P}vouch @seller <product> <amount> <price>`\n\n"
                "**Examples:**\n"
                f"`{P}vouch @seller Netflix 2 ₹199`\n"
                f"`{P}vouch @seller Spotify 1 $5`\n"
                f"`{P}vouch @seller Discord Nitro 1 ₹499`\n\n"
                "The bot generates a ready-to-copy vouch text in the standard format."
            ),
            color=C["gold"],
        )
        await ctx.send(embed=e)
        return

    prod_clean  = product.strip()
    amt_clean   = product_amount.strip().lstrip("xX")
    price_clean = product_price.strip()

    vouch_text = (
        f"+rep {user.mention} LEGIT BOUGHT {prod_clean} {amt_clean} "
        f"IN {price_clean} [Legit And Instant] || TYSM"
    )
    vouch_plain = (
        f"+rep @{user.display_name} LEGIT BOUGHT {prod_clean} {amt_clean} "
        f"IN {price_clean} [Legit And Instant] || TYSM"
    )

    vouch_ch   = bot.get_channel(VOUCH_CH_ID)
    vouch_link = vouch_ch.mention if vouch_ch else f"<#{VOUCH_CH_ID}>"

    e = discord.Embed(
        title="⭐  Vouch Generated",
        color=C["gold"],
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    e.add_field(name="🧑 Seller",  value=user.mention,   inline=True)
    e.add_field(name="📦 Product", value=prod_clean,      inline=True)
    e.add_field(name="🔢 Amount",  value=amt_clean,       inline=True)
    e.add_field(name="💰 Price",   value=price_clean,     inline=True)
    e.add_field(name="📌 Post in", value=vouch_link,      inline=True)
    e.add_field(name="\u200b",     value="\u200b",        inline=True)
    e.add_field(
        name="👇  Tap to copy (mobile-friendly)",
        value=f"```\n{vouch_plain}\n```",
        inline=False,
    )
    e.set_footer(text=footer(f"Generated for {ctx.author.display_name}"))
    await ctx.send(embed=e)



async def setup(bot: commands.Bot):
    """Load the wallet extension using discord.py's extension contract."""

    await bot.add_cog(
        Wallet(bot)
    )

    # These project helpers are synchronous.
    register_module_commands(
        bot,
        globals(),
    )

    register_module_app_commands(
        bot,
        globals(),
    )

    if not api_health_monitor.is_running():
        api_health_monitor.start()

    print("✅ Wallet module loaded successfully.")
