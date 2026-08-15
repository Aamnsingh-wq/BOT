import discord
from discord import app_commands
from discord.ext import commands
import datetime
import io
import asyncio
import sqlite3
import json
from config import PREFIX, LOG_CH_ID, VOUCH_CH_ID, PROOFS_CH_ID, VOUCHER_ROLE_ID
from core.database import load_data, save_data

class _ProofRequestView(discord.ui.View):
    """
    Sent in buyer's DM after delivery.
    'Submit Proof' arms the DM listener; bot catches the next image message.
    """
    def __init__(self, buyer_id: int, product_name: str, pid: str, qty: int):
        super().__init__(timeout=None)
        self.buyer_id     = buyer_id
        self.product_name = product_name
        self.pid          = pid
        self.qty          = qty

    @discord.ui.button(label="📸  Submit Proof", style=discord.ButtonStyle.primary,
                       custom_id="autobuy:proof:submit")
    async def submit_proof(self, i: discord.Interaction, btn: discord.ui.Button):
        if i.user.id != self.buyer_id:
            await i.response.send_message("❌ Only the buyer can submit proof.", ephemeral=True)
            return
        _pending_proof[self.buyer_id] = {
            "product_name": self.product_name,
            "pid":          self.pid,
            "qty":          self.qty,
            "waiting":      True,
        }
        await i.response.send_message(
            "📸 **Send your delivery screenshot in this DM now.**\n"
            "The bot will automatically detect it and post it to the proofs channel."
        )
        btn.disabled = True
        btn.label    = "✅  Screenshot Expected"
        self.stop()
        try:
            await i.message.edit(view=self)
        except Exception:
            pass



class VouchInfoModal(discord.ui.Modal, title="📋  Vouch Information"):
    seller_username = discord.ui.TextInput(
        label="Seller Username / @mention",
        placeholder="e.g.  @YourName",
        max_length=100,
    )
    product_name = discord.ui.TextInput(
        label="Product Name",
        placeholder="e.g.  Netflix Premium",
        max_length=100,
    )
    product_amount = discord.ui.TextInput(
        label="Product Amount / Quantity",
        placeholder="e.g.  1 Month  or  2x  or  1 Account",
        max_length=80,
    )
    product_price = discord.ui.TextInput(
        label="Product Price",
        placeholder="e.g.  $5  or  ₹250  or  0.01 LTC",
        max_length=80,
    )

    async def on_submit(self, i: discord.Interaction):
        seller = self.seller_username.value.strip()
        name   = self.product_name.value.strip()
        amt    = self.product_amount.value.strip()
        price  = self.product_price.value.strip()

        fmt = (f"+rep {seller} LEGIT BOUGHT {name} {amt} "
               f"IN {price} (LEGIT AND INSTANT) || TYSM")

        _pending_vouches[i.channel.id] = {
            "format":    fmt,
            "seller":    seller,
            "seller_id": i.user.id,
            "client_id": None,
        }

        # confirm to seller (ephemeral)
        confirm_e = discord.Embed(
            title="✅  Vouch Format Created",
            description=(
                f"**Generated message:**\n```\n{fmt}\n```\n\n"
                f"The **⭐ Vouch Now** button has been posted for the client.\n"
                f"They'll get the format and temporary access to <#{VOUCH_CHANNEL_ID}>."
            ),
            color=C["success"],
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        confirm_e.set_footer(text=footer("Vouch System"))
        await i.response.send_message(embed=confirm_e, ephemeral=True)

        # post the public vouch button for the client
        client_e = discord.Embed(
            title="⭐  Please Leave a Vouch!",
            description=(
                "Your order is complete — thank you for shopping with us! 🎉\n\n"
                "Click **⭐ Vouch Now** below to leave a review for your seller.\n"
                "It takes less than 30 seconds!"
            ),
            color=C["gold"],
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        client_e.set_footer(text=footer("Vouch System  ·  Your feedback means everything!"))
        await i.channel.send(embed=client_e, view=VouchClientView())


# ── view: trigger button that seller clicks to open modal ────────────────

class _VouchStartView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="📋  Enter Vouch Info", style=discord.ButtonStyle.primary,
                       custom_id="vouch:start:open_modal")
    async def open_modal(self, i: discord.Interaction, btn: discord.ui.Button):
        await i.response.send_modal(VouchInfoModal())


# ── view: ⭐ Vouch Now button shown to client in ticket ───────────────────

class VouchClientView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="⭐  Vouch Now", style=discord.ButtonStyle.success,
                       custom_id="vouch:client:vouch_now")
    async def vouch_now(self, i: discord.Interaction, btn: discord.ui.Button):
        pending = _pending_vouches.get(i.channel.id)
        if not pending:
            await i.response.send_message(
                embed=discord.Embed(
                    description="❌  No vouch info found for this ticket. Ask the seller to run `,vouch` first.",
                    color=C["danger"]),
                ephemeral=True)
            return

        # record client
        pending["client_id"] = i.user.id
        fmt = pending["format"]

        # give temp vouch role
        vouch_role = await _ensure_vouch_role(i.guild)
        if vouch_role:
            try:
                await i.user.add_roles(vouch_role, reason="Vouch system: temporary channel access")
            except discord.Forbidden:
                pass

        # give permanent voucher role (VOUCHER_ROLE_ID)
        perm_role = i.guild.get_role(VOUCHER_ROLE_ID)
        if perm_role:
            try:
                await i.user.add_roles(perm_role, reason="Vouch system: permanent voucher role")
            except discord.Forbidden:
                pass

        vouch_ch  = i.guild.get_channel(VOUCH_CHANNEL_ID)
        ch_link   = vouch_ch.jump_url if vouch_ch else f"https://discord.com/channels/{i.guild.id}/{VOUCH_CHANNEL_ID}"

        # ── 1. ephemeral instruction embed ────────────────────────────
        format_e = discord.Embed(
            title="📋  Your Vouch Message",
            description=(
                f"**Long-press the message posted below in this ticket → tap Copy Text, "
                f"then go to <#{VOUCH_CHANNEL_ID}> and paste it.**\n\n"
                f"➡️  [**Click here to open the vouch channel**]({ch_link})\n\n"
                "After you paste the message, your access to the vouch channel will be "
                "removed automatically. ✅"
            ),
            color=C["gold"],
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        format_e.set_footer(text=footer("Long-press the message below → Copy Text → paste in vouch channel"))
        await i.response.send_message(embed=format_e, ephemeral=True)

        # ── 2. plain text message in ticket — long-press to copy on mobile ──
        await i.channel.send(
            f"{i.user.mention} — **long-press the line below and tap Copy Text:**\n`{fmt}`"
        )


# ── prefix command: ,vouchpanel (staff/seller only, in ticket) ───────────

@commands.command(name="vp", aliases=["vouchinit", "vouchflow", "vouchpanel"])
@staff_check()
async def vouchpanel_cmd(ctx):
    """,vouchpanel  — (staff only, inside a ticket) Start the interactive vouch flow for the client."""
    d = load_data()
    if str(ctx.channel.id) not in d.get("tickets", {}):
        await ctx.send(embed=discord.Embed(
            description="❌  This command must be used inside a ticket channel.",
            color=C["danger"]))
        return

    start_e = discord.Embed(
        title="📋  Vouch Setup",
        description=(
            "Click the button below to fill in the product details.\n"
            "The bot will generate the vouch message and post it for the client."
        ),
        color=C["brand"],
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    start_e.set_footer(text=footer("Vouch System  ·  Staff only"))
    await ctx.send(embed=start_e, view=_VouchStartView())


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  OWNER WALLET ADDRESSES  (hardcoded — used by DM slash commands)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

# ── sp (owner) ────────────────────────────────────────────────────────────
SP_LTC  = "LW4VRWVkK95NWhaGNmDPcv35NWNMfG9u8G"
SP_BTC  = "bc1q9nvlzv887fd2undwy52vcvmyj05d7e8dde0lj8"
SP_USDT = "0x11702E198ef9554299dA23a0B6703198a4d7f62c"
SP_SOL  = "EVfks1cD8HsnJiTpL3wQrrysr4jmnNpSTxrzhqbk1vi"

# ── ishu (partner) ────────────────────────────────────────────────────────
ISHU_LTC  = "LVhKLJHZriJqt3U6NpvWY15X2daGe9EDpR"
ISHU_BTC  = "bc1qh2vqcjrzfu03vhkpy5r60aaptzl5f2tu87zmyz"
ISHU_USDT = "0xe07abA9cE978E8237dAA082fF6B7CA20f0f13417"
ISHU_SOL  = "2y1GVFwPGWafikG29zHkLH3Pbpd9Quy55QsyuXyacFFu"

# backward-compat aliases (used by DM slash commands)
OWNER_LTC  = SP_LTC
OWNER_BTC  = SP_BTC
OWNER_USDT = SP_USDT
OWNER_SOL  = SP_SOL

WALLETS = {
    "sp":   {"LTC": SP_LTC,   "BTC": SP_BTC,   "USDT": SP_USDT,   "SOL": SP_SOL},
    "ishu": {"LTC": ISHU_LTC, "BTC": ISHU_BTC, "USDT": ISHU_USDT, "SOL": ISHU_SOL},
}

CURRENCY_INFO = {
    "LTC":  {"name": "Litecoin",   "emoji": "🪙",  "address": SP_LTC,  "color": 0xB8B8B8},
    "BTC":  {"name": "Bitcoin",    "emoji": "₿",   "address": SP_BTC,  "color": 0xF7931A},
    "USDT": {"name": "Tether USD", "emoji": "💵",  "address": SP_USDT, "color": 0x26A17B},
    "SOL":  {"name": "Solana",     "emoji": "◎",   "address": SP_SOL,  "color": 0x9945FF},
}

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  BLOCKCHAIN API HELPERS  (BTC · USDT/ETH · SOL · live prices)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

async def _btc_tx_history(self, addr: str, limit: int = 8) -> list:
    """Fetch recent BTC transactions via BlockCypher."""
    url = f"https://api.blockcypher.com/v1/btc/main/addrs/{addr}/full?limit={limit}"
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(url, timeout=aiohttp.ClientTimeout(total=15)) as r:
                if r.status != 200:
                    return []
                j = await r.json()
        txs = []
        for tx in j.get("txs", []):
            outs_to  = sum(o["value"] for o in tx.get("outputs", []) if addr in o.get("addresses", []))
            ins_from = sum(inp.get("output_value", 0) for inp in tx.get("inputs", [])
                          if addr in (inp.get("addresses") or []))
            direction = "in" if outs_to > ins_from else "out"
            amt = abs(outs_to - ins_from) / 1e8
            txs.append({
                "hash":          tx.get("hash", "?"),
                "direction":     direction,
                "amount":        amt,
                "confirmations": tx.get("confirmations", 0),
                "at":            tx.get("received", "")[:19].replace("T", " "),
            })
        return txs
    except Exception:
        return []


async def _ltc_tx_history(self, addr: str, limit: int = 8) -> list:
    """Fetch recent LTC transactions.
    Primary: BlockCypher.  Fallback 1: Blockchair.  Fallback 2: SoChain.
    All three guarded by the circuit breaker.
    """
    headers = {"User-Agent": "Mozilla/5.0 BloodOathBot/1.0"}

    def _parse_blockcypher(j: dict) -> list:
        txs = []
        for tx in j.get("txs", []):
            outs_to  = sum(o["value"] for o in tx.get("outputs", []) if addr in o.get("addresses", []))
            ins_from = sum(inp.get("output_value", 0) for inp in tx.get("inputs", [])
                          if addr in (inp.get("addresses") or []))
            direction = "in" if outs_to > ins_from else "out"
            amt = abs(outs_to - ins_from) / 1e8
            txs.append({
                "hash":          tx.get("hash", "?"),
                "direction":     direction,
                "amount":        amt,
                "confirmations": tx.get("confirmations", 0),
                "at":            tx.get("received", "")[:19].replace("T", " "),
            })
        return txs

    # ── Primary: BlockCypher ────────────────────────────────────────────────
    if _circuit_ok("blockcypher_ltc_tx"):
        try:
            url = f"https://api.blockcypher.com/v1/ltc/main/addrs/{addr}/full?limit={limit}"
            async with aiohttp.ClientSession(headers=headers) as s:
                async with s.get(url, timeout=aiohttp.ClientTimeout(total=15)) as r:
                    if r.status == 429:
                        _circuit_fail("blockcypher_ltc_tx")
                    elif r.status == 200:
                        j = await r.json()
                        result = _parse_blockcypher(j)
                        if result:
                            _circuit_success("blockcypher_ltc_tx")
                            return result
                    else:
                        _circuit_fail("blockcypher_ltc_tx")
        except Exception:
            _circuit_fail("blockcypher_ltc_tx")

    # ── Fallback 1: Blockchair ───────────────────────────────────────────────
    if _circuit_ok("blockchair_ltc_tx"):
        try:
            url2 = (f"https://api.blockchair.com/litecoin/dashboards/address/{addr}"
                    f"?transaction_details=true&limit={limit}")
            async with aiohttp.ClientSession(headers=headers) as s:
                async with s.get(url2, timeout=aiohttp.ClientTimeout(total=15)) as r:
                    if r.status == 429 or r.status == 402:
                        _circuit_fail("blockchair_ltc_tx")
                    elif r.status == 200:
                        j    = await r.json()
                        data = (j.get("data") or {}).get(addr, {})
                        txs  = []
                        for tx in (data.get("transactions") or [])[:limit]:
                            delta     = tx.get("balance_change", 0)
                            amt       = abs(delta) / 1e8
                            direction = "in" if delta > 0 else "out"
                            ts_raw    = tx.get("time", "")[:19].replace("T", " ")
                            txs.append({
                                "hash":          tx.get("hash", "?"),
                                "direction":     direction,
                                "amount":        amt,
                                "confirmations": 1 if tx.get("block_id") else 0,
                                "at":            ts_raw,
                            })
                        if txs:
                            _circuit_success("blockchair_ltc_tx")
                            return txs
                    else:
                        _circuit_fail("blockchair_ltc_tx")
        except Exception:
            _circuit_fail("blockchair_ltc_tx")

    # ── Fallback 2: LitecoinSpace (mempool.space fork, free, no key) ────────
    if _circuit_ok("litecoinspace_ltc_tx"):
        try:
            url3 = f"https://litecoinspace.org/api/address/{addr}/txs"
            async with aiohttp.ClientSession(headers=headers) as s:
                async with s.get(url3, timeout=aiohttp.ClientTimeout(total=15)) as r:
                    if r.status == 200:
                        raw_txs = await r.json()
                        _circuit_success("litecoinspace_ltc_tx")
                        txs = []
                        for tx in (raw_txs or [])[:limit]:
                            # vout: sum outputs whose scriptpubkey_address matches our addr
                            received = sum(
                                v.get("value", 0) for v in tx.get("vout", [])
                                if v.get("scriptpubkey_address") == addr
                            )
                            # vin: sum inputs where prevout belonged to our addr
                            spent = sum(
                                inp.get("prevout", {}).get("value", 0)
                                for inp in tx.get("vin", [])
                                if inp.get("prevout", {}).get("scriptpubkey_address") == addr
                            )
                            net   = received - spent
                            confs = tx.get("status", {}).get("block_height", None)
                            txs.append({
                                "hash":          tx.get("txid", "?"),
                                "direction":     "in" if net > 0 else "out",
                                "amount":        abs(net) / 1e8,
                                "confirmations": 1 if confs else 0,
                                "at":            "",
                            })
                        if txs:
                            return txs
                    else:
                        _circuit_fail("litecoinspace_ltc_tx")
        except Exception:
            _circuit_fail("litecoinspace_ltc_tx")

    return []


async def _usdt_erc20_tx_history(self, addr: str, limit: int = 8) -> list:
    """Fetch recent USDT ERC-20 transactions via Etherscan (direction/at format).
    NOTE: renamed from _usdt_tx_history to avoid shadowing the 3-arg version at
    line ~1997 which is used by /txh and returns {hash, amount, time, label, explorer}.
    """
    usdt_contract = "0xdAC17F958D2ee523a2206206994597C13D831ec7"
    url = (
        f"https://api.etherscan.io/api?module=account&action=tokentx"
        f"&contractaddress={usdt_contract}&address={addr}"
        f"&sort=desc&offset={limit}&page=1"
    )
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(url, timeout=aiohttp.ClientTimeout(total=15)) as r:
                if r.status != 200:
                    return []
                j = await r.json()
        if j.get("status") != "1":
            return []
        txs = []
        for tx in j.get("result", [])[:limit]:
            direction = "in" if tx.get("to", "").lower() == addr.lower() else "out"
            decimals  = int(tx.get("tokenDecimal", 6))
            amt       = int(tx.get("value", 0)) / (10 ** decimals)
            ts_str    = datetime.datetime.utcfromtimestamp(int(tx.get("timeStamp", 0))).strftime("%Y-%m-%d %H:%M")
            txs.append({
                "hash":          tx.get("hash", "?"),
                "direction":     direction,
                "amount":        amt,
                "confirmations": int(tx.get("confirmations", 0)),
                "at":            ts_str,
            })
        return txs
    except Exception:
        return []


async def _sol_tx_history(self, addr: str, limit: int = 8) -> list:
    """Fetch recent Solana transactions with real SOL amounts via mainnet-beta RPC.
    Step 1: getSignaturesForAddress  →  get list of sigs.
    Step 2: concurrent getTransaction for each sig  →  pre/post balances → actual amount.
    """
    rpc = "https://api.mainnet-beta.solana.com"
    try:
        async with aiohttp.ClientSession() as s:
            # ── Step 1: get signatures ────────────────────────────────────────
            async with s.post(
                rpc,
                json={"jsonrpc": "2.0", "id": 1, "method": "getSignaturesForAddress",
                      "params": [addr, {"limit": limit}]},
                timeout=aiohttp.ClientTimeout(total=15),
            ) as r:
                if r.status != 200:
                    return []
                j = await r.json()
            sig_infos = j.get("result", [])
            if not sig_infos:
                return []

            # ── Step 2: fetch all TX details concurrently ─────────────────────
            async def _fetch_tx(self, sig_info: dict) -> dict:
                sig     = sig_info.get("signature", "?")
                ts_unix = sig_info.get("blockTime")
                ts_str  = (datetime.datetime.utcfromtimestamp(ts_unix).strftime("%Y-%m-%d %H:%M")
                           if ts_unix else "?")
                err     = sig_info.get("err")
                amount  = None
                direction = "?"
                try:
                    async with s.post(
                        rpc,
                        json={"jsonrpc": "2.0", "id": 2, "method": "getTransaction",
                              "params": [sig, {"encoding": "json",
                                               "maxSupportedTransactionVersion": 0}]},
                        timeout=aiohttp.ClientTimeout(total=10),
                    ) as r2:
                        td = await r2.json()
                    res  = td.get("result") or {}
                    meta = res.get("meta") or {}
                    pre_bals  = meta.get("preBalances", [])
                    post_bals = meta.get("postBalances", [])
                    msg_data  = (res.get("transaction") or {}).get("message") or {}
                    accounts  = msg_data.get("accountKeys") or []
                    for idx, acct in enumerate(accounts):
                        acct_key = acct if isinstance(acct, str) else (acct.get("pubkey") or "")
                        if acct_key == addr:
                            if idx < len(pre_bals) and idx < len(post_bals):
                                diff  = post_bals[idx] - pre_bals[idx]
                                fee   = meta.get("fee", 0) if idx == 0 else 0
                                amount = abs(diff + fee) / 1e9   # exclude fee for sender
                                direction = "in" if diff > 0 else "out"
                            break
                except Exception:
                    pass
                return {"hash": sig, "direction": direction, "amount": amount,
                        "confirmations": 0 if err else 1, "at": ts_str, "err": err}

            tasks = [_fetch_tx(si) for si in sig_infos]
            results = await asyncio.gather(*tasks)
            return list(results)
    except Exception:
        return []


async def _sol_balance(self, addr: str) -> dict | None:
    """Fetch SOL balance with both finalized (confirmed) and processed (pending) amounts."""
    url = "https://api.mainnet-beta.solana.com"
    try:
        async with aiohttp.ClientSession() as s:
            async with s.post(
                url,
                json={"jsonrpc": "2.0", "id": 1, "method": "getBalance",
                      "params": [addr, {"commitment": "finalized"}]},
                timeout=aiohttp.ClientTimeout(total=12),
            ) as r:
                j_fin = await r.json()
            async with s.post(
                url,
                json={"jsonrpc": "2.0", "id": 2, "method": "getBalance",
                      "params": [addr, {"commitment": "processed"}]},
                timeout=aiohttp.ClientTimeout(total=12),
            ) as r:
                j_proc = await r.json()
        confirmed = j_fin.get("result", {}).get("value")
        processed = j_proc.get("result", {}).get("value")
        if confirmed is None:
            return None
        return {
            "confirmed": confirmed / 1e9,
            "processed": processed / 1e9 if processed is not None else confirmed / 1e9,
        }
    except Exception:
        return None


async def _sol_get_sigs(self, addr: str, limit: int = 10) -> list[str]:
    """Lightweight: fetch only transaction signatures for an address (no per-tx RPC calls)."""
    url = "https://api.mainnet-beta.solana.com"
    try:
        async with aiohttp.ClientSession() as s:
            async with s.post(
                url,
                json={
                    "jsonrpc": "2.0", "id": 1,
                    "method": "getSignaturesForAddress",
                    "params": [addr, {"limit": limit, "commitment": "confirmed"}],
                },
                timeout=aiohttp.ClientTimeout(total=12),
            ) as r:
                j = await r.json()
        return [item["signature"] for item in (j.get("result") or [])]
    except Exception:
        return []


async def _eth_balance(self, addr: str) -> dict | None:
    """Fetch ETH balance (confirmed + pending) and confirmed USDT ERC-20 balance via Etherscan."""
    USDT_CONTRACT = "0xdAC17F958D2ee523a2206206994597C13D831ec7"
    base = "https://api.etherscan.io/api"
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                f"{base}?module=account&action=balance&address={addr}&tag=latest",
                timeout=aiohttp.ClientTimeout(total=12),
            ) as r:
                j_conf = await r.json()
            async with s.get(
                f"{base}?module=account&action=balance&address={addr}&tag=pending",
                timeout=aiohttp.ClientTimeout(total=12),
            ) as r:
                j_pend = await r.json()
            async with s.get(
                f"{base}?module=account&action=tokenbalance"
                f"&contractaddress={USDT_CONTRACT}&address={addr}&tag=latest",
                timeout=aiohttp.ClientTimeout(total=12),
            ) as r:
                j_usdt = await r.json()
        conf_eth = int(j_conf["result"]) / 1e18 if j_conf.get("status") == "1" else None
        pend_eth = int(j_pend["result"]) / 1e18 if j_pend.get("status") == "1" else conf_eth
        usdt_bal = int(j_usdt["result"]) / 1e6  if j_usdt.get("status") == "1" else None
        return {
            "confirmed_eth": conf_eth,
            "pending_eth":   pend_eth,
            "usdt":          usdt_bal,
        }
    except Exception:
        return None


async def _btc_balance(self, addr: str) -> dict | None:
    """Fetch BTC balance including confirmed + unconfirmed.
    Three sources with circuit-breaker protection:
      1. BlockCypher   — fast, rate-limited
      2. Blockchair    — generous free tier
      3. mempool.space — always free, no rate limit for address stats
    """
    headers = {"User-Agent": "Mozilla/5.0 BloodOathBot/1.0"}

    # ── Primary: BlockCypher ────────────────────────────────────────────────
    if _circuit_ok("blockcypher_btc_bal"):
        try:
            url = f"https://api.blockcypher.com/v1/btc/main/addrs/{addr}/balance"
            async with aiohttp.ClientSession(headers=headers) as s:
                async with s.get(url, timeout=aiohttp.ClientTimeout(total=12)) as r:
                    if r.status == 429:
                        _circuit_fail("blockcypher_btc_bal")
                    elif r.status == 200:
                        j = await r.json()
                        _circuit_success("blockcypher_btc_bal")
                        return {
                            "balance_btc":      j.get("balance", 0) / 1e8,
                            "unconfirmed_btc":  j.get("unconfirmed_balance", 0) / 1e8,
                            "total_received":   j.get("total_received", 0) / 1e8,
                            "total_sent":       j.get("total_sent", 0) / 1e8,
                            "n_tx":             j.get("n_tx", 0),
                            "unconfirmed_n_tx": j.get("unconfirmed_n_txs", 0),
                        }
                    else:
                        _circuit_fail("blockcypher_btc_bal")
        except Exception:
            _circuit_fail("blockcypher_btc_bal")

    # ── Fallback 1: Blockchair ───────────────────────────────────────────────
    if _circuit_ok("blockchair_btc_bal"):
        try:
            url2 = f"https://api.blockchair.com/bitcoin/dashboards/address/{addr}"
            async with aiohttp.ClientSession(headers=headers) as s:
                async with s.get(url2, timeout=aiohttp.ClientTimeout(total=15)) as r:
                    if r.status in (429, 402):
                        _circuit_fail("blockchair_btc_bal")
                    elif r.status == 200:
                        j    = await r.json()
                        row  = ((j.get("data") or {}).get(addr)
                                or (j.get("data") or {}).get(addr.lower()) or {})
                        data = row.get("address", {})
                        _circuit_success("blockchair_btc_bal")
                        confirmed   = int(data.get("balance", 0))             / 1e8
                        unconfirmed = int(data.get("unconfirmed_balance", 0)) / 1e8
                        return {
                            "balance_btc":      confirmed,
                            "unconfirmed_btc":  unconfirmed,
                            "total_received":   int(data.get("received", 0)) / 1e8,
                            "total_sent":       int(data.get("spent", 0))    / 1e8,
                            "n_tx":             int(data.get("transaction_count", 0)),
                            "unconfirmed_n_tx": int(data.get("unconfirmed_transaction_count", 0)),
                        }
                    else:
                        _circuit_fail("blockchair_btc_bal")
        except Exception:
            _circuit_fail("blockchair_btc_bal")

    # ── Fallback 2: mempool.space ────────────────────────────────────────────
    if _circuit_ok("mempoolspace_btc_bal"):
        try:
            url3 = f"https://mempool.space/api/address/{addr}"
            async with aiohttp.ClientSession(headers=headers) as s:
                async with s.get(url3, timeout=aiohttp.ClientTimeout(total=15)) as r:
                    if r.status == 429:
                        _circuit_fail("mempoolspace_btc_bal")
                    elif r.status == 200:
                        j       = await r.json()
                        chain   = j.get("chain_stats",  {})
                        mempool = j.get("mempool_stats", {})
                        _circuit_success("mempoolspace_btc_bal")
                        confirmed   = (chain.get("funded_txo_sum", 0) - chain.get("spent_txo_sum", 0)) / 1e8
                        unconfirmed = (mempool.get("funded_txo_sum", 0) - mempool.get("spent_txo_sum", 0)) / 1e8
                        return {
                            "balance_btc":      confirmed,
                            "unconfirmed_btc":  unconfirmed,
                            "total_received":   chain.get("funded_txo_sum", 0) / 1e8,
                            "total_sent":       chain.get("spent_txo_sum", 0)  / 1e8,
                            "n_tx":             chain.get("tx_count", 0),
                            "unconfirmed_n_tx": mempool.get("tx_count", 0),
                        }
                    else:
                        _circuit_fail("mempoolspace_btc_bal")
        except Exception:
            _circuit_fail("mempoolspace_btc_bal")

    return None


async def _crypto_prices(self) -> dict:
    """Fetch live USD prices for LTC, BTC, SOL.
    Primary: CoinGecko (with proper User-Agent to avoid 403/429).
    Fallback: CoinCap (no key, generous rate limit).
    """
    headers = {"User-Agent": "Mozilla/5.0 BloodOathBot/1.0", "Accept": "application/json"}

    # ── Primary: CoinGecko ──────────────────────────────────────────────────
    url = "https://api.coingecko.com/api/v3/simple/price?ids=litecoin,bitcoin,solana&vs_currencies=usd"
    try:
        async with aiohttp.ClientSession(headers=headers) as s:
            async with s.get(url, timeout=aiohttp.ClientTimeout(total=10)) as r:
                if r.status == 200:
                    j = await r.json()
                    ltc = j.get("litecoin", {}).get("usd")
                    btc = j.get("bitcoin",  {}).get("usd")
                    sol = j.get("solana",   {}).get("usd")
                    if ltc and btc and sol:
                        return {"LTC": float(ltc), "BTC": float(btc), "SOL": float(sol), "USDT": 1.0}
    except Exception:
        pass

    # ── Fallback: CoinCap v2 ────────────────────────────────────────────────
    try:
        url2 = "https://api.coincap.io/v2/assets?ids=litecoin,bitcoin,solana"
        async with aiohttp.ClientSession(headers=headers) as s:
            async with s.get(url2, timeout=aiohttp.ClientTimeout(total=10)) as r:
                if r.status == 200:
                    j = await r.json()
                    prices = {"USDT": 1.0}
                    for asset in j.get("data", []):
                        aid = asset.get("id", "").lower()
                        p   = float(asset.get("priceUsd") or 0)
                        if aid == "litecoin":  prices["LTC"] = p
                        elif aid == "bitcoin":  prices["BTC"] = p
                        elif aid == "solana":   prices["SOL"] = p
                    return prices
    except Exception:
        pass

    return {"USDT": 1.0}


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  PAYMENT CURRENCY SELECT VIEW  (used by /payment_menu)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  WALLET BUTTON UI  (copy addresses · switch sp ↔ ishu · refresh)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

async def _build_wallet_embed(self, wallet_name: str) -> discord.Embed:
    """Fetch all 4 wallet balances for wallet_name in parallel and build a rich embed."""
    waddrs = WALLETS[wallet_name]
    try:
        prices, ltc_r, btc_r, eth_r, sol_r = await asyncio.gather(
            _crypto_prices(),
            _ltc_address_balance(waddrs["LTC"]),
            _btc_balance(waddrs["BTC"]),
            _eth_balance(waddrs["USDT"]),
            _sol_balance(waddrs["SOL"]),
            return_exceptions=True,
        )
    except Exception:
        prices = ltc_r = btc_r = eth_r = sol_r = None

    def _ok(v):
        return None if isinstance(v, Exception) else v

    prices = _ok(prices) or {}
    ltc_r  = _ok(ltc_r)
    btc_r  = _ok(btc_r)
    eth_r  = _ok(eth_r)
    sol_r  = _ok(sol_r)
    ltc_p  = prices.get("LTC") or 0
    btc_p  = prices.get("BTC") or 0
    sol_p  = prices.get("SOL") or 0

    # ── compute total portfolio USD value ─────────────────────────────
    portfolio_usd = 0.0
    ltc_conf = ltc_r["balance_ltc"]  if ltc_r else 0
    btc_conf = btc_r["balance_btc"]  if btc_r else 0
    usdt_val = (eth_r.get("usdt") or 0) if eth_r else 0
    sol_conf = sol_r["confirmed"]    if sol_r is not None else 0
    portfolio_usd = ltc_conf * ltc_p + btc_conf * btc_p + usdt_val + sol_conf * sol_p

    icon  = "👑" if wallet_name == "sp" else "🤝"
    other = "ishu" if wallet_name == "sp" else "sp"

    e = discord.Embed(
        title=f"{icon}  [{wallet_name}]  Live Wallet Balances",
        description=(
            f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"💼  **Portfolio Value  ≈  ${portfolio_usd:,.2f} USD**\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
        ),
        color=C["gold"],
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    e.set_thumbnail(url=_COIN_LOGOS["BTC"])   # BTC gif in corner

    # ── LTC ──────────────────────────────────────────────────────────
    addr = waddrs["LTC"]
    if ltc_r:
        c   = ltc_r["balance_ltc"]
        u   = ltc_r["unconfirmed_ltc"]
        usd = f"💵 **${c * ltc_p:,.2f} USD**" if ltc_p else ""
        val = (
            f"`{addr[:30]}…`\n"
            f"✅ **{c:.8f} LTC**  {usd}\n"
            f"⏳ {f'`{u:+.8f} LTC` pending' if u != 0 else '`none pending`'}\n"
            f"💱 1 LTC = **${ltc_p:,.2f}**  ·  **{ltc_r['n_tx']}** txs"
        )
    else:
        val = f"`{addr[:30]}…`\n⚠️ API unavailable"
    e.add_field(name="🪙  Litecoin (LTC)", value=val, inline=False)

    # ── BTC ──────────────────────────────────────────────────────────
    addr = waddrs["BTC"]
    if btc_r:
        c   = btc_r["balance_btc"]
        u   = btc_r["unconfirmed_btc"]
        usd = f"💵 **${c * btc_p:,.2f} USD**" if btc_p else ""
        val = (
            f"`{addr[:30]}…`\n"
            f"✅ **{c:.8f} BTC**  {usd}\n"
            f"⏳ {f'`{u:+.8f} BTC` pending' if u != 0 else '`none pending`'}\n"
            f"💱 1 BTC = **${btc_p:,.2f}**  ·  **{btc_r['n_tx']}** txs"
        )
    else:
        val = f"`{addr[:30]}…`\n⚠️ API unavailable"
    e.add_field(name="₿  Bitcoin (BTC)", value=val, inline=False)

    # ── USDT ─────────────────────────────────────────────────────────
    addr = waddrs["USDT"]
    if eth_r and eth_r.get("usdt") is not None:
        usdt  = eth_r["usdt"]
        c_eth = eth_r.get("confirmed_eth") or 0
        p_eth = eth_r.get("pending_eth") or c_eth
        diff  = p_eth - c_eth
        val   = (
            f"`{addr[:30]}…`\n"
            f"✅ **${usdt:,.2f} USDT**  💵 **≈ ${usdt:,.2f} USD** *(1:1)*\n"
            f"⛽ Gas: `{c_eth:.6f} ETH`"
            + (f"  ·  ⏳ `{diff:+.6f} ETH` pending" if abs(diff) > 1e-9 else "")
        )
    else:
        val = f"`{addr[:30]}…`\n⚠️ API unavailable"
    e.add_field(name="💵  USDT (ERC-20)", value=val, inline=False)

    # ── SOL ──────────────────────────────────────────────────────────
    addr = waddrs["SOL"]
    if sol_r is not None:
        c    = sol_r["confirmed"]
        diff = sol_r["processed"] - c
        usd  = f"💵 **${c * sol_p:,.2f} USD**" if sol_p else ""
        val  = (
            f"`{addr[:30]}…`\n"
            f"✅ **{c:.6f} SOL**  {usd}\n"
            f"⏳ {f'`{diff:+.6f} SOL` processing' if abs(diff) > 1e-9 else '`none pending`'}\n"
            f"💱 1 SOL = **${sol_p:,.2f}**"
        )
    else:
        val = f"`{addr[:30]}…`\n⚠️ API unavailable"
    e.add_field(name="◎  Solana (SOL)", value=val, inline=False)

    e.set_author(name="Blood Oath Bot", icon_url=_bot_icon())
    e.set_footer(text=footer(
        f"📋 Copy buttons below  ·  🔄 Switch to [{other}] wallet  ·  🔁 Refresh  ·  "
        "BlockCypher · Etherscan · Solana RPC · CoinGecko"
    ))
    return e




class VouchNowView(discord.ui.View):
    def __init__(self, vouch_text: str, vouch_link: str | None, buyer_name: str):
        super().__init__(timeout=None)   # never expires — stays active until the client vouches
        self.vouch_text  = vouch_text
        self.vouch_link  = vouch_link
        self.buyer_name  = buyer_name

    @discord.ui.button(
        label="🎟️  Vouch Now",
        style=discord.ButtonStyle.success,
    )
    async def vouch_now(self, interaction: discord.Interaction, button: discord.ui.Button):
        try:
            # Disable button immediately so it can't be double-clicked
            button.disabled = True
            button.label    = "✅  Vouched!"
            self.stop()
            try:
                await interaction.message.edit(view=self)
            except Exception:
                pass

            divider = "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"

            if self.vouch_link:
                plain_msg = (
                    f"{divider}\n"
                    f"✅ **VOUCH — CLICK TO COPY!**\n"
                    f"{divider}\n\n"
                    f"📋  **Your Vouch:**\n"
                    f"{self.vouch_text}\n\n"
                    f"📌  **Paste it in the vouch channel:**\n"
                    f"➜  {self.vouch_link}\n\n"
                    f"💬  *Copy the text above → open the link → paste & send!*\n"
                    f"{divider}"
                )
            else:
                plain_msg = (
                    f"{divider}\n"
                    f"✅ **VOUCH — CLICK TO COPY!**\n"
                    f"{divider}\n\n"
                    f"📋  **Your Vouch:**\n"
                    f"{self.vouch_text}\n\n"
                    f"⚠️  *No vouch channel set — the seller can run `/setvouchchannel` to add one.*\n"
                    f"{divider}"
                )

            await interaction.response.send_message(plain_msg)

        except Exception as exc:
            try:
                await interaction.response.send_message(
                    f"❌ Button error: `{type(exc).__name__}: {exc}`",
                    ephemeral=True,
                )
            except Exception:
                pass


@app_commands.command(name="vouch", description="Generate a +rep vouch message for a seller")
@_IA
@_IC
@discord.app_commands.describe(
    seller="Seller's @mention, username, or User ID — paste their ID if the picker doesn't work",
    seller_id="(Alternative) Seller's Discord User ID — use when the seller field fails",
    product="Name of the product you bought",
    amount="Quantity (e.g. 1, 2x, 5x)",
    price="Price paid — any format (e.g. $4.99, 0.01 LTC, ₹500)",
)
async def slash_vouch(
    i: discord.Interaction,
    product: str,
    amount: str,
    price: str,
    seller: str | None = None,
    seller_id: str | None = None,
):
    await i.response.defer(ephemeral=False)
    try:
        # ── Resolve seller ─────────────────────────────────────────────────────
        # Accept: discord.User from picker, raw numeric ID, or @mention string.
        resolved_seller: discord.User | None = None

        for raw in filter(None, [seller, seller_id]):
            raw = raw.strip().lstrip("<@!").rstrip(">")
            if raw.isdigit():
                try:
                    resolved_seller = await bot.fetch_user(int(raw))
                    break
                except Exception:
                    continue

        if resolved_seller is None:
            await i.followup.send(
                embed=discord.Embed(
                    description=(
                        "❌ **Could not find the seller.**\n\n"
                        "• Paste the seller's **User ID** into the `seller` field.\n"
                        "• Or use the `seller_id` field with their numeric User ID.\n\n"
                        "*To get a User ID: enable Developer Mode → right-click user → Copy User ID.*"
                    ),
                    color=C["danger"],
                ),
                ephemeral=True,
            )
            return

        # ── Build vouch text ──────────────────────────────────────────────────
        # Uses the seller's @mention so it renders properly when pasted in a channel
        vouch_text = (
            f"`+rep @{resolved_seller.name} LEGIT BOUGHT {product} {amount} "
            f"IN {price} [LEGIT AND INSTANT] || TYSM`"
        )

        # ── Load the SELLER's saved vouch channel link ────────────────────────
        # Each seller sets their own link once via /setvouchchannel.
        # The buyer sees the seller's link so they know where to post.
        try:
            d = load_data()
        except Exception:
            d = {}
        vouch_link = (
            d.get("vouch_settings", {})
             .get("users", {})
             .get(str(resolved_seller.id), {})
             .get("channel_link")
        )

        # ── Safe avatars ──────────────────────────────────────────────────────
        try:
            author_icon = i.user.display_avatar.url if i.user.display_avatar else None
        except Exception:
            author_icon = None
        try:
            seller_icon = resolved_seller.display_avatar.url if resolved_seller.display_avatar else None
        except Exception:
            seller_icon = None

        # ── Main embed ────────────────────────────────────────────────────────
        e = discord.Embed(
            title="💰  Vouch Generated!",
            description=(
                "Your vouch is ready! 🎉\n"
                "Press **🎟️ Vouch Now** below to get the copy-ready text, "
                "then paste it in the vouch channel.\n\n"
                f"📋  **Your Vouch:**\n{vouch_text}"
            ),
            color=0xF1C40F,
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )

        e.set_image(url="https://media.tenor.com/26GTxQvMDVYAAAAC/money-cash.gif")

        if seller_icon:
            e.set_thumbnail(url=seller_icon)

        if author_icon:
            e.set_author(name=f"{i.user.display_name}  ·  Vouch System", icon_url=author_icon)
        else:
            e.set_author(name=f"{i.user.display_name}  ·  Vouch System")

        e.add_field(name="👑  Seller",     value=f"{resolved_seller.mention}\n`{resolved_seller.name}`", inline=True)
        e.add_field(name="📦  Product",    value=f"**{product}**",    inline=True)
        e.add_field(name="🔢  Amount",     value=f"**{amount}**",     inline=True)
        e.add_field(name="💵  Price Paid", value=f"**{price}**",      inline=True)
        e.add_field(name="⚡  Status",     value="✅  Legit & Instant", inline=True)

        if vouch_link:
            e.add_field(name="📌  Vouch Channel", value=vouch_link, inline=False)
        else:
            e.add_field(
                name="⚠️  Vouch Channel",
                value=f"*{resolved_seller.display_name} hasn't set a vouch channel yet.*",
                inline=False,
            )

        e.set_footer(text="🎟️ Click 'Vouch Now' → copy the text → paste in vouch channel!")

        view = VouchNowView(
            vouch_text=vouch_text,
            vouch_link=vouch_link,
            buyer_name=i.user.display_name,
        )
        await i.followup.send(embed=e, view=view)

    except Exception as exc:
        try:
            await i.followup.send(
                f"❌ Failed to generate vouch: `{type(exc).__name__}: {exc}`",
                ephemeral=True,
            )
        except Exception:
            pass


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  /synccmds  — admin force-re-sync slash commands to fix "outdated" errors
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━



@app_commands.command(name="prf", description="Upload a delivery proof / screenshot to the proofs channel")
@_IA
@_IC
@discord.app_commands.describe(
    product="Product name or description (e.g. Netflix Premium x1)",
    image_url="Direct URL to your screenshot (e.g. a Discord CDN link)",
    note="Optional short note shown alongside the proof",
)
async def slash_prf(
    i: discord.Interaction,
    product: str,
    image_url: str | None = None,
    note: str | None = None,
):
    # If no image URL, respond immediately (non-ephemeral, visible to everyone)
    # BEFORE any defer — once you defer(ephemeral=True) every followup is locked ephemeral.
    if not image_url:
        _pending_prf[i.user.id] = {
            "product": product.strip(),
            "note":    note.strip() if note else None,
            "waiting": True,
        }
        # Try to DM the user instructions (same pattern as AutoBuy proof system)
        try:
            await i.user.send(
                f"📸 **Send your delivery screenshot here in this DM now.**\n"
                f"Product: **{product.strip()}**\n"
                "The bot will automatically detect it and post it to the proofs channel."
            )
            await i.response.send_message(
                "📸 Check your DMs! Send your screenshot there and the bot will auto-detect it. 🙏",
                ephemeral=True,
            )
        except discord.Forbidden:
            # DMs closed — tell them to DM the bot manually
            await i.response.send_message(
                "📸 Please **DM this bot** your screenshot directly.\n"
                f"Product: **{product.strip()}** — the bot will auto-detect and post it to the proofs channel. 🙏",
                ephemeral=True,
            )
        return

    # Image URL provided — defer ephemerally and post the proof
    await i.response.defer(ephemeral=True)

    proofs_ch = bot.get_channel(PROOFS_CH_ID)
    if not proofs_ch:
        await i.followup.send(
            embed=discord.Embed(
                description="❌  Proofs channel not found — contact an administrator.",
                color=C["danger"]),
            ephemeral=True)
        return

    proof_e = discord.Embed(
        title="📸  Delivery Proof",
        color=C["success"],
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    proof_e.add_field(name="🛒 Product",  value=product.strip(), inline=False)
    proof_e.add_field(name="👤 Submitted by", value=i.user.mention, inline=True)
    if note:
        proof_e.add_field(name="💬 Note", value=note.strip(), inline=False)
    try:
        proof_e.set_image(url=image_url.strip())
    except Exception:
        proof_e.add_field(name="🔗 Link", value=image_url.strip(), inline=False)
    proof_e.set_footer(text=footer("Proof System"))

    try:
        await proofs_ch.send(embed=proof_e)
    except discord.Forbidden:
        await i.followup.send(
            embed=discord.Embed(
                description=f"❌  Cannot send messages in <#{PROOFS_CH_ID}> — check bot permissions.",
                color=C["danger"]),
            ephemeral=True)
        return

    await i.followup.send(
        embed=discord.Embed(
            description=f"✅  Proof posted in <#{PROOFS_CH_ID}>! Thank you 🙏",
            color=C["success"]),
        ephemeral=True)


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  GLOBAL ERROR HANDLERS — prevent any single crash from taking the bot offline
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━



class Vouch(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

@commands.command(name="vouch")
async def vouch_cmd(ctx, user: discord.Member = None, product: str = None,
                    product_amount: str = None, *, product_price: str = None):
    """,vouch @seller <product> <amount> <price>  — generate a tap-to-copy vouch message."""
    if not user or not product or not product_amount or not product_price:
        e = discord.Embed(
            title="⭐  Vouch Generator — Usage",
            description=(
                f"**Syntax:** `{P}vouch @seller <product> <amount> <price>`\n\n"
                "**Examples:**\n"
                f"`{P}vouch @seller Netflix 2 ₹199`\n"
                f"`{P}vouch @seller Spotify 1 $5`\n"
                f"`{P}vouch @seller Discord Nitro 1 ₹499`\n\n"
                "The bot generates a ready-to-copy vouch text in the standard format."
            ),
            color=C["gold"],
        )
        await ctx.send(embed=e)
        return

    prod_clean  = product.strip()
    amt_clean   = product_amount.strip().lstrip("xX")
    price_clean = product_price.strip()

    vouch_text = (
        f"+rep {user.mention} LEGIT BOUGHT {prod_clean} {amt_clean} "
        f"IN {price_clean} [Legit And Instant] || TYSM"
    )
    vouch_plain = (
        f"+rep @{user.display_name} LEGIT BOUGHT {prod_clean} {amt_clean} "
        f"IN {price_clean} [Legit And Instant] || TYSM"
    )

    vouch_ch   = bot.get_channel(VOUCH_CH_ID)
    vouch_link = vouch_ch.mention if vouch_ch else f"<#{VOUCH_CH_ID}>"

    e = discord.Embed(
        title="⭐  Vouch Generated",
        color=C["gold"],
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    e.add_field(name="🧑 Seller",  value=user.mention,   inline=True)
    e.add_field(name="📦 Product", value=prod_clean,      inline=True)
    e.add_field(name="🔢 Amount",  value=amt_clean,       inline=True)
    e.add_field(name="💰 Price",   value=price_clean,     inline=True)
    e.add_field(name="📌 Post in", value=vouch_link,      inline=True)
    e.add_field(name="\u200b",     value="\u200b",        inline=True)
    e.add_field(
        name="👇  Tap to copy (mobile-friendly)",
        value=f"```\n{vouch_plain}\n```",
        inline=False,
    )
    e.set_footer(text=footer(f"Generated for {ctx.author.display_name}"))
    await ctx.send(embed=e)

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  AUTOBUY SHOP PANEL  ·  COMMAND
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def _autobuy_manage_check():
    """Allow server administrators or the configured AutoBuy staff role."""
    async def predicate(self, ctx):
        if not ctx.guild:
            raise commands.CheckFailure("AutoBuy can only be used in a server.")
        if ctx.author.guild_permissions.administrator:
            return True
        role = ctx.guild.get_role(AUTOBUY_STAFF_ROLE_ID)
        if role and role in getattr(ctx.author, "roles", []):
            return True
        raise commands.MissingPermissions(["administrator or AutoBuy staff"])
    return commands.check(predicate)


def _autobuy_channel_permissions(ctx) -> tuple[list[str], str]:
    """Return channel-level missing permissions and the Discord error context."""
    guild = ctx.guild
    me = guild.me if guild else None
    if not guild or not me:
        return [], "the bot member is not available in this server"

    perms = ctx.channel.permissions_for(me)
    required = {
        "View Channel": perms.view_channel,
        "Send Messages": perms.send_messages,
        "Embed Links": perms.embed_links,
        "Attach Files": perms.attach_files,
    }
    missing = [name for name, allowed in required.items() if not allowed]
    return missing, "channel permissions include server and channel overrides"


async def _send_autobuy_panel(self, ctx, embed: discord.Embed, view: discord.ui.View) -> bool:
    """Post a panel with graceful fallbacks for channel permission overrides.

    The normal panel uses an embed, buttons, and the banner attachment. If
    Discord rejects the optional banner attachment, retry with the embed and
    buttons only. Never send a duplicate plain-text product summary.
    """
    try:
        await ctx.send(
            embed=embed,
            view=view,
            file=discord.File(BANNER_GIF, filename="blood_oath.gif"),
        )
        return True
    except (discord.Forbidden, discord.HTTPException) as exc:
        print(f"⚠️  AutoBuy panel attachment send failed: {exc!r}")
    except Exception as exc:
        print(f"⚠️  AutoBuy panel send failed: {exc!r}")

    # Attach Files is the most common channel-level difference. Keep the
    # product panel and buttons even when the decorative GIF is blocked.
    try:
        embed.remove_image()
        await ctx.send(embed=embed, view=view)
        return True
    except (discord.Forbidden, discord.HTTPException) as exc:
        print(f"⚠️  AutoBuy panel embed send failed: {exc!r}")
    except Exception as exc:
        print(f"⚠️  AutoBuy panel fallback failed: {exc!r}")

    # A malformed legacy product record can still make the rich embed invalid.
    # Retry with a valid minimal embed, while keeping the live buttons.
    minimal = discord.Embed(
        title="🛍️  AutoBuy Shop",
        description="Use the buttons below to browse products or buy.",
        color=C["orange"],
    )
    minimal.set_footer(text=footer("AutoBuy Shop"))
    try:
        await ctx.send(embed=minimal, view=view)
        return True
    except (discord.Forbidden, discord.HTTPException) as exc:
        print(f"⚠️  AutoBuy minimal embed send failed: {exc!r}")
    except Exception as exc:
        print(f"⚠️  AutoBuy minimal embed fallback failed: {exc!r}")

    # Do not fall back to plain content. If Discord rejects the view itself,
    # still leave the user with an embed rather than an empty command result.
    try:
        await ctx.send(embed=minimal)
        return True
    except (discord.Forbidden, discord.HTTPException) as exc:
        print(f"⚠️  AutoBuy embed-only send failed: {exc!r}")
    except Exception as exc:
        print(f"⚠️  AutoBuy final embed send failed: {exc!r}")
    return False




async def setup(self, bot: commands.Bot):
    await bot.add_cog(Vouch(bot))
