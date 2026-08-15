import os
import sys
import time
import asyncio
import threading
import traceback
import discord
from config import TOKEN, PREFIX
from core.bot import bot, load_all_cogs, status_guard, loop_watchdog
from core.webhooks import start_webhook_thread, _bot_loop

def main():
    print("🚀 Starting Advanced Modular Discord Bot...")

    # Start Flask webhook server thread
    start_webhook_thread()

    reconnect_delay = 5
    while True:
        try:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            
            # Load cogs on loop
            loop.run_until_complete(load_all_cogs())
            
            bot.run(TOKEN, reconnect=True, log_handler=None)
        except KeyboardInterrupt:
            print("Bot stopped by keyboard interrupt.")
            break
        except SystemExit:
            print("Bot stopped by SystemExit.")
            break
        except Exception as _run_exc:
            print(f"bot.run() crashed: {_run_exc!r} -- reconnecting in {reconnect_delay}s...")
            traceback.print_exc()
            time.sleep(reconnect_delay)
            reconnect_delay = min(reconnect_delay * 2, 60)
        else:
            print("bot.run() exited cleanly.")
            break

if __name__ == "__main__":
    main()
