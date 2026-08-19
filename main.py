"""
Main entry point for the Discord bot.

This file is responsible ONLY for starting the bot.

Startup flow:

    main.py
        ↓
    asyncio.run(main())
        ↓
    start webhook server
        ↓
    bot.start(TOKEN)
        ↓
    core.bot.setup_hook()
        ↓
    load all Cogs
        ↓
    sync slash commands
        ↓
    Discord connection

The bot's functionality remains unchanged.
This file only fixes the startup/event-loop architecture.
"""

from __future__ import annotations

import asyncio
import time
import traceback

from config import TOKEN
from core.bot import bot
from core.webhooks import start_webhook_thread


# ============================================================================
# MAIN ASYNC STARTUP
# ============================================================================

async def main() -> None:
    """
    Start the Discord bot.

    Cogs are NOT manually loaded here.

    core.bot.setup_hook() is responsible for loading them on the same
    asyncio event loop that Discord uses.
    """

    if not TOKEN:
        raise RuntimeError(
            "DISCORD_TOKEN/BOT_TOKEN is missing. "
            "Please configure the bot token in your environment variables."
        )

    print("🚀 Starting Advanced Modular Discord Bot...")

    # ------------------------------------------------------------------
    # Start Flask webhook server
    # ------------------------------------------------------------------
    #
    # Flask runs in its own daemon thread because it is synchronous.
    # The Discord asyncio loop remains completely separate.
    #
    # core.bot.setup_hook() will register the actual Discord event loop
    # with core.webhooks before Discord becomes fully ready.
    #
    try:
        start_webhook_thread()
        print("✅ Webhook server thread started.")
    except Exception as exc:
        # Do not prevent the Discord bot from starting merely because the
        # optional webhook server failed.
        print(
            f"⚠️ Failed to start webhook server: {exc!r}"
        )
        traceback.print_exc()

    # ------------------------------------------------------------------
    # Start Discord
    # ------------------------------------------------------------------

    reconnect_delay = 5

    while True:

        try:

            print("🔌 Connecting to Discord...")

            # bot.start() uses THIS asyncio event loop.
            #
            # It also handles Discord reconnects internally.
            await bot.start(
                TOKEN,
                reconnect=True,
            )

        except asyncio.CancelledError:

            print(
                "🛑 Bot startup task was cancelled."
            )

            raise

        except KeyboardInterrupt:

            print(
                "🛑 Bot stopped by keyboard interrupt."
            )

            break

        except SystemExit:

            print(
                "🛑 Bot stopped by SystemExit."
            )

            break

        except Exception as exc:

            print(
                f"❌ Discord bot crashed: {exc!r}"
            )

            traceback.print_exc()

            print(
                f"🔄 Reconnecting in {reconnect_delay} seconds..."
            )

            try:
                await asyncio.sleep(
                    reconnect_delay
                )
            except asyncio.CancelledError:
                raise

            reconnect_delay = min(
                reconnect_delay * 2,
                60,
            )

        else:

            print(
                "ℹ️ Discord bot exited cleanly."
            )

            break


# ============================================================================
# PROCESS ENTRY POINT
# ============================================================================

if __name__ == "__main__":

    try:

        asyncio.run(
            main()
        )

    except KeyboardInterrupt:

        print(
            "🛑 Bot stopped."
        )

    except Exception as exc:

        print(
            f"❌ Fatal startup error: {exc!r}"
        )

        traceback.print_exc()

        raise