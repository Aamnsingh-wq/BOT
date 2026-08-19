# verification.py

import asyncio
import datetime
import sqlite3
import time as _tm
from pathlib import Path

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks

from core.database import load_user_data


# ============================================================
# CONFIGURATION
# ============================================================

_VPOLL: int = 15
_VTOUT: int = 3600

_VLTC_API = "https://litecoinspace.org/api"

_VSOL_RPCS = [
    "https://api.mainnet-beta.solana.com",
    "https://rpc.ankr.com/solana",
    "https://solana-mainnet.rpc.extrnode.com",
]

_VDB_PATH = Path("verify.db")

_VHDR = {
    "User-Agent": "BOSBot-Verify/2.0",
    "Accept": "application/json",
}

_VCOIN_META = {
    "LTC": {
        "name": "Litecoin",
        "emoji": "🪙",
        "color": 0xBFBFBF,
        "explorer": "https://blockchair.com/litecoin/transaction/{}",
        "gif_ok": "https://media.tenor.com/GSScrv5MmLkAAAAC/ltc-litecoin.gif",
    },
    "SOL": {
        "name": "Solana",
        "emoji": "◎",
        "color": 0x9945FF,
        "explorer": "https://solscan.io/tx/{}",
        "gif_ok": "https://media.tenor.com/OZXOSTQFGYwAAAAC/solana-sol.gif",
    },
}

_VGIF_PICKER = (
    "https://media.tenor.com/YTPpyYYp7S0AAAAC/loading.gif"
)

_VGIF_SUCCESS = (
    "https://media.tenor.com/W9CkYCXD-wkAAAAC/verified-check.gif"
)

_VGIF_TIMEOUT = (
    "https://media.tenor.com/8Y9aX16yp4QAAAAC/loading-buffering.gif"
)

_VGIF_SCANNING = (
    "https://media.tenor.com/ygI4VW-TBX4AAAAC/scanning.gif"
)

_VGIF_WARN = (
    "https://media.tenor.com/wIJ1RsF17rEAAAAC/wait-waiting.gif"
)


# ============================================================
# CRYPTO PRICE HELPER
# ============================================================

async def _crypto_prices():
    """
    Return current LTC/SOL USD prices.

    The original verification code called _crypto_prices()
    but did not define or import it. This implementation keeps
    the existing USD-value functionality without requiring
    another project helper.
    """

    url = "https://api.coingecko.com/api/v3/simple/price"

    params = {
        "ids": "litecoin,solana",
        "vs_currencies": "usd",
    }

    try:
        timeout = aiohttp.ClientTimeout(total=10)

        async with aiohttp.ClientSession(
            headers=_VHDR
        ) as session:

            async with session.get(
                url,
                params=params,
                timeout=timeout,
            ) as response:

                if response.status != 200:
                    return {}

                data = await response.json()

        return {
            "LTC": float(
                data.get("litecoin", {}).get("usd", 0)
            ),
            "SOL": float(
                data.get("solana", {}).get("usd", 0)
            ),
        }

    except Exception as exc:
        print(
            f"[verify] Crypto price error: {exc!r}"
        )
        return {}


# ============================================================
# SQLITE HELPERS
# ============================================================

def _vdb_open():
    conn = sqlite3.connect(
        _VDB_PATH,
        check_same_thread=False,
    )

    conn.execute(
        "PRAGMA journal_mode=WAL"
    )

    conn.row_factory = sqlite3.Row

    return conn


def _vdb_setup():
    with _vdb_open() as conn:

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS verifications (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id         INTEGER NOT NULL,
                guild_id        INTEGER,
                channel_id      INTEGER NOT NULL,
                coin            TEXT NOT NULL,
                wallet          TEXT NOT NULL,
                start_time      REAL NOT NULL,
                status          TEXT NOT NULL DEFAULT 'pending',
                tx_hash         TEXT,
                detected_amount REAL,
                completed_at    REAL,
                created_at      REAL NOT NULL
            )
            """
        )

        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_verify_status
            ON verifications (status)
            """
        )

        conn.commit()

    print(
        "[verify-db] Database ready:",
        _VDB_PATH.resolve(),
    )


def _vdb_insert(
    user_id,
    guild_id,
    channel_id,
    coin,
    wallet,
):
    now = _tm.time()

    with _vdb_open() as conn:

        cur = conn.execute(
            """
            INSERT INTO verifications
            (
                user_id,
                guild_id,
                channel_id,
                coin,
                wallet,
                start_time,
                status,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)
            """,
            (
                user_id,
                guild_id,
                channel_id,
                coin,
                wallet,
                now,
                now,
            ),
        )

        conn.commit()

        return cur.lastrowid


def _vdb_complete(
    sid,
    tx_hash,
    detected_amount,
):
    with _vdb_open() as conn:

        conn.execute(
            """
            UPDATE verifications
            SET
                status = 'completed',
                tx_hash = ?,
                detected_amount = ?,
                completed_at = ?
            WHERE id = ?
            """,
            (
                tx_hash,
                detected_amount,
                _tm.time(),
                sid,
            ),
        )

        conn.commit()


def _vdb_expire(sid):
    with _vdb_open() as conn:

        conn.execute(
            """
            UPDATE verifications
            SET status = 'expired'
            WHERE id = ?
            """,
            (sid,),
        )

        conn.commit()


def _vdb_cancel(sid):
    with _vdb_open() as conn:

        conn.execute(
            """
            UPDATE verifications
            SET
                status = 'cancelled',
                completed_at = ?
            WHERE id = ?
            """,
            (
                _tm.time(),
                sid,
            ),
        )

        conn.commit()


def _vdb_pending():
    with _vdb_open() as conn:

        return conn.execute(
            """
            SELECT *
            FROM verifications
            WHERE status = 'pending'
            """
        ).fetchall()


def _vdb_tx_exists(tx_hash):
    with _vdb_open() as conn:

        return bool(
            conn.execute(
                """
                SELECT 1
                FROM verifications
                WHERE tx_hash = ?
                LIMIT 1
                """,
                (tx_hash,),
            ).fetchone()
        )


def _vdb_has_pending(user_id):
    with _vdb_open() as conn:

        return bool(
            conn.execute(
                """
                SELECT 1
                FROM verifications
                WHERE user_id = ?
                  AND status = 'pending'
                LIMIT 1
                """,
                (user_id,),
            ).fetchone()
        )


# ============================================================
# LTC BLOCKCHAIN
# ============================================================

async def _verify_ltc_txs(addr):

    # Primary API
    try:

        timeout = aiohttp.ClientTimeout(
            total=10
        )

        async with aiohttp.ClientSession(
            headers=_VHDR
        ) as session:

            async with session.get(
                f"{_VLTC_API}/address/{addr}/txs",
                timeout=timeout,
            ) as response:

                if response.status == 200:

                    raw = await response.json()

                    out = []

                    for tx in raw or []:

                        recv = sum(
                            v.get("value", 0)
                            for v in tx.get(
                                "vout",
                                [],
                            )
                            if v.get(
                                "scriptpubkey_address",
                                "",
                            ).lower()
                            == addr.lower()
                        )

                        if recv <= 0:
                            continue

                        status = tx.get(
                            "status",
                            {},
                        )

                        out.append(
                            {
                                "txid": tx.get(
                                    "txid",
                                    "",
                                ),
                                "amount": recv / 1e8,
                                "timestamp": (
                                    status.get(
                                        "block_time"
                                    )
                                    or 0
                                ),
                                "confirmed": status.get(
                                    "confirmed",
                                    False,
                                ),
                            }
                        )

                    return out

    except Exception as exc:

        print(
            f"[verify] LTC LitecoinSpace error: {exc!r}"
        )

    # Fallback API
    try:

        url = (
            "https://api.blockcypher.com/"
            f"v1/ltc/main/addrs/{addr}/full?limit=50"
        )

        timeout = aiohttp.ClientTimeout(
            total=12
        )

        async with aiohttp.ClientSession(
            headers=_VHDR
        ) as session:

            async with session.get(
                url,
                timeout=timeout,
            ) as response:

                if response.status == 200:

                    data = await response.json()

                    out = []

                    for tx in data.get(
                        "txs",
                        [],
                    ):

                        recv = sum(
                            output.get(
                                "value",
                                0,
                            )
                            for output in tx.get(
                                "outputs",
                                [],
                            )
                            if addr
                            in output.get(
                                "addresses",
                                [],
                            )
                        )

                        if recv <= 0:
                            continue

                        try:

                            timestamp = (
                                datetime.datetime
                                .fromisoformat(
                                    tx.get(
                                        "received",
                                        "",
                                    ).replace(
                                        "Z",
                                        "+00:00",
                                    )
                                )
                                .timestamp()
                            )

                        except Exception:

                            timestamp = 0.0

                        out.append(
                            {
                                "txid": tx.get(
                                    "hash",
                                    "",
                                ),
                                "amount": recv / 1e8,
                                "timestamp": timestamp,
                                "confirmed": (
                                    tx.get(
                                        "confirmations",
                                        0,
                                    )
                                    > 0
                                ),
                            }
                        )

                    return out

    except Exception as exc:

        print(
            f"[verify] LTC BlockCypher error: {exc!r}"
        )

    return []


# ============================================================
# SOLANA RPC
# ============================================================

async def _verify_sol_rpc(
    method,
    params,
    timeout=12,
):

    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": method,
        "params": params,
    }

    for url in _VSOL_RPCS:

        try:

            client_timeout = aiohttp.ClientTimeout(
                total=timeout
            )

            async with aiohttp.ClientSession(
                headers=_VHDR
            ) as session:

                async with session.post(
                    url,
                    json=body,
                    timeout=client_timeout,
                ) as response:

                    if response.status != 200:
                        continue

                    data = await response.json()

                    if data.get(
                        "result"
                    ) is not None:

                        return data

        except Exception:

            continue

    return None


async def _verify_sol_txs(
    addr,
    since_ts,
):

    data = await _verify_sol_rpc(
        "getSignaturesForAddress",
        [
            addr,
            {
                "limit": 25,
                "commitment": "confirmed",
            },
        ],
    )

    if not data:
        return []

    out = []

    for sig_info in data.get(
        "result",
        [],
    ):

        signature = sig_info.get(
            "signature",
            "",
        )

        block_time = (
            sig_info.get(
                "blockTime"
            )
            or 0
        )

        if (
            block_time
            and block_time < since_ts
        ):
            break

        tx_data = await _verify_sol_rpc(
            "getTransaction",
            [
                signature,
                {
                    "encoding": "json",
                    "commitment": "confirmed",
                    "maxSupportedTransactionVersion": 0,
                },
            ],
            timeout=15,
        )

        if not tx_data:
            continue

        tx = (
            tx_data.get("result")
            or {}
        )

        meta = (
            tx.get("meta")
            or {}
        )

        account_keys = (
            tx.get("transaction", {})
            .get("message", {})
            .get("accountKeys", [])
        )

        pre_balances = meta.get(
            "preBalances",
            [],
        )

        post_balances = meta.get(
            "postBalances",
            [],
        )

        received = 0.0

        for index, account in enumerate(
            account_keys
        ):

            if isinstance(
                account,
                dict,
            ):
                key = account.get(
                    "pubkey"
                )
            else:
                key = account

            if (
                key == addr
                and index < len(pre_balances)
                and index < len(post_balances)
            ):

                delta = (
                    post_balances[index]
                    - pre_balances[index]
                )

                if delta > 0:
                    received = (
                        delta / 1e9
                    )

                break

        if received > 0:

            confirmation_status = (
                sig_info.get(
                    "confirmationStatus",
                    "",
                )
            )

            out.append(
                {
                    "sig": signature,
                    "amount": received,
                    "timestamp": block_time,
                    "confirmed": (
                        confirmation_status
                        in (
                            "confirmed",
                            "finalized",
                        )
                    ),
                }
            )

    return out


# ============================================================
# CANCEL VIEW
# ============================================================

class _CancelVerifyView(
    discord.ui.View
):

    def __init__(
        self,
        cog,
        sid: int,
    ):

        super().__init__(
            timeout=_VTOUT
        )

        self.cog = cog
        self.sid = sid

    @discord.ui.button(
        label="🚫 Cancel Session",
        style=discord.ButtonStyle.danger,
        custom_id="vcancel:btn",
    )
    async def cancel_btn(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ):

        sid = self.sid

        self.stop()

        _vdb_cancel(
            sid
        )

        self.cog._status_msgs.pop(
            sid,
            None,
        )

        self.cog._cancel_views.pop(
            sid,
            None,
        )

        print(
            f"[verify] Session #{sid} "
            f"cancelled by user "
            f"{interaction.user.id}"
        )

        coin = "?"

        try:

            with _vdb_open() as conn:

                row = conn.execute(
                    """
                    SELECT coin
                    FROM verifications
                    WHERE id = ?
                    """,
                    (sid,),
                ).fetchone()

            if row:
                coin = row["coin"]

        except Exception:
            pass

        try:

            await interaction.response.edit_message(
                embed=self.cog._cancelled_embed(
                    coin,
                    sid,
                ),
                view=None,
            )

        except Exception:

            try:

                if interaction.message:

                    await interaction.message.edit(
                        embed=self.cog._cancelled_embed(
                            coin,
                            sid,
                        ),
                        view=None,
                    )

            except Exception:
                pass

    async def on_timeout(
        self,
    ):

        self.cog._cancel_views.pop(
            self.sid,
            None,
        )


# ============================================================
# COIN PICKER VIEW
# ============================================================

class _VerifyCoinPickerView(
    discord.ui.View
):

    def __init__(
        self,
        cog,
    ):

        super().__init__(
            timeout=120
        )

        self.cog = cog

    @discord.ui.button(
        label="🪙 Litecoin (LTC)",
        style=discord.ButtonStyle.secondary,
        custom_id="vpick_ltc",
    )
    async def pick_ltc(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ):

        await self._launch(
            interaction,
            "LTC",
        )

    @discord.ui.button(
        label="◎ Solana (SOL)",
        style=discord.ButtonStyle.primary,
        custom_id="vpick_sol",
    )
    async def pick_sol(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ):

        await self._launch(
            interaction,
            "SOL",
        )

    async def _launch(
        self,
        interaction: discord.Interaction,
        coin: str,
    ):

        await interaction.response.defer()

        self.stop()

        for item in self.children:
            item.disabled = True

        try:

            if interaction.message:
                await interaction.message.edit(
                    view=self
                )

        except Exception:
            pass

        await self.cog._begin_session(
            interaction,
            coin,
        )

    async def on_timeout(
        self,
    ):

        for item in self.children:
            item.disabled = True


# ============================================================
# VERIFY COG
# ============================================================

class VerifyCog(
    commands.Cog
):

    def __init__(
        self,
        bot_instance: commands.Bot,
    ):

        self.bot = bot_instance

        self._seen_hashes = set()

        self._status_msgs = {}

        self._cancel_views = {}

        _vdb_setup()

        self._load_seen()

        self.monitor.start()

        print(
            f"[verify] VerifyCog ready "
            f"-- poll every {_VPOLL}s"
        )

    # --------------------------------------------------------
    # USER WALLET
    # --------------------------------------------------------

    def _get_user_wallet(
        self,
        user_id: int,
        coin: str,
    ):

        data = load_user_data()

        return (
            data
            .get(str(user_id), {})
            .get(coin.lower())
        )

    # --------------------------------------------------------
    # LOAD SEEN TRANSACTIONS
    # --------------------------------------------------------

    def _load_seen(
        self,
    ):

        with _vdb_open() as conn:

            rows = conn.execute(
                """
                SELECT tx_hash
                FROM verifications
                WHERE tx_hash IS NOT NULL
                """
            ).fetchall()

        for row in rows:

            if row["tx_hash"]:
                self._seen_hashes.add(
                    row["tx_hash"]
                )

        print(
            f"[verify-db] Loaded "
            f"{len(self._seen_hashes)} "
            f"known tx hashes"
        )

    # --------------------------------------------------------
    # UNLOAD
    # --------------------------------------------------------

    def cog_unload(
        self,
    ):

        self.monitor.cancel()

    # --------------------------------------------------------
    # /VERIFY
    # --------------------------------------------------------

    @app_commands.command(
        name="verify",
        description=(
            "Verify a crypto payment -- "
            "watch the saved LTC or SOL wallet"
        ),
    )
    @app_commands.allowed_installs(
        guilds=True,
        users=True,
    )
    @app_commands.allowed_contexts(
        guilds=True,
        dms=True,
        private_channels=True,
    )
    async def slash_verify(
        self,
        interaction: discord.Interaction,
    ):

        await interaction.response.defer(
            ephemeral=False
        )

        print(
            f"[verify] /verify -- user "
            f"{interaction.user.id} "
            f"({interaction.user})"
        )

        if _vdb_has_pending(
            interaction.user.id
        ):

            embed = discord.Embed(
                title="Active Session Already Running",
                description=(
                    "You already have an active "
                    "verification session.\n"
                    "Wait for it to complete or "
                    "time out (max 1 hour)."
                ),
                color=0xFEE75C,
            )

            embed.set_image(
                url=_VGIF_WARN
            )

            embed.set_footer(
                text=(
                    "Your current session is "
                    "still being monitored"
                )
            )

            await interaction.followup.send(
                embed=embed,
                ephemeral=True,
            )

            return

        ltc_wallet = self._get_user_wallet(
            interaction.user.id,
            "LTC",
        )

        sol_wallet = self._get_user_wallet(
            interaction.user.id,
            "SOL",
        )

        if not ltc_wallet and not sol_wallet:

            await interaction.followup.send(
                embed=discord.Embed(
                    title="No Addresses Saved",
                    description=(
                        "You haven't saved a LTC "
                        "or SOL address yet.\n\n"
                        "Use `/setltc <address>` "
                        "to save your Litecoin address, "
                        "or `/setsol <address>` "
                        "to save your Solana address, "
                        "then run `/verify` again."
                    ),
                    color=0xED4245,
                ),
                ephemeral=True,
            )

            return

        picker = discord.Embed(
            title="💳 Payment Verification",
            description=(
                "**Choose which coin you want "
                "to monitor.**\n\n"
                "The bot watches **your own saved "
                "wallet address** and confirms "
                "incoming payments automatically."
            ),
            color=0x5865F2,
        )

        picker.set_image(
            url=_VGIF_PICKER
        )

        if ltc_wallet:

            picker.add_field(
                name="🪙 Litecoin (LTC)",
                value=(
                    "Fast · Low fees\n"
                    f"`{ltc_wallet[:24]}...`"
                ),
                inline=True,
            )

        if sol_wallet:

            picker.add_field(
                name="◎ Solana (SOL)",
                value=(
                    "Near-instant · Very low fees\n"
                    f"`{sol_wallet[:24]}...`"
                ),
                inline=True,
            )

        picker.set_footer(
            text=(
                "Picker expires in 2 minutes · "
                "Monitoring your personal address"
            )
        )

        picker.timestamp = (
            datetime.datetime.now(
                datetime.timezone.utc
            )
        )

        await interaction.followup.send(
            embed=picker,
            view=_VerifyCoinPickerView(
                self
            ),
        )

    # --------------------------------------------------------
    # BEGIN SESSION
    # --------------------------------------------------------

    async def _begin_session(
        self,
        interaction: discord.Interaction,
        coin: str,
    ):

        wallet = self._get_user_wallet(
            interaction.user.id,
            coin,
        )

        if not wallet:

            await interaction.followup.send(
                embed=discord.Embed(
                    title=(
                        f"No {coin} Address Saved"
                    ),
                    description=(
                        f"You don't have a {coin} "
                        "address saved.\n"
                        f"Use `/set{coin.lower()}` "
                        "to save one, then run "
                        "`/verify` again."
                    ),
                    color=0xED4245,
                ),
                ephemeral=True,
            )

            return

        sid = _vdb_insert(
            interaction.user.id,
            interaction.guild_id,
            interaction.channel_id,
            coin,
            wallet,
        )

        print(
            f"[verify] Session #{sid} started "
            f"-- user={interaction.user.id} "
            f"coin={coin} "
            f"wallet={wallet[:24]}..."
        )

        view = _CancelVerifyView(
            self,
            sid,
        )

        embed = self._watching_embed(
            coin,
            wallet,
            sid,
            0,
        )

        channel = interaction.channel

        try:

            if channel:

                message = await channel.send(
                    embed=embed,
                    view=view,
                )

            else:

                message = await interaction.followup.send(
                    embed=embed,
                    view=view,
                    wait=True,
                )

        except Exception:

            message = await interaction.followup.send(
                embed=embed,
                view=view,
                wait=True,
            )

        self._status_msgs[sid] = message

        self._cancel_views[sid] = view

    # --------------------------------------------------------
    # WATCHING EMBED
    # --------------------------------------------------------

    def _watching_embed(
        self,
        coin,
        wallet,
        sid,
        elapsed,
    ):

        meta = _VCOIN_META[coin]

        remaining = max(
            _VTOUT - elapsed,
            0,
        )

        mins, sec = divmod(
            remaining,
            60,
        )

        embed = discord.Embed(
            title=(
                f"{meta['emoji']} "
                f"Watching for "
                f"{meta['name']} Payment"
            ),
            color=meta["color"],
            timestamp=datetime.datetime.now(
                datetime.timezone.utc
            ),
        )

        embed.set_image(
            url=_VGIF_SCANNING
        )

        embed.add_field(
            name="Send to This Wallet Address",
            value=(
                f"```\n"
                f"{wallet}\n"
                f"```"
            ),
            inline=False,
        )

        embed.add_field(
            name="Time Remaining",
            value=(
                f"`{mins}m {sec:02d}s`"
            ),
            inline=True,
        )

        embed.add_field(
            name="Poll Interval",
            value=f"`every {_VPOLL}s`",
            inline=True,
        )

        embed.add_field(
            name="Session",
            value=f"`#{sid}`",
            inline=True,
        )

        embed.add_field(
            name="How It Works",
            value=(
                "Any incoming transaction received "
                "**after** you ran `/verify` is "
                "detected automatically."
            ),
            inline=False,
        )

        embed.set_footer(
            text=(
                "Monitoring blockchain - "
                f"Session #{sid} - "
                f"every {_VPOLL}s"
            )
        )

        return embed

    # --------------------------------------------------------
    # SUCCESS EMBED
    # --------------------------------------------------------

    def _success_embed(
        self,
        coin,
        amount,
        tx_hash,
        user,
        usd_value=None,
    ):

        meta = _VCOIN_META[coin]

        explorer_url = meta[
            "explorer"
        ].format(tx_hash)

        mention = (
            user.mention
            if hasattr(
                user,
                "mention",
            )
            else f"<@{user.id}>"
        )

        if (
            usd_value is not None
            and usd_value > 0
        ):

            amount_string = (
                f"`{amount:.8f} {coin}`\n"
                f"≈ **${usd_value:,.2f} USD**"
            )

        else:

            amount_string = (
                f"`{amount:.8f} {coin}`"
            )

        embed = discord.Embed(
            title="Payment Verified!",
            description=(
                f"🎉 {mention} -- your "
                f"**{meta['name']}** payment "
                "has been confirmed!"
            ),
            color=0x57F287,
            timestamp=datetime.datetime.now(
                datetime.timezone.utc
            ),
        )

        embed.set_image(
            url=_VGIF_SUCCESS
        )

        embed.set_thumbnail(
            url=meta["gif_ok"]
        )

        embed.add_field(
            name="Amount Received",
            value=amount_string,
            inline=True,
        )

        embed.add_field(
            name="Network",
            value=f"`{meta['name']}`",
            inline=True,
        )

        embed.add_field(
            name="Status",
            value="`Confirmed`",
            inline=True,
        )

        embed.add_field(
            name="Transaction",
            value=(
                f"[View on Explorer]"
                f"({explorer_url})\n"
                f"`{tx_hash[:40]}...`"
            ),
            inline=False,
        )

        embed.set_footer(
            text=(
                "Verification complete -- thank you!"
            )
        )

        return embed

    # --------------------------------------------------------
    # TIMEOUT EMBED
    # --------------------------------------------------------

    def _timeout_embed(
        self,
        coin,
    ):

        meta = _VCOIN_META[coin]

        embed = discord.Embed(
            title="Verification Timed Out",
            description=(
                f"No **{meta['name']}** payment "
                f"detected within "
                f"**{_VTOUT // 60} minutes**.\n\n"
                "Run `/verify` again when ready."
            ),
            color=0xED4245,
        )

        embed.set_image(
            url=_VGIF_TIMEOUT
        )

        embed.set_footer(
            text=(
                "Session expired - "
                "Run /verify to start a new session"
            )
        )

        return embed

    # --------------------------------------------------------
    # CANCELLED EMBED
    # --------------------------------------------------------

    def _cancelled_embed(
        self,
        coin,
        sid,
    ):

        meta = _VCOIN_META.get(
            coin,
            {
                "name": coin,
                "emoji": "💳",
                "color": 0x99AAB5,
            },
        )

        embed = discord.Embed(
            title="Session Cancelled",
            description=(
                f"Your **{meta['name']}** "
                "verification session has been "
                "cancelled.\n\n"
                "No payment has been recorded.\n"
                "Run `/verify` again whenever "
                "you're ready."
            ),
            color=0x99AAB5,
            timestamp=datetime.datetime.now(
                datetime.timezone.utc
            ),
        )

        embed.set_footer(
            text=(
                f"Session #{sid} cancelled by user"
            )
        )

        return embed

    # ========================================================
    # MONITOR
    # ========================================================

    @tasks.loop(
        seconds=_VPOLL
    )
    async def monitor(
        self,
    ):

        pending = _vdb_pending()

        if not pending:
            return

        now = _tm.time()

        print(
            f"[verify-monitor] Tick -- "
            f"{len(pending)} session(s) at "
            f"{datetime.datetime.now(datetime.timezone.utc).strftime('%H:%M:%S')} UTC"
        )

        by_wallet = {}

        for row in pending:

            key = (
                row["coin"],
                row["wallet"],
            )

            by_wallet.setdefault(
                key,
                [],
            ).append(row)

        for (
            coin,
            wallet,
        ), sessions in by_wallet.items():

            oldest = min(
                session["start_time"]
                for session in sessions
            )

            print(
                f"[verify-monitor] "
                f"Fetching {coin} txs for "
                f"{wallet[:24]}..."
            )

            try:

                if coin == "LTC":

                    txs = await _verify_ltc_txs(
                        wallet
                    )

                    txs = [
                        tx
                        for tx in txs
                        if (
                            tx["timestamp"] == 0
                            or tx["timestamp"] >= oldest
                        )
                    ]

                elif coin == "SOL":

                    txs = await _verify_sol_txs(
                        wallet,
                        oldest,
                    )

                else:

                    continue

            except Exception as exc:

                print(
                    f"[verify-monitor] "
                    f"{coin} fetch error: "
                    f"{exc!r}"
                )

                continue

            print(
                f"[verify-monitor] "
                f"{coin}: {len(txs)} "
                "candidate tx(s)"
            )

            for session in sessions:

                sid = session["id"]

                start_time = session[
                    "start_time"
                ]

                elapsed = int(
                    now - start_time
                )

                user_id = session[
                    "user_id"
                ]

                # ------------------------------------------------
                # TIMEOUT
                # ------------------------------------------------

                if elapsed >= _VTOUT:

                    _vdb_expire(
                        sid
                    )

                    message = (
                        self._status_msgs.pop(
                            sid,
                            None,
                        )
                    )

                    cancel_view = (
                        self._cancel_views.pop(
                            sid,
                            None,
                        )
                    )

                    if cancel_view:
                        cancel_view.stop()

                    await self._post_timeout(
                        message,
                        session,
                    )

                    print(
                        f"[verify-monitor] "
                        f"Session #{sid} expired "
                        f"(user {user_id})"
                    )

                    continue

                # ------------------------------------------------
                # FIND TRANSACTION
                # ------------------------------------------------

                matched = None

                for tx in txs:

                    tx_id = (
                        tx.get("txid")
                        or tx.get("sig")
                        or ""
                    )

                    if not tx_id:
                        continue

                    timestamp = tx.get(
                        "timestamp",
                        0,
                    )

                    if (
                        timestamp
                        and timestamp < start_time
                    ):
                        continue

                    if (
                        tx_id
                        in self._seen_hashes
                        or _vdb_tx_exists(
                            tx_id
                        )
                    ):
                        continue

                    matched = tx

                    break

                # ------------------------------------------------
                # PAYMENT FOUND
                # ------------------------------------------------

                if matched:

                    tx_id = (
                        matched.get("txid")
                        or matched.get("sig")
                        or ""
                    )

                    amount = matched.get(
                        "amount",
                        0.0,
                    )

                    self._seen_hashes.add(
                        tx_id
                    )

                    _vdb_complete(
                        sid,
                        tx_id,
                        amount,
                    )

                    message = (
                        self._status_msgs.pop(
                            sid,
                            None,
                        )
                    )

                    cancel_view = (
                        self._cancel_views.pop(
                            sid,
                            None,
                        )
                    )

                    if cancel_view:
                        cancel_view.stop()

                    print(
                        f"[verify-monitor] "
                        f"Session #{sid} verified! "
                        f"tx={tx_id[:24]}... "
                        f"amount={amount:.8f} "
                        f"{coin} "
                        f"user={user_id}"
                    )

                    await self._post_success(
                        message,
                        session,
                        tx_id,
                        amount,
                    )

                else:

                    print(
                        f"[verify-monitor] "
                        f"Session #{sid}: "
                        f"no new tx "
                        f"(elapsed {elapsed}s)"
                    )

                    await self._edit_status(
                        sid,
                        coin,
                        wallet,
                        elapsed,
                    )

    @monitor.before_loop
    async def _before_monitor(
        self,
    ):

        await self.bot.wait_until_ready()

        print(
            "[verify-monitor] Monitor started "
            f"-- polling every {_VPOLL}s"
        )

    @monitor.error
    async def _monitor_error(
        self,
        error,
    ):

        print(
            "[verify-monitor] Loop error "
            f"(retrying next tick): {error!r}"
        )

    # ========================================================
    # EDIT WATCHING MESSAGE
    # ========================================================

    async def _edit_status(
        self,
        sid,
        coin,
        wallet,
        elapsed,
    ):

        message = self._status_msgs.get(
            sid
        )

        if not message:
            return

        try:

            view = self._cancel_views.get(
                sid
            )

            await message.edit(
                embed=self._watching_embed(
                    coin,
                    wallet,
                    sid,
                    elapsed,
                ),
                view=view,
            )

        except Exception:
            pass

    # ========================================================
    # POST SUCCESS
    # ========================================================

    async def _post_success(
        self,
        status_msg,
        session,
        tx_hash,
        detected_amount,
    ):

        coin = session["coin"]

        user_id = session[
            "user_id"
        ]

        try:

            user = await self.bot.fetch_user(
                user_id
            )

        except Exception:

            user = discord.Object(
                id=user_id
            )

        usd_value = None

        try:

            prices = await _crypto_prices()

            rate = prices.get(
                coin
            )

            if (
                rate
                and detected_amount
            ):

                usd_value = (
                    detected_amount
                    * rate
                )

        except Exception:
            pass

        embed = self._success_embed(
            coin,
            detected_amount,
            tx_hash,
            user,
            usd_value,
        )

        coin_name = (
            _VCOIN_META
            .get(
                coin,
                {},
            )
            .get(
                "name",
                coin,
            )
        )

        ping_text = (
            f"✅ <@{user_id}> your "
            f"**{coin_name}** payment "
            "has been confirmed! 🎉"
        )

        embed_sent = False

        if status_msg:

            try:

                await status_msg.edit(
                    embed=embed,
                    view=None,
                )

                embed_sent = True

            except Exception:
                pass

            try:

                await status_msg.reply(
                    ping_text
                )

                return

            except Exception:
                pass

        channel = self.bot.get_channel(
            session["channel_id"]
        )

        if channel is None:

            try:

                channel = await self.bot.fetch_channel(
                    session["channel_id"]
                )

            except Exception:

                channel = None

        if channel:

            try:

                if not embed_sent:

                    await channel.send(
                        embed=embed
                    )

                await channel.send(
                    ping_text
                )

            except Exception:
                pass

    # ========================================================
    # POST TIMEOUT
    # ========================================================

    async def _post_timeout(
        self,
        status_msg,
        session,
    ):

        embed = self._timeout_embed(
            session["coin"]
        )

        if status_msg:

            try:

                await status_msg.edit(
                    embed=embed,
                    view=None,
                )

                return

            except Exception:
                pass

        channel = self.bot.get_channel(
            session["channel_id"]
        )

        if channel is None:

            try:

                channel = await self.bot.fetch_channel(
                    session["channel_id"]
                )

            except Exception:

                channel = None

        if channel:

            try:

                await channel.send(
                    embed=embed
                )

            except Exception:
                pass


# ============================================================
# DISCORD EXTENSION SETUP
# ============================================================

async def setup(
    bot: commands.Bot,
):
    await bot.add_cog(
        VerifyCog(bot)
    )

    print(
        "✅ Verification module loaded successfully."
    )