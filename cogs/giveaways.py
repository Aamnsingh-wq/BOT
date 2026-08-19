import discord
from discord.ext import commands, tasks
import datetime
import asyncio
import json
import random
from config import PREFIX, LOG_CH_ID, STAFF_ROLE_ID
from core.database import load_giveaways, save_giveaways
from utils.cog_shared import bot, C, P, footer, send_log, register_module_commands

# ── Custom Animated Emojis ────────────────────────────────────────────────
# Replace the 18-digit placeholder IDs with your real server emoji IDs.
# Animated: <a:name:ID>   |   Static: <:name:ID>
# How to get an emoji ID:  type  \:emojiname:  in any Discord chat.
GW_EMOJI = {
    "giveaway":  "<a:giveaway:000000000000000001>",
    "tada":      "<a:tada:000000000000000002>",
    "crown":     "<a:crown:000000000000000003>",
    "gift":      "<a:gift:000000000000000004>",
    "star":      "<a:star:000000000000000005>",
    "confetti":  "<a:confetti:000000000000000006>",
    "diamond":   "<a:diamond:000000000000000007>",
}
GW_EMOJI_PLAIN = {
    "giveaway": "🎉", "tada": "🎊", "crown": "👑",
    "gift": "🎁", "star": "⭐", "confetti": "🎊", "diamond": "💎",
}

def ge(name: str) -> str:
    """Return the custom animated emoji, or its plain fallback."""
    val = GW_EMOJI.get(name, "")
    if "000000000000000" in val:
        return GW_EMOJI_PLAIN.get(name, "🎉")
    return val

GW_COLOR_ACTIVE = 0xF700FF
GW_COLOR_ENDED  = 0x2F3136
GW_COLOR_WIN    = 0xF1C40F
GW_COLOR_DROP   = 0xFF8C00


def _parse_dur(text: str) -> int | None:
    units = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
    text  = text.lower().strip()
    try:
        return int(text[:-1]) * units.get(text[-1], 60)
    except Exception:
        return None


def _bar(count: int, width: int = 22) -> str:
    filled = min(count, width)
    return "▰" * filled + "▱" * (width - filled)


def _fmt_time(seconds: int) -> str:
    d, r = divmod(seconds, 86400)
    h, r = divmod(r, 3600)
    m    = r // 60
    parts = []
    if d: parts.append(f"{d}d")
    if h: parts.append(f"{h}h")
    if m: parts.append(f"{m}m")
    return " ".join(parts) or "< 1m"


def giveaway_embed(
    prize:       str,
    winners:     int,
    host_id:     int,
    end_dt:      datetime.datetime,
    entrants:    list,
    reqs:        str | None  = None,
    bonus_roles: dict | None = None,
    ended:       bool        = False,
    winner_ids:  list | None = None,
) -> discord.Embed:
    unique = list(set(entrants))
    count  = len(unique)
    ts     = int(end_dt.timestamp())
    color  = GW_COLOR_ENDED if ended else GW_COLOR_ACTIVE
    title  = (
        f"{ge('giveaway')}  Giveaway Ended  {ge('giveaway')}"
        if ended else
        f"{ge('giveaway')}  G I V E A W A Y  {ge('giveaway')}"
    )
    e    = discord.Embed(title=title, color=color, timestamp=end_dt)
    desc = f"## {ge('gift')} {prize[:46] + ('…' if len(prize) > 46 else '')}\n{'─' * 38}\n"
    if reqs:
        desc += f"> {ge('star')} **Requirements:** {reqs}\n"
    if bonus_roles:
        parts = [f"<@&{rid}> `×{mult}`" for rid, mult in bonus_roles.items()]
        desc += f"> {ge('diamond')} **Bonus Entries:** {'  ·  '.join(parts)}\n"
    desc += (
        f"> 🏆 **Winners:** `{winners}`\n"
        f"> 🎙️ **Hosted by:** <@{host_id}>\n"
        f"> ⏱️ **{'Ended' if ended else 'Ends'}:** "
        f"<t:{ts}:R>  ·  <t:{ts}:F>\n"
    )
    if ended:
        if winner_ids:
            mentions = "  ".join(f"<@{uid}>" for uid in winner_ids)
            desc += f"\n{ge('crown')} **Winner{'s' if len(winner_ids) > 1 else ''}:** {mentions}\n"
        else:
            desc += f"\n😔 **No valid entrants.**\n"
    desc += f"\n**`[{_bar(count)}]`**\n**{count}** {'entrant' if count == 1 else 'entrants'}\n"
    if not ended:
        desc += (
            f"\n> *Click {ge('tada')} **Enter** to join the giveaway!*\n"
            f"> *Already entered? Click 🚪 **Leave** to withdraw.*"
        )
    e.description = desc
    e.set_footer(text=f"{'Ended' if ended else 'Ends'} at")
    return e


async def _refresh_gw_embed(self, interaction: discord.Interaction, gw: dict, gid: str) -> None:
    g   = gw[gid]
    end = datetime.datetime.fromisoformat(g["end_time"])
    try:
        await interaction.message.edit(embed=giveaway_embed(
            g["prize"], g["winners"], g["host_id"], end,
            g["entrants"], g.get("requirements"), g.get("bonus_roles"),
        ))
    except Exception:
        pass


class GiveawayView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Enter Giveaway", style=discord.ButtonStyle.success,
        emoji="🎉", custom_id="gw:enter", row=0,
    )
    async def enter_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        gw  = load_giveaways()
        gid = str(interaction.message.id)
        g   = gw.get(gid)
        if not g or g.get("ended"):
            await interaction.response.send_message("❌ This giveaway has already ended.", ephemeral=True)
            return
        uid = str(interaction.user.id)
        if uid in g["entrants"]:
            await interaction.response.send_message(
                f"⚠️ You're already entered! Use **Leave** if you want to exit.", ephemeral=True)
            return
        req_roles = g.get("req_roles", [])
        if req_roles:
            member_rids = [str(r.id) for r in interaction.user.roles]
            for rid in req_roles:
                if rid not in member_rids:
                    role = interaction.guild.get_role(int(rid))
                    await interaction.response.send_message(
                        f"❌ You need the **{role.name if role else rid}** role to enter!", ephemeral=True)
                    return
        bonus_roles  = g.get("bonus_roles", {})
        member_rids  = [str(r.id) for r in interaction.user.roles]
        highest_mult = 1
        for rid, mult in bonus_roles.items():
            if rid in member_rids:
                highest_mult = max(highest_mult, int(mult))
        for _ in range(highest_mult):
            g["entrants"].append(uid)
        save_giveaways(gw)
        bonus_txt = (
            f" **(+{highest_mult - 1} bonus {'entry' if highest_mult - 1 == 1 else 'entries'}!)**"
            if highest_mult > 1 else ""
        )
        await interaction.response.send_message(
            f"✅ You've entered **{g['prize']}**!{bonus_txt}\n"
            f"**{len(set(g['entrants']))}** total participants.", ephemeral=True)
        await _refresh_gw_embed(interaction, gw, gid)

    @discord.ui.button(
        label="Leave", style=discord.ButtonStyle.danger,
        emoji="🚪", custom_id="gw:leave", row=0,
    )
    async def leave_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        gw  = load_giveaways()
        gid = str(interaction.message.id)
        g   = gw.get(gid)
        if not g or g.get("ended"):
            await interaction.response.send_message("❌ This giveaway has already ended.", ephemeral=True)
            return
        uid = str(interaction.user.id)
        if uid not in g["entrants"]:
            await interaction.response.send_message("❌ You're not in this giveaway!", ephemeral=True)
            return
        g["entrants"] = [e for e in g["entrants"] if e != uid]
        save_giveaways(gw)
        await interaction.response.send_message(
            f"👋 You've left the **{g['prize']}** giveaway.", ephemeral=True)
        await _refresh_gw_embed(interaction, gw, gid)

    @discord.ui.button(
        label="Participants", style=discord.ButtonStyle.secondary,
        emoji="👥", custom_id="gw:list", row=0,
    )
    async def list_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        gw  = load_giveaways()
        gid = str(interaction.message.id)
        g   = gw.get(gid)
        if not g:
            await interaction.response.send_message("Giveaway not found.", ephemeral=True)
            return
        unique = list(set(g["entrants"]))
        if not unique:
            await interaction.response.send_message("Nobody has entered yet!", ephemeral=True)
            return
        shown    = unique[:50]
        mentions = " ".join(f"<@{uid}>" for uid in shown)
        txt = f"**{len(unique)} participant(s):**\n{mentions}"
        if len(unique) > 50:
            txt += f"\n*… and {len(unique) - 50} more*"
        await interaction.response.send_message(txt, ephemeral=True)


class DropView(discord.ui.View):
    def __init__(self, host_id: int, prize: str):
        super().__init__(timeout=3600)
        self.host_id = str(host_id)
        self.prize   = prize
        self.claimed = False

    @discord.ui.button(label="⚡  Claim Now!", style=discord.ButtonStyle.success, emoji="⚡")
    async def claim_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.claimed:
            await interaction.response.send_message("❌ Already claimed!", ephemeral=True)
            return
        if str(interaction.user.id) == self.host_id:
            await interaction.response.send_message("❌ You can't claim your own drop!", ephemeral=True)
            return
        self.claimed    = True
        button.disabled = True
        button.label    = f"Claimed by {interaction.user.display_name}"
        await interaction.message.edit(view=self)
        win_e = discord.Embed(
            title=f"⚡  Drop Claimed — {self.prize}",
            description=(
                f"### {ge('crown')} {interaction.user.mention} won!\n\n"
                f"{ge('gift')} **Prize:** {self.prize}\n"
                f"🎙️ **Hosted by:** <@{self.host_id}>\n\n"
                f"Congratulations! Contact the host to claim your prize. {ge('confetti')}"
            ),
            color=GW_COLOR_WIN,
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        await interaction.response.send_message(content=interaction.user.mention, embed=win_e)
        self.stop()


async def end_giveaway(self, gid: str) -> None:
    gw = load_giveaways()
    g  = gw.get(gid)
    if not g or g.get("ended"):
        return
    guild   = bot.get_guild(g["guild_id"])
    channel = guild.get_channel(g["channel_id"]) if guild else None
    if not channel:
        return
    pool     = g["entrants"]
    unique   = list(set(pool))
    end_dt   = datetime.datetime.fromisoformat(g["end_time"])
    jump_url = "#"
    if pool:
        sample_uids = []
        pool_copy   = pool.copy()
        draw_count  = min(g["winners"], len(unique))
        for _ in range(draw_count):
            if not pool_copy:
                break
            chosen = random.choice(pool_copy)
            sample_uids.append(chosen)
            pool_copy = [e for e in pool_copy if e != chosen]
        winner_mentions = [f"<@{uid}>" for uid in sample_uids]
    else:
        sample_uids     = []
        winner_mentions = []
    msg = None
    try:
        msg      = await channel.fetch_message(int(gid))
        jump_url = msg.jump_url
        end_e    = giveaway_embed(
            g["prize"], g["winners"], g["host_id"], end_dt,
            unique, g.get("requirements"), g.get("bonus_roles"),
            ended=True, winner_ids=sample_uids,
        )
        await msg.edit(embed=end_e, view=None)
    except Exception:
        pass
    if sample_uids:
        w_ping = " ".join(winner_mentions)
        ann_e  = discord.Embed(
            title=f"{ge('confetti')}  Giveaway Ended — {g['prize']}",
            description=(
                f"### {ge('crown')} Congratulations!\n"
                f"{w_ping}\n\n"
                f"{ge('gift')} **Prize:** {g['prize']}\n"
                f"🎙️ **Hosted by:** <@{g['host_id']}>\n"
                + (f"🔗 [Jump to Giveaway]({jump_url})\n" if jump_url != "#" else "")
                + f"\n*Contact the host to claim your prize.*"
            ),
            color=GW_COLOR_WIN,
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        ann_e.set_footer(text=f"{len(unique)} total participants")
        ann_msg = await channel.send(content=w_ping, embed=ann_e)
        for uid in sample_uids:
            member = guild.get_member(int(uid))
            if member:
                try:
                    dm_e = discord.Embed(
                        title=f"🏆  You Won — {g['prize']}!",
                        description=(
                            f"Congratulations! You won the **{g['prize']}** giveaway "
                            f"in **{guild.name}**! {ge('confetti')}\n\n"
                            f"🎙️ Hosted by <@{g['host_id']}>\n"
                            + f"🔗 [Jump to announcement]({ann_msg.jump_url})\n"
                            + "\nPlease contact the host in the server to claim your prize."
                        ),
                        color=GW_COLOR_WIN,
                        timestamp=datetime.datetime.now(datetime.timezone.utc),
                    )
                    if guild.icon:
                        dm_e.set_thumbnail(url=guild.icon.url)
                    await member.send(embed=dm_e)
                except discord.Forbidden:
                    pass
    else:
        no_e = discord.Embed(
            title=f"{ge('giveaway')}  Giveaway Ended — {g['prize']}",
            description="😔 Nobody entered, so there are no winners this time.",
            color=GW_COLOR_ENDED,
        )
        await channel.send(embed=no_e)
    gw[gid]["ended"]      = True
    gw[gid]["winner_ids"] = sample_uids
    save_giveaways(gw)




class _GPanelView(discord.ui.View):
    def __init__(self, gid: str, prize: str):
        super().__init__(timeout=180)
        self.gid   = gid
        self.prize = prize

    @discord.ui.button(label="✅  End Now", style=discord.ButtonStyle.success, row=0)
    async def end_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message("❌ Manage Server required.", ephemeral=True)
            return
        gw = load_giveaways()
        if self.gid not in gw or gw[self.gid].get("ended"):
            await interaction.response.send_message("❌ Already ended.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        await end_giveaway(self.gid)
        await interaction.followup.send(
            embed=discord.Embed(
                description=f"✅ Giveaway **{self.prize}** ended — winners picked!",
                color=C["success"]), ephemeral=True)
        self.stop()

    @discord.ui.button(label="🚫  Cancel", style=discord.ButtonStyle.danger, row=0)
    async def cancel_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message("❌ Manage Server required.", ephemeral=True)
            return
        gw = load_giveaways()
        if self.gid not in gw or gw[self.gid].get("ended"):
            await interaction.response.send_message("❌ Already ended.", ephemeral=True)
            return
        g  = gw[self.gid]
        ch = interaction.guild.get_channel(g["channel_id"])
        try:
            msg = await ch.fetch_message(int(self.gid))
            await msg.edit(embed=discord.Embed(
                title="🚫  Giveaway Cancelled",
                description=(
                    f"**Prize:** {g['prize']}\n"
                    f"Cancelled by {interaction.user.mention}."
                ),
                color=C["danger"]), view=None)
        except Exception:
            pass
        gw[self.gid]["ended"] = True
        save_giveaways(gw)
        await interaction.response.send_message(
            embed=discord.Embed(
                description=f"✅ Giveaway **{self.prize}** cancelled.", color=C["success"]),
            ephemeral=True)
        self.stop()

    @discord.ui.button(label="🔁  Reroll", style=discord.ButtonStyle.primary, row=0)
    async def reroll_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message("❌ Manage Server required.", ephemeral=True)
            return
        gw = load_giveaways()
        g  = gw.get(self.gid)
        if not g or not g.get("ended"):
            await interaction.response.send_message(
                "❌ This giveaway hasn't ended yet. End it first.", ephemeral=True)
            return
        unique = list(set(g["entrants"]))
        if not unique:
            await interaction.response.send_message("❌ No entrants to reroll.", ephemeral=True)
            return
        winner  = random.choice(unique)
        mention = f"<@{winner}>"
        e = discord.Embed(
            title=f"🔁  Reroll — {self.prize}",
            description=(
                f"### {ge('crown')} New Winner!\n"
                f"{mention}\n\nCongratulations! {ge('confetti')}"
            ),
            color=GW_COLOR_WIN,
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        e.set_footer(text=f"Rerolled by {interaction.user.display_name}")
        await interaction.response.send_message(content=mention, embed=e)




class Giveaways(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

        # IMPORTANT:
        # giveaway_loop must be a member of this Cog because __init__
        # starts it with self.giveaway_loop.start().
        #
        # The previous version defined giveaway_loop at module level,
        # which caused:
        #   AttributeError: 'Giveaways' object has no attribute 'giveaway_loop'
        self.giveaway_loop.start()

    def cog_unload(self):
        if self.giveaway_loop.is_running():
            self.giveaway_loop.cancel()

    @tasks.loop(seconds=30)
    async def giveaway_loop(self):
        try:
            now = datetime.datetime.now(datetime.timezone.utc)

            for gid, g in list(load_giveaways().items()):
                if g.get("ended"):
                    continue

                try:
                    end_dt = datetime.datetime.fromisoformat(g["end_time"])

                    # Handle old stored timestamps that may not contain
                    # timezone information.
                    if end_dt.tzinfo is None:
                        end_dt = end_dt.replace(tzinfo=datetime.timezone.utc)

                    if now >= end_dt:
                        await end_giveaway(gid)

                except (KeyError, TypeError, ValueError) as exc:
                    print(
                        f"⚠️ Invalid giveaway data for {gid}: {exc!r}"
                    )

        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # Do not allow one bad giveaway to kill the background loop.
            print(f"⚠️ giveaway_loop iteration error: {exc!r}")

    @giveaway_loop.before_loop
    async def _before_giveaway_loop(self):
        await self.bot.wait_until_ready()
        print("✅ Giveaway background loop started (30s interval)")

    @giveaway_loop.error
    async def _giveaway_loop_error(self, exc: BaseException):
        print(
            f"⚠️ giveaway_loop crashed: {exc!r}"
        )
        # discord.py stops a task loop when its callback raises.
        # Restart it after a short delay.
        await asyncio.sleep(10)

        if not self.giveaway_loop.is_running():
            try:
                self.giveaway_loop.restart()
                print("🔄 giveaway_loop restarted")
            except RuntimeError as restart_error:
                print(
                    f"❌ Could not restart giveaway_loop: "
                    f"{restart_error!r}"
                )


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  HELP SYSTEM
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

HELP = {
    "home": {
        "emoji": "🏠", "label": "Home", "color": C["brand"],
        "title": "📖  Command Reference",
        "desc": (
            f"**Prefix:** `{P}`   •   Use the dropdown to pick a category.\n\n"
            "```\n"
            f"  🎫  Tickets           {P}ticket, {P}close …\n"
            f"  💱  Exchange System   {P}rates, {P}setrate, {P}delrate, {P}done …\n"
            f"  🛡️  Moderation        {P}ban, {P}kick, {P}mute …\n"
            f"  🔧  Utility           {P}dm, {P}say, {P}status …\n"
            f"  💳  Payments & QR     {P}payment, {P}payqr, {P}mybal, {P}ishubal …\n"
            f"  💼  Live Wallet Bal   {P}mybal [sp|ishu] — buttons + copy addresses\n"
            f"  🛍️  AutoBuy Shop      {P}shoppanel  (live buy buttons)\n"
            f"  🎉  Giveaway          {P}gstart, {P}gdrop, {P}gpanel …\n"
            f"  📨  Invites & Status  {P}invites, {P}inviteinfo, {P}inviteleader …\n"
            f"  🏅  Leveling          {P}rank, {P}leaderboard …\n"
            f"  👋  Welcome / Leave   {P}setwelcomechannel …\n"
            f"  🤖  AutoMod           {P}automod, {P}antispam, {P}antiraid …\n"
            "```\n"
            "> *(Staff)* = Staff role  ·  *(Admin)* = Administrator"
        ),
        "fields": [],
    },
    "exchange": {
        "emoji": "💱", "label": "Exchange System", "color": C["teal"],
        "title": "💱  Exchange System",
        "desc": (
            "Staff-verified currency exchange — swap **Fiat ↔ Crypto** with a 5-step button wizard.\n"
            "Rates are set **per $1 USD**. All info is collected before the ticket is created."
        ),
        "fields": [
            ("🎫  How to Open an Exchange Ticket  (5-step wizard)",
             "1. Click **💱 Exchange Currency** in the ticket panel\n"
             "2. Read TOS → click **✅ I Agree**\n"
             "3. Choose direction: **💸 Fiat → Crypto** or **🔄 Crypto → Fiat**\n"
             "4. Pick your fiat currency: ₹ **INR** · Rs **NPR** · ৳ **BDT** · Rs **PKR**\n"
             "5. Pick UPI/payment app: 📱 PhonePe · 🅖 GPay · 📲 Paytm · 🏦 Bank · 🔗 Other\n"
             "6. Pick crypto: 🪙 **LTC** · ◎ **SOL** · 💵 **USDT** · ₿ **BTC**\n"
             "7. Enter amount via numpad → auto-calculates USD value\n"
             "8. Review full summary → **✅ Confirm** → ticket created with all details shown", False),
            ("📊  Rate Display (Anyone)",
             f"`{P}rates` — show all rates in **fiat per $1 USD** format\n"
             f"   Aliases: `,exrates`  `,exchangerates`\n\n"
             "💱 **Exchange Rates** button also on the ticket panel — shows the same info", False),
            ("⚙️  Rate Admin Commands *(Admin only)*",
             f"`{P}setrate 'CURRENCY1' TO 'CURRENCY2' 'Amount'`\n"
             f"   **Rates are per $1 USD** — set each direction separately\n"
             f"   e.g. `{P}setrate 'INR' TO 'CRYPTO' '103'`  →  INR TO CRYPTO: ₹103/$\n"
             f"   e.g. `{P}setrate 'CRYPTO' TO 'INR' '100'`  →  CRYPTO TO INR: ₹100/$\n"
             f"   e.g. `{P}setrate 'NPR' TO 'CRYPTO' '180'`  ·  `{P}setrate 'CRYPTO' TO 'NPR' '130'`\n"
             f"   Aliases: `,addrate`  `,editrate`\n\n"
             f"`{P}delrate <CURRENCY>` — remove rates for a currency\n"
             f"   e.g. `{P}delrate INR`  ·  Aliases: `,removerate`  `,rmrate`", False),
            ("⚡  Staff Commands — Inside Exchange Ticket",
             f"`{P}done` — mark deal complete *(Staff only)*\n"
             "   → Shows buyer a confirmation embed with full deal info\n"
             "   → Buyer clicks ✅ Yes → auto-vouch posted · ticket closes in **30 s**\n"
             "   → Buyer clicks ❌ No → flagged for staff to resolve\n\n"
             f"`{P}close` — close & archive ticket\n"
             f"`{P}adduser @u` — add member to ticket *(Staff)*\n"
             f"`{P}claim` — claim via control bar button", False),
            ("📝  Auto-Generated Vouch (after buyer confirms)",
             "`+rep @claimer LEGIT EXCHANGED {FROM} TO ~${USD} {CRYPTO} [FIAT TO CRYPTO] {LEGIT AND INSTANT} || TYSM`\n\n"
             "Buyer is given the format + a **⭐ Vouch Now** button after confirming receipt.", False),
            ("💡  Rate Calculation Examples",
             "Rate set: `'INR' TO 'CRYPTO' '103'`  +  `'CRYPTO' TO 'INR' '100'`\n"
             "• User sends **₹5,000** → ~**$48.54** worth of crypto\n"
             "• User wants **₹5,000** back → must send ~**$50.00** worth of crypto\n\n"
             "Rate set: `'NPR' TO 'CRYPTO' '180'`  +  `'CRYPTO' TO 'NPR' '130'`\n"
             "• User sends **Rs 9,000** → ~**$50.00** worth of crypto\n"
             "• User wants **Rs 6,500** back → must send ~**$50.00** worth of crypto", False),
        ],
    },
    "tickets": {
        "emoji": "🎫", "label": "Tickets", "color": C["brand"],
        "title": "🎫  Ticket Commands",
        "desc": "Private support channels with transcripts and deal reminders.",
        "fields": [
            ("Panel Setup",
             f"`{P}ticket` — Post ticket panel *(Admin)*", False),
            ("Inside a Ticket",
             f"`{P}close` — Close & archive\n"
             f"`{P}transcript` — Download log *(Staff)*\n"
             f"`{P}adduser @u` — Add member *(Staff)*\n"
             f"`{P}removeuser @u` — Remove member *(Staff)*\n"
             f"`{P}renameticket <name>` — Rename current ticket channel *(Staff)*", False),
            ("🔔  Deal Reminder Button",
             "Inside every ticket, click **Send Reminder** *(Staff only)*.\n"
             "A modal lets you add a custom note, then:\n"
             "• DMs the ticket opener with an action-required card\n"
             "• Pings them in the ticket channel\n"
             "• Logs the reminder to the log channel", False),
            ("📌  Flow",
             "1. User picks ticket type from dropdown (6 categories):\n"
             "   🛒 Purchase  ·  🛠️ Support  ·  🚨 Report\n"
             "   🤝 Partnership  ·  💱 Exchange Currency  ·  🎁 ID Claim Reward\n"
             "2. Private channel + staff role auto-access\n"
             "3. Close → transcript to log + opener's DM", False),
        ],
    },
    "moderation": {
        "emoji": "🛡️", "label": "Moderation", "color": C["danger"],
        "title": "🛡️  Moderation Commands",
        "desc": "All actions DM the user and are logged.",
        "fields": [
            ("Bans & Kicks",
             f"`{P}kick @u [reason]`\n`{P}ban @u [reason]`\n"
             f"`{P}ipban @u [reason]` — +7d msg delete\n`{P}unban <id>`", False),
            ("Timeout", f"`{P}mute @u [mins]` — default 10 min\n`{P}unmute @u`", False),
            ("Warnings", f"`{P}warn @u [reason]`\n`{P}warnings [@u]`\n`{P}clearwarn @u`", False),
            ("Channel", f"`{P}purge <n>` (1–1000)\n`{P}lock` / `{P}unlock`", False),
            ("💡  Examples",
             f"`{P}ban @User Repeated spam`\n`{P}mute @User 30 Toxic`\n`{P}purge 100`", False),
        ],
    },
    "utility": {
        "emoji": "🔧", "label": "Utility", "color": C["success"],
        "title": "🔧  Utility Commands",
        "desc": "General tools for staff and members.",
        "fields": [
            ("Messaging *(Staff)*",
             f"`{P}dm @u <msg>`\n`{P}say <msg>`\n`{P}pingevery [msg]`\n"
             f"`{P}announce <msg>`\n`{P}embed <Title>|<Desc>`\n"
             "Custom emoji: paste it directly from Discord for other-server emojis "
             "(`<:name:id>` / `<a:name:id>`), or type `:emoji_name:` when the bot "
             "is connected to that emoji's server.", False),
            ("Info",
             f"`{P}ping` — latency with signal bar\n`{P}serverinfo`\n"
             f"`{P}userinfo [@u]`\n`{P}avatar [@u]`\n"
             f"`{P}status @u` — 🟢🟡🔴⚫ + activity", False),
            ("💡  Examples",
             f"`{P}status @User`\n`{P}embed Sale!|20% off today`", False),
        ],
    },
    "payments": {
        "emoji": "💳", "label": "Payments & QR", "color": C["gold"],
        "title": "💳  Payments & Balance Commands",
        "desc": "Payment QR codes, wallet addresses, balance management, transactions, sales, feedback.",
        "fields": [
            ("💳  Payment Addresses & Live Balances",
             f"`{P}payment` — picker → choose **sp** or **ishu** → live balances + 📋 copy buttons\n"
             f"`{P}payment sp` — go straight to sp's addresses + live balances\n"
             f"`{P}payment ishu` — go straight to ishu's addresses + live balances\n"
             "Aliases: `,pay` · `,payinfo`", False),
            ("💼  Live Wallet Balance Card",
             f"`{P}mybal` — picker → choose **sp** or **ishu** → confirmed + unconfirmed balances\n"
             f"`{P}mybal sp` — sp wallet directly  ·  `{P}mybal ishu` — ishu wallet directly\n"
             f"`{P}ishubal` — ishu wallet shortcut\n"
             "Each view has **📋 Copy LTC / BTC / USDT / SOL** buttons and a **🔄 Switch Wallet** button.\n"
             "Aliases for mybal: `,mywallet` · `,wallets` · `,spbal`", False),
            ("🔎  Address Balance Checker",
             f"`{P}bal ltc <address>` — confirmed + unconfirmed LTC balance + last 3 TXs\n"
             f"`{P}bal sol <address>` — confirmed + unconfirmed SOL balance + last 3 TXs\n"
             "Works for **any** address — not just saved wallets.", False),
            ("🔥  Payment QR Generator — 4 Currencies, 2 Wallets",
             f"`{P}payqr ltc  <$amt> [sp|ishu]` — **$USD → LTC** live rate QR\n"
             f"`{P}payqr btc  <$amt> [sp|ishu]` — **$USD → BTC** live rate QR\n"
             f"`{P}payqr usdt <$amt> [sp|ishu]` — USDT exact amount QR (ERC-20)\n"
             f"`{P}payqr sol  <$amt> [sp|ishu]` — **$USD → SOL** live rate QR\n\n"
             "Default wallet = **sp**. Add `ishu` at the end to use ishu's address.\n"
             f"Run `{P}payqr` with no args to see the full usage card.", False),
            ("🧾  Transactions",
             f"`{P}addtx @u <amt> [note]` — log a manual tx *(Admin)*\n"
             f"`{P}removetx @u <#>` — delete tx by index *(Admin)*\n"
             f"`{P}cleartx @u` — wipe all txs for a user *(Admin)*\n"
             f"`{P}txhistory [@u]` — full log · last 20 · date range · stats\n"
             f"`{P}txstats [@u]` — analytics: total, avg, largest, monthly\n"
             f"`{P}settxlimit <amt>` — set max single-tx limit *(Admin)*", False),
            ("⭐  Vouch",
             f"`{P}vouch @seller <product> <amount> <price>` — tap-to-copy vouch", False),
            ("💡  Examples",
             f"`{P}payment` · `{P}payment ishu` · `{P}mybal sp` · `{P}ishubal`\n"
             f"`{P}payqr ltc 50` · `{P}payqr ltc 50 ishu` · `{P}payqr usdt 100`\n"
             f"`{P}txstats @u` · `{P}vouch @seller Netflix 2 ₹199`", False),
        ],
    },
    "products": {
        "emoji": "🛍️", "label": "AutoBuy Shop Panel", "color": C["orange"],
        "title": "🛍️   AutoBuy Shop Panel",
        "desc": "Live product panel — customers browse and **auto-buy via buttons** (creates a private AutoBuy ticket, no commands needed).",
        "fields": [
            ("Post the Panel *(Admin)*",
             f"`{P}shoppanel` — Post the live AutoBuy Shop panel\n"
             "Browse products with ⬅️ ➡️, click 🛒 **Buy** to open an AutoBuy ticket.", False),
            ("🛒  Customer Flow (no commands)",
             "1. User clicks **🛒 Buy** on the product they want\n"
             "2. Bot auto-creates a private **AutoBuy ticket** in the ticket category\n"
             "3. User picks a currency (LTC/BTC/SOL/USDT) and gets exact amount + QR\n"
             "4. Bot detects payment automatically every 30 s — no staff needed\n"
             "5. Keys auto-DM'd + posted instantly on confirmation ✅", False),
            ("🔧  Admin Buttons on the Panel",
             "**➕ Add Product** — opens modal (name / desc / price / category / delivery type)\n"
             "**📥 Add Stock** — opens modal to paste delivery keys (one per line)\n"
             "**✏️  Edit Product** — modal to edit any field (incl. `delivery_type`)\n"
             "**🗑️ Delete Product** — modal with `CONFIRM` safety check", False),
            ("⌨️  Admin Text Commands",
             f"`{P}addstock <PID> <key1 | key2 | ...>` — add delivery keys to a product\n"
             f"`{P}productlist` — list all products with their PIDs & stock counts", False),
            ("🚚  Delivery Types",
             "`link` 🔗 — download / drive link\n"
             "`password` 🔑 — credentials / passwords\n"
             "`mail` 📧 — full mail:pass / account info\n"
             "`code` 🎟️ — activation / license codes\n"
             "`custom` 📦 — anything else", False),
            ("📊  Sales",
             f"`{P}topselling` — top 10 products by units sold\n"
             f"`{P}saleslog [n]` — full sales log *(Staff)*", False),
        ],
    },
    "giveaway": {
        "emoji": "🎉", "label": "Giveaway", "color": C["purple"],
        "title": "🎉  Giveaway Commands",
        "desc": "Premium-style giveaways with animated emojis, bonus entries, role requirements, winner DMs & instant drops.",
        "fields": [
            ("Starting Giveaways *(Manage Server)*",
             f"`{P}gstart <dur> <N>w <prize>` — one-line launch (wizard if args missing)\n"
             f"`{P}gdrop <prize>` — instant drop, first click wins\n\n"
             "**Inline options:** `--channel #ch`  `--req @Role`  `--bonus @Role X`  `--invites N`", False),
            ("Managing Giveaways *(Manage Server)*",
             f"`{P}gend <id>` — end early & pick winners\n"
             f"`{P}gcancel <id>` — cancel, no winners\n"
             f"`{P}greroll <id> [n]` — pick N new winners\n"
             f"`{P}glist` — list active giveaways\n"
             f"`{P}gpanel` — staff control panel (buttons)", False),
            ("Entry Buttons",
             "🎉 **Enter Giveaway** · 🚪 **Leave** · 👥 **Participants** (all separate buttons)", False),
            ("📌  Message ID",
             "Settings → Advanced → **Developer Mode** → right-click → **Copy Message ID**", False),
            ("💡  Example",
             f"`,gstart 12h 2w Steam Key --channel #giveaways --req @Member --bonus @Booster 2`", False),
        ],
    },
    "invites": {
        "emoji": "📨", "label": "Invites & Status", "color": C["teal"],
        "title": "📨  Invite Tracking  ·  Falcon-Style",
        "desc": "Full invite analytics — live member status, who invited who, leaderboard, bonus invites, server-wide stats.",
        "fields": [
            ("📊  Member Invite Card",
             f"`{P}invites [@u]` — full breakdown: real/total/bonus/in-server/left/fake/rejoins\n"
             "Also lists invited members with their **live status** (🟢 🟡 🔴 ⚫)\n"
             f"Aliases: `,inv`", False),
            ("🔍  Who Invited",
             f"`{P}inviteinfo @u` — who invited this user, when they joined, current status & activity\n"
             f"Aliases: `,whoinvited @u`", False),
            ("🏆  Leaderboard",
             f"`{P}inviteleader` — top 10 by **real** invites with live status icons\n"
             f"Aliases: `,invitetop` · `,topinvites`", False),
            ("📈  Server Stats",
             f"`{P}invitestats` — server-wide total/real/left/fake/rejoin counts across all inviters\n"
             f"Aliases: `,serverinvites`", False),
            ("⚙️  Admin Controls",
             f"`{P}addinvites @u <n>` — add **bonus** invites to a member\n"
             f"`{P}removeinvites @u <n>` — remove bonus invites\n"
             f"`{P}invitereset @u` — reset one member's invite stats\n"
             f"`{P}resetallinvites` — wipe **all** invite data *(careful!)*", False),
            ("📡  Status Check",
             f"`{P}status @u` — 🟢 Online · 🟡 Idle · 🔴 DND · ⚫ Offline\n"
             "Shows current game, Spotify track, stream, custom status, mobile detection.", False),
            ("📌  Definitions",
             "**Real** = Total − Left − Fake + Bonus\n"
             "**Fake** = left within 10 min of joining\n"
             "**Left** = invited but later left\n"
             "**Bonus** = manually added by admins\n"
             "**Rejoins** = joined more than once", False),
        ],
    },
    "leveling": {
        "emoji": "🏅", "label": "Leveling", "color": C["purple"],
        "title": "🏅  Leveling / XP System",
        "desc": "Advanced server-wide XP & level rewards.",
        "fields": [
            ("Member",
             f"`{P}rank [@u]` — your rank card with progress bar\n"
             f"`{P}leaderboard` — top 10 by level + XP", False),
            ("Admin",
             f"`{P}setlevelchannel [#ch]` — where level-up posts go\n"
             f"`{P}setlevelrole <lvl> <role>` — auto-create / assign role at level\n"
             f"`{P}levelroles` — list all level role rewards\n"
             f"`{P}removelevelrole <lvl>`\n"
             f"`{P}addxp @u <amount>`  ·  `{P}resetxp @u`", False),
            ("⚙️  Curve",
             "XP needed for next level = `5·L² + 50·L + 100`\n"
             "XP per message: **15–25** every 60s of activity.", False),
            ("💡  Suggested mapping",
             f"`{P}setlevelrole 5 New Client`\n"
             f"`{P}setlevelrole 10 Regular Client`\n"
             f"`{P}setlevelrole 15 Old Client`\n"
             f"`{P}setlevelrole 20 VIP Client`", False),
        ],
    },
    "welcome": {
        "emoji": "👋", "label": "Welcome / Leave", "color": C["teal"],
        "title": "👋  Welcome & Leave System",
        "desc": "Auto-post embeds with full user info, invite & avatar.",
        "fields": [
            ("Setup *(Admin)*",
             f"`{P}setwelcomechannel [#ch]`\n"
             f"`{P}setleavechannel [#ch]`", False),
            ("📋  Welcome embed shows",
             "• Username & ID  ·  account-creation date (+ age)\n"
             "• Joined-server date  ·  member number\n"
             "• Invite code & full invite link used\n"
             "• Who invited them  ·  user avatar", False),
            ("📋  Leave embed shows",
             "• Username, ID, account age\n"
             "• Joined date  ·  total time stayed\n"
             "• Who invited them  ·  current member count", False),
        ],
    },
    "autobuy": {
        "emoji": "🤖", "label": "AutoBuy", "color": C["teal"],
        "title": "🤖  AutoBuy System  ·  Fully Automated",
        "desc": "Real-time crypto payment detection for LTC · BTC · SOL · USDT. Product is auto-delivered the instant payment confirms. **Zero staff needed.**",
        "fields": [
            ("🛒  Customer Flow  (zero commands needed)",
             "1. Browse the shop panel and click **🛒 Buy Now**\n"
             "2. Bot creates a private AutoBuy ticket instantly\n"
             "3. Pick a currency → 🪙 LTC  ₿ BTC  ◎ SOL  💵 USDT\n"
             "4. Bot shows exact crypto amount + wallet address + QR code\n"
             "5. Send payment — bot detects it automatically (every 30 s)\n"
             "6. Product keys delivered to DMs + ticket **instantly** ✅", False),
            ("⚙️  How detection works",
             "• LTC/BTC — BlockCypher API (1 confirmation required)\n"
             "• SOL — Solana mainnet-beta RPC (confirmed slot)\n"
             "• USDT — Etherscan ERC-20 token transfer API\n"
             "• Prices live from CoinGecko  ·  3% amount tolerance\n"
             "• Orders expire after **2 hours** if no payment detected", False),
            ("🔧  Admin Commands",
             f"`{P}shoppanel` — post the live shop panel\n"
             f"`{P}addstock <PID> <key|key2|…>` — add delivery keys\n"
             f"`{P}productlist` — list all products + stock counts\n"
             f"`{P}topselling` — top 10 by units sold\n"
             f"`{P}orderlist [pending|all]` — view AutoBuy orders\n"
             f"`{P}saleslog [n]` — full sales log *(Staff)*", False),
            ("💳  Accepted Currencies",
             "🪙 **Litecoin (LTC)** · ₿ **Bitcoin (BTC)**\n"
             "◎ **Solana (SOL)** · 💵 **Tether USDT (ERC-20)**\n\n"
             "All prices are in **USD**. Crypto amounts calculated live.", False),
        ],
    },
    "wallets": {
        "emoji": "💼", "label": "Wallet Balances", "color": C["teal"],
        "title": "💼  Wallet Balance Commands",
        "desc": (
            "View **live on-chain balances** for sp & ishu across LTC · BTC · USDT · SOL.\n"
            "All addresses are hardcoded — button-driven picker, no setup required."
        ),
        "fields": [
            ("💼  Live Wallet Picker",
             f"`{P}mybal` — shows **[👑 sp Wallet]** and **[🤝 ishu Wallet]** picker buttons\n"
             f"`{P}mybal sp` — jump straight to sp's balances\n"
             f"`{P}mybal ishu` — jump straight to ishu's balances\n"
             f"`{P}ishubal` — ishu shortcut  ·  aliases: `{P}mywallet` · `{P}wallets` · `{P}spbal`",
             False),
            ("📋  Copy Address Buttons",
             "Each wallet view has **4 copy buttons** (one per currency):\n"
             "**📋 Copy LTC · 📋 Copy BTC · 📋 Copy USDT · 📋 Copy SOL**\n"
             "Clicking any copy button sends you **only the address** (visible to you only),\n"
             "so you can select and copy it with no extra formatting.",
             False),
            ("🔄  Switch & Refresh",
             "**🔄 Switch Wallet** — flip between sp ↔ ishu without a new command\n"
             "**🔁 Refresh** — re-fetch all balances on demand",
             False),
            ("💳  Payment Addresses Overview",
             f"`{P}payment`  ·  aliases: `{P}pay` · `{P}payinfo`\n"
             "Same picker UI — shows addresses + live balances for the chosen wallet.\n"
             f"Generate QRs: `{P}payqr <ltc|btc|usdt|sol> <USD> [sp|ishu]`",
             False),
            ("📡  Data Sources",
             "• **LTC / BTC** — BlockCypher API (confirmed + unconfirmed)\n"
             "• **USDT** — Etherscan ERC-20 (confirmed + ETH gas)\n"
             "• **SOL** — Solana mainnet RPC (finalized + processed)\n"
             "• **Prices** — CoinGecko live rates", False),
        ],
    },
    "automod": {
        "emoji": "🤖", "label": "AutoMod", "color": C["danger"],
        "title": "🤖  AutoMod System  ·  Full Reference",
        "desc": (
            "Advanced server protection with 11 modules — all **off by default**, "
            "enabled and configured through commands only. All commands require **Administrator**.\n\n"
            "**How it works:** AutoMod watches every message, every join, and every audit-log "
            "event (bans, role/channel deletes). When a threshold is crossed the configured "
            "action fires automatically and a detailed log is posted to the log channel.\n\n"
            f"Start here → `{P}automod enable` then tune each module below."
        ),
        "fields": [
            ("⚙️  Global Setup",
             f"`{P}automod` — full status panel for every module\n"
             f"`{P}automod enable` / `{P}automod disable` — global on/off switch\n"
             f"`{P}automodlog [#ch]` — set the channel where all automod logs are posted\n"
             f"`{P}automodhelp` — full command reference (all flags & values)",
             False),
            ("🗨️  Anti-Spam  ·  floods / message spam",
             f"`{P}antispam on` / `{P}antispam off`\n"
             f"`{P}antispam set threshold <n>` — messages in window before action *(default 5)*\n"
             f"`{P}antispam set window <secs>` — sliding time window *(default 5s)*\n"
             f"`{P}antispam set action mute|kick|ban|quarantine`\n"
             f"`{P}antispam set mute <mins>` — mute length *(default 10 min)*",
             False),
            ("📣  Anti-Mention Spam  ·  mass pings in one message",
             f"`{P}antimention on` / `{P}antimention off`\n"
             f"`{P}antimention set threshold <n>` — max @mentions per message *(default 5)*\n"
             f"`{P}antimention set action mute|kick|ban`\n"
             f"`{P}antimention set mute <mins>`",
             False),
            ("🚨  Anti-Raid  ·  mass join detection",
             f"`{P}antiraid on` / `{P}antiraid off`\n"
             f"`{P}antiraid set threshold <n>` — joins that trigger the alarm *(default 10)*\n"
             f"`{P}antiraid set window <secs>` — window to count joins in *(default 10s)*\n"
             f"`{P}antiraid set action lockdown|kick|ban`\n"
             f"  — **lockdown** freezes all text channels for @everyone automatically\n"
             f"`{P}antiraidoff` — lift active lockdown and reopen all channels",
             False),
            ("🎭  Anti-Role  ·  rapid role deletions",
             f"`{P}antirole on` / `{P}antirole off`\n"
             f"`{P}antirole set threshold <n>` *(default 3 deletions)*\n"
             f"`{P}antirole set window <secs>` *(default 10s)*\n"
             f"`{P}antirole set action ban|kick|quarantine`",
             False),
            ("📁  Anti-Channel  ·  rapid channel deletions",
             f"`{P}antichannel on` / `{P}antichannel off`\n"
             f"`{P}antichannel set threshold <n>` *(default 3)*\n"
             f"`{P}antichannel set window <secs>` *(default 10s)*\n"
             f"`{P}antichannel set action ban|kick|quarantine`",
             False),
            ("💣  Anti-Nuke  ·  combined mass-destruction detection",
             f"`{P}antinuke on` / `{P}antinuke off`\n"
             f"`{P}antinuke set ban <n>` — ban threshold *(default 3)*\n"
             f"`{P}antinuke set channel <n>` — channel-delete threshold *(default 3)*\n"
             f"`{P}antinuke set role <n>` — role-delete threshold *(default 3)*\n"
             f"`{P}antinuke set kick <n>` — kick threshold *(default 5)*\n"
             f"`{P}antinuke set window <secs>` *(default 10s)*\n"
             f"`{P}antinuke set action ban|kick|quarantine`",
             False),
            ("🔨  Anti-Ban  ·  moderators mass-banning",
             f"`{P}antiban on` / `{P}antiban off`\n"
             f"`{P}antiban set threshold <n>` *(default 3 bans)*\n"
             f"`{P}antiban set window <secs>` *(default 10s)*\n"
             f"`{P}antiban set action quarantine|ban|kick`",
             False),
            ("🔗  Anti-Link  ·  unauthorized URLs",
             f"`{P}antilink on` / `{P}antilink off`\n"
             f"`{P}antilink set action delete|warn|mute|kick|ban` *(default delete)*\n"
             f"`{P}antilink invites on|off` — allow/block Discord invite links\n"
             f"`{P}antilink whitelist add <url>` — allow a specific domain or URL\n"
             f"`{P}antilink whitelist remove <url>`\n"
             f"`{P}antilink whitelist list`",
             False),
            ("🤬  Anti-Bad-Words  ·  custom word filter",
             f"`{P}badwords on` / `{P}badwords off`\n"
             f"`{P}badwords add <word> [word2] …` — add one or more words\n"
             f"`{P}badwords remove <word>`\n"
             f"`{P}badwords list` — see all filtered words\n"
             f"`{P}badwords clear` — wipe the entire list\n"
             f"`{P}badwords action delete|warn|mute|kick|ban`",
             False),
            ("🔡  Anti-Caps  ·  excessive capitalisation",
             f"`{P}anticaps on` / `{P}anticaps off`\n"
             f"`{P}anticaps set threshold <pct>` — % caps to trigger *(default 70%)*\n"
             f"`{P}anticaps set minlen <n>` — minimum message length *(default 10 chars)*\n"
             f"`{P}anticaps set action delete|warn|mute`",
             False),
            ("📢  Anti-Everyone  ·  block @everyone / @here pings",
             f"`{P}antieveryone on` / `{P}antieveryone off`\n"
             f"`{P}antieveryone set action delete|warn|mute`",
             False),
            ("⬜  Whitelist  ·  exempt users, roles, or channels",
             f"`{P}amwhitelist add user @user` — always skip this member\n"
             f"`{P}amwhitelist add role @role` — skip all members with this role\n"
             f"`{P}amwhitelist add channel #ch` — skip all messages in this channel\n"
             f"`{P}amwhitelist remove user|role|channel <id>`\n"
             f"`{P}amwhitelist list` — show all whitelisted entries\n"
             "*(Administrators are always automatically whitelisted)*",
             False),
            ("🔒  Quarantine  ·  Wick-style isolation",
             "Quarantine **strips all roles** from a member, gives them a locked-down "
             "**🔒 Quarantined** role (auto-created if needed, denied access to every channel), "
             "and saves their original roles for full restoration.\n\n"
             f"`{P}quarantine @user [reason]` — quarantine a member manually\n"
             f"`{P}unquarantine @user` — restore roles & remove quarantine\n"
             f"`{P}quarantinelist` — list every currently quarantined member\n"
             f"`{P}setquarantinerole @role` — use an existing role instead of auto-creating one\n\n"
             "Anti-Ban & Anti-Nuke can also **auto-quarantine** an offender "
             "when their action is set to `quarantine`.",
             False),
            ("🔄  Status Guard  ·  status lock",
             "The bot's status is locked to **Playing Managing .gg/bos**.\n"
             "A background task re-asserts it every **5 minutes** so no other bot "
             "(e.g. Vaultcord) can override it permanently.",
             False),
            ("💡  Quick-start example",
             f"```\n"
             f"{P}automod enable\n"
             f"{P}automodlog #mod-logs\n"
             f"{P}antispam on\n"
             f"{P}antispam set threshold 5\n"
             f"{P}antispam set action mute\n"
             f"{P}antiraid on\n"
             f"{P}antiraid set action lockdown\n"
             f"{P}antinuke on\n"
             f"{P}badwords on\n"
             f"{P}badwords add badword1 badword2\n"
             f"{P}antilink on\n"
             f"{P}antilink invites off\n"
             f"{P}amwhitelist add role @Staff\n"
             "```",
             False),
        ],
    },
}


def help_embed(key: str) -> discord.Embed:
    pg = HELP[key]
    e = discord.Embed(
        title=pg["title"],
        description=pg["desc"],
        color=pg["color"],
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )

    for name, value, inline in pg["fields"]:
        e.add_field(name=name, value=value, inline=inline)

    return e


@commands.command(name="gstart", aliases=["gcreate"])
@commands.has_permissions(manage_guild=True)
async def gstart_cmd(ctx, duration: str = None, winners: str = None, *, prize: str = None):
    """
    ,gstart <duration> <winners>w <prize> [inline options]

    Inline options (append after the prize):
      --channel #channel      Post in specific channel (default: current)
      --req @Role             Require a role to enter  (repeatable)
      --bonus @Role X         Give role members X bonus entries
      --invites N             Require N invites to enter

    Examples:
      ,gstart 1h 1w Nitro Classic
      ,gstart 24h 3w Steam Gift Card --channel #giveaways
      ,gstart 12h 1w Custom Hoodie --req @Member --bonus @Booster 2 --channel #giveaways
    """
    target_ch    = ctx.channel
    req_roles    = []
    bonus_roles  = {}
    req_invites  = 0
    reqs_display = []

    if duration is None or winners is None or prize is None:
        wizard_e = discord.Embed(
            title=f"{ge('giveaway')}  Giveaway Setup Wizard",
            description=(
                f"**Quick syntax:**  `,gstart <duration> <winners>w <prize>`\n"
                f"e.g. `,gstart 1h 1w Nitro Classic`\n\n"
                f"{'─' * 36}\n"
                f"Answer the questions below or type `cancel` to stop.\n"
                f"*60 seconds per question.*"
            ),
            color=GW_COLOR_ACTIVE,
        )
        wizard_e.set_footer(text=f"Wizard started by {ctx.author.display_name}")
        await ctx.send(embed=wizard_e)

        chk = lambda m: m.author == ctx.author and m.channel == ctx.channel

        questions = [
            (f"📢 **Channel?**\nMention it (`#channel`) or say `here`.", "channel"),
            (f"⏰ **Duration?**\nExamples: `10m` · `2h` · `1d` · `1w`", "duration"),
            (f"🏆 **How many winners?**", "winners"),
            (f"{ge('gift')} **Prize?**\nWhat is being given away?", "prize"),
            (f"{ge('star')} **Requirements?**\nMention a role (e.g. `@Member`) or say `none`.", "requirements"),
            (
                f"{ge('diamond')} **Bonus entries?**\n"
                f"Format: `@Role multiplier`  (e.g. `@Booster 2`)\n"
                f"Or say `none`.", "bonus"
            ),
        ]

        ans = {}
        for q_text, q_key in questions:
            qe = discord.Embed(description=q_text, color=0x2F3136)
            qe.set_footer(text="Reply below  ·  type cancel to abort  ·  60 s timeout")
            await ctx.send(embed=qe)
            try:
                msg = await bot.wait_for("message", check=chk, timeout=60)
                if msg.content.lower() == "cancel":
                    await ctx.send(embed=discord.Embed(description="❌ Cancelled.", color=C["danger"]))
                    return
                ans[q_key] = msg.content.strip()
            except asyncio.TimeoutError:
                await ctx.send(embed=discord.Embed(description="⏳ Timed out.", color=C["danger"]))
                return

        raw_ch = ans["channel"].replace("<#", "").replace(">", "").strip()
        if raw_ch.lower() not in ("here", "this"):
            try:
                ch_obj = ctx.guild.get_channel(int(raw_ch))
                if ch_obj:
                    target_ch = ch_obj
            except ValueError:
                pass

        duration = ans["duration"]
        winners  = ans["winners"]
        prize    = ans["prize"]

        if ans["requirements"].lower() not in ("none", "n/a", "-", "no"):
            for token in ans["requirements"].split():
                rid = token.replace("<@&", "").replace(">", "")
                try:
                    role = ctx.guild.get_role(int(rid))
                    if role:
                        req_roles.append(str(role.id))
                        reqs_display.append(f"@{role.name}")
                except ValueError:
                    reqs_display.append(token)

        if ans["bonus"].lower() not in ("none", "n/a", "-", "no"):
            parts = ans["bonus"].split()
            if len(parts) >= 2:
                rid = parts[0].replace("<@&", "").replace(">", "")
                try:
                    role = ctx.guild.get_role(int(rid))
                    mult = int(parts[1])
                    if role and mult > 1:
                        bonus_roles[str(role.id)] = mult
                except (ValueError, AttributeError):
                    pass

    else:
        tokens = prize.split()
        clean  = []
        i      = 0
        while i < len(tokens):
            t = tokens[i]
            if t == "--channel" and i + 1 < len(tokens):
                raw = tokens[i + 1].replace("<#", "").replace(">", "")
                try:
                    ch_obj = ctx.guild.get_channel(int(raw))
                    if ch_obj:
                        target_ch = ch_obj
                except (ValueError, AttributeError):
                    pass
                i += 2
            elif t == "--req" and i + 1 < len(tokens):
                rid = tokens[i + 1].replace("<@&", "").replace(">", "")
                try:
                    role = ctx.guild.get_role(int(rid))
                    if role:
                        req_roles.append(str(role.id))
                        reqs_display.append(f"@{role.name}")
                except (ValueError, AttributeError):
                    pass
                i += 2
            elif t == "--bonus" and i + 2 < len(tokens):
                rid = tokens[i + 1].replace("<@&", "").replace(">", "")
                try:
                    role = ctx.guild.get_role(int(rid))
                    mult = int(tokens[i + 2])
                    if role and mult > 1:
                        bonus_roles[str(role.id)] = mult
                except (ValueError, AttributeError):
                    pass
                i += 3
            elif t == "--invites" and i + 1 < len(tokens):
                try:
                    req_invites = int(tokens[i + 1])
                    reqs_display.append(f"{req_invites} invites")
                except ValueError:
                    pass
                i += 2
            else:
                clean.append(t)
                i += 1
        prize = " ".join(clean).strip() or prize

    secs = _parse_dur(str(duration))
    if not secs or secs <= 0:
        await ctx.send(embed=discord.Embed(
            description="❌ Invalid duration. Examples: `10m`, `2h`, `1d`, `1w`.", color=C["danger"]))
        return
    if secs > 2_592_000:
        await ctx.send(embed=discord.Embed(
            description="❌ Duration cannot exceed **30 days**.", color=C["danger"]))
        return

    try:
        wcount = max(1, int(str(winners).lower().rstrip("w")))
    except ValueError:
        await ctx.send(embed=discord.Embed(description="❌ Invalid winner count.", color=C["danger"]))
        return

    if not prize:
        await ctx.send(embed=discord.Embed(description="❌ No prize specified.", color=C["danger"]))
        return

    end_dt   = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=secs)
    reqs_str = ", ".join(reqs_display) if reqs_display else None

    gw_e = giveaway_embed(prize, wcount, ctx.author.id, end_dt, [], reqs_str, bonus_roles or None)
    gm   = await target_ch.send(embed=gw_e, view=GiveawayView())

    gw = load_giveaways()
    gw[str(gm.id)] = {
        "channel_id":   target_ch.id,
        "guild_id":     ctx.guild.id,
        "prize":        prize,
        "winners":      wcount,
        "host_id":      ctx.author.id,
        "end_time":     end_dt.isoformat(),
        "entrants":     [],
        "requirements": reqs_str,
        "req_roles":    req_roles,
        "bonus_roles":  bonus_roles,
        "req_invites":  req_invites,
        "ended":        False,
    }
    save_giveaways(gw)

    conf_e = discord.Embed(
        title=f"{ge('giveaway')}  Giveaway Launched!",
        description=(
            f"**Prize:** {prize}\n"
            f"**Channel:** {target_ch.mention}\n"
            f"**Winners:** {wcount}\n"
            f"**Duration:** {_fmt_time(secs)}\n"
            f"**Ends:** <t:{int(end_dt.timestamp())}:R>\n"
            + (f"**Requirements:** {reqs_str}\n" if reqs_str else "")
            + (
                "**Bonus Roles:** "
                + ", ".join(f"<@&{r}> ×{m}" for r, m in bonus_roles.items())
                + "\n"
                if bonus_roles else ""
            )
            + f"\n[Jump to Giveaway ↗]({gm.jump_url})"
        ),
        color=C["success"],
    )
    conf_e.set_footer(
        text=f"Started by {ctx.author.display_name}",
        icon_url=ctx.author.display_avatar.url,
    )
    await ctx.send(embed=conf_e)


@commands.command(name="gend")
@commands.has_permissions(manage_guild=True)
async def gend_cmd(ctx, message_id: int):
    """,gend <message_id>  — End a giveaway early and pick winners immediately."""
    gw  = load_giveaways()
    gid = str(message_id)
    if gid not in gw:
        await ctx.send(embed=discord.Embed(description="❌ Giveaway not found.", color=C["danger"]))
        return
    if gw[gid].get("ended"):
        await ctx.send(embed=discord.Embed(description="❌ Already ended.", color=C["danger"]))
        return
    await end_giveaway(gid)
    await ctx.send(embed=discord.Embed(
        description=f"✅ Giveaway **{gw[gid]['prize']}** ended — winners picked!", color=C["success"]))


@commands.command(name="greroll")
@commands.has_permissions(manage_guild=True)
async def greroll_cmd(ctx, message_id: int, count: int = 1):
    """,greroll <message_id> [count]  — Pick N new winners from a finished giveaway."""
    gw  = load_giveaways()
    gid = str(message_id)
    if gid not in gw or not gw[gid].get("ended"):
        await ctx.send(embed=discord.Embed(
            description="❌ Giveaway not found or hasn't ended yet.", color=C["danger"]))
        return
    unique = list(set(gw[gid]["entrants"]))
    if not unique:
        await ctx.send(embed=discord.Embed(description="❌ No entrants to reroll.", color=C["danger"]))
        return
    count    = max(1, min(count, len(unique)))
    sample   = random.sample(unique, count)
    mentions = " ".join(f"<@{uid}>" for uid in sample)
    e = discord.Embed(
        title=f"🔁  Reroll — {gw[gid]['prize']}",
        description=(
            f"### {ge('crown')} New Winner{'s' if count > 1 else ''}!\n"
            f"{mentions}\n\n"
            f"Congratulations! {ge('confetti')}"
        ),
        color=GW_COLOR_WIN,
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    e.set_footer(text=f"Rerolled by {ctx.author.display_name}  ·  {count} winner(s)")
    await ctx.send(content=mentions, embed=e)
    log_e = discord.Embed(title="🔁  Giveaway Rerolled", color=GW_COLOR_WIN, timestamp=datetime.datetime.now(datetime.timezone.utc))
    log_e.add_field(name="Prize",         value=gw[gid]["prize"])
    log_e.add_field(name="Msg ID",        value=str(message_id))
    log_e.add_field(name="New Winner(s)", value=mentions)
    log_e.add_field(name="Rerolled by",   value=ctx.author.mention)
    log_e.set_footer(text=footer())
    await send_log(ctx.guild, log_e)


@commands.command(name="glist")
async def glist_cmd(ctx):
    """,glist  — Show all active giveaways in this server."""
    gw     = load_giveaways()
    active = [(gid, g) for gid, g in gw.items()
              if not g.get("ended") and g.get("guild_id") == ctx.guild.id]
    if not active:
        await ctx.send(embed=discord.Embed(description="❌ No active giveaways right now.", color=C["danger"]))
        return
    e = discord.Embed(
        title=f"{ge('giveaway')}  Active Giveaways  ({len(active)})",
        color=GW_COLOR_ACTIVE,
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    for gid, g in active:
        ch  = ctx.guild.get_channel(g["channel_id"])
        end = datetime.datetime.fromisoformat(g["end_time"])
        e.add_field(
            name=f"{ge('gift')} {g['prize']}",
            value=(
                f"Channel: {ch.mention if ch else '?'}\n"
                f"Ends: <t:{int(end.timestamp())}:R>\n"
                f"Participants: **{len(set(g['entrants']))}**  ·  Winners: **{g['winners']}**\n"
                + (f"Reqs: {g['requirements']}\n" if g.get("requirements") else "")
                + f"`ID: {gid}`"
            ),
            inline=False,
        )
    e.set_footer(text=footer())
    await ctx.send(embed=e)


@commands.command(name="gcancel")
@commands.has_permissions(manage_guild=True)
async def gcancel_cmd(ctx, message_id: int):
    """,gcancel <message_id>  — Cancel a running giveaway without picking winners."""
    gw  = load_giveaways()
    gid = str(message_id)
    if gid not in gw:
        await ctx.send(embed=discord.Embed(description="❌ Giveaway not found.", color=C["danger"]))
        return
    if gw[gid].get("ended"):
        await ctx.send(embed=discord.Embed(description="❌ Already ended.", color=C["danger"]))
        return
    g  = gw[gid]
    ch = ctx.guild.get_channel(g["channel_id"])
    try:
        msg   = await ch.fetch_message(int(gid))
        can_e = discord.Embed(
            title="🚫  Giveaway Cancelled",
            description=(
                f"**Prize:** {g['prize']}\n"
                f"Cancelled by {ctx.author.mention}.\n"
                f"No winners were picked."
            ),
            color=C["danger"],
        )
        await msg.edit(embed=can_e, view=None)
    except Exception:
        pass
    gw[gid]["ended"] = True
    save_giveaways(gw)
    await ctx.send(embed=discord.Embed(
        description=f"✅ Giveaway **{g['prize']}** cancelled.", color=C["success"]))


@commands.command(name="gdrop")
@commands.has_permissions(manage_guild=True)
async def gdrop_cmd(ctx, *, prize: str = None):
    """,gdrop <prize>  — Instant drop: first person to click Claim wins immediately!"""
    if not prize:
        await ctx.send(embed=discord.Embed(
            description="❌ Provide a prize. Usage: `,gdrop <prize>`", color=C["danger"]))
        return
    expire_ts = int((datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=1)).timestamp())
    e = discord.Embed(
        title="⚡  INSTANT DROP  ⚡",
        description=(
            f"## {ge('gift')} {prize}\n"
            f"{'─' * 36}\n"
            f"⚡ **First Come, First Served!**\n"
            f"The **first** person to click Claim wins instantly!\n\n"
            f"🎙️ **Hosted by:** <@{ctx.author.id}>\n"
            f"⏱️ **Expires:** <t:{expire_ts}:R>\n\n"
            f"*Click the button before anyone else!*"
        ),
        color=GW_COLOR_DROP,
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    e.set_footer(text="Drop Giveaway  ·  First click wins  ·  Expires in 1 hour")
    await ctx.send(embed=e, view=DropView(ctx.author.id, prize))


# ── Giveaway Panel buttons ────────────────────────────────────────────────────



@commands.command(name="gpanel")
@commands.has_permissions(manage_guild=True)
async def gpanel_cmd(ctx):
    """,gpanel  — Staff control panel for all active (and recent ended) giveaways."""
    gw     = load_giveaways()
    guild_gws = [(gid, g) for gid, g in gw.items() if g.get("guild_id") == ctx.guild.id]
    active  = [(gid, g) for gid, g in guild_gws if not g.get("ended")]
    recent  = [(gid, g) for gid, g in guild_gws if g.get("ended")][-5:]

    header_e = discord.Embed(
        title=f"{ge('giveaway')}  Giveaway Staff Panel",
        description=(
            f"**{len(active)}** active · **{len(recent)}** recently ended\n"
            f"{'─' * 38}\n"
            f"Use the buttons under each giveaway to **End / Cancel / Reroll**."
        ),
        color=GW_COLOR_ACTIVE,
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    header_e.set_footer(text=footer(f"Panel for {ctx.author.display_name}"))
    await ctx.send(embed=header_e)

    if not active and not recent:
        await ctx.send(embed=discord.Embed(
            description="📭 No giveaways found for this server.", color=C["dark"]))
        return

    for gid, g in active:
        ch  = ctx.guild.get_channel(g["channel_id"])
        end = datetime.datetime.fromisoformat(g["end_time"])
        e = discord.Embed(
            title=f"{ge('gift')}  [LIVE] {g['prize']}",
            color=GW_COLOR_ACTIVE,
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        e.add_field(name="Channel",      value=ch.mention if ch else "?",                   inline=True)
        e.add_field(name="Ends",         value=f"<t:{int(end.timestamp())}:R>",             inline=True)
        e.add_field(name="Participants", value=str(len(set(g["entrants"]))),                inline=True)
        e.add_field(name="Winners",      value=str(g["winners"]),                           inline=True)
        e.add_field(name="Host",         value=f"<@{g['host_id']}>",                       inline=True)
        e.add_field(name="Message ID",   value=f"`{gid}`",                                 inline=True)
        if g.get("requirements"):
            e.add_field(name="Requirements", value=g["requirements"], inline=False)
        e.set_footer(text=footer("✅ End  ·  🚫 Cancel  ·  🔁 Reroll (after ended)"))
        await ctx.send(embed=e, view=_GPanelView(gid, g["prize"]))

    if recent:
        sep_e = discord.Embed(description="─── Recently Ended ───", color=GW_COLOR_ENDED)
        await ctx.send(embed=sep_e)
        for gid, g in recent:
            ch  = ctx.guild.get_channel(g["channel_id"])
            e = discord.Embed(
                title=f"🏁  [ENDED] {g['prize']}",
                color=GW_COLOR_ENDED,
                timestamp=datetime.datetime.now(datetime.timezone.utc),
            )
            winner_ids = g.get("winner_ids", [])
            e.add_field(name="Channel",    value=ch.mention if ch else "?",                        inline=True)
            e.add_field(name="Participants", value=str(len(set(g["entrants"]))),                   inline=True)
            e.add_field(name="Winner(s)",  value=" ".join(f"<@{uid}>" for uid in winner_ids) or "None", inline=False)
            e.add_field(name="Message ID", value=f"`{gid}`",                                       inline=True)
            e.set_footer(text=footer("🔁 Reroll to pick a new winner"))
            await ctx.send(embed=e, view=_GPanelView(gid, g["prize"]))


@commands.command(name="ghelp")
async def ghelp_cmd(ctx):
    """,ghelp  — Show all giveaway commands with usage examples."""
    e = discord.Embed(
        title=f"{ge('giveaway')}  Giveaway Commands",
        description=(
            "Premium-style giveaways with animated emojis, live entry bars, "
            "bonus entries, winner DMs, and instant drops."
        ),
        color=GW_COLOR_ACTIVE,
    )
    e.add_field(
        name=f"{ge('gift')} Starting Giveaways",
        value=(
            "`,gstart <dur> <N>w <prize> [options]` — Launch a giveaway\n"
            "`,gcreate` — Same as gstart\n"
            "`,gdrop <prize>` — Instant drop, first click wins\n\n"
            "**Inline Options:**\n"
            "`--channel #ch` — Post in a specific channel\n"
            "`--req @Role`   — Require a role to enter  *(repeatable)*\n"
            "`--bonus @Role X` — Give X bonus entries to role members\n"
            "`--invites N`  — Require N invites to enter\n\n"
            "**Example:**\n"
            "`,gstart 12h 2w Steam Key --channel #giveaways --req @Member --bonus @Booster 2`"
        ),
        inline=False,
    )
    e.add_field(
        name="⚙️ Managing Giveaways  *(Manage Server)*",
        value=(
            "`,gend <msg_id>` — End early & pick winners now\n"
            "`,gcancel <msg_id>` — Cancel without picking winners\n"
            "`,greroll <msg_id> [count]` — Pick N new winners\n"
            "`,glist` — Show all active giveaways\n"
            "`,gpanel` — Staff control panel (End/Cancel/Reroll buttons)"
        ),
        inline=False,
    )
    e.add_field(
        name="🖱️ Entry Buttons",
        value=(
            f"{ge('tada')} **Enter Giveaway** — Join\n"
            f"🚪 **Leave** — Withdraw your entry\n"
            f"👥 **Participants** — See who's entered *(private)*"
        ),
        inline=False,
    )
    e.set_footer(text=footer())
    await ctx.send(embed=e)


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━


async def setup(bot: commands.Bot):
    # GiveawayView uses timeout=None and stable custom_ids, so register
    # one persistent view when the Cog loads. This allows buttons on
    # existing giveaway messages to continue working after a restart.
    bot.add_view(GiveawayView())

    await bot.add_cog(Giveaways(bot))
    register_module_commands(bot, globals())
