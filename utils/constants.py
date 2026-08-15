from __future__ import annotations

import os

PREFIX = os.getenv("BOT_PREFIX", ",")
TOKEN = os.getenv("DISCORD_TOKEN", "")
GUILD_ID = int(os.getenv("BOT_GUILD_ID", "0") or 0)

TRANSCRIPT_CH_ID = int(os.getenv("TRANSCRIPT_CH_ID", "1465802103644491907") or 0)
LOG_CH_ID = int(os.getenv("LOG_CH_ID", "1488962351964098753") or 0)
FEEDBACK_CH_ID = int(os.getenv("FEEDBACK_CH_ID", "1488951988434767925") or 0)
VOUCH_CH_ID = int(os.getenv("VOUCH_CH_ID", "1464195077097259009") or 0)
STAFF_ROLE_ID = int(os.getenv("STAFF_ROLE_ID", "1486698029489848422") or 0)
AUTOBUY_STAFF_ROLE_ID = int(os.getenv("AUTOBUY_STAFF_ROLE_ID", "1463782237727363257") or 0)
EXCHANGER_ROLE_ID = int(os.getenv("EXCHANGER_ROLE_ID", "1515343774111236166") or 0)
PROOFS_CH_ID = int(os.getenv("PROOFS_CH_ID", "1464258526343073945") or 0)
VOUCHER_ROLE_ID = int(os.getenv("VOUCHER_ROLE_ID", "1509176978719248459") or 0)
TICKET_CATEGORY = os.getenv("TICKET_CATEGORY", "╰── 「 ✦ ʙᴜʏ ᴛɪᴄᴋᴇᴛs ✦ 」──╮")

DATA_FILE = os.getenv("DATA_FILE", "data.json")
GIVEAWAY_FILE = os.getenv("GIVEAWAY_FILE", "giveaways.json")
STOCK_FILE = os.getenv("STOCK_FILE", "stock.json")
EXCHANGE_RATES_FILE = os.getenv("EXCHANGE_RATES_FILE", "exchange_rates.json")

DEFAULT_COLOR_SUCCESS = 0x2ECC71
DEFAULT_COLOR_ERROR = 0xE74C3C
DEFAULT_COLOR_INFO = 0x5865F2
DEFAULT_COLOR_WARNING = 0xF1C40F
DEFAULT_COLOR_NEUTRAL = 0x2F3136

STATUS_ICON = {
    "online": "🟢",
    "idle": "🟡",
    "dnd": "🔴",
    "offline": "⚫",
}
