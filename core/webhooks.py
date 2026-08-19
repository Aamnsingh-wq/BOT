"""
HTTP webhook bridge for payment notifications.

Responsibilities:
    - Run the Flask HTTP server in a daemon thread.
    - Authenticate incoming payment webhooks.
    - Validate webhook payloads.
    - Find matching pending orders.
    - Safely hand matching orders to the AutoBuy Cog.
    - Provide a /health endpoint.

IMPORTANT:
    Flask runs in its own thread.
    Discord runs on its own asyncio event loop.

    Never create a second Discord asyncio loop here.

    The Discord loop is supplied by the bot runtime through:
        set_bot_loop(loop)

AutoBuy delivery remains owned by cogs/autobuy.py.
"""

from __future__ import annotations
import discord 
import asyncio
import hmac
import logging
import threading
import time
from typing import Any

from config import (
    LOG_CH_ID,
    WEBHOOK_HOST,
    WEBHOOK_PORT,
    WEBHOOK_SECRET,
)

from core.database import (
    load_orders,
    save_orders,
)


# ============================================================================
# OPTIONAL FLASK IMPORT
# ============================================================================

try:
    from flask import (
        Flask,
        jsonify,
        request,
    )

    _FLASK_AVAILABLE = True

except ImportError:
    Flask = None
    jsonify = None
    request = None

    _FLASK_AVAILABLE = False


# ============================================================================
# RUNTIME STATE
# ============================================================================

# This MUST be the same asyncio event loop Discord is using.
_bot_loop: asyncio.AbstractEventLoop | None = None

# Prevent duplicate webhook-server startup.
_webhook_thread: threading.Thread | None = None

# Protect the webhook startup state.
_webhook_lock = threading.Lock()

# Transaction hashes processed by the webhook server.
#
# This is only an in-memory fast guard.
# Orders are also checked on disk so a process restart doesn't automatically
# allow the same transaction to be delivered twice.
_seen_tx: set[str] = set()

# Prevent two simultaneous webhook requests from claiming the same order.
_order_claim_lock = threading.Lock()

# Track timestamps for old in-memory transaction entries.
_seen_tx_times: dict[str, float] = {}

# Keep the in-memory cache bounded.
_SEEN_TX_TTL = 24 * 60 * 60


# ============================================================================
# LOGGING
# ============================================================================

_logger = logging.getLogger("blood_oath.webhooks")


def _log(message: str, *args: Any) -> None:
    """
    Small logging wrapper.
    """

    try:
        _logger.info(message, *args)
    except Exception:
        print(
            "[webhook] "
            + (
                message % args
                if args
                else message
            )
        )


def _log_error(message: str, *args: Any) -> None:
    try:
        _logger.error(message, *args)
    except Exception:
        print(
            "[webhook] ERROR: "
            + (
                message % args
                if args
                else message
            )
        )


# ============================================================================
# EVENT LOOP BRIDGE
# ============================================================================

def set_bot_loop(
    loop: asyncio.AbstractEventLoop | None,
) -> None:
    """
    Register the asyncio loop used by Discord.

    This MUST be called from the Discord event loop, normally from
    setup_hook() or the main async startup function.
    """

    global _bot_loop

    if loop is None:
        _bot_loop = None
        _log(
            "Discord event loop cleared."
        )
        return

    if loop.is_closed():
        raise RuntimeError(
            "Cannot register a closed Discord event loop."
        )

    _bot_loop = loop

    _log(
        "Discord event loop registered for webhook bridge."
    )


def get_bot_loop() -> asyncio.AbstractEventLoop | None:
    """
    Return the currently registered Discord asyncio loop.
    """

    return _bot_loop


def bot_loop_ready() -> bool:
    """
    Return True when the webhook bridge can submit Discord coroutines.
    """

    loop = _bot_loop

    return bool(
        loop is not None
        and not loop.is_closed()
        and loop.is_running()
    )


# ============================================================================
# TRANSACTION CACHE
# ============================================================================

def _cleanup_seen_transactions() -> None:
    """
    Remove old in-memory transaction hashes.
    """

    now = time.monotonic()

    expired = [
        tx_hash
        for tx_hash, created_at
        in _seen_tx_times.items()
        if now - created_at > _SEEN_TX_TTL
    ]

    for tx_hash in expired:

        _seen_tx.discard(
            tx_hash
        )

        _seen_tx_times.pop(
            tx_hash,
            None,
        )


def _tx_seen(tx_hash: str) -> bool:
    _cleanup_seen_transactions()

    return tx_hash in _seen_tx


def _mark_tx_seen(
    tx_hash: str,
) -> None:

    _cleanup_seen_transactions()

    _seen_tx.add(
        tx_hash
    )

    _seen_tx_times[
        tx_hash
    ] = time.monotonic()


# ============================================================================
# WEBHOOK AUTHENTICATION
# ============================================================================

def _constant_time_secret_match(
    provided: str,
) -> bool:
    """
    Compare webhook secrets using constant-time comparison.

    If WEBHOOK_SECRET is empty, webhooks are disabled rather than accepting
    unauthenticated requests.
    """

    configured = str(
        WEBHOOK_SECRET or ""
    ).strip()

    provided = str(
        provided or ""
    ).strip()

    if not configured:
        return False

    if not provided:
        return False

    return hmac.compare_digest(
        provided,
        configured,
    )


def _get_request_secret(
    body: dict[str, Any],
) -> str:
    """
    Accept the secret from the preferred HTTP header or the JSON body.

    Header:
        X-Webhook-Secret

    Body:
        secret
    """

    if request is None:
        return ""

    header_secret = (
        request.headers.get(
            "X-Webhook-Secret",
            "",
        )
        or request.headers.get(
            "X-Webhook-Token",
            "",
        )
    )

    if header_secret:
        return str(
            header_secret
        ).strip()

    return str(
        body.get("secret") or ""
    ).strip()


# ============================================================================
# PAYLOAD VALIDATION
# ============================================================================

_SUPPORTED_COINS = {
    "LTC",
    "SOL",
    "BTC",
    "USDT",
}


def _parse_payload(
    body: Any,
) -> tuple[dict[str, Any] | None, str | None]:
    """
    Validate and normalize a webhook payload.

    Expected payload:

        {
            "tx_hash": "...",
            "amount": 0.123,
            "coin": "LTC",
            "address": "..."
        }
    """

    if not isinstance(
        body,
        dict,
    ):
        return None, (
            "Request body must be a JSON object."
        )

    tx_hash = str(
        body.get("tx_hash")
        or body.get("tx")
        or body.get("transaction_hash")
        or ""
    ).strip()

    address = str(
        body.get("address")
        or body.get("wallet")
        or ""
    ).strip()

    coin = str(
        body.get("coin")
        or body.get("currency")
        or ""
    ).strip().upper()

    raw_amount = (
        body.get("amount")
    )

    try:
        amount = float(
            raw_amount
        )
    except (
        TypeError,
        ValueError,
    ):
        return None, (
            "'amount' must be a number."
        )

    if not tx_hash:
        return None, (
            "Missing 'tx_hash'."
        )

    if not address:
        return None, (
            "Missing 'address'."
        )

    if not coin:
        return None, (
            "Missing 'coin'."
        )

    if coin not in _SUPPORTED_COINS:
        return None, (
            f"Unsupported coin '{coin}'. "
            f"Supported coins: "
            f"{', '.join(sorted(_SUPPORTED_COINS))}."
        )

    if amount <= 0:
        return None, (
            "'amount' must be greater than zero."
        )

    if amount != amount:
        return None, (
            "'amount' cannot be NaN."
        )

    if amount == float("inf"):
        return None, (
            "'amount' cannot be infinite."
        )

    return {
        "tx_hash": tx_hash,
        "address": address,
        "coin": coin,
        "amount": amount,
    }, None


# ============================================================================
# ORDER MATCHING
# ============================================================================

def _order_currency(
    order: dict[str, Any],
) -> str:
    """
    Extract an order's payment currency.
    """

    return str(
        order.get("currency")
        or order.get("coin")
        or order.get("symbol")
        or ""
    ).strip().upper()


def _order_expected_crypto(
    order: dict[str, Any],
) -> float:
    """
    Extract the expected crypto amount.
    """

    candidates = (
        order.get("expected_crypto"),
        order.get("expected_amount"),
        order.get("crypto_amount"),
        order.get("amount_crypto"),
    )

    for value in candidates:

        try:

            amount = float(
                value
            )

            if amount > 0:
                return amount

        except (
            TypeError,
            ValueError,
        ):
            continue

    return 0.0


def _order_address(
    order: dict[str, Any],
) -> str:
    """
    Extract the receiving address from an order.
    """

    return str(
        order.get("address")
        or order.get("payment_address")
        or order.get("receive_address")
        or order.get("wallet_address")
        or ""
    ).strip()


def _address_matches(
    expected: str,
    received: str,
) -> bool:
    """
    Compare wallet addresses.

    Cryptocurrency addresses are case-sensitive for some chains and
    case-insensitive for others. We use exact matching first, then a
    conservative case-insensitive fallback for compatibility with old
    stored orders.
    """

    expected = str(
        expected or ""
    ).strip()

    received = str(
        received or ""
    ).strip()

    if not expected or not received:
        return False

    if expected == received:
        return True

    return (
        expected.casefold()
        == received.casefold()
    )


def _amount_matches(
    expected: float,
    received: float,
    tolerance: float = 0.02,
) -> bool:
    """
    Compare expected and received amounts.

    Default tolerance: ±2%.
    """

    if expected <= 0:
        return False

    difference = abs(
        expected - received
    )

    return (
        difference / expected
        <= tolerance
    )


def _find_matching_order(
    coin: str,
    amount: float,
    address: str,
) -> tuple[str | None, dict[str, Any] | None]:
    """
    Find a pending order matching:

        - pending status
        - currency
        - receiving address
        - expected crypto amount

    Address is required when the order has an address stored.

    Returns:
        (order_id, order)
    """

    orders = load_orders()

    if not isinstance(
        orders,
        dict,
    ):
        return None, None

    for order_id, raw_order in orders.items():

        if not isinstance(
            raw_order,
            dict,
        ):
            continue

        status = str(
            raw_order.get(
                "status",
                "",
            )
        ).strip().lower()

        if status not in {
            "pending",
            "pending_payment",
            "awaiting_payment",
        }:
            continue

        if _order_currency(
            raw_order
        ) != coin:
            continue

        expected = _order_expected_crypto(
            raw_order
        )

        if expected <= 0:
            continue

        if not _amount_matches(
            expected,
            amount,
        ):
            continue

        expected_address = _order_address(
            raw_order
        )

        # If the order contains a receiving address, it MUST match.
        if expected_address:
            if not _address_matches(
                expected_address,
                address,
            ):
                continue

        return (
            str(order_id),
            raw_order,
        )

    return None, None


# ============================================================================
# CLAIM ORDER
# ============================================================================

def _claim_order(
    order_id: str,
    tx_hash: str,
) -> bool:
    """
    Atomically-ish claim an order for a transaction.

    This prevents two simultaneous webhook requests from both delivering the
    same pending order.

    Returns:
        True  -> claim succeeded
        False -> order already claimed / no longer pending
    """

    with _order_claim_lock:

        orders = load_orders()

        if not isinstance(
            orders,
            dict,
        ):
            return False

        order = orders.get(
            str(order_id)
        )

        if not isinstance(
            order,
            dict,
        ):
            return False

        status = str(
            order.get(
                "status",
                "",
            )
        ).strip().lower()

        if status not in {
            "pending",
            "pending_payment",
            "awaiting_payment",
        }:
            return False

        existing_tx = str(
            order.get(
                "payment_tx",
                "",
            )
            or ""
        ).strip()

        if existing_tx:

            if existing_tx == tx_hash:
                return False

            return False

        order["status"] = "processing"

        order["payment_tx"] = tx_hash

        save_orders(
            orders
        )

        return True


def _release_order_claim(
    order_id: str,
) -> None:
    """
    Return a processing order to pending if webhook delivery fails before
    AutoBuy takes ownership of it.
    """

    with _order_claim_lock:

        orders = load_orders()

        if not isinstance(
            orders,
            dict,
        ):
            return

        order = orders.get(
            str(order_id)
        )

        if not isinstance(
            order,
            dict,
        ):
            return

        if str(
            order.get("status", "")
        ).lower() != "processing":
            return

        order["status"] = "pending"

        order.pop(
            "payment_tx",
            None,
        )

        save_orders(
            orders
        )


# ============================================================================
# AUTOBUY BRIDGE
# ============================================================================

async def _auto_deliver(
    order_id: str,
    tx_hash: str,
    coin: str,
) -> Any:
    """
    Forward a payment to the AutoBuy Cog.

    The actual delivery implementation belongs to cogs/autobuy.py.

    We import lazily here to avoid the circular dependency:

        core.webhooks
            ↓
        cogs.autobuy
            ↓
        core.webhooks

    If AutoBuy isn't loaded, the webhook reports a controlled error instead
    of crashing the entire bot.
    """

    try:
        module = __import__(
            "cogs.autobuy",
            fromlist=[
                "_auto_deliver",
                "webhook_auto_deliver",
            ],
        )

    except Exception as exc:

        _log_error(
            "Could not import AutoBuy for order %s: %r",
            order_id,
            exc,
        )

        raise RuntimeError(
            "AutoBuy Cog is not available."
        ) from exc

    delivery_function = getattr(
        module,
        "webhook_auto_deliver",
        None,
    )

    if delivery_function is None:

        delivery_function = getattr(
            module,
            "_auto_deliver",
            None,
        )

    if delivery_function is None:

        raise RuntimeError(
            "cogs.autobuy does not expose "
            "webhook_auto_deliver() or _auto_deliver()."
        )

    # Support either the new three-argument bridge or the existing
    # four-argument AutoBuy watcher implementation.
    try:

        return await delivery_function(
            order_id,
            tx_hash,
            coin,
        )

    except TypeError as first_error:

        # Existing AutoBuy implementations may require:
        #
        # _auto_deliver(order_id, tx_hash, symbol, received_crypto)
        #
        # Retrieve the amount from the order.
        orders = load_orders()

        order = (
            orders.get(
                str(order_id),
                {},
            )
            if isinstance(orders, dict)
            else {}
        )

        received_crypto = _order_expected_crypto(
            order
        )

        try:

            return await delivery_function(
                order_id,
                tx_hash,
                coin,
                received_crypto,
            )

        except TypeError:
            raise first_error


# ============================================================================
# DISCORD ALERT
# ============================================================================

async def _webhook_no_order_alert(
    coin: str,
    amount: float,
    address: str,
    tx_hash: str,
) -> None:
    """
    Send a Discord log when a webhook payment has no matching order.
    """

    try:

        from core.bot import bot

        channel = bot.get_channel(
            LOG_CH_ID
        )

        if channel is None:

            try:
                channel = await bot.fetch_channel(
                    LOG_CH_ID
                )
            except Exception:
                channel = None

        if channel is None:
            return

        embed = discord.Embed(
            title="⚡ Webhook Payment — No Matching Order",
            description=(
                "A payment arrived through the webhook "
                "but no pending order matched it."
            ),
            color=0xFEE75C,
            timestamp=__import__(
                "datetime"
            ).datetime.now(
                __import__(
                    "datetime"
                ).timezone.utc
            ),
        )

        embed.add_field(
            name="Coin",
            value=f"`{coin}`",
            inline=True,
        )

        embed.add_field(
            name="Amount",
            value=f"`{amount}`",
            inline=True,
        )

        embed.add_field(
            name="Address",
            value=f"`{address}`",
            inline=False,
        )

        embed.add_field(
            name="Transaction",
            value=f"`{tx_hash}`",
            inline=False,
        )

        embed.set_footer(
            text="Webhook System · Manual review required"
        )

        await channel.send(
            embed=embed
        )

    except Exception as exc:

        _log_error(
            "Failed to send no-order webhook alert: %r",
            exc,
        )


# ============================================================================
# FLASK APPLICATION
# ============================================================================

def _build_webhook_app():
    """
    Create the Flask application.
    """

    if not _FLASK_AVAILABLE:
        raise RuntimeError(
            "Flask is not installed."
        )

    app = Flask(
        "blood_oath_payment_webhook"
    )

    # Silence noisy Werkzeug request logs.
    logging.getLogger(
        "werkzeug"
    ).setLevel(
        logging.ERROR
    )

    @app.route(
        "/health",
        methods=["GET"],
    )
    def health():
        """
        Render/uptime health endpoint.
        """

        try:

            from core.bot import bot

            return jsonify(
                {
                    "status": "ok",
                    "bot_ready": bot.is_ready(),
                    "webhook_loop_ready": bot_loop_ready(),
                }
            ), 200

        except Exception as exc:

            return jsonify(
                {
                    "status": "ok",
                    "bot_ready": False,
                    "webhook_loop_ready": bot_loop_ready(),
                    "error": str(exc),
                }
            ), 200

    @app.route(
        "/payment-webhook",
        methods=["POST"],
    )
    def payment_webhook():
        """
        Receive and process a payment notification.
        """

        # --------------------------------------------------------------
        # 1. Parse JSON
        # --------------------------------------------------------------

        try:

            body = request.get_json(
                silent=True
            ) or {}

        except Exception:

            return jsonify(
                {
                    "error": "Invalid JSON body."
                }
            ), 400

        # --------------------------------------------------------------
        # 2. Authenticate
        # --------------------------------------------------------------

        secret = _get_request_secret(
            body
        )

        if not _constant_time_secret_match(
            secret
        ):

            _log_error(
                "Rejected unauthorized webhook request."
            )

            return jsonify(
                {
                    "error": "Unauthorized."
                }
            ), 401

        # --------------------------------------------------------------
        # 3. Validate payload
        # --------------------------------------------------------------

        payload, error = _parse_payload(
            body
        )

        if error:

            return jsonify(
                {
                    "error": error
                }
            ), 400

        assert payload is not None

        tx_hash = payload[
            "tx_hash"
        ]

        address = payload[
            "address"
        ]

        coin = payload[
            "coin"
        ]

        amount = payload[
            "amount"
        ]

        _log(
            "Payment webhook received: coin=%s amount=%s tx=%s...",
            coin,
            amount,
            tx_hash[:20],
        )

        # --------------------------------------------------------------
        # 4. Duplicate transaction protection
        # --------------------------------------------------------------

        if _tx_seen(
            tx_hash
        ):

            return jsonify(
                {
                    "status": "skipped",
                    "reason": "transaction already processed",
                    "tx_hash": tx_hash,
                }
            ), 200

        # Also check persisted orders for this TX.
        orders = load_orders()

        if isinstance(
            orders,
            dict,
        ):

            for existing_order in orders.values():

                if not isinstance(
                    existing_order,
                    dict,
                ):
                    continue

                if str(
                    existing_order.get(
                        "payment_tx",
                        "",
                    )
                ).strip() == tx_hash:

                    _mark_tx_seen(
                        tx_hash
                    )

                    return jsonify(
                        {
                            "status": "skipped",
                            "reason": "transaction already attached to an order",
                            "tx_hash": tx_hash,
                        }
                    ), 200

        # --------------------------------------------------------------
        # 5. Find matching order
        # --------------------------------------------------------------

        order_id, order = _find_matching_order(
            coin=coin,
            amount=amount,
            address=address,
        )

        if not order_id or not order:

            _log(
                "No matching pending order: %s %.12f",
                coin,
                amount,
            )

            # Do NOT mark the TX as processed permanently here.
            # The payment may arrive before the order is visible.
            #
            # We still send a Discord alert.
            loop = _bot_loop

            if (
                loop is not None
                and not loop.is_closed()
                and loop.is_running()
            ):

                asyncio.run_coroutine_threadsafe(
                    _webhook_no_order_alert(
                        coin,
                        amount,
                        address,
                        tx_hash,
                    ),
                    loop,
                )

            return jsonify(
                {
                    "status": "noted",
                    "reason": "no matching pending order",
                    "tx_hash": tx_hash,
                }
            ), 200

        # --------------------------------------------------------------
        # 6. Verify Discord event loop
        # --------------------------------------------------------------

        if not bot_loop_ready():

            _log_error(
                "Matching order %s found, but Discord event loop "
                "is not ready.",
                order_id,
            )

            return jsonify(
                {
                    "error": (
                        "Discord bot event loop is not ready. "
                        "Try again shortly."
                    ),
                    "order_id": order_id,
                }
            ), 503

        # --------------------------------------------------------------
        # 7. Claim order
        # --------------------------------------------------------------

        if not _claim_order(
            order_id,
            tx_hash,
        ):

            return jsonify(
                {
                    "status": "skipped",
                    "reason": (
                        "order was already claimed or processed"
                    ),
                    "order_id": order_id,
                }
            ), 200

        # --------------------------------------------------------------
        # 8. Submit delivery to Discord loop
        # --------------------------------------------------------------

        loop = _bot_loop

        assert loop is not None

        try:

            future = (
                asyncio.run_coroutine_threadsafe(
                    _auto_deliver(
                        order_id,
                        tx_hash,
                        coin,
                    ),
                    loop,
                )
            )

            # Flask waits for a bounded amount of time.
            #
            # The actual Discord task continues only while the bot event loop
            # is alive. If delivery takes too long, the webhook returns 504
            # rather than hanging forever.
            future.result(
                timeout=30
            )

            _mark_tx_seen(
                tx_hash
            )

            _log(
                "Order %s delivered through webhook.",
                order_id,
            )

            return jsonify(
                {
                    "status": "delivered",
                    "order_id": order_id,
                    "coin": coin,
                    "amount": amount,
                    "tx_hash": tx_hash,
                }
            ), 200

        except TimeoutError:

            _log_error(
                "Delivery timed out for order %s.",
                order_id,
            )

            # Leave the transaction attached to the order so a retry cannot
            # blindly create a duplicate delivery.
            return jsonify(
                {
                    "error": "Delivery timed out.",
                    "order_id": order_id,
                }
            ), 504

        except Exception as exc:

            _log_error(
                "Delivery failed for order %s: %r",
                order_id,
                exc,
            )

            # Do not immediately erase the payment TX.
            # The order is still marked processing, preventing duplicate
            # automatic deliveries until AutoBuy/staff handles it.
            return jsonify(
                {
                    "error": "Delivery failed.",
                    "order_id": order_id,
                }
            ), 500

    return app


# ============================================================================
# FLASK SERVER
# ============================================================================

def _start_webhook_server() -> None:
    """
    Flask thread target.
    """

    if not _FLASK_AVAILABLE:

        _log_error(
            "Flask is not installed. "
            "Install it with: pip install flask"
        )

        return

    try:

        app = _build_webhook_app()

        _log(
            "Payment webhook server listening on "
            "%s:%s",
            WEBHOOK_HOST,
            WEBHOOK_PORT,
        )

        app.run(
            host=WEBHOOK_HOST,
            port=WEBHOOK_PORT,
            debug=False,
            use_reloader=False,
            threaded=True,
        )

    except Exception as exc:

        _log_error(
            "Webhook server crashed: %r",
            exc,
        )


def start_webhook_thread():
    """
    Start the Flask webhook server exactly once.

    Returns:
        Thread object, or None if Flask is unavailable/already running.
    """

    global _webhook_thread

    if not _FLASK_AVAILABLE:

        _log_error(
            "Flask is unavailable; webhook server disabled."
        )

        return None

    with _webhook_lock:

        if (
            _webhook_thread is not None
            and _webhook_thread.is_alive()
        ):

            return _webhook_thread

        _webhook_thread = threading.Thread(
            target=_start_webhook_server,
            name="blood-oath-webhook",
            daemon=True,
        )

        _webhook_thread.start()

        return _webhook_thread


def webhook_server_running() -> bool:
    """
    Return whether the Flask server thread is alive.
    """

    return bool(
        _webhook_thread is not None
        and _webhook_thread.is_alive()
    )


# ============================================================================
# PUBLIC EXPORTS
# ============================================================================

__all__ = [
    "_bot_loop",
    "_seen_tx",

    "set_bot_loop",
    "get_bot_loop",
    "bot_loop_ready",

    "_build_webhook_app",

    "_auto_deliver",
    "_webhook_no_order_alert",

    "start_webhook_thread",
    "webhook_server_running",
]