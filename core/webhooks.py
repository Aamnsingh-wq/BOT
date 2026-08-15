import threading
import asyncio
from config import _FLASK_AVAILABLE
from core.database import load_orders

if _FLASK_AVAILABLE:
    from flask import Flask as _Flask, request as _flask_req, jsonify as _jsonify

WEBHOOK_SECRET = "blood-oath-secret-key-99"
WEBHOOK_PORT = 5000
WEBHOOK_HOST = "0.0.0.0"

_bot_loop = None
_seen_tx = set()

def _build_webhook_app() -> "_Flask":
    """Create and return the configured Flask webhook application."""
    app = _Flask(__name__)

    # Silence Flask's default startup banner and access logs in production
    import logging as _logging
    _logging.getLogger("werkzeug").setLevel(_logging.ERROR)

    @app.route("/payment-webhook", methods=["POST"])
    def payment_webhook():
        # ── 1. Auth ─────────────────────────────────────────────────────────
        body   = _flask_req.get_json(silent=True) or {}
        secret = (
            _flask_req.headers.get("X-Webhook-Secret", "")
            or body.get("secret", "")
        )
        if secret != WEBHOOK_SECRET:
            return _jsonify({"error": "Unauthorized — wrong or missing secret"}), 401

        # ── 2. Parse + validate fields ───────────────────────────────────────
        tx_hash = str(body.get("tx_hash") or "").strip()
        address = str(body.get("address") or "").strip()
        coin    = str(body.get("coin") or body.get("currency") or "").upper().strip()
        try:
            amount = float(body.get("amount") or 0)
        except (TypeError, ValueError):
            return _jsonify({"error": "Invalid 'amount' — must be a number"}), 400

        missing = [k for k, v in [("tx_hash", tx_hash), ("address", address),
                                   ("coin", coin)] if not v] + (["amount"] if amount <= 0 else [])
        if missing:
            return _jsonify({"error": f"Missing or zero required fields: {missing}"}), 400

        if coin not in ("LTC", "SOL", "BTC", "USDT"):
            return _jsonify({"error": f"Unsupported coin '{coin}'. Use LTC, SOL, BTC, or USDT"}), 400

        print(f"[webhook] ▶ {coin}  {amount}  tx={tx_hash[:20]}…  addr={address[:20]}…")

        # ── 3. Guard against re-using an already processed tx hash ───────────
        if tx_hash in _seen_tx:
            return _jsonify({"status": "skipped", "reason": "tx_hash already processed"}), 200

        # ── 4. Find a matching pending order ─────────────────────────────────
        #       Match on: status=pending + currency=coin + expected_crypto≈amount (±2%)
        matched_oid: str | None = None
        try:
            orders = load_orders()
            for oid, order in orders.items():
                if order.get("status") != "pending":
                    continue
                if order.get("currency", "").upper() != coin:
                    continue
                try:
                    expected = float(order.get("expected_crypto") or 0)
                except (TypeError, ValueError):
                    continue
                if expected <= 0:
                    continue
                tolerance = abs(expected - amount) / expected
                if tolerance <= 0.02:          # within 2% of expected amount
                    matched_oid = oid
                    break
        except Exception as lookup_exc:
            print(f"[webhook] order lookup error: {lookup_exc!r}")

        # ── 5a. Matching order found → trigger delivery ──────────────────────
        if matched_oid:
            loop = _bot_loop
            if loop is None or not loop.is_running():
                return _jsonify({"error": "Bot event loop not ready — try again in a moment"}), 503

            future = asyncio.run_coroutine_threadsafe(
                _auto_deliver(matched_oid, tx_hash, coin),
                loop,
            )
            try:
                future.result(timeout=30)      # block the HTTP response until delivery completes
                print(f"[webhook] ✅  Delivered order {matched_oid} via {coin} tx {tx_hash[:20]}…")
                return _jsonify({
                    "status":   "delivered",
                    "order_id": matched_oid,
                    "coin":     coin,
                    "amount":   amount,
                    "tx_hash":  tx_hash,
                }), 200
            except Exception as deliver_exc:
                print(f"[webhook] ❌  _auto_deliver({matched_oid}) failed: {deliver_exc!r}")
                return _jsonify({"error": f"Delivery coroutine failed: {deliver_exc}"}), 500

        # ── 5b. No matching order → log alert to Discord, still return 200 ───
        print(f"[webhook] ⚠️  No matching order for {coin} {amount} — sending log alert")
        loop = _bot_loop
        if loop and loop.is_running():
            asyncio.run_coroutine_threadsafe(
                _webhook_no_order_alert(coin, amount, address, tx_hash),
                loop,
            )
        return _jsonify({
            "status": "noted",
            "reason": "no matching pending order — log alert sent to Discord",
        }), 200

    @app.route("/health", methods=["GET"])
    def health():
        """Simple liveness probe — useful for uptime monitors."""
        from core.bot import bot
        return _jsonify({"status": "ok", "bot_ready": bot.is_ready()}), 200

    return app


# Placeholder implementations for webhook functions
async def _auto_deliver(order_id: str, tx_hash: str, coin: str):
    """Placeholder for auto-delivery logic — should be implemented in autobuy cog."""
    print(f"[webhook] Placeholder _auto_deliver called for order {order_id}")


async def _webhook_no_order_alert(coin: str, amount: float, address: str, tx_hash: str):
    """Placeholder for webhook alert — should be implemented in a logging service."""
    print(f"[webhook] Placeholder alert: {coin} {amount} to {address} — no matching order")


def _start_webhook_server() -> None:
    """Target function for the Flask daemon thread."""
    if not _FLASK_AVAILABLE:
        print("⚠️  Flask not installed — skipping webhook server. pip install flask")
        return
    try:
        app = _build_webhook_app()
        print(f"🌐  Payment webhook server listening on port {WEBHOOK_PORT}  "
              f"(POST /payment-webhook  ·  GET /health)")
        # use_reloader=False and threaded=True are required when running inside a thread
        app.run(host="0.0.0.0", port=WEBHOOK_PORT, debug=False,
                use_reloader=False, threaded=True)
    except Exception as exc:
        print(f"⚠️  Webhook server crashed: {exc!r}")


def start_webhook_thread():
    if not _FLASK_AVAILABLE:
        print("ℹ️ Flask not available — webhook server disabled.")
        return None
    thread = threading.Thread(
        target=_start_webhook_server,
        name="flask-webhook",
        daemon=True,
    )
    thread.start()
    return thread

