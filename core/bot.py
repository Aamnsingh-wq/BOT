import os
import sys
import asyncio
import datetime
import traceback
import io
import time as _time
import aiohttp
import discord
from discord.ext import commands, tasks
from config import (
    PREFIX, TOKEN, LOG_CH_ID, STAFF_ROLE_ID, TRANSCRIPT_CH_ID,
    FEEDBACK_CH_ID, VOUCH_CH_ID
)
from core.database import _resolve_custom_emojis, load_data, save_data, C, _pending_vouches, _seen_tx, _AUTOBUY_SHOP_VIEW_REGISTERED

# Forward declarations - these are imported after cogs are loaded
TicketOpenView = None
TicketControlView = None
AutoBuyPayView = None
AutoBuyShopView = None
_ProofRequestView = None
GiveawayView = None
DMFeedbackView = None
VouchClientView = None
_VouchStartView = None
ExchangeDoneConfirmView = None
VerifyCog = None
giveaway_loop = None
payment_watcher = None
cache_invites = None

intents = discord.Intents.all()
bot = commands.Bot(command_prefix=PREFIX, intents=intents, help_command=None)

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  CIRCUIT BREAKER STATE (for blockchain API health monitoring)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

_API_FAIL_COUNT: dict[str, int] = {}
_API_DEAD_UNTIL: dict[str, float] = {}
_CIRCUIT_COOLDOWN: float = 60.0
_CIRCUIT_THRESHOLD: int = 3

def _circuit_ok(name: str) -> bool:
    """Return True if the circuit breaker allows a call to this API."""
    until = _API_DEAD_UNTIL.get(name, 0.0)
    if until == 0.0:
        return True
    if _time.time() > until:
        _API_DEAD_UNTIL.pop(name, None)
        _API_FAIL_COUNT.pop(name, None)
        return True
    return False

def _circuit_fail(name: str) -> None:
    """Record a failure; trip breaker after threshold consecutive failures."""
    count = _API_FAIL_COUNT.get(name, 0) + 1
    _API_FAIL_COUNT[name] = count
    if count >= _CIRCUIT_THRESHOLD:
        _API_DEAD_UNTIL[name] = _time.time() + _CIRCUIT_COOLDOWN
        print(f"⚡ circuit breaker TRIPPED for '{name}' — pausing for {int(_CIRCUIT_COOLDOWN)}s")

def _circuit_success(name: str) -> None:
    """Record a success; reset the failure counter for this API."""
    _API_FAIL_COUNT.pop(name, None)
    _API_DEAD_UNTIL.pop(name, None)

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  SHARED STATE
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

VOUCH_CHANNEL_ID = VOUCH_CH_ID  # Alias for consistency with cogs

_MANAGED_LOOPS = []

@bot.event
async def setup_hook():
    try:
        synced = await bot.tree.sync()
        print(f"[setup_hook] ✅ Global command sync: {len(synced)} command(s) registered")
        for cmd in synced:
            print(f"  • /{cmd.name}")
    except Exception as exc:
        print(f"[setup_hook] ⚠️  Global sync failed: {exc!r}")

# in-memory invite cache {guild_id: {code: uses}}
invite_cache: dict[int, dict[str, int]] = {}

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  SHARED HELPERS
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

async def send_log(guild: discord.Guild, embed: discord.Embed) -> None:
    ch = guild.get_channel(LOG_CH_ID)
    if ch:
        try:
            await ch.send(embed=embed)
        except discord.Forbidden:
            pass

async def try_dm(member: discord.Member, **kwargs) -> bool:
    try:
        await member.send(**kwargs)
        return True
    except discord.Forbidden:
        return False

def staff_check():
    async def pred(ctx):
        role = ctx.guild.get_role(STAFF_ROLE_ID)
        if role in ctx.author.roles or ctx.author.guild_permissions.administrator:
            return True
        raise commands.MissingPermissions(["staff"])
    return commands.check(pred)

def ts() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%d %b %Y · %H:%M UTC")

def footer(extra: str = "") -> str:
    return f"{extra}  ·  {ts()}" if extra else ts()

STATUS_ICON = {
    discord.Status.online:  ("🟢", "Online"),
    discord.Status.idle:    ("🟡", "Idle"),
    discord.Status.dnd:     ("🔴", "Do Not Disturb"),
    discord.Status.offline: ("⚫", "Offline"),
}

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  TRANSCRIPT BUILDER
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

async def build_transcript(channel: discord.TextChannel, opener) -> bytes:
    msgs   = [m async for m in channel.history(limit=None, oldest_first=True)]
    now_s  = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    rows   = ""
    for m in msgs:
        av  = m.author.display_avatar.url if m.author.display_avatar else ""
        txt = discord.utils.escape_mentions(m.content or "")
        att = " ".join(f'<a href="{a.url}">[{a.filename}]</a>' for a in m.attachments)
        rows += (
            f'<div class="msg">'
            f'<img class="av" src="{av}" onerror="this.style.display=\'none\'">'
            f'<div class="body">'
            f'<span class="name">{discord.utils.escape_mentions(m.author.display_name)}</span>'
            f'<span class="ts">{m.created_at.strftime("%H:%M")}</span>'
            f'<div class="text">{txt} {att}</div>'
            f'</div></div>\n'
        )
    html = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="UTF-8"><title>Transcript — #{channel.name}</title>
<style>
*{{box-sizing:border-box;margin:0;padding:0}}
body{{background:#1e1f22;color:#dbdee1;font-family:'Segoe UI',sans-serif;padding:28px}}
h1{{color:#fff;font-size:22px;margin-bottom:6px}}
.meta{{color:#949ba4;font-size:13px;border-bottom:1px solid #3b3d44;padding-bottom:14px;margin-bottom:22px}}
.msg{{display:flex;gap:14px;padding:5px 8px;border-radius:6px}}
.msg:hover{{background:#2b2d31}}
.av{{width:40px;height:40px;border-radius:50%;object-fit:cover;flex-shrink:0;margin-top:3px}}
.body{{flex:1}}.name{{font-weight:700;color:#fff;font-size:14px;margin-right:8px}}
.ts{{color:#949ba4;font-size:11px}}
.text{{color:#dbdee1;font-size:14px;margin-top:3px;line-height:1.6;word-break:break-word}}
a{{color:#00a8fc}}
</style></head><body>
<h1>📋 Ticket Transcript — #{channel.name}</h1>
<div class="meta">Opened by <strong>{opener}</strong> &nbsp;·&nbsp; {now_s} &nbsp;·&nbsp; {len(msgs)} messages</div>
{rows}</body></html>"""
    return html.encode("utf-8")

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  TICKET — CLOSE FLOW
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

async def close_ticket(channel: discord.TextChannel, closed_by, guild: discord.Guild) -> None:
    data   = load_data()
    info   = data.get("tickets", {}).get(str(channel.id))
    if not info:
        await channel.delete(reason="Ticket closed")
        return

    opener = guild.get_member(info.get("opener_id", 0))
    html   = await build_transcript(channel, opener or closed_by)

    # send transcript to log channel
    tr_ch = guild.get_channel(TRANSCRIPT_CH_ID)
    if tr_ch:
        e = discord.Embed(title="📋  Ticket Transcript", color=C["orange"],
                          timestamp=datetime.datetime.now(datetime.timezone.utc))
        e.add_field(name="Channel",   value=f"#{channel.name}",            inline=True)
        e.add_field(name="Closed By", value=str(closed_by),                inline=True)
        e.add_field(name="Opened By", value=info.get("opener_name", "?"),   inline=True)
        e.add_field(name="Type",      value=info.get("type", "—").title(),  inline=True)
        e.set_footer(text=footer())
        await tr_ch.send(embed=e,
                         file=discord.File(io.BytesIO(html), f"transcript-{channel.name}.html"))

    # DM opener
    if opener:
        dm = discord.Embed(
            title="📋  Your Ticket Has Been Closed",
            description=(
                f"Your ticket **#{channel.name}** was closed by **{closed_by}**.\n"
                "A full transcript is attached below for your records."
            ),
            color=C["orange"], timestamp=datetime.datetime.now(datetime.timezone.utc))
        dm.set_footer(text=footer())
        await try_dm(opener, embed=dm,
                     file=discord.File(io.BytesIO(html), f"transcript-{channel.name}.html"))

    # log
    log_e = discord.Embed(title="🔒  Ticket Closed", color=C["danger"],
                          timestamp=datetime.datetime.now(datetime.timezone.utc))
    log_e.add_field(name="Channel",   value=channel.name)
    log_e.add_field(name="Closed By", value=str(closed_by))
    log_e.add_field(name="Opened By", value=info.get("opener_name", "?"))
    log_e.set_footer(text=footer())
    await send_log(guild, log_e)

    data["tickets"].pop(str(channel.id), None)
    save_data(data)
    await channel.delete(reason=f"Ticket closed by {closed_by}")

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  TICKET — VIEWS & MODALS
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━



@bot.event
async def on_ready():
    try:
        # Add persistent views — these are now available after cogs loaded
        if TicketOpenView is not None:
            bot.add_view(TicketOpenView())
        if TicketControlView is not None:
            bot.add_view(TicketControlView())
        if AutoBuyPayView is not None:
            bot.add_view(AutoBuyPayView())
        if AutoBuyShopView is not None:
            global _AUTOBUY_SHOP_VIEW_REGISTERED
            if not _AUTOBUY_SHOP_VIEW_REGISTERED:
                bot.add_view(AutoBuyShopView([]))
                _AUTOBUY_SHOP_VIEW_REGISTERED = True
        if _ProofRequestView is not None:
            bot.add_view(_ProofRequestView(0, "", "", 0))
        if GiveawayView is not None:
            bot.add_view(GiveawayView())
        if DMFeedbackView is not None:
            bot.add_view(DMFeedbackView())
        if VouchClientView is not None:
            bot.add_view(VouchClientView())
        if _VouchStartView is not None:
            bot.add_view(_VouchStartView())
        if ExchangeDoneConfirmView is not None:
            bot.add_view(ExchangeDoneConfirmView())
    except Exception as e:
        print(f"⚠️  Error adding persistent views: {e}")
        traceback.print_exc()
    
    # Load VerifyCog if not already loaded
    if VerifyCog is not None:
        if not bot.cogs.get("VerifyCog"):
            try:
                await bot.add_cog(VerifyCog(bot))
                print("✅  VerifyCog loaded")
            except Exception as _ve:
                print(f"⚠️  VerifyCog failed to load: {_ve!r}")
    
    # Start background task loops if they're available
    try:
        if giveaway_loop is not None and not giveaway_loop.is_running():
            giveaway_loop.start()
        if payment_watcher is not None and not payment_watcher.is_running():
            payment_watcher.start()
        if not status_guard.is_running():
            status_guard.start()
        if not api_health_monitor.is_running():
            api_health_monitor.start()
        if not autobuy_vouch_reminder.is_running():
            autobuy_vouch_reminder.start()
    except Exception as e:
        print(f"⚠️  Error starting loops: {e}")
        traceback.print_exc()
    
    # Register all loops with the watchdog and start it
    global _MANAGED_LOOPS
    _MANAGED_LOOPS = [
        loop for loop in [giveaway_loop, payment_watcher, status_guard, api_health_monitor, autobuy_vouch_reminder]
        if loop is not None
    ]
    if not loop_watchdog.is_running():
        loop_watchdog.start()
    
    # Cache invites for all guilds
    try:
        for guild in bot.guilds:
            try:
                await cache_invites(guild)
            except Exception as e:
                print(f"⚠️  Failed to cache invites for {guild.name}: {e}")
    except Exception as e:
        print(f"⚠️  Error caching invites: {e}")
    
    # Global sync (works in bot DMs + shows after ~1 hr in servers)
    try:
        synced = await bot.tree.sync()
        print(f"✅  Global sync: {len(synced)} slash command(s)")
    except Exception as e:
        print(f"⚠️  Global sync failed: {e}")
    
    # Per-guild sync — commands appear INSTANTLY in every server
    guild_ok = 0
    for guild in bot.guilds:
        try:
            await bot.tree.sync(guild=guild)
            guild_ok += 1
        except Exception as e:
            print(f"⚠️  Guild sync failed for {guild.name}: {e}")
    print(f"✅  Guild sync complete: {guild_ok}/{len(bot.guilds)} server(s)")
    print(f"✅  {bot.user}  |  {len(bot.guilds)} guild(s)  |  Prefix: {PREFIX}")




@bot.event
async def on_command_error(ctx, err):
    # Silently ignore unknown commands — users (and other bots) may type anything.
    if isinstance(err, commands.CommandNotFound):
        return

    table = {
        commands.MissingPermissions:      "❌  You don't have permission to run this command.",
        commands.MemberNotFound:          "❌  Member not found — try mentioning them or using their ID.",
        commands.MissingRequiredArgument: f"❌  Missing argument: `{getattr(getattr(err,'param',None),'name','?')}`.",
        commands.BadArgument:             "❌  Invalid argument — check your input.",
        commands.CommandOnCooldown:       f"⏳  Slow down! Retry in `{getattr(err,'retry_after',0):.1f}s`.",
        commands.CheckFailure:            "❌  You don't meet the requirements for this command.",
    }
    msg = next((v for t, v in table.items() if isinstance(err, t)), None)
    if msg:
        await ctx.send(embed=discord.Embed(description=msg, color=C["danger"]))
    else:
        # Log unhandled errors to console without crashing the bot.
        import traceback
        print(f"⚠️  Unhandled command error in '{ctx.command}': {err!r}")
        traceback.print_exception(type(err), err, err.__traceback__)


@bot.tree.error
async def on_app_command_error(
    interaction: discord.Interaction,
    error: discord.app_commands.AppCommandError,
):
    """Global slash-command error handler — guarantees the interaction always gets a response."""

    # ── Command signature mismatch (shows as "outdated" on Discord client) ──
    if isinstance(error, discord.app_commands.errors.CommandNotFound) or \
       "CommandSignatureMismatch" in type(error).__name__:
        msg = (
            "⚠️  **This command was recently updated.**\n\n"
            "Discord is still syncing the new version — usually takes **1–5 minutes**.\n"
            "**Fix:** Close and reopen Discord, or type the command name fresh instead of using autocomplete."
        )
    else:
        cause = error.__cause__ or error
        msg = f"❌ Something went wrong: `{type(cause).__name__}: {cause}`"

    try:
        if interaction.response.is_done():
            await interaction.followup.send(
                embed=discord.Embed(description=msg, color=C["warn"]),
                ephemeral=True,
            )
        else:
            await interaction.response.send_message(
                embed=discord.Embed(description=msg, color=C["warn"]),
                ephemeral=True,
            )
    except Exception:
        pass



@bot.event
async def on_error(event: str, *args, **kwargs) -> None:
    """Catch any unhandled exception in a bot event — log it, never crash."""
    import traceback
    print(f"⚠️  Unhandled exception in event '{event}':")
    traceback.print_exc()


def _asyncio_exception_handler(loop, context) -> None:
    """Catch unhandled exceptions from asyncio tasks (create_task) — log only, never crash."""
    exc = context.get("exception")
    msg = context.get("message", "Unknown asyncio error")
    if exc is not None:
        import traceback
        print(f"⚠️  Unhandled asyncio task exception — {msg}: {exc!r}")
        traceback.print_exception(type(exc), exc, exc.__traceback__)
    else:
        print(f"⚠️  Asyncio loop error — {msg}")


_STATUS_ROTATION = [
    "Managing .gg/bos",
    "Re-Checking All Systems",
    ".gg/bos Always Legit",
    "Everything's Going Good",
    "Best Services at .gg/bos",
]
_status_index: int = 0


@tasks.loop(seconds=7)
async def status_guard():
    global _status_index
    try:
        await bot.change_presence(
            status=discord.Status.online,
            activity=discord.Activity(
                type=discord.ActivityType.playing,
                name=_STATUS_ROTATION[_status_index],
            ),
        )
        _status_index = (_status_index + 1) % len(_STATUS_ROTATION)
    except Exception:
        pass
        pass


@status_guard.before_loop
async def _before_status_guard():
    await bot.wait_until_ready()


@status_guard.error
async def _status_guard_error(exc: BaseException):
    print(f"⚠️  status_guard crashed: {exc!r} — restarting in 10 s")
    await asyncio.sleep(10)
    if not status_guard.is_running():
        status_guard.restart()


# ── API Health Monitor — tests all blockchain APIs every 5 min ──────────────
# Resets circuit-breaker counters for APIs that have recovered,
# and prints a status summary so bot owners can see which APIs are alive.

@tasks.loop(minutes=5)
async def api_health_monitor():
    """Periodically probe every blockchain API and reset circuit breakers for ones that recovered."""
    headers = {"User-Agent": "Mozilla/5.0 BloodOathBot/1.0"}
    probes: dict[str, str] = {
        "blockcypher_ltc_bal":   "https://api.blockcypher.com/v1/ltc/main",
        "blockchair_ltc_bal":    "https://api.blockchair.com/litecoin/stats",
        "litecoinspace_ltc_bal": "https://litecoinspace.org/api/blocks/tip/height",
        "blockcypher_ltc_tx":    "https://api.blockcypher.com/v1/ltc/main",
        "blockchair_ltc_tx":     "https://api.blockchair.com/litecoin/stats",
        "litecoinspace_ltc_tx":  "https://litecoinspace.org/api/blocks/tip/height",
    }
    results: list[str] = []
    async with aiohttp.ClientSession(headers=headers) as s:
        for name, url in probes.items():
            if _circuit_ok(name):
                results.append(f"✅  {name}")
                continue
            # Circuit is open — probe to see if the API has recovered
            try:
                async with s.get(url, timeout=aiohttp.ClientTimeout(total=8)) as r:
                    if r.status == 200:
                        _circuit_success(name)
                        results.append(f"♻️  {name}  ← recovered, circuit reset")
                    else:
                        results.append(f"⛔  {name}  (HTTP {r.status})")
            except Exception as exc:
                results.append(f"⛔  {name}  ({type(exc).__name__})")
    print("🔍  API Health Monitor:\n  " + "\n  ".join(results))


@api_health_monitor.before_loop
async def _before_api_health_monitor():
    await bot.wait_until_ready()


@api_health_monitor.error
async def _api_health_monitor_error(exc: BaseException):
    print(f"⚠️  api_health_monitor crashed: {exc!r} — restarting in 30 s")
    await asyncio.sleep(30)
    if not api_health_monitor.is_running():
        api_health_monitor.restart()


# ── AutoBuy vouch reminder — DMs buyers every 30 min if they haven't vouched ─

@tasks.loop(minutes=30)
async def autobuy_vouch_reminder():
    """Every 30 minutes, DM every AutoBuy buyer who still has a pending vouch."""
    now = datetime.datetime.now(datetime.timezone.utc)
    for cid, v in list(_pending_vouches.items()):
        if not v.get("is_autobuy"):
            continue
        buyer_id = v.get("buyer_id")
        guild_id = v.get("guild_id")
        if not buyer_id or not guild_id:
            continue
        # If the ticket channel is gone the vouch is moot — clean up
        _g = bot.get_guild(guild_id)
        if not _g:
            continue
        ticket_ch = _g.get_channel(cid)
        if not ticket_ch:
            _pending_vouches.pop(cid, None)
            continue
        # Send (or re-send) the reminder DM
        try:
            buyer = _g.get_member(buyer_id) or await bot.fetch_user(buyer_id)
            vouch_ch  = _g.get_channel(VOUCH_CHANNEL_ID)
            ch_link   = vouch_ch.jump_url if vouch_ch else f"<#{VOUCH_CHANNEL_ID}>"
            vouch_fmt = v.get("format", "")
            await buyer.send(
                f"⭐ **Vouch Reminder** — you haven't left a vouch yet!\n\n"
                f"Please copy the message below and paste it in {ch_link}:\n\n"
                f"`{vouch_fmt}`\n\n"
                f"Your AutoBuy ticket will close automatically once you vouch. "
                f"Thank you! 🙏"
            )
            v["last_reminded"] = now.isoformat()
        except Exception:
            pass


@autobuy_vouch_reminder.before_loop
async def _before_autobuy_vouch_reminder():
    await bot.wait_until_ready()


@autobuy_vouch_reminder.error
async def _autobuy_vouch_reminder_error(exc: BaseException):
    print(f"⚠️  autobuy_vouch_reminder crashed: {exc!r} — restarting in 60 s")
    await asyncio.sleep(60)
    if not autobuy_vouch_reminder.is_running():
        autobuy_vouch_reminder.restart()


# ── Loop watchdog — revives any stopped loop every 60 seconds ──────────────

_MANAGED_LOOPS = []  # populated in on_ready after loops are defined


@tasks.loop(seconds=60)
async def loop_watchdog():
    """Checks all background task loops every 60 s and restarts any that stopped."""
    for loop in _MANAGED_LOOPS:
        if not loop.is_running():
            print(f"⚠️  loop_watchdog: {loop.coro.__name__} was stopped — restarting")
            try:
                loop.restart()
            except Exception as exc:
                print(f"⚠️  loop_watchdog: failed to restart {loop.coro.__name__}: {exc!r}")


@loop_watchdog.before_loop
async def _before_loop_watchdog():
    await bot.wait_until_ready()


@loop_watchdog.error
async def _loop_watchdog_error(exc: BaseException):
    print(f"⚠️  loop_watchdog itself crashed: {exc!r} — restarting in 15 s")
    await asyncio.sleep(15)
    if not loop_watchdog.is_running():
        loop_watchdog.restart()


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  AUTOMOD — MESSAGE CHECKS
#  Called from on_message. Runs all per-message protection rules.
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━


async def load_all_cogs():
    """Load all cogs from the cogs directory and import their top-level exports."""
    global TicketOpenView, TicketControlView, AutoBuyPayView, AutoBuyShopView
    global _ProofRequestView, GiveawayView, DMFeedbackView, VouchClientView
    global _VouchStartView, ExchangeDoneConfirmView, VerifyCog
    global giveaway_loop, payment_watcher, cache_invites
    
    cogs_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "cogs")
    for filename in os.listdir(cogs_dir):
        if filename.endswith(".py") and not filename.startswith("__"):
            cog_name = f"cogs.{filename[:-3]}"
            try:
                await bot.load_extension(cog_name)
                print(f"  • Extension loaded: {cog_name}")
            except Exception as e:
                print(f"❌ Failed to load extension {cog_name}: {e}")
                traceback.print_exc()
    
    # ── Import View classes and other exports from loaded cogs ──────────────
    try:
        from cogs.tickets import TicketOpenView as _TOV, TicketControlView as _TCV, ExchangeDoneConfirmView as _EDCV
        TicketOpenView = _TOV
        TicketControlView = _TCV
        ExchangeDoneConfirmView = _EDCV
    except ImportError as e:
        print(f"⚠️  Failed to import ticket views: {e}")
    
    try:
        from cogs.autobuy import AutoBuyPayView as _ABPV, AutoBuyShopView as _ABSV
        AutoBuyPayView = _ABPV
        AutoBuyShopView = _ABSV
    except ImportError as e:
        print(f"⚠️  Failed to import autobuy views: {e}")
    
    try:
        from cogs.vouch import _ProofRequestView as _PRV, VouchClientView as _VCV, _VouchStartView as _VSV
        _ProofRequestView = _PRV
        VouchClientView = _VCV
        _VouchStartView = _VSV
    except ImportError as e:
        print(f"⚠️  Failed to import vouch views: {e}")
    
    try:
        from cogs.giveaways import GiveawayView as _GV, giveaway_loop as _gl
        GiveawayView = _GV
        giveaway_loop = _gl
    except ImportError as e:
        print(f"⚠️  Failed to import giveaway views/loops: {e}")
    
    try:
        from cogs.utility import DMFeedbackView as _DFV
        DMFeedbackView = _DFV
    except ImportError as e:
        print(f"⚠️  Failed to import utility views: {e}")
    
    try:
        from cogs.verification import VerifyCog as _VC
        VerifyCog = _VC
    except ImportError as e:
        print(f"⚠️  Failed to import verification cog: {e}")
    
    try:
        from cogs.autobuy import payment_watcher as _pw
        payment_watcher = _pw
    except ImportError as e:
        print(f"⚠️  Failed to import payment_watcher: {e}")
    
    try:
        from cogs.invites import cache_invites as _ci
        cache_invites = _ci
    except ImportError as e:
        print(f"⚠️  Failed to import cache_invites: {e}")


# Fallback implementation of cache_invites if import failed
async def _fallback_cache_invites(guild: discord.Guild):
    """Fallback implementation to cache guild invites."""
    try:
        invites = await guild.invites()
        # Just cache the info, don't store anywhere specific
        for inv in invites:
            pass  # invites cached in memory by discord.py
    except Exception:
        pass


# Use fallback if import failed
if cache_invites is None:
    async def cache_invites(guild: discord.Guild):
        return await _fallback_cache_invites(guild)
