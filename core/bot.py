"""
Core Discord bot instance and runtime helpers.

Responsibilities:
    - Create the single Discord Bot instance
    - Load Cogs exactly once
    - Provide shared helpers used by Cogs
    - Maintain invite cache
    - Provide API circuit-breaker state
    - Handle global Discord errors
    - Run lightweight bot-wide background tasks

Do NOT:
    - create another Bot instance
    - create another asyncio event loop
    - start Flask/webhook servers
    - manually import individual Cog classes after loading
"""

from __future__ import annotations

import asyncio
import datetime
import importlib
import os
import time
import traceback
from pathlib import Path
from typing import Any

import discord
from discord.ext import commands, tasks

from config import (
    PREFIX,
    TOKEN,
    LOG_CH_ID,
    STAFF_ROLE_ID,
    VOUCH_CH_ID,
)

from core.database import (
    _resolve_custom_emojis,
    load_data,
    save_data,
    C,
    _pending_vouches,
    _seen_tx,
    _AUTOBUY_SHOP_VIEW_REGISTERED,
)


# ============================================================================
# DISCORD BOT
# ============================================================================

intents = discord.Intents.all()

bot = commands.Bot(
    command_prefix=PREFIX,
    intents=intents,
    help_command=None,
)


# ============================================================================
# GLOBAL ALIASES
# ============================================================================

VOUCH_CHANNEL_ID = VOUCH_CH_ID


# ============================================================================
# INVITE CACHE
# ============================================================================

# {
#     guild_id: {
#         invite_code: uses
#     }
# }
invite_cache: dict[int, dict[str, int]] = {}


async def cache_invites(
    guild: discord.Guild,
) -> dict[str, int]:
    """
    Cache invite usage for a guild.

    The bot requires Manage Server / Manage Guild permissions to fetch
    invites. If Discord refuses the request, the existing cache is preserved.
    """

    if guild is None:
        return {}

    try:
        invites = await guild.invites()

        snapshot = {
            invite.code: invite.uses or 0
            for invite in invites
        }

        invite_cache[guild.id] = snapshot

        return snapshot

    except discord.Forbidden:
        print(
            f"[invites] Missing permission to read invites in "
            f"{guild.name} ({guild.id})"
        )
        return invite_cache.get(guild.id, {})

    except discord.HTTPException as exc:
        print(
            f"[invites] Failed to fetch invites for "
            f"{guild.name}: {exc!r}"
        )
        return invite_cache.get(guild.id, {})

    except Exception as exc:
        print(
            f"[invites] Unexpected invite-cache error for "
            f"{guild.name}: {exc!r}"
        )
        return invite_cache.get(guild.id, {})


# ============================================================================
# SHARED DISCORD HELPERS
# ============================================================================

async def send_log(
    guild: discord.Guild | None,
    embed: discord.Embed,
) -> None:
    """
    Send an embed to the configured log channel.
    """

    if guild is None:
        return

    try:
        channel = guild.get_channel(LOG_CH_ID)

        if channel is None:
            try:
                channel = await bot.fetch_channel(LOG_CH_ID)
            except Exception:
                channel = None

        if channel is None:
            return

        await channel.send(embed=embed)

    except discord.Forbidden:
        print(
            f"[log] Missing permission to send to log channel "
            f"{LOG_CH_ID}"
        )

    except discord.HTTPException as exc:
        print(
            f"[log] Failed to send log embed: {exc!r}"
        )

    except Exception as exc:
        print(
            f"[log] Unexpected logging error: {exc!r}"
        )


async def try_dm(
    member: discord.Member | discord.User,
    **kwargs: Any,
) -> bool:
    """
    Safely send a DM.

    Returns True when the DM was successfully sent.
    """

    try:
        await member.send(**kwargs)
        return True

    except discord.Forbidden:
        return False

    except discord.HTTPException as exc:
        print(
            f"[dm] HTTP error sending DM to {member}: {exc!r}"
        )
        return False

    except Exception as exc:
        print(
            f"[dm] Unexpected DM error: {exc!r}"
        )
        return False


def ts() -> str:
    """
    Current UTC timestamp formatted for embeds/logs.
    """

    return datetime.datetime.now(
        datetime.timezone.utc
    ).strftime(
        "%d %b %Y · %H:%M UTC"
    )


def footer(extra: str = "") -> str:
    """
    Standard bot footer.
    """

    if extra:
        return f"{extra}  ·  {ts()}"

    return ts()


def staff_check():
    """
    Standard prefix-command staff permission check.

    Administrators are always allowed.
    Otherwise the configured STAFF_ROLE_ID is required.
    """

    async def predicate(ctx: commands.Context) -> bool:

        if ctx.guild is None:
            raise commands.NoPrivateMessage()

        member = ctx.author

        if member.guild_permissions.administrator:
            return True

        role = ctx.guild.get_role(
            STAFF_ROLE_ID
        )

        if role is not None and role in member.roles:
            return True

        raise commands.MissingPermissions(
            ["staff"]
        )

    return commands.check(predicate)


# ============================================================================
# API CIRCUIT BREAKER
# ============================================================================

_API_FAIL_COUNT: dict[str, int] = {}
_API_DEAD_UNTIL: dict[str, float] = {}

_CIRCUIT_COOLDOWN = 60.0
_CIRCUIT_THRESHOLD = 3


def _circuit_ok(
    name: str,
) -> bool:
    """
    Return True when an API is currently allowed to be called.
    """

    now = time.monotonic()

    dead_until = _API_DEAD_UNTIL.get(
        name,
        0.0,
    )

    if dead_until <= 0:
        return True

    if now >= dead_until:

        _API_DEAD_UNTIL.pop(
            name,
            None,
        )

        _API_FAIL_COUNT.pop(
            name,
            None,
        )

        return True

    return False


def _circuit_fail(
    name: str,
) -> None:
    """
    Record an API failure.

    After three consecutive failures the circuit is opened temporarily.
    """

    count = (
        _API_FAIL_COUNT.get(name, 0)
        + 1
    )

    _API_FAIL_COUNT[name] = count

    if count >= _CIRCUIT_THRESHOLD:

        _API_DEAD_UNTIL[name] = (
            time.monotonic()
            + _CIRCUIT_COOLDOWN
        )

        print(
            f"⚡ Circuit breaker TRIPPED for "
            f"'{name}' — pausing for "
            f"{int(_CIRCUIT_COOLDOWN)}s"
        )


def _circuit_success(
    name: str,
) -> None:
    """
    Reset the failure counter for an API.
    """

    _API_FAIL_COUNT.pop(
        name,
        None,
    )

    _API_DEAD_UNTIL.pop(
        name,
        None,
    )


# ============================================================================
# COG LOADING
# ============================================================================

_COGS_LOADED = False


def _cogs_directory() -> Path:
    """
    Return the project's cogs directory.
    """

    return (
        Path(__file__).resolve().parent.parent
        / "cogs"
    )


def _discover_cogs() -> list[str]:
    """
    Discover all Python files inside cogs/.

    __init__.py and private files are ignored.
    """

    directory = _cogs_directory()

    if not directory.exists():
        raise FileNotFoundError(
            f"Cogs directory does not exist: {directory}"
        )

    names: list[str] = []

    for path in sorted(
        directory.glob("*.py")
    ):

        filename = path.name

        if filename.startswith("_"):
            continue

        if filename == "__init__.py":
            continue

        names.append(
            f"cogs.{path.stem}"
        )

    return names


async def load_all_cogs() -> list[str]:
    """
    Load every Cog exactly once.

    IMPORTANT:
    This function does NOT manually import classes/functions from Cogs after
    loading them. That old architecture caused circular dependencies and
    undefined globals.

    Each Cog must expose exactly:

        async def setup(bot):
            ...

    """

    global _COGS_LOADED

    if _COGS_LOADED:
        print(
            "[cogs] Cogs are already loaded; skipping duplicate load."
        )

        return list(
            bot.extensions.keys()
        )

    loaded: list[str] = []
    failed: list[tuple[str, Exception]] = []

    for extension in _discover_cogs():

        if extension in bot.extensions:
            print(
                f"[cogs] Already loaded: {extension}"
            )
            continue

        try:

            await bot.load_extension(
                extension
            )

            loaded.append(
                extension
            )

            print(
                f"  • Extension loaded: {extension}"
            )

        except Exception as exc:

            failed.append(
                (
                    extension,
                    exc,
                )
            )

            print(
                f"❌ Failed to load extension "
                f"{extension}: {exc!r}"
            )

            traceback.print_exc()

    if failed:

        print(
            "\n❌ Cog loading completed with errors:"
        )

        for extension, error in failed:

            print(
                f"   • {extension}: "
                f"{type(error).__name__}: {error}"
            )

        # Do NOT pretend the bot is fully healthy.
        #
        # We still allow the remaining valid Cogs to run, but deployment logs
        # clearly show which extensions failed.

    _COGS_LOADED = True

    print(
        f"[cogs] Loaded {len(loaded)} extension(s), "
        f"{len(failed)} failed."
    )

    return loaded


# ============================================================================
# BOT-WIDE STATUS TASK
# ============================================================================

_STATUS_ROTATION = [
    "Managing .gg/bos",
    "Re-Checking All Systems",
    ".gg/bos Always Legit",
    "Everything's Going Good",
    "Best Services at .gg/bos",
]

_status_index = 0


@tasks.loop(seconds=7)
async def status_guard():
    """
    Rotate the bot's presence.
    """

    global _status_index

    try:

        if not bot.is_ready():
            return

        activity = discord.Game(
            name=_STATUS_ROTATION[
                _status_index
            ]
        )

        await bot.change_presence(
            status=discord.Status.online,
            activity=activity,
        )

        _status_index = (
            _status_index + 1
        ) % len(_STATUS_ROTATION)

    except Exception as exc:

        print(
            f"[status] Failed to update presence: {exc!r}"
        )


@status_guard.before_loop
async def _before_status_guard():
    await bot.wait_until_ready()


@status_guard.error
async def _status_guard_error(
    error: BaseException,
):
    print(
        f"⚠️ status_guard crashed: "
        f"{error!r}"
    )

    await asyncio.sleep(10)

    if not status_guard.is_running():

        try:
            status_guard.restart()
        except Exception as exc:
            print(
                f"[status] Failed to restart: {exc!r}"
            )


# ============================================================================
# LOOP WATCHDOG
# ============================================================================

_MANAGED_LOOPS: list[tasks.Loop] = []


@tasks.loop(seconds=60)
async def loop_watchdog():
    """
    Check registered background loops and restart stopped loops.

    Cogs should register their own loops only if necessary. This watchdog is
    intentionally conservative and never creates a loop that doesn't exist.
    """

    for loop in list(_MANAGED_LOOPS):

        try:

            if not loop.is_running():

                print(
                    f"⚠️ loop_watchdog: "
                    f"{getattr(loop.coro, '__name__', 'unknown')} "
                    f"stopped; restarting."
                )

                loop.restart()

        except RuntimeError:
            # Loop may have been cancelled/unloaded.
            continue

        except Exception as exc:

            print(
                f"⚠️ loop_watchdog error: "
                f"{exc!r}"
            )


@loop_watchdog.before_loop
async def _before_loop_watchdog():
    await bot.wait_until_ready()


@loop_watchdog.error
async def _loop_watchdog_error(
    error: BaseException,
):
    print(
        f"⚠️ loop_watchdog crashed: "
        f"{error!r}"
    )

    await asyncio.sleep(15)

    if not loop_watchdog.is_running():

        try:
            loop_watchdog.restart()
        except Exception as exc:
            print(
                f"[watchdog] Failed to restart: {exc!r}"
            )


# ============================================================================
# COMMAND ERROR HANDLER
# ============================================================================

@bot.event
async def on_command_error(
    ctx: commands.Context,
    error: commands.CommandError,
):
    """
    Global prefix-command error handler.
    """

    # Commands can be wrapped by CommandInvokeError.
    original = getattr(
        error,
        "original",
        error,
    )

    if isinstance(
        error,
        commands.CommandNotFound,
    ):
        return

    if isinstance(
        error,
        commands.MissingPermissions,
    ):

        message = (
            "❌ You don't have permission "
            "to run this command."
        )

    elif isinstance(
        error,
        commands.NoPrivateMessage,
    ):

        message = (
            "❌ This command can only be "
            "used inside a server."
        )

    elif isinstance(
        error,
        commands.MemberNotFound,
    ):

        message = (
            "❌ Member not found. "
            "Try mentioning them or using their ID."
        )

    elif isinstance(
        error,
        commands.MissingRequiredArgument,
    ):

        argument = getattr(
            getattr(
                error,
                "param",
                None,
            ),
            "name",
            "?",
        )

        message = (
            f"❌ Missing argument: `{argument}`."
        )

    elif isinstance(
        error,
        commands.BadArgument,
    ):

        message = (
            "❌ Invalid argument. "
            "Please check your input."
        )

    elif isinstance(
        error,
        commands.CommandOnCooldown,
    ):

        message = (
            "⏳ Slow down! "
            f"Try again in "
            f"`{error.retry_after:.1f}s`."
        )

    elif isinstance(
        error,
        commands.CheckFailure,
    ):

        message = (
            "❌ You don't meet the requirements "
            "for this command."
        )

    else:

        print(
            f"⚠️ Unhandled command error in "
            f"'{getattr(ctx.command, 'qualified_name', '?')}': "
            f"{error!r}"
        )

        traceback.print_exception(
            type(original),
            original,
            original.__traceback__,
        )

        message = (
            "❌ Something went wrong while "
            "executing that command."
        )

    try:

        await ctx.send(
            embed=discord.Embed(
                description=message,
                color=C["danger"],
            )
        )

    except (
        discord.Forbidden,
        discord.HTTPException,
    ):
        pass


# ============================================================================
# SLASH COMMAND ERROR HANDLER
# ============================================================================

@bot.tree.error
async def on_app_command_error(
    interaction: discord.Interaction,
    error: discord.app_commands.AppCommandError,
):
    """
    Global application-command error handler.
    """

    if isinstance(
        error,
        discord.app_commands.CommandNotFound,
    ):

        message = (
            "⚠️ This command is no longer available. "
            "Please reopen Discord or try the command again."
        )

    elif (
        "CommandSignatureMismatch"
        in type(error).__name__
    ):

        message = (
            "⚠️ This command was recently updated.\n\n"
            "Discord may still have the old command cached. "
            "Please wait a moment and try again."
        )

    elif isinstance(
        error,
        discord.app_commands.errors.CheckFailure,
    ):

        message = (
            "❌ You don't meet the requirements "
            "for this command."
        )

    else:

        cause = getattr(
            error,
            "__cause__",
            None,
        ) or error

        print(
            f"⚠️ Unhandled slash-command error: "
            f"{type(cause).__name__}: {cause}"
        )

        traceback.print_exception(
            type(cause),
            cause,
            cause.__traceback__,
        )

        message = (
            "❌ Something went wrong while "
            "executing this command."
        )

    try:

        embed = discord.Embed(
            description=message,
            color=C["warn"],
        )

        if interaction.response.is_done():

            await interaction.followup.send(
                embed=embed,
                ephemeral=True,
            )

        else:

            await interaction.response.send_message(
                embed=embed,
                ephemeral=True,
            )

    except Exception:
        pass


# ============================================================================
# GLOBAL EVENT ERROR HANDLER
# ============================================================================

@bot.event
async def on_error(
    event: str,
    *args: Any,
    **kwargs: Any,
):
    """
    Catch unexpected Discord event exceptions and log them.
    """

    print(
        f"⚠️ Unhandled exception in event "
        f"'{event}':"
    )

    traceback.print_exc()


# ============================================================================
# ASYNCIO EXCEPTION HANDLER
# ============================================================================

def _asyncio_exception_handler(
    loop: asyncio.AbstractEventLoop,
    context: dict[str, Any],
) -> None:
    """
    Log unhandled asyncio task exceptions.
    """

    exception = context.get(
        "exception"
    )

    message = context.get(
        "message",
        "Unknown asyncio error",
    )

    if exception is not None:

        print(
            f"⚠️ Unhandled asyncio task exception — "
            f"{message}: {exception!r}"
        )

        traceback.print_exception(
            type(exception),
            exception,
            exception.__traceback__,
        )

    else:

        print(
            f"⚠️ Asyncio loop error — "
            f"{message}"
        )


# ============================================================================
# BOT EVENTS
# ============================================================================

@bot.event
async def on_ready():
    """
    Discord-ready event.

    This function intentionally does NOT:
        - load Cogs
        - create Cogs
        - manually import Cog classes
        - sync commands repeatedly
        - start Cog-owned background tasks

    Those responsibilities belong to setup/startup or the relevant Cog.
    """

    print(
        f"✅ Logged in as {bot.user} "
        f"(ID: {getattr(bot.user, 'id', '?')})"
    )

    print(
        f"✅ Connected to {len(bot.guilds)} guild(s)"
    )

    print(
        f"✅ Prefix: {PREFIX}"
    )

    # Cache invites.
    for guild in bot.guilds:

        try:
            await cache_invites(
                guild
            )
        except Exception as exc:
            print(
                f"[invites] Failed to cache "
                f"{guild.name}: {exc!r}"
            )

    # The presence task belongs to the core bot.
    if not status_guard.is_running():

        try:
            status_guard.start()
        except RuntimeError:
            pass

    # The watchdog belongs to the core bot.
    if not loop_watchdog.is_running():

        try:
            loop_watchdog.start()
        except RuntimeError:
            pass

    # Do not repeatedly global-sync commands on every reconnect.
    #
    # Slash-command synchronization is performed once in setup_hook().
    print(
        "[ready] Bot is ready."
    )


# ============================================================================
# SETUP HOOK
# ============================================================================

@bot.event
async def setup_hook():
    """
    Discord.py startup hook.

    This executes on the SAME asyncio loop used by the Discord bot.

    This fixes the old architecture where main.py created one event loop,
    loaded Cogs on it, and then bot.run() created another one.
    """

    print(
        "🔧 Running bot setup_hook..."
    )

    # Load extensions before syncing the application command tree.
    await load_all_cogs()

    # Sync application commands exactly once during startup.
    try:

        synced = await bot.tree.sync()

        print(
            f"✅ Global slash-command sync: "
            f"{len(synced)} command(s)"
        )

    except Exception as exc:

        print(
            f"⚠️ Global slash-command sync failed: "
            f"{exc!r}"
        )

    # Configure the active event loop for asyncio diagnostics.
    try:

        loop = asyncio.get_running_loop()

        loop.set_exception_handler(
            _asyncio_exception_handler
        )

    except RuntimeError:
        pass

    print(
        "✅ Bot setup complete."
    )


# ============================================================================
# STARTUP HELPERS
# ============================================================================

async def start_core_tasks():
    """
    Start only tasks owned by core.bot.

    Kept as a separate function so tests and future startup code can call it
    without duplicating task-start logic.
    """

    if not status_guard.is_running():

        try:
            status_guard.start()
        except RuntimeError:
            pass

    if not loop_watchdog.is_running():

        try:
            loop_watchdog.start()
        except RuntimeError:
            pass


async def stop_core_tasks():
    """
    Stop core-owned background tasks cleanly.
    """

    if status_guard.is_running():
        status_guard.cancel()

    if loop_watchdog.is_running():
        loop_watchdog.cancel()


# ============================================================================
# RUNTIME HEALTH
# ============================================================================

def bot_runtime_status() -> dict[str, Any]:
    """
    Return a safe snapshot of bot runtime state.

    Useful for diagnostics/tests.
    """

    return {
        "ready": bot.is_ready(),
        "closed": bot.is_closed(),
        "guild_count": len(bot.guilds),
        "extension_count": len(bot.extensions),
        "cog_count": len(bot.cogs),
        "command_count": len(bot.commands),
        "slash_command_count": len(
            bot.tree.get_commands()
        ),
        "status_guard_running": status_guard.is_running(),
        "loop_watchdog_running": loop_watchdog.is_running(),
    }


# ============================================================================
# PUBLIC EXPORTS
# ============================================================================

__all__ = [
    # Bot
    "bot",
    "intents",

    # Configuration
    "PREFIX",
    "TOKEN",
    "VOUCH_CHANNEL_ID",

    # Shared helpers
    "send_log",
    "try_dm",
    "footer",
    "ts",
    "staff_check",

    # Invites
    "invite_cache",
    "cache_invites",

    # Circuit breaker
    "_circuit_ok",
    "_circuit_fail",
    "_circuit_success",

    # Cog loading
    "load_all_cogs",

    # Tasks
    "status_guard",
    "loop_watchdog",
    "_MANAGED_LOOPS",

    # Error handling
    "_asyncio_exception_handler",

    # Runtime
    "start_core_tasks",
    "stop_core_tasks",
    "bot_runtime_status",

    # Shared database state
    "_pending_vouches",
    "_seen_tx",
    "_AUTOBUY_SHOP_VIEW_REGISTERED",
    "load_data",
    "save_data",
    "_resolve_custom_emojis",
    "C",
]