"""
Core persistence and shared data helpers.

This module is responsible for:
    - JSON data files
    - orders
    - giveaways
    - stock
    - exchange rates
    - user wallet data
    - wallet/account helpers
    - AutoBuy product helpers
    - shared AutoBuy/vouch state
    - verification SQLite connection helpers

It must NOT:
    - create the Discord bot
    - load Cogs
    - start background tasks
    - start Flask/webhook servers
    - register Discord commands
"""

from __future__ import annotations

import json
import os
import random
import re
import sqlite3
import string
from pathlib import Path
from typing import Any

import aiohttp
import discord

from config import (
    C,
    DATA_FILE,
    EXCHANGE_RATES_FILE,
    GIVEAWAY_FILE,
    STOCK_FILE,
    USER_DATA_FILE,
    VERIFY_DB_PATH,
)


# ============================================================================
# CONSTANTS
# ============================================================================

DELIVERY_TYPES = {
    "link": "🔗 Link",
    "password": "🔑 Password",
    "mail": "📧 Mail / Account",
    "code": "🎟️ Code / Key",
    "custom": "📦 Custom",
}


# ============================================================================
# JSON STORAGE
# ============================================================================

def _load_json(path: str | os.PathLike[str]) -> dict:
    """
    Safely load a JSON object.

    Missing, invalid, corrupted, or non-object JSON files return {} instead
    of crashing the bot during startup.
    """

    path = Path(path)

    if not path.exists():
        return {}

    try:
        with path.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)

        if isinstance(payload, dict):
            return payload

        print(f"[database] WARNING: {path} does not contain a JSON object.")
        return {}

    except json.JSONDecodeError as exc:
        print(f"[database] WARNING: invalid JSON in {path}: {exc}")
        return {}

    except OSError as exc:
        print(f"[database] WARNING: could not read {path}: {exc}")
        return {}

    except Exception as exc:
        print(f"[database] WARNING: unexpected read error for {path}: {exc!r}")
        return {}


def _save_json(
    path: str | os.PathLike[str],
    payload: dict,
) -> None:
    """
    Atomically-ish save a JSON object.

    A temporary file is written first and then replaced where possible.
    This reduces the chance of leaving a half-written JSON file after a
    process interruption.
    """

    path = Path(path)

    path.parent.mkdir(parents=True, exist_ok=True)

    if not isinstance(payload, dict):
        raise TypeError(
            f"JSON storage expects a dict, got {type(payload).__name__}"
        )

    temp_path = path.with_suffix(path.suffix + ".tmp")

    try:
        with temp_path.open("w", encoding="utf-8") as handle:
            json.dump(
                payload,
                handle,
                indent=2,
                ensure_ascii=False,
            )
            handle.write("\n")

        temp_path.replace(path)

    except Exception:
        try:
            if temp_path.exists():
                temp_path.unlink()
        except OSError:
            pass
        raise


# ============================================================================
# MAIN BOT DATA
# ============================================================================

def load_data() -> dict:
    return _load_json(DATA_FILE)


def save_data(data: dict) -> None:
    _save_json(DATA_FILE, data)


# ============================================================================
# GIVEAWAYS
# ============================================================================

def load_giveaways() -> dict:
    return _load_json(GIVEAWAY_FILE)


def save_giveaways(data: dict) -> None:
    _save_json(GIVEAWAY_FILE, data)


# ============================================================================
# STOCK
# ============================================================================

def load_stock() -> dict:
    return _load_json(STOCK_FILE)


def save_stock(data: dict) -> None:
    _save_json(STOCK_FILE, data)


# ============================================================================
# EXCHANGE RATES
# ============================================================================

def load_exchange_rates() -> dict:
    return _load_json(EXCHANGE_RATES_FILE)


def save_exchange_rates(data: dict) -> None:
    _save_json(EXCHANGE_RATES_FILE, data)


# ============================================================================
# ORDERS
# ============================================================================

ORDERS_FILE = "orders.json"


def load_orders() -> dict:
    return _load_json(ORDERS_FILE)


def save_orders(data: dict) -> None:
    _save_json(ORDERS_FILE, data)


# ============================================================================
# USER DATA
# ============================================================================

def load_user_data() -> dict:
    return _load_json(USER_DATA_FILE)


def save_user_data(data: dict) -> None:
    _save_json(USER_DATA_FILE, data)


# ============================================================================
# SHOP / OWNER WALLET ADDRESSES
# ============================================================================

# SP wallet
SP_LTC = "LW4VRWVkK95NWhaGNmDPcv35NWNMfG9u8G"
SP_BTC = "bc1q9nvlzv887fd2undwy52vcvmyj05d7e8dde0lj8"
SP_USDT = "0x11702E198ef9554299dA23a0B6703198a4d7f62c"
SP_SOL = "EVfks1cD8HsnJiTpL3wQrrysr4jmnNpSTxrzhqbk1vi"

# ISHU wallet
ISHU_LTC = "LVhKLJHZriJqt3U6NpvWY15X2daGe9EDpR"
ISHU_BTC = "bc1qh2vqcjrzfu03vhkpy5r60aaptzl5f2tu87zmyz"
ISHU_USDT = "0xe07abA9cE978E8237dAA082fF6B7CA20f0f13417"
ISHU_SOL = "2y1GVFwPGWafikG29zHkLH3Pbpd9Quy55QsyuXyacFFu"

# Backward-compatible aliases
OWNER_LTC = SP_LTC
OWNER_BTC = SP_BTC
OWNER_USDT = SP_USDT
OWNER_SOL = SP_SOL


WALLETS = {
    "sp": {
        "LTC": SP_LTC,
        "BTC": SP_BTC,
        "USDT": SP_USDT,
        "SOL": SP_SOL,
    },
    "ishu": {
        "LTC": ISHU_LTC,
        "BTC": ISHU_BTC,
        "USDT": ISHU_USDT,
        "SOL": ISHU_SOL,
    },
}


CURRENCY_INFO = {
    "LTC": {
        "name": "Litecoin",
        "emoji": "🪙",
        "address": SP_LTC,
        "color": 0xB8B8B8,
    },
    "BTC": {
        "name": "Bitcoin",
        "emoji": "₿",
        "address": SP_BTC,
        "color": 0xF7931A,
    },
    "USDT": {
        "name": "Tether USD",
        "emoji": "💵",
        "address": SP_USDT,
        "color": 0x26A17B,
    },
    "SOL": {
        "name": "Solana",
        "emoji": "◎",
        "address": SP_SOL,
        "color": 0x9945FF,
    },
}


# ============================================================================
# SHARED RUNTIME STATE
# ============================================================================

# Used by vouch / AutoBuy / ticket systems.
_pending_vouches: dict[int, dict[str, Any]] = {}

# Used by AutoBuy payment detection.
_seen_tx: set[str] = set()

# Used to prevent repeated AutoBuy shop view registration.
_AUTOBUY_SHOP_VIEW_REGISTERED = False


# ============================================================================
# AUTOBUY DATA HELPERS
# ============================================================================

def _autobuy_float(
    value: Any,
    default: float = 0.0,
) -> float:
    """
    Convert a value into a non-negative float.
    """

    try:
        number = float(value)
    except (TypeError, ValueError):
        return default

    if number < 0:
        return default

    return number


def _autobuy_text(
    value: Any,
    default: str = "—",
    limit: int = 1024,
) -> str:
    """
    Convert a value into safe Discord text with a maximum length.
    """

    text = str(value).strip() if value is not None else ""

    if not text:
        text = default

    if len(text) > limit:
        text = text[: max(1, limit - 1)].rstrip() + "…"

    return text


def _normalise_autobuy_product(
    pid: str,
    product: object,
) -> dict:
    """
    Convert old/partial stock records into one predictable structure.

    This function does not write anything back to stock.json.
    """

    raw = dict(product) if isinstance(product, dict) else {}

    pid = str(pid).strip()

    raw["name"] = (
        str(raw.get("name") or pid).strip()
        or pid
    )

    raw["description"] = str(
        raw.get("description") or ""
    ).strip()

    raw["category"] = _autobuy_text(
        raw.get("category"),
    )

    raw["delivery_type"] = str(
        raw.get("delivery_type") or "custom"
    ).strip().lower()

    if raw["delivery_type"] not in DELIVERY_TYPES:
        raw["delivery_type"] = "custom"

    raw["price"] = _autobuy_float(
        raw.get("price"),
    )

    price_inr = raw.get("price_inr")

    if price_inr in (None, ""):
        raw["price_inr"] = None
    else:
        raw["price_inr"] = _autobuy_float(
            price_inr,
        )

    stock = raw.get("stock", [])

    if isinstance(stock, str):
        stock = [
            line.strip()
            for line in stock.splitlines()
            if line.strip()
        ]

    elif isinstance(stock, (list, tuple)):
        stock = [
            str(item).strip()
            for item in stock
            if str(item).strip()
        ]

    else:
        stock = []

    raw["stock"] = stock

    raw["sold"] = max(
        0,
        int(
            _autobuy_float(
                raw.get("sold"),
            )
        ),
    )

    raw["hidden"] = bool(
        raw.get("hidden", False)
    )

    return raw


def _autobuy_products() -> list[tuple[str, dict]]:
    """
    Return visible AutoBuy products.

    Returns:
        [(product_id, product_dict), ...]
    """

    try:
        stock = load_stock()
    except Exception as exc:
        print(
            f"[database] AutoBuy stock could not be read: {exc!r}"
        )
        return []

    if not isinstance(stock, dict):
        print(
            "[database] WARNING: stock.json is not a JSON object."
        )
        return []

    products: list[tuple[str, dict]] = []

    for raw_pid, raw_product in stock.items():

        pid = str(raw_pid).strip()

        if not pid:
            continue

        product = _normalise_autobuy_product(
            pid,
            raw_product,
        )

        if product.get("hidden"):
            continue

        products.append(
            (pid, product)
        )

    return products


def _get_autobuy_seller_id(
    guild_id: int,
) -> int | None:
    """
    Return the configured AutoBuy seller for a guild.
    """

    try:
        data = load_data()

        settings = (
            data
            .get("autobuy_settings", {})
            .get("guilds", {})
        )

        record = settings.get(
            str(guild_id),
            {},
        )

        seller_id = record.get("seller_id")

        return int(seller_id) if seller_id else None

    except (
        TypeError,
        ValueError,
        AttributeError,
    ):
        return None


def _autobuy_vouch_format(
    guild: discord.Guild,
    product_name: str,
    quantity: int,
    total_price: float,
) -> tuple[str, int | None]:
    """
    Generate the standard AutoBuy vouch text.
    """

    seller_id = _get_autobuy_seller_id(
        guild.id
    )

    seller_mention = (
        f"<@{seller_id}>"
        if seller_id
        else "@seller"
    )

    amount = (
        f"x{quantity}"
        if quantity > 1
        else "1"
    )

    price = f"${total_price:.2f} USD"

    vouch_text = (
        f"+rep {seller_mention} LEGIT BOUGHT "
        f"**{product_name}** {amount} "
        f"IN **{price}** "
        f"[LEGIT AND INSTANT] || TYSM"
    )

    return vouch_text, seller_id


def _autobuy_seller_setup_note(
    seller_id: int | None,
) -> str:
    if seller_id:
        return ""

    return (
        "\n\n⚠️ AutoBuy seller is not configured yet. "
        "An administrator should run `,slr @seller`."
    )


# ============================================================================
# PRODUCT ID
# ============================================================================

def gen_pid() -> str:
    """
    Generate a six-character product ID.

    Fixed from the old version:
    string is explicitly imported instead of being referenced undefined.
    """

    return "".join(
        random.choices(
            string.ascii_uppercase + string.digits,
            k=6,
        )
    )


# ============================================================================
# PAYMENT ACCOUNT HELPERS
# ============================================================================

def _accounts(
    pay: dict,
    key: str,
) -> list[dict]:
    """
    Return the account list for a payment method.

    Supports both:
        btc_accounts = [{"name": "...", "value": "..."}]

    and legacy:
        btc = "address"
    """

    if not isinstance(pay, dict):
        return []

    accounts = pay.get(
        f"{key}_accounts"
    )

    if isinstance(accounts, list):
        cleaned = []

        for account in accounts:
            if not isinstance(account, dict):
                continue

            name = str(
                account.get("name") or "main"
            ).strip()

            value = str(
                account.get("value") or ""
            ).strip()

            if value:
                cleaned.append(
                    {
                        "name": name,
                        "value": value,
                    }
                )

        if cleaned:
            return cleaned

    single = pay.get(key)

    if single:
        return [
            {
                "name": "main",
                "value": str(single),
            }
        ]

    return []


def _find_account(
    pay: dict,
    key: str,
    name: str | None = None,
) -> dict | None:
    """
    Find a named payment account.
    """

    accounts = _accounts(
        pay,
        key,
    )

    if not accounts:
        return None

    if not name:
        return accounts[0]

    name_lower = str(name).strip().lower()

    for account in accounts:

        account_name = str(
            account.get("name", "")
        ).strip().lower()

        if account_name == name_lower:
            return account

    return None


def _set_account(
    pay: dict,
    key: str,
    name: str,
    value: str,
) -> None:
    """
    Add or update a named payment account.
    """

    if not isinstance(pay, dict):
        raise TypeError("pay must be a dictionary")

    name = str(name).strip()

    if not name:
        name = "main"

    value = str(value).strip()

    if not value:
        raise ValueError(
            "Payment account value cannot be empty."
        )

    accounts = _accounts(
        pay,
        key,
    )

    name_lower = name.lower()

    for account in accounts:

        if (
            str(account.get("name", ""))
            .strip()
            .lower()
            == name_lower
        ):
            account["value"] = value
            break

    else:
        accounts.append(
            {
                "name": name,
                "value": value,
            }
        )

    pay[f"{key}_accounts"] = accounts

    if accounts:
        pay[key] = accounts[0]["value"]


def _remove_account(
    pay: dict,
    key: str,
    name: str,
) -> bool:
    """
    Remove a named payment account.

    Returns:
        True  -> removed
        False -> account wasn't found
    """

    if not isinstance(pay, dict):
        return False

    accounts = _accounts(
        pay,
        key,
    )

    name_lower = str(
        name
    ).strip().lower()

    new_accounts = [
        account
        for account in accounts
        if str(
            account.get("name", "")
        ).strip().lower()
        != name_lower
    ]

    if len(new_accounts) == len(accounts):
        return False

    pay[f"{key}_accounts"] = new_accounts

    if new_accounts:
        pay[key] = new_accounts[0]["value"]
    else:
        pay[key] = None

    return True


# ============================================================================
# LTC PRICE
# ============================================================================

async def _ltc_usd_price() -> float:
    """
    Get the current LTC/USD price.

    CoinGecko is attempted first.
    CoinCap is used as a fallback.

    Returns:
        float price in USD
        0.0 when unavailable
    """

    headers = {
        "User-Agent": "BloodOathBot/1.0",
        "Accept": "application/json",
    }

    # ------------------------------------------------------------------
    # CoinGecko
    # ------------------------------------------------------------------

    try:
        url = (
            "https://api.coingecko.com/api/v3/simple/price"
            "?ids=litecoin&vs_currencies=usd"
        )

        async with aiohttp.ClientSession(
            headers=headers
        ) as session:

            async with session.get(
                url,
                timeout=aiohttp.ClientTimeout(total=10),
            ) as response:

                if response.status == 200:

                    data = await response.json()

                    price = (
                        data
                        .get("litecoin", {})
                        .get("usd")
                    )

                    if price:
                        return float(price)

    except Exception as exc:
        print(
            f"[database] CoinGecko LTC price failed: {exc!r}"
        )

    # ------------------------------------------------------------------
    # CoinCap fallback
    # ------------------------------------------------------------------

    try:
        url = (
            "https://api.coincap.io/v2/assets/litecoin"
        )

        async with aiohttp.ClientSession(
            headers=headers
        ) as session:

            async with session.get(
                url,
                timeout=aiohttp.ClientTimeout(total=10),
            ) as response:

                if response.status == 200:

                    data = await response.json()

                    price = (
                        data
                        .get("data", {})
                        .get("priceUsd")
                    )

                    if price:
                        return float(price)

    except Exception as exc:
        print(
            f"[database] CoinCap LTC price failed: {exc!r}"
        )

    return 0.0


# ============================================================================
# CUSTOM EMOJI RESOLUTION
# ============================================================================

_TYPED_CUSTOM_EMOJI_RE = re.compile(
    r"(?<![<\w]):(?P<name>[A-Za-z0-9_~]{2,32}):(?![\w>])"
)


def _resolve_custom_emojis(
    message: str,
    emojis: Any = None,
) -> str:
    """
    Replace :emoji_name: tokens with Discord custom emoji strings.

    The previous implementation attempted to call the nonexistent
    discord.utils.get_discord_emojis().

    This implementation accepts an optional iterable of Emoji objects.

    Example:
        _resolve_custom_emojis(text, bot.emojis)

    If no emoji collection is supplied, the message is returned unchanged.
    """

    if not message:
        return message

    if emojis is None:
        return message

    try:
        emoji_by_name: dict[str, str] = {}

        for emoji in emojis:

            name = getattr(
                emoji,
                "name",
                None,
            )

            emoji_id = getattr(
                emoji,
                "id",
                None,
            )

            if name and emoji_id:
                emoji_by_name.setdefault(
                    name.casefold(),
                    str(emoji),
                )

        if not emoji_by_name:
            return message

        return _TYPED_CUSTOM_EMOJI_RE.sub(
            lambda match: emoji_by_name.get(
                match.group("name").casefold(),
                match.group(0),
            ),
            message,
        )

    except Exception:
        return message


# ============================================================================
# SQLITE
# ============================================================================

DB_PATH = Path(
    VERIFY_DB_PATH
)


def initialize_sqlite() -> sqlite3.Connection:
    """
    Open/create the SQLite database.

    If database/schema.sql exists, execute it.
    """

    DB_PATH.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    connection = sqlite3.connect(
        DB_PATH,
        check_same_thread=False,
    )

    connection.row_factory = sqlite3.Row

    connection.execute(
        "PRAGMA journal_mode=WAL"
    )

    connection.execute(
        "PRAGMA foreign_keys=ON"
    )

    connection.execute(
        "PRAGMA busy_timeout=5000"
    )

    schema_path = (
        Path(__file__).resolve().parent.parent
        / "database"
        / "schema.sql"
    )

    if schema_path.exists():

        try:
            with schema_path.open(
                "r",
                encoding="utf-8",
            ) as handle:

                connection.executescript(
                    handle.read()
                )

        except Exception as exc:
            connection.close()

            raise RuntimeError(
                f"Failed to initialize SQLite schema: {exc}"
            ) from exc

    connection.commit()

    return connection


def get_connection() -> sqlite3.Connection:
    """
    Backward-compatible alias for SQLite access.
    """

    return initialize_sqlite()


# ============================================================================
# LEGACY ORDER FILE ALIAS
# ============================================================================

ORDER_FILE = ORDERS_FILE


# ============================================================================
# PUBLIC EXPORTS
# ============================================================================

__all__ = [
    # Constants
    "C",
    "DELIVERY_TYPES",

    # JSON
    "_load_json",
    "_save_json",
    "load_data",
    "save_data",
    "load_giveaways",
    "save_giveaways",
    "load_stock",
    "save_stock",
    "load_exchange_rates",
    "save_exchange_rates",
    "load_orders",
    "save_orders",
    "load_user_data",
    "save_user_data",

    # Wallets
    "SP_LTC",
    "SP_BTC",
    "SP_USDT",
    "SP_SOL",
    "ISHU_LTC",
    "ISHU_BTC",
    "ISHU_USDT",
    "ISHU_SOL",
    "OWNER_LTC",
    "OWNER_BTC",
    "OWNER_USDT",
    "OWNER_SOL",
    "WALLETS",
    "CURRENCY_INFO",

    # Shared state
    "_pending_vouches",
    "_seen_tx",
    "_AUTOBUY_SHOP_VIEW_REGISTERED",

    # AutoBuy
    "_autobuy_float",
    "_autobuy_text",
    "_normalise_autobuy_product",
    "_autobuy_products",
    "_get_autobuy_seller_id",
    "_autobuy_vouch_format",
    "_autobuy_seller_setup_note",
    "gen_pid",

    # Payment accounts
    "_accounts",
    "_find_account",
    "_set_account",
    "_remove_account",

    # Prices
    "_ltc_usd_price",

    # Emoji
    "_resolve_custom_emojis",

    # SQLite
    "DB_PATH",
    "initialize_sqlite",
    "get_connection",
    "ORDER_FILE",
]