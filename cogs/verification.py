import discord
from discord import app_commands
from discord.ext import commands, tasks
import datetime
import io
import asyncio
import sqlite3
import json
import aiohttp
from pathlib import Path
import time as _tm

_VPOLL: int   = 15
_VTOUT: int   = 3600

_VLTC_API  = "https://litecoinspace.org/api"
_VSOL_RPCS = [
    "https://api.mainnet-beta.solana.com",
    "https://rpc.ankr.com/solana",
    "https://solana-mainnet.rpc.extrnode.com",
]
_VDB_PATH = Path("verify.db")
_VHDR     = {"User-Agent": "BOSBot-Verify/2.0", "Accept": "application/json"}

_VCOIN_META = {
    "LTC": {
        "name": "Litecoin", "emoji": "\U0001fa99", "color": 0xBFBFBF,
        "explorer": "https://blockchair.com/litecoin/transaction/{}",
        "gif_ok": "https://media.tenor.com/GSScrv5MmLkAAAAC/ltc-litecoin.gif",
    },
    "SOL": {
        "name": "Solana", "emoji": "\u25ce", "color": 0x9945FF,
        "explorer": "https://solscan.io/tx/{}",
        "gif_ok": "https://media.tenor.com/OZXOSTQFGYwAAAAC/solana-sol.gif",
    },
}
_VGIF_PICKER   = "https://media.tenor.com/YTPpyYYp7S0AAAAC/loading.gif"
_VGIF_SUCCESS  = "https://media.tenor.com/W9CkYCXD-wkAAAAC/verified-check.gif"
_VGIF_TIMEOUT  = "https://media.tenor.com/8Y9aX16yp4QAAAAC/loading-buffering.gif"
_VGIF_SCANNING = "https://media.tenor.com/ygI4VW-TBX4AAAAC/scanning.gif"
_VGIF_WARN     = "https://media.tenor.com/wIJ1RsF17rEAAAAC/wait-waiting.gif"

# -- SQLite helpers --------------------------------------------------------

def _vdb_open():
    conn = sqlite3.connect(_VDB_PATH, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.row_factory = sqlite3.Row
    return conn

def _vdb_setup():
    with _vdb_open() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS verifications (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id         INTEGER NOT NULL,
                guild_id        INTEGER,
                channel_id      INTEGER NOT NULL,
                coin            TEXT    NOT NULL,
                wallet          TEXT    NOT NULL,
                start_time      REAL    NOT NULL,
                status          TEXT    NOT NULL DEFAULT 'pending',
                tx_hash         TEXT,
                detected_amount REAL,
                completed_at    REAL,
                created_at      REAL    NOT NULL
            )
        """)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_verify_status ON verifications (status)"
        )
        try:
            conn.execute("ALTER TABLE verifications ADD COLUMN detected_amount REAL")
        except sqlite3.OperationalError:
            pass
        conn.commit()
    print("[verify-db] Database ready:", _VDB_PATH.resolve())

def _vdb_insert(user_id, guild_id, channel_id, coin, wallet):
    import time as _tm
    now = _tm.time()
    with _vdb_open() as conn:
        cur = conn.execute(
            "INSERT INTO verifications "
            "(user_id,guild_id,channel_id,coin,wallet,start_time,status,created_at) "
            "VALUES (?,?,?,?,?,?,'pending',?)",
            (user_id, guild_id, channel_id, coin, wallet, now, now),
        )
        conn.commit()
        return cur.lastrowid

def _vdb_complete(sid, tx_hash, detected_amount):
    import time as _tm
    with _vdb_open() as conn:
        conn.execute(
            "UPDATE verifications SET status='completed',tx_hash=?,detected_amount=?,completed_at=? WHERE id=?",
            (tx_hash, detected_amount, _tm.time(), sid),
        )
        conn.commit()

def _vdb_expire(sid):
    with _vdb_open() as conn:
        conn.execute("UPDATE verifications SET status='expired' WHERE id=?", (sid,))
        conn.commit()

def _vdb_cancel(sid):
    import time as _tm
    with _vdb_open() as conn:
        conn.execute(
            "UPDATE verifications SET status='cancelled',completed_at=? WHERE id=?",
            (_tm.time(), sid),
        )
        conn.commit()

def _vdb_pending():
    with _vdb_open() as conn:
        return conn.execute("SELECT * FROM verifications WHERE status='pending'").fetchall()

def _vdb_tx_exists(tx_hash):
    with _vdb_open() as conn:
        return bool(conn.execute(
            "SELECT 1 FROM verifications WHERE tx_hash=? LIMIT 1", (tx_hash,)
        ).fetchone())

def _vdb_has_pending(user_id):
    with _vdb_open() as conn:
        return bool(conn.execute(
            "SELECT 1 FROM verifications WHERE user_id=? AND status='pending' LIMIT 1",
            (user_id,),
        ).fetchone())

# -- Blockchain helpers ----------------------------------------------------

async def _verify_ltc_txs(addr):
    try:
        async with aiohttp.ClientSession(headers=_VHDR) as s:
            async with s.get(f"{_VLTC_API}/address/{addr}/txs",
                             timeout=aiohttp.ClientTimeout(total=10)) as r:
                if r.status == 200:
                    raw = await r.json()
                    out = []
                    for tx in (raw or []):
                        recv = sum(
                            v.get("value", 0) for v in tx.get("vout", [])
                            if v.get("scriptpubkey_address", "").lower() == addr.lower()
                        )
                        if recv <= 0:
                            continue
                        st = tx.get("status", {})
                        out.append({
                            "txid":      tx.get("txid", ""),
                            "amount":    recv / 1e8,
                            "timestamp": st.get("block_time") or 0,
                            "confirmed": st.get("confirmed", False),
                        })
                    return out
    except Exception as exc:
        print(f"[verify] LTC LitecoinSpace error: {exc!r}")
    try:
        async with aiohttp.ClientSession(headers=_VHDR) as s:
            async with s.get(
                f"https://api.blockcypher.com/v1/ltc/main/addrs/{addr}/full?limit=50",
                timeout=aiohttp.ClientTimeout(total=12),
            ) as r:
                if r.status == 200:
                    j = await r.json()
                    out = []
                    for tx in j.get("txs", []):
                        recv = sum(
                            o.get("value", 0) for o in tx.get("outputs", [])
                            if addr in o.get("addresses", [])
                        )
                        if recv <= 0:
                            continue
                        try:
                            ts = datetime.datetime.fromisoformat(
                                tx.get("received", "").replace("Z", "+00:00")
                            ).timestamp()
                        except Exception:
                            ts = 0.0
                        out.append({
                            "txid":      tx.get("hash", ""),
                            "amount":    recv / 1e8,
                            "timestamp": ts,
                            "confirmed": tx.get("confirmations", 0) > 0,
                        })
                    return out
    except Exception as exc:
        print(f"[verify] LTC BlockCypher error: {exc!r}")
    return []

async def _verify_sol_rpc(method, params, timeout=12):
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    for url in _VSOL_RPCS:
        try:
            async with aiohttp.ClientSession() as s:
                async with s.post(url, json=body,
                                  timeout=aiohttp.ClientTimeout(total=timeout)) as r:
                    j = await r.json()
                    if j.get("result") is not None:
                        return j
        except Exception:
            continue
    return None

async def _verify_sol_txs(addr, since_ts):
    j = await _verify_sol_rpc(
        "getSignaturesForAddress",
        [addr, {"limit": 25, "commitment": "confirmed"}],
    )
    if not j:
        return []
    out = []
    for sig_info in j.get("result", []):
        sig = sig_info.get("signature", "")
        bt  = sig_info.get("blockTime") or 0
        if bt and bt < since_ts:
            break
        tx_j = await _verify_sol_rpc(
            "getTransaction",
            [sig, {"encoding": "json", "commitment": "confirmed",
                   "maxSupportedTransactionVersion": 0}],
            timeout=15,
        )
        if not tx_j:
            continue
        tx   = tx_j.get("result") or {}
        meta = tx.get("meta") or {}
        accs = (tx.get("transaction") or {}).get("message", {}).get("accountKeys", [])
        pre  = meta.get("preBalances",  [])
        post = meta.get("postBalances", [])
        recv = 0.0
        for idx, acc in enumerate(accs):
            key = acc.get("pubkey", acc) if isinstance(acc, dict) else acc
            if key == addr and idx < len(pre) and idx < len(post):
                delta = post[idx] - pre[idx]
                if delta > 0:
                    recv = delta / 1e9
                break
        if recv > 0:
            sc = sig_info.get("confirmationStatus", "")
            out.append({"sig": sig, "amount": recv, "timestamp": bt,
                        "confirmed": sc in ("confirmed", "finalized")})
    return out

# -- Cancel session view ---------------------------------------------------
# Each /verify session gets its own instance bound to that session's sid.
# The button custom_id is static ("vcancel:btn") — safe because discord.py
# routes non-persistent view interactions by message_id, not custom_id alone.
#
# Collision note: /verify watches each user's personal saved address
# (user_data.json[uid]["ltc/sol"]).  AutoBuy payment_watcher watches the
# shop's own SHOP_WALLETS addresses.  These are always different addresses,
# so the two detectors are fully independent and cannot double-fire.

class _CancelVerifyView(discord.ui.View):
    def __init__(self, cog, sid: int):
        super().__init__(timeout=_VTOUT)  # same lifetime as the session
        self.cog = cog
        self.sid = sid

    @discord.ui.button(label="🚫  Cancel Session",
                       style=discord.ButtonStyle.danger,
                       custom_id="vcancel:btn")
    async def cancel_btn(self, interaction: discord.Interaction,
                         _btn: discord.ui.Button):
        sid = self.sid

        # Stop view immediately so double-clicks are ignored
        self.stop()

        # Mark session cancelled in DB — monitor skips it on next tick
        _vdb_cancel(sid)

        # Remove from cog's tracking dicts
        self.cog._status_msgs.pop(sid, None)
        self.cog._cancel_views.pop(sid, None)

        print(f"[verify] Session #{sid} cancelled by user {interaction.user.id}")

        # Retrieve the coin name for the embed
        coin = "?"
        try:
            with _vdb_open() as conn:
                row = conn.execute(
                    "SELECT coin FROM verifications WHERE id=?", (sid,)
                ).fetchone()
            if row:
                coin = row["coin"]
        except Exception:
            pass

        # After a component interaction you MUST respond within 3 s.
        # edit_original_response() both acknowledges the click AND updates
        # the message in one shot — no separate defer() needed.
        try:
            await interaction.response.edit_message(
                embed=self.cog._cancelled_embed(coin, sid),
                view=None,
            )
        except Exception:
            # Fallback: if already acknowledged somehow, use followup edit
            try:
                await interaction.message.edit(
                    embed=self.cog._cancelled_embed(coin, sid),
                    view=None,
                )
            except Exception:
                pass

    async def on_timeout(self):
        # Session timed out through the monitor loop — just clean up silently
        self.cog._cancel_views.pop(self.sid, None)


# -- Coin picker view ------------------------------------------------------

class _VerifyCoinPickerView(discord.ui.View):
    def __init__(self, cog):
        super().__init__(timeout=120)
        self.cog = cog

    @discord.ui.button(label="\U0001fa99  Litecoin  (LTC)",
                       style=discord.ButtonStyle.secondary, custom_id="vpick_ltc")
    async def pick_ltc(self, interaction: discord.Interaction, _btn: discord.ui.Button):
        await self._launch(interaction, "LTC")

    @discord.ui.button(label="\u25ce  Solana  (SOL)",
                       style=discord.ButtonStyle.primary, custom_id="vpick_sol")
    async def pick_sol(self, interaction: discord.Interaction, _btn: discord.ui.Button):
        await self._launch(interaction, "SOL")

    async def _launch(self, interaction: discord.Interaction, coin: str):
        # Acknowledge the button click immediately — Discord requires a response
        # within 3 seconds or it shows "Application did not respond".
        await interaction.response.defer()
        self.stop()
        for item in self.children:
            item.disabled = True
        try:
            await interaction.message.edit(view=self)
        except Exception:
            pass
        await self.cog._begin_session(interaction, coin)

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True

# -- VerifyCog -------------------------------------------------------------

class VerifyCog(commands.Cog):
    def __init__(self, bot_instance):
        self.bot             = bot_instance
        self._seen_hashes    = set()
        self._status_msgs    = {}
        self._cancel_views   = {}   # sid -> _CancelVerifyView
        _vdb_setup()
        self._load_seen()
        self.monitor.start()
        print(f"[verify] VerifyCog ready -- poll every {_VPOLL}s")

    def _get_user_wallet(self, user_id: int, coin: str) -> str | None:
        ud = load_user_data()
        return ud.get(str(user_id), {}).get(coin.lower())

    def _load_seen(self):
        with _vdb_open() as conn:
            rows = conn.execute(
                "SELECT tx_hash FROM verifications WHERE tx_hash IS NOT NULL"
            ).fetchall()
        for row in rows:
            self._seen_hashes.add(row["tx_hash"])
        print(f"[verify-db] Loaded {len(self._seen_hashes)} known tx hashes")

    def cog_unload(self):
        self.monitor.cancel()

    @app_commands.command(name="verify",
                          description="Verify a crypto payment -- watch the shared wallet for LTC or SOL")
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def slash_verify(self, i: discord.Interaction):
        await i.response.defer(ephemeral=False)
        print(f"[verify] /verify -- user {i.user.id} ({i.user})")
        if _vdb_has_pending(i.user.id):
            e = discord.Embed(
                title="Active Session Already Running",
                description="You already have an active verification session.\nWait for it to complete or time out (max 1 hour).",
                color=0xFEE75C,
            )
            e.set_image(url=_VGIF_WARN)
            e.set_footer(text="Your current session is still being monitored")
            await i.followup.send(embed=e, ephemeral=True)
            return
        ltc_w = self._get_user_wallet(i.user.id, "LTC")
        sol_w = self._get_user_wallet(i.user.id, "SOL")
        if not ltc_w and not sol_w:
            await i.followup.send(embed=discord.Embed(
                title="No Addresses Saved",
                description=(
                    "You haven't saved a LTC or SOL address yet.\n\n"
                    "Use `/setltc <address>` to save your Litecoin address, or\n"
                    "`/setsol <address>` to save your Solana address, then run `/verify` again."
                ),
                color=0xED4245,
            ), ephemeral=True)
            return
        picker = discord.Embed(
            title="\U0001f4b3  Payment Verification",
            description=(
                "**Choose which coin you want to monitor.**\n\n"
                "The bot watches **your own saved wallet address** and confirms "
                "any incoming payment automatically within **15 seconds** of arrival."
            ),
            color=0x5865F2,
        )
        picker.set_image(url=_VGIF_PICKER)
        if ltc_w:
            picker.add_field(name="\U0001fa99  Litecoin (LTC)",
                             value=f"Fast · Low fees\n`{ltc_w[:24]}...`", inline=True)
        if sol_w:
            picker.add_field(name="\u25ce  Solana (SOL)",
                             value=f"Near-instant · Very low fees\n`{sol_w[:24]}...`", inline=True)
        picker.set_footer(text="Picker expires in 2 minutes · Monitoring your personal address")
        picker.timestamp = datetime.datetime.now(datetime.timezone.utc)
        await i.followup.send(embed=picker, view=_VerifyCoinPickerView(self))

    async def _begin_session(self, interaction: discord.Interaction, coin: str):
        wallet = self._get_user_wallet(interaction.user.id, coin)
        if not wallet:
            await interaction.followup.send(embed=discord.Embed(
                title=f"No {coin} Address Saved",
                description=(
                    f"You don't have a {coin} address saved.\n"
                    f"Use `/set{coin.lower()}` to save one, then run `/verify` again."
                ),
                color=0xED4245,
            ), ephemeral=True)
            return
        sid = _vdb_insert(
            interaction.user.id, interaction.guild_id,
            interaction.channel_id, coin, wallet,
        )
        print(f"[verify] Session #{sid} started -- user={interaction.user.id} "
              f"coin={coin} wallet={wallet[:24]}...")
        view  = _CancelVerifyView(self, sid)
        embed = self._watching_embed(coin, wallet, sid, 0)
        ch    = interaction.channel
        try:
            msg = await ch.send(embed=embed, view=view) if ch \
                  else await interaction.followup.send(embed=embed, view=view, wait=True)
        except Exception:
            msg = await interaction.followup.send(embed=embed, view=view, wait=True)
        self._status_msgs[sid]  = msg
        self._cancel_views[sid] = view

    def _watching_embed(self, coin, wallet, sid, elapsed):
        meta = _VCOIN_META[coin]
        remaining = max(_VTOUT - elapsed, 0)
        mins, sec = divmod(remaining, 60)
        e = discord.Embed(
            title=f"{meta['emoji']}  Watching for {meta['name']} Payment",
            color=meta["color"],
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        e.set_image(url=_VGIF_SCANNING)
        e.add_field(name="Send to This Wallet Address",
                    value=f"```\n{wallet}\n```", inline=False)
        e.add_field(name="Time Remaining", value=f"`{mins}m {sec:02d}s`", inline=True)
        e.add_field(name="Poll Interval",  value=f"`every {_VPOLL}s`",    inline=True)
        e.add_field(name="Session",        value=f"`#{sid}`",              inline=True)
        e.add_field(name="How It Works",
                    value="Any incoming tx received **after** you ran `/verify` is detected automatically.",
                    inline=False)
        e.set_footer(text=f"Monitoring blockchain - Session #{sid} - every {_VPOLL}s")
        return e

    def _success_embed(self, coin, amount, tx_hash, user, usd_value: float | None = None):
        meta    = _VCOIN_META[coin]
        ex_url  = meta["explorer"].format(tx_hash)
        mention = user.mention if hasattr(user, "mention") else f"<@{user.id}>"
        if usd_value and usd_value > 0:
            amount_str = f"`{amount:.8f} {coin}`\n≈ **${usd_value:,.2f} USD**"
        else:
            amount_str = f"`{amount:.8f} {coin}`"
        e = discord.Embed(
            title="Payment Verified!",
            description=f"🎉 {mention} -- your **{meta['name']}** payment has been confirmed!",
            color=0x57F287,
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        e.set_image(url=_VGIF_SUCCESS)
        e.set_thumbnail(url=meta["gif_ok"])
        e.add_field(name="Amount Received", value=amount_str,           inline=True)
        e.add_field(name="Network",         value=f"`{meta['name']}`",  inline=True)
        e.add_field(name="Status",          value="`Confirmed`",        inline=True)
        e.add_field(name="Transaction",
                    value=f"[View on Explorer]({ex_url})\n`{tx_hash[:40]}...`",
                    inline=False)
        e.set_footer(text="Verification complete -- thank you!")
        return e

    def _timeout_embed(self, coin):
        meta = _VCOIN_META[coin]
        e = discord.Embed(
            title="Verification Timed Out",
            description=(f"No **{meta['name']}** payment detected within "
                         f"**{_VTOUT // 60} minutes**.\n\nRun `/verify` again when ready."),
            color=0xED4245,
        )
        e.set_image(url=_VGIF_TIMEOUT)
        e.set_footer(text="Session expired - Run /verify to start a new session")
        return e

    def _cancelled_embed(self, coin, sid):
        meta = _VCOIN_META.get(coin, {"name": coin, "emoji": "💳", "color": 0x99AAB5})
        e = discord.Embed(
            title="Session Cancelled",
            description=(
                f"Your **{meta['name']}** verification session has been cancelled.\n\n"
                "No payment has been recorded.\n"
                "Run `/verify` again whenever you're ready."
            ),
            color=0x99AAB5,
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        e.set_footer(text=f"Session #{sid} cancelled by user")
        return e

    @tasks.loop(seconds=_VPOLL)
    async def monitor(self):
        import time as _tm
        pending = _vdb_pending()
        if not pending:
            return
        now = _tm.time()
        print(f"[verify-monitor] Tick -- {len(pending)} session(s) at "
              f"{datetime.datetime.utcnow().strftime('%H:%M:%S')} UTC")
        by_wallet = {}
        for row in pending:
            key = (row["coin"], row["wallet"])
            by_wallet.setdefault(key, []).append(row)

        for (coin, wallet), sessions in by_wallet.items():
            oldest = min(s["start_time"] for s in sessions)
            print(f"[verify-monitor]   Fetching {coin} txs for {wallet[:24]}...")
            try:
                if coin == "LTC":
                    txs = await _verify_ltc_txs(wallet)
                    txs = [t for t in txs if t["timestamp"] == 0 or t["timestamp"] >= oldest]
                elif coin == "SOL":
                    txs = await _verify_sol_txs(wallet, oldest)
                else:
                    continue
            except Exception as exc:
                print(f"[verify-monitor] {coin} fetch error: {exc!r}")
                continue
            print(f"[verify-monitor]   {coin}: {len(txs)} candidate tx(s)")

            for session in sessions:
                sid        = session["id"]
                start_time = session["start_time"]
                elapsed    = int(now - start_time)
                user_id    = session["user_id"]

                if elapsed >= _VTOUT:
                    _vdb_expire(sid)
                    msg = self._status_msgs.pop(sid, None)
                    cv  = self._cancel_views.pop(sid, None)
                    if cv:
                        cv.stop()
                    await self._post_timeout(msg, session)
                    print(f"[verify-monitor] Session #{sid} expired (user {user_id})")
                    continue

                matched = None
                for tx in txs:
                    tx_id = tx.get("txid") or tx.get("sig", "")
                    if not tx_id:
                        continue
                    ts = tx.get("timestamp", 0)
                    if ts and ts < start_time:
                        continue
                    if tx_id in self._seen_hashes or _vdb_tx_exists(tx_id):
                        continue
                    matched = tx
                    break

                if matched:
                    tx_id  = matched.get("txid") or matched.get("sig", "")
                    amount = matched.get("amount", 0.0)
                    self._seen_hashes.add(tx_id)
                    _vdb_complete(sid, tx_id, amount)
                    msg = self._status_msgs.pop(sid, None)
                    cv  = self._cancel_views.pop(sid, None)
                    if cv:
                        cv.stop()
                    print(f"[verify-monitor] Session #{sid} verified! tx={tx_id[:24]}... "
                          f"amount={amount:.8f} {coin} user={user_id}")
                    await self._post_success(msg, session, tx_id, amount)
                else:
                    print(f"[verify-monitor]   Session #{sid}: no new tx (elapsed {elapsed}s)")
                    await self._edit_status(sid, coin, wallet, elapsed)

    @monitor.before_loop
    async def _before_monitor(self):
        await self.bot.wait_until_ready()
        print(f"[verify-monitor] Monitor started -- polling every {_VPOLL}s")

    @monitor.error
    async def _monitor_error(self, exc):
        print(f"[verify-monitor] Loop error (retrying next tick): {exc!r}")

    async def _edit_status(self, sid, coin, wallet, elapsed):
        msg = self._status_msgs.get(sid)
        if not msg:
            return
        try:
            view = self._cancel_views.get(sid)
            await msg.edit(embed=self._watching_embed(coin, wallet, sid, elapsed),
                           view=view)
        except Exception:
            pass

    async def _post_success(self, status_msg, session, tx_hash, detected_amount):
        coin    = session["coin"]
        user_id = session["user_id"]
        try:
            user = await self.bot.fetch_user(user_id)
        except Exception:
            user = discord.Object(id=user_id)
        usd_value = None
        try:
            prices = await _crypto_prices()
            rate   = prices.get(coin)
            if rate and detected_amount:
                usd_value = detected_amount * rate
        except Exception:
            pass

        embed     = self._success_embed(coin, detected_amount, tx_hash, user, usd_value)
        coin_name = _VCOIN_META.get(coin, {}).get("name", coin)
        ping_text = f"✅ <@{user_id}> your **{coin_name}** payment has been confirmed! 🎉"

        # Track whether we already posted the embed so the fallback doesn't
        # duplicate it if only the ping step failed.
        embed_sent = False

        if status_msg:
            # Step 1 — update the watching embed → success (removes cancel button)
            try:
                await status_msg.edit(embed=embed, view=None)
                embed_sent = True
            except Exception:
                pass

            # Step 2 — plain-text ping as a reply to the status message
            try:
                await status_msg.reply(ping_text)
                return          # both steps done — we're finished
            except Exception:
                pass            # reply failed; fall through to channel-level ping

        # Fallback path — resolve the channel.
        # bot.get_channel() only covers cached guild channels;
        # fetch_channel() also works for DM channels.
        ch = self.bot.get_channel(session["channel_id"])
        if ch is None:
            try:
                ch = await self.bot.fetch_channel(session["channel_id"])
            except Exception:
                ch = None

        if ch:
            try:
                if not embed_sent:
                    # Embed wasn't updated in place — send it fresh
                    await ch.send(embed=embed)
                # Always send the ping (reply path failed above)
                await ch.send(ping_text)
            except Exception:
                pass

    async def _post_timeout(self, status_msg, session):
        embed = self._timeout_embed(session["coin"])
        if status_msg:
            try:
                # view=None removes the cancel button on the timed-out message
                await status_msg.edit(embed=embed, view=None)
                return
            except Exception:
                pass
        ch = self.bot.get_channel(session["channel_id"])
        if ch is None:
            try:
                ch = await self.bot.fetch_channel(session["channel_id"])
            except Exception:
                ch = None
        if ch:
            try:
                await ch.send(embed=embed)
            except Exception:
                pass


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━


async def setup(bot: commands.Bot):
    await bot.add_cog(VerifyCog(bot))
