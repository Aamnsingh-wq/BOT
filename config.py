"""
Central configuration for the Discord bot.

This file should contain configuration/constants only.

Do NOT put:
    - Discord bot instances
    - asyncio event loops
    - database logic
    - Cog logic
    - background tasks
    - Flask startup logic

Secrets should be supplied through environment variables.
"""

from __future__ import annotations

import base64
import os
import tempfile
from pathlib import Path

import discord

TICKET_CATEGORY = int(
    os.getenv(
        "TICKET_CATEGORY",
        "0",
    )
)

TICKET_CATEGORY_ID = TICKET_CATEGORY
# ============================================================================
# ENVIRONMENT HELPERS
# ============================================================================

def _env(name: str, default: str = "") -> str:
    """Read an environment variable safely."""
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip()


def _env_int(name: str, default: int = 0) -> int:
    """Read an integer environment variable safely."""
    raw = _env(name, str(default))

    try:
        return int(raw)
    except (TypeError, ValueError):
        print(
            f"[config] Invalid integer for {name!r}: {raw!r}. "
            f"Using default {default}."
        )
        return default


# ============================================================================
# DISCORD
# ============================================================================

TOKEN = _env("DISCORD_TOKEN") or _env("BOT_TOKEN")

PREFIX = _env("BOT_PREFIX", ",")

# Optional guild ID.
# 0 means no single-guild restriction.
GUILD_ID = _env_int("BOT_GUILD_ID", 0)


# ============================================================================
# CHANNEL IDs
# ============================================================================

TRANSCRIPT_CH_ID = _env_int(
    "TRANSCRIPT_CH_ID",
    1465802103644491907,
)

LOG_CH_ID = _env_int(
    "LOG_CH_ID",
    1488962351964098753,
)

FEEDBACK_CH_ID = _env_int(
    "FEEDBACK_CH_ID",
    1488951988434767925,
)

VOUCH_CH_ID = _env_int(
    "VOUCH_CH_ID",
    1464195077097259009,
)

PROOFS_CH_ID = _env_int(
    "PROOFS_CH_ID",
    1464258526343073945,
)


# ============================================================================
# ROLE IDs
# ============================================================================

STAFF_ROLE_ID = _env_int(
    "STAFF_ROLE_ID",
    1486698029489848422,
)

AUTOBUY_STAFF_ROLE_ID = _env_int(
    "AUTOBUY_STAFF_ROLE_ID",
    1463782237727363257,
)

EXCHANGER_ROLE_ID = _env_int(
    "EXCHANGER_ROLE_ID",
    1515343774111236166,
)

VOUCHER_ROLE_ID = _env_int(
    "VOUCHER_ROLE_ID",
    1509176978719248459,
)


# ============================================================================
# SERVER / CATEGORY CONFIGURATION
# ============================================================================

TICKET_CATEGORY = _env(
    "TICKET_CATEGORY",
    "╰── 「 ✦ ʙᴜʏ ᴛɪᴄᴋᴇᴛs ✦ 」──╮",
)

EXCHANGE_CATEGORY_ID = _env_int(
    "EXCHANGE_CATEGORY_ID",
    1484134493152608266,
)

# AutoBuy can optionally be restricted to one guild.
# 0 = AutoBuy available in every guild where the bot is installed.
AUTOBUY_AUTHORIZED_GUILD_ID = _env_int(
    "AUTOBUY_AUTHORIZED_GUILD_ID",
    0,
)


# ============================================================================
# DATA FILES
# ============================================================================

DATA_FILE = _env("DATA_FILE", "data.json")

GIVEAWAY_FILE = _env(
    "GIVEAWAY_FILE",
    "giveaways.json",
)

STOCK_FILE = _env(
    "STOCK_FILE",
    "stock.json",
)

EXCHANGE_RATES_FILE = _env(
    "EXCHANGE_RATES_FILE",
    "exchange_rates.json",
)

ORDERS_FILE = _env(
    "ORDERS_FILE",
    "orders.json",
)

USER_DATA_FILE = _env(
    "USER_DATA_FILE",
    "user_data.json",
)

# Verification has historically used a separate SQLite database.
VERIFY_DB_PATH = _env(
    "VERIFY_DB_PATH",
    "verify.db",
)


# ============================================================================
# AUTO-ROLE
# ============================================================================

AUTO_ROLE_IDS = [
    1468284537590255870,
    1468289340592619721,
]

# Approximately four months.
AUTO_ROLE_MIN_DAYS = _env_int(
    "AUTO_ROLE_MIN_DAYS",
    4 * 30,
)


# ============================================================================
# COLOUR PALETTE
# ============================================================================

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


# ============================================================================
# TICKET CONFIGURATION
# ============================================================================
TICKET_CATEGORY = int(
    os.getenv(
        "TICKET_CATEGORY",
        "0",
    )
)

TICKET_CATEGORY_ID = TICKET_CATEGORY
TICKET_TYPES = {
    "buy": {
        "label": "🛒  Purchase",
        "desc": "Buy a product from our shop",
        "emoji": "🛒",
    },
    "support": {
        "label": "🛠️  Support",
        "desc": "Get help with an existing order",
        "emoji": "🛠️",
    },
    "report": {
        "label": "🚨  Report",
        "desc": "Report a user or an issue",
        "emoji": "🚨",
    },
    "partner": {
        "label": "🤝  Partnership",
        "desc": "Partnership / collab enquiry",
        "emoji": "🤝",
    },
    "exchange": {
        "label": "💱  Exchange Currency",
        "desc": "Convert / swap currencies",
        "emoji": "💱",
    },
    "idclaim": {
        "label": "🎁  ID Claim Reward",
        "desc": "Claim your ID rewards / prizes",
        "emoji": "🎁",
    },
}


TICKET_WELCOME = {
    "buy": (
        "Tell us **what you'd like to purchase** — "
        "our team will be right with you."
    ),
    "support": (
        "Describe your **issue or order details** "
        "and we'll get it sorted."
    ),
    "report": (
        "Share **what happened** along with any evidence you have."
    ),
    "partner": (
        "Tell us about your **server / community** "
        "and the partnership you have in mind."
    ),
    "exchange": (
        "Tell us the **currency pair you want to exchange** "
        "(e.g. ₹500 → LTC) and we'll quote you a rate instantly."
    ),
    "idclaim": (
        "Share your **ID / proof of eligibility** and the "
        "**reward you're claiming**. Our staff will verify and credit you ASAP."
    ),
}


# ============================================================================
# COMMAND / APPLICATION COMMAND HELPERS
# ============================================================================

P = PREFIX

# These are discord.py application-command decorators.
#
# Keeping them here preserves compatibility with the existing Cogs, which
# currently use @_IA and @_IC.
_IA = discord.app_commands.allowed_installs(
    guilds=True,
    users=True,
)

_IC = discord.app_commands.allowed_contexts(
    guilds=True,
    dms=True,
    private_channels=True,
)


# ============================================================================
# CRYPTO PAYMENT URI SCHEMES
# ============================================================================

CRYPTO_SCHEMES = {
    "ltc": "litecoin:{addr}?amount={amt}",
    "btc": "bitcoin:{addr}?amount={amt}",
    "eth": "ethereum:{addr}?value={amt}",
    "usdt": "ethereum:{addr}?value={amt}",
    "sol": "solana:{addr}?amount={amt}",
}


# ============================================================================
# USDT NETWORK CONFIGURATION
# ============================================================================

USDT_NETWORK_INFO = {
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


# ============================================================================
# WEBHOOK CONFIGURATION
# ============================================================================
WEBHOOK_HOST = os.getenv(
    "WEBHOOK_HOST",
    "0.0.0.0",
)
WEBHOOK_SECRET = _env(
    "WEBHOOK_SECRET",
    "",
)

WEBHOOK_PORT = _env_int(
    "WEBHOOK_PORT",
    5000,
)

# IMPORTANT:
# This is only configuration state.
# It is assigned by the runtime when the Discord bot actually starts.
_bot_loop = None


# ============================================================================
# BANNER
# ============================================================================

def _resolve_banner_gif() -> str | None:
    """
    Resolve the AutoBuy/ticket banner.

    Preferred:
        BANNER_GIF=/absolute/or/relative/path/to/banner.gif

    If no file is configured, return None.

    The previous config embedded a very large base64 GIF directly in this
    module. That made config.py unnecessarily huge and fragile. The actual
    banner should be stored as a normal file or configured through an
    environment variable.
    """

    configured = _env("BANNER_GIF", "")

    if configured:
        path = Path(configured)

        if path.exists() and path.is_file():
            return str(path)

        print(
            f"[config] WARNING: BANNER_GIF points to a missing file: {path}"
        )

    # Optional conventional locations.
    candidates = (
        Path("assets") / "blood_oath.gif",
        Path("assets") / "banner.gif",
        Path("blood_oath.gif"),
        Path("banner.gif"),
    )

    for path in candidates:
        if path.exists() and path.is_file():
            return str(path)

    return None


BANNER_GIF = _resolve_banner_gif()


# ============================================================================
# OPTIONAL LEGACY COMPATIBILITY
# ============================================================================

# The old config generated a temporary GIF file from an embedded base64 blob.
# We intentionally do not recreate that giant blob here.
#
# If a legacy Cog expects BANNER_GIF to be present, it should check:
#
#     if BANNER_GIF:
#         ...
#
# and gracefully skip the attachment if it is None.


# ============================================================================
# VALIDATION
# ============================================================================

def validate_config() -> list[str]:
    """
    Return configuration warnings.

    This does not prevent the bot from starting because some values are
    intentionally optional.
    """

    warnings: list[str] = []

    if not TOKEN:
        warnings.append(
            "DISCORD_TOKEN/BOT_TOKEN is not configured."
        )

    if not PREFIX:
        warnings.append(
            "BOT_PREFIX is empty."
        )

    if WEBHOOK_PORT <= 0 or WEBHOOK_PORT > 65535:
        warnings.append(
            f"WEBHOOK_PORT={WEBHOOK_PORT} is outside the valid range."
        )

    if not WEBHOOK_SECRET:
        warnings.append(
            "WEBHOOK_SECRET is empty. Payment webhook authentication "
            "should not be enabled without a secret."
        )

    if BANNER_GIF is None:
        warnings.append(
            "No BANNER_GIF file was found. Banner attachments will be disabled."
        )

    return warnings


def print_config_warnings() -> None:
    """Print configuration warnings without exposing secrets."""

    for warning in validate_config():
        print(f"[config] WARNING: {warning}")


# ============================================================================
# PUBLIC EXPORTS
# ============================================================================

__all__ = [
    # Discord
    "TOKEN",
    "PREFIX",
    "P",
    "GUILD_ID",

    # Channels
    "TRANSCRIPT_CH_ID",
    "LOG_CH_ID",
    "FEEDBACK_CH_ID",
    "VOUCH_CH_ID",
    "PROOFS_CH_ID",

    # Roles
    "STAFF_ROLE_ID",
    "AUTOBUY_STAFF_ROLE_ID",
    "EXCHANGER_ROLE_ID",
    "VOUCHER_ROLE_ID",

    # Server
    "TICKET_CATEGORY",
    "EXCHANGE_CATEGORY_ID",
    "AUTOBUY_AUTHORIZED_GUILD_ID",

    # Data
    "DATA_FILE",
    "GIVEAWAY_FILE",
    "STOCK_FILE",
    "EXCHANGE_RATES_FILE",
    "ORDERS_FILE",
    "USER_DATA_FILE",
    "VERIFY_DB_PATH",

    # Auto-role
    "AUTO_ROLE_IDS",
    "AUTO_ROLE_MIN_DAYS",

    # Visual
    "C",
    "BANNER_GIF",

    # Tickets
    "TICKET_TYPES",
    "TICKET_WELCOME",

    # Application commands
    "_IA",
    "_IC",

    # Crypto
    "CRYPTO_SCHEMES",
    "USDT_NETWORK_INFO",

    # Webhook
    "WEBHOOK_SECRET",
    "WEBHOOK_PORT",
    "_bot_loop",

    # Validation
    "validate_config",
    "print_config_warnings",
]