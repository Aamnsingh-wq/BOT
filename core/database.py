import json
import os
import random
import re
import sqlite3
from pathlib import Path

import aiohttp
import discord

from config import DATA_FILE, EXCHANGE_RATES_FILE, GIVEAWAY_FILE, STOCK_FILE

DB_PATH = Path("verify.db")

C = {
    "brand": 0x5865F2,
    "success": 0x57F287,
    "warn": 0xFEE75C,
    "danger": 0xED4245,
    "gold": 0xF1C40F,
    "purple": 0x9B59B6,
    "orange": 0xE67E22,
    "dark": 0x2F3136,
    "teal": 0x1ABC9C,
    "pink": 0xFF73FA,
}

DELIVERY_TYPES = {
    "link": "🔗 Link",
    "password": "🔑 Password",
    "mail": "📧 Mail / Account",
    "code": "🎟️ Code / Key",
    "custom": "📦 Custom",
}


def _load_json(path: str) -> dict:
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
            return payload if isinstance(payload, dict) else {}
    except (OSError, ValueError, json.JSONDecodeError):
        return {}


def _save_json(path: str, payload: dict) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, ensure_ascii=False)
        handle.write("\n")


def load_data() -> dict:
    return _load_json(DATA_FILE)


def save_data(data: dict) -> None:
    _save_json(DATA_FILE, data)


def load_giveaways() -> dict:
    return _load_json(GIVEAWAY_FILE)


def save_giveaways(data: dict) -> None:
    _save_json(GIVEAWAY_FILE, data)


def load_stock() -> dict:
    return _load_json(STOCK_FILE)


def save_stock(data: dict) -> None:
    _save_json(STOCK_FILE, data)


def load_exchange_rates() -> dict:
    return _load_json(EXCHANGE_RATES_FILE)


def save_exchange_rates(data: dict) -> None:
    _save_json(EXCHANGE_RATES_FILE, data)


ORDERS_FILE = "orders.json"
USER_DATA_FILE = "user_data.json"


def load_orders() -> dict:
    return _load_json(ORDERS_FILE)


def save_orders(data: dict) -> None:
    _save_json(ORDERS_FILE, data)


def load_user_data() -> dict:
    return _load_json(USER_DATA_FILE)


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  WALLET ADDRESSES
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

# ── sp (owner) ────────────────────────────────────────────────────────────
SP_LTC  = "LW4VRWVkK95NWhaGNmDPcv35NWNMfG9u8G"
SP_BTC  = "bc1q9nvlzv887fd2undwy52vcvmyj05d7e8dde0lj8"
SP_USDT = "0x11702E198ef9554299dA23a0B6703198a4d7f62c"
SP_SOL  = "EVfks1cD8HsnJiTpL3wQrrysr4jmnNpSTxrzhqbk1vi"

# ── ishu (partner) ────────────────────────────────────────────────────────
ISHU_LTC  = "LVhKLJHZriJqt3U6NpvWY15X2daGe9EDpR"
ISHU_BTC  = "bc1qh2vqcjrzfu03vhkpy5r60aaptzl5f2tu87zmyz"
ISHU_USDT = "0xe07abA9cE978E8237dAA082fF6B7CA20f0f13417"
ISHU_SOL  = "2y1GVFwPGWafikG29zHkLH3Pbpd9Quy55QsyuXyacFFu"

# backward-compat aliases (used by DM slash commands)
OWNER_LTC  = SP_LTC
OWNER_BTC  = SP_BTC
OWNER_USDT = SP_USDT
OWNER_SOL  = SP_SOL

WALLETS = {
    "sp":   {"LTC": SP_LTC,   "BTC": SP_BTC,   "USDT": SP_USDT,   "SOL": SP_SOL},
    "ishu": {"LTC": ISHU_LTC, "BTC": ISHU_BTC, "USDT": ISHU_USDT, "SOL": ISHU_SOL},
}

CURRENCY_INFO = {
    "LTC":  {"name": "Litecoin",   "emoji": "🪙",  "address": SP_LTC,  "color": 0xB8B8B8},
    "BTC":  {"name": "Bitcoin",    "emoji": "₿",   "address": SP_BTC,  "color": 0xF7931A},
    "USDT": {"name": "Tether USD", "emoji": "💵",  "address": SP_USDT, "color": 0x26A17B},
    "SOL":  {"name": "Solana",     "emoji": "◎",   "address": SP_SOL,  "color": 0x9945FF},
}

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  SHARED STATE (used across multiple cogs)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

# Shared vouch tracking dictionary (used by autobuy, tickets, vouch cogs)
_pending_vouches: dict[int, dict] = {}

# Shared transaction hashes set (used by autobuy payment_watcher)
_seen_tx: set[str] = set()

# Shared shop view registration flag
_AUTOBUY_SHOP_VIEW_REGISTERED = False


def save_user_data(data: dict) -> None:
    _save_json(USER_DATA_FILE, data)


def _autobuy_float(value, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if number >= 0 else default


def _autobuy_text(value, default: str = "—", limit: int = 1024) -> str:
    text = str(value).strip() if value is not None else ""
    if not text:
        text = default
    if len(text) > limit:
        text = text[: max(1, limit - 1)].rstrip() + "…"
    return text


def _normalise_autobuy_product(pid: str, product: object) -> dict:
    raw = dict(product) if isinstance(product, dict) else {}
    raw["name"] = str(raw.get("name") or pid).strip() or str(pid)
    raw["description"] = str(raw.get("description") or "").strip()
    raw["category"] = _autobuy_text(raw.get("category"))
    raw["delivery_type"] = str(raw.get("delivery_type") or "custom").strip().lower()
    if raw["delivery_type"] not in DELIVERY_TYPES:
        raw["delivery_type"] = "custom"
    raw["price"] = _autobuy_float(raw.get("price"))

    price_inr = raw.get("price_inr")
    raw["price_inr"] = _autobuy_float(price_inr) if price_inr not in (None, "") else None

    stock = raw.get("stock", [])
    if isinstance(stock, str):
        stock = [line.strip() for line in stock.splitlines() if line.strip()]
    elif isinstance(stock, (list, tuple)):
        stock = [str(key).strip() for key in stock if str(key).strip()]
    else:
        stock = []
    raw["stock"] = stock
    raw["sold"] = max(0, int(_autobuy_float(raw.get("sold"))))
    raw["hidden"] = bool(raw.get("hidden", False))
    return raw


def _autobuy_products() -> list[tuple[str, dict]]:
    try:
        stock = load_stock()
    except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
        print(f"⚠️  AutoBuy stock could not be read: {exc!r}")
        return []

    if not isinstance(stock, dict):
        print("⚠️  AutoBuy stock file is not a JSON object; showing an empty shop.")
        return []

    products = []
    for raw_pid, raw_product in stock.items():
        pid = str(raw_pid).strip()
        if not pid:
            continue
        product = _normalise_autobuy_product(pid, raw_product)
        if not product.get("hidden"):
            products.append((pid, product))
    return products


def _get_autobuy_seller_id(guild_id: int) -> int | None:
    try:
        settings = load_data().get("autobuy_settings", {}).get("guilds", {})
        seller_id = settings.get(str(guild_id), {}).get("seller_id")
        return int(seller_id) if seller_id else None
    except (TypeError, ValueError, AttributeError):
        return None


def _autobuy_vouch_format(guild: discord.Guild, product_name: str, quantity: int, total_price: float) -> tuple[str, int | None]:
    seller_id = _get_autobuy_seller_id(guild.id)
    seller_mention = f"<@{seller_id}>" if seller_id else "@seller"
    amount = f"x{quantity}" if quantity > 1 else "1"
    price = f"${total_price:.2f} USD"
    vouch_text = (
        f"+rep {seller_mention} LEGIT BOUGHT **{product_name}** {amount} "
        f"IN **{price}** [LEGIT AND INSTANT] || TYSM"
    )
    return vouch_text, seller_id


def _autobuy_seller_setup_note(seller_id: int | None) -> str:
    if seller_id:
        return ""
    return "\n\n⚠️ AutoBuy seller is not configured yet. An administrator should run `,slr @seller`."


def gen_pid() -> str:
    return "".join(random.choices(string.ascii_uppercase + string.digits, k=6))


def _accounts(pay: dict, key: str) -> list:
    accs = pay.get(f"{key}_accounts")
    if accs:
        return accs
    single = pay.get(key)
    return [{"name": "main", "value": single}] if single else []


def _find_account(pay: dict, key: str, name: str = None) -> dict:
    accs = _accounts(pay, key)
    if not accs:
        return None
    if not name:
        return accs[0]
    name_l = name.lower()
    for account in accs:
        if account.get("name", "").lower() == name_l:
            return account
    return None


def _set_account(pay: dict, key: str, name: str, value: str) -> None:
    accs = _accounts(pay, key)
    name_l = name.lower()
    found = False
    for account in accs:
        if account.get("name", "").lower() == name_l:
            account["value"] = value
            found = True
            break
    if not found:
        accs.append({"name": name, "value": value})
    pay[f"{key}_accounts"] = accs
    pay[key] = accs[0]["value"]


def _remove_account(pay: dict, key: str, name: str) -> bool:
    accs = _accounts(pay, key)
    name_l = name.lower()
    new = [account for account in accs if account.get("name", "").lower() != name_l]
    if len(new) == len(accs):
        return False
    pay[f"{key}_accounts"] = new
    pay[key] = new[0]["value"] if new else None
    return True


async def _ltc_usd_price() -> float:
    headers = {"User-Agent": "Mozilla/5.0 BloodOathBot/1.0", "Accept": "application/json"}
    try:
        url = "https://api.coingecko.com/api/v3/simple/price?ids=litecoin&vs_currencies=usd"
        async with aiohttp.ClientSession(headers=headers) as session:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as response:
                if response.status == 200:
                    data = await response.json()
                    price = data.get("litecoin", {}).get("usd")
                    if price:
                        return float(price)
    except Exception:
        pass

    try:
        url = "https://api.coincap.io/v2/assets/litecoin"
        async with aiohttp.ClientSession(headers=headers) as session:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as response:
                if response.status == 200:
                    data = await response.json()
                    price = (data.get("data") or {}).get("priceUsd")
                    if price:
                        return float(price)
    except Exception:
        pass
    return 0.0


_TYPED_CUSTOM_EMOJI_RE = re.compile(r"(?<![<\w]):(?P<name>[A-Za-z0-9_~]{2,32}):(?![\w>])")


def _resolve_custom_emojis(message: str) -> str:
    if not message or not getattr(discord.Client, "emojis", None):
        return message
    emoji_by_name: dict[str, str] = {}
    for emoji in discord.utils.get_discord_emojis():
        if emoji.name and getattr(emoji, "id", None):
            emoji_by_name.setdefault(emoji.name.casefold(), str(emoji))
    if not emoji_by_name:
        return message
    return _TYPED_CUSTOM_EMOJI_RE.sub(
        lambda match: emoji_by_name.get(match.group("name").casefold(), match.group(0)),
        message,
    )


def initialize_sqlite() -> sqlite3.Connection:
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    schema_path = Path(__file__).resolve().parent.parent / "database" / "schema.sql"
    if schema_path.exists():
        with open(schema_path, "r", encoding="utf-8") as handle:
            connection.executescript(handle.read())
    connection.commit()
    return connection


def get_connection() -> sqlite3.Connection:
    return initialize_sqlite()


ORDER_FILE = "orders.json"
