import discord
from discord.ext import commands
import datetime
import io
import asyncio
import json
from config import PREFIX, LOG_CH_ID, STAFF_ROLE_ID
from core.database import load_data, save_data

invites_cache = {}

async def cache_invites(self, guild: discord.Guild):
    try:
        invites = await guild.invites()
        invites_cache[guild.id] = {inv.code: inv.uses for inv in invites}
    except Exception:
        pass

class Invites(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_invite_create(self, invite: discord.Invite):
        await cache_invites(invite.guild)

    @commands.Cog.listener()
    async def on_invite_delete(self, invite: discord.Invite):
        await cache_invites(invite.guild)

@commands.command(name="invites", aliases=["inv"])
async def invites_cmd(ctx, member: discord.Member = None):
    """,invites [@user]  — full invite breakdown with live status of each invited member."""
    member  = member or ctx.author
    d       = load_data()
    stats   = d.get("invite_stats", {}).get(str(member.id), {})
    total   = stats.get("total",   0)
    left    = stats.get("left",    0)
    fake    = stats.get("fake",    0)
    rejoins = stats.get("rejoins", 0)
    bonus   = stats.get("bonus",   0)
    real    = max(0, total - left - fake + bonus)
    joined_ids = stats.get("joined", [])

    e = discord.Embed(
        title=f"📨  Invites  ·  {member.display_name}",
        color=C["teal"],
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    e.set_thumbnail(url=member.display_avatar.url)
    e.add_field(name="✅ Real",      value=f"**{real}**",    inline=True)
    e.add_field(name="📊 Total",     value=f"**{total}**",   inline=True)
    e.add_field(name="🎁 Bonus",     value=f"**{bonus}**",   inline=True)
    e.add_field(name="👥 In Server", value=f"**{len(joined_ids)}**", inline=True)
    e.add_field(name="🚪 Left",      value=f"**{left}**",    inline=True)
    e.add_field(name="👻 Fake",      value=f"**{fake}**",    inline=True)
    e.add_field(name="🔄 Rejoins",   value=f"**{rejoins}**", inline=True)

    # show live status of each currently-in-server invitee (up to 10)
    if joined_ids:
        rows = []
        for uid in joined_ids[-10:]:
            m2 = ctx.guild.get_member(int(uid))
            if m2:
                rows.append(f"{_status_str(m2)}  {m2.display_name}")
            else:
                rows.append(f"⚫ `<@{uid}>` *(left)*")
        label = f"👥  Invited Members ({min(len(joined_ids), 10)} shown)"
        e.add_field(name=label, value="\n".join(rows) or "—", inline=False)

    e.set_footer(text=footer("Fake = left within 10 min  ·  Real = Total − Left − Fake + Bonus"))
    await ctx.send(embed=e)


@commands.command(name="inviteinfo", aliases=["whoinvited"])
async def inviteinfo_cmd(ctx, member: discord.Member = None):
    """,inviteinfo @user  — show who invited this user, when they joined, their current status."""
    if not member:
        await ctx.send(embed=discord.Embed(
            description=f"❌  Usage: `{P}inviteinfo @user`", color=C["danger"]))
        return
    d       = load_data()
    invites = d.get("invite_stats", {})
    inviter_id = None
    for uid, s in invites.items():
        if str(member.id) in [str(x) for x in s.get("joined", [])]:
            inviter_id = uid
            break

    e = discord.Embed(
        title=f"🔍  Invite Info  ·  {member.display_name}",
        color=C["teal"],
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    e.set_thumbnail(url=member.display_avatar.url)
    e.add_field(name="👤 User",       value=f"{member.mention}\n`{member.id}`", inline=True)
    e.add_field(name="📅 Joined",
                value=f"<t:{int(member.joined_at.timestamp())}:D>" if member.joined_at else "Unknown",
                inline=True)
    e.add_field(name="📡 Status",     value=_status_str(member), inline=True)

    act = next((a for a in member.activities if not isinstance(a, discord.CustomActivity)), None)
    cus = next((a for a in member.activities if isinstance(a, discord.CustomActivity)), None)
    if act:
        e.add_field(name="🎮 Activity", value=str(act.name), inline=True)
    if cus and cus.name:
        e.add_field(name="💬 Custom Status", value=str(cus.name)[:80], inline=True)

    if inviter_id:
        inv_member = ctx.guild.get_member(int(inviter_id))
        inv_str    = inv_member.mention if inv_member else f"<@{inviter_id}> *(left)*"
        e.add_field(name="📨 Invited By", value=inv_str, inline=False)
    else:
        e.add_field(name="📨 Invited By", value="Unknown / used a direct link", inline=False)

    e.add_field(name="📆 Account Age",
                value=f"<t:{int(member.created_at.timestamp())}:R>", inline=True)
    e.set_footer(text=footer())
    await ctx.send(embed=e)


@commands.command(name="inviteleader", aliases=["invitetop", "topinvites"])
async def inviteleader_cmd(ctx):
    """,inviteleader  — top 10 invite leaderboard with real/left/fake breakdown."""
    stats = load_data().get("invite_stats", {})
    if not stats:
        await ctx.send(embed=discord.Embed(description="❌  No invite data yet.", color=C["danger"]))
        return
    ranked = sorted(
        stats.items(),
        key=lambda x: max(0, x[1].get("total", 0) - x[1].get("left", 0) - x[1].get("fake", 0) + x[1].get("bonus", 0)),
        reverse=True
    )[:10]
    medals = ["🥇", "🥈", "🥉"]
    e = discord.Embed(title="📨  Invite Leaderboard", color=C["teal"],
                      timestamp=datetime.datetime.now(datetime.timezone.utc))
    for idx, (uid, s) in enumerate(ranked, 1):
        m2    = ctx.guild.get_member(int(uid))
        name  = (m2.display_name if m2 else f"<@{uid}>")
        lbl   = medals[idx - 1] if idx <= 3 else f"`#{idx}`"
        bonus = s.get("bonus", 0)
        real  = max(0, s.get("total", 0) - s.get("left", 0) - s.get("fake", 0) + bonus)
        status = _status_str(m2) if m2 else "⚫ Left"
        e.add_field(
            name=f"{lbl}  {name}  {status}",
            value=(
                f"✅ Real: **{real}**  ·  📊 Total: **{s.get('total', 0)}**  ·  "
                f"🚪 Left: **{s.get('left', 0)}**  ·  👻 Fake: **{s.get('fake', 0)}**"
                + (f"  ·  🎁 Bonus: **{bonus}**" if bonus else "")
            ),
            inline=False,
        )
    e.set_footer(text=footer("Sorted by real invites"))
    await ctx.send(embed=e)


@commands.command(name="invitestats", aliases=["serverinvites"])
async def invitestats_cmd(ctx):
    """,invitestats  — server-wide invite analytics."""
    stats = load_data().get("invite_stats", {})
    if not stats:
        await ctx.send(embed=discord.Embed(description="❌  No invite data yet.", color=C["danger"]))
        return
    total_inv  = sum(s.get("total", 0)   for s in stats.values())
    total_real = sum(max(0, s.get("total", 0) - s.get("left", 0) - s.get("fake", 0) + s.get("bonus", 0)) for s in stats.values())
    total_left = sum(s.get("left",  0)   for s in stats.values())
    total_fake = sum(s.get("fake",  0)   for s in stats.values())
    total_rej  = sum(s.get("rejoins", 0) for s in stats.values())
    inviters   = len([s for s in stats.values() if s.get("total", 0) > 0])
    e = discord.Embed(
        title=f"📊  Server Invite Statistics  ·  {ctx.guild.name}",
        color=C["teal"],
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    e.set_thumbnail(url=ctx.guild.icon.url if ctx.guild.icon else discord.Embed.Empty)
    e.add_field(name="📨 Total Invites",  value=f"**{total_inv}**",  inline=True)
    e.add_field(name="✅ Real Invites",   value=f"**{total_real}**", inline=True)
    e.add_field(name="👥 Active Inviters",value=f"**{inviters}**",   inline=True)
    e.add_field(name="🚪 Left",           value=f"**{total_left}**", inline=True)
    e.add_field(name="👻 Fake",           value=f"**{total_fake}**", inline=True)
    e.add_field(name="🔄 Rejoins",        value=f"**{total_rej}**",  inline=True)
    e.set_footer(text=footer(f"{len(stats)} tracked member(s)"))
    await ctx.send(embed=e)


@commands.command(name="addinvites", aliases=["bonusinvites"])
@commands.has_permissions(administrator=True)
async def addinvites_cmd(ctx, member: discord.Member, amount: int):
    """,addinvites @user <n>  — add bonus invites to a member (Admin)."""
    if amount <= 0:
        await ctx.send(embed=discord.Embed(description="❌  Amount must be > 0.", color=C["danger"]))
        return
    d = load_data()
    d.setdefault("invite_stats", {}).setdefault(str(member.id), {})
    d["invite_stats"][str(member.id)]["bonus"] = d["invite_stats"][str(member.id)].get("bonus", 0) + amount
    save_data(d)
    new_bonus = d["invite_stats"][str(member.id)]["bonus"]
    await ctx.send(embed=discord.Embed(
        description=f"✅  Added **{amount}** bonus invite(s) to {member.mention}. Total bonus: **{new_bonus}**.",
        color=C["success"]))


@commands.command(name="removeinvites", aliases=["deductinvites"])
@commands.has_permissions(administrator=True)
async def removeinvites_cmd(ctx, member: discord.Member, amount: int):
    """,removeinvites @user <n>  — remove bonus invites from a member (Admin)."""
    if amount <= 0:
        await ctx.send(embed=discord.Embed(description="❌  Amount must be > 0.", color=C["danger"]))
        return
    d = load_data()
    d.setdefault("invite_stats", {}).setdefault(str(member.id), {})
    cur = d["invite_stats"][str(member.id)].get("bonus", 0)
    d["invite_stats"][str(member.id)]["bonus"] = cur - amount
    save_data(d)
    new_bonus = d["invite_stats"][str(member.id)]["bonus"]
    await ctx.send(embed=discord.Embed(
        description=f"✅  Removed **{amount}** bonus invite(s) from {member.mention}. Bonus now: **{new_bonus}**.",
        color=C["success"]))


@commands.command(name="invitereset", aliases=["resetinvite"])
@commands.has_permissions(administrator=True)
async def invitereset_cmd(ctx, member: discord.Member):
    """,invitereset @user  — reset all invite stats for one member (Admin)."""
    d = load_data()
    d.setdefault("invite_stats", {}).pop(str(member.id), None)
    save_data(d)
    await ctx.send(embed=discord.Embed(
        description=f"✅  Invite stats reset for {member.mention}.", color=C["success"]))


@commands.command(name="resetallinvites", aliases=["clearallinvites"])
@commands.has_permissions(administrator=True)
async def resetallinvites_cmd(ctx):
    """,resetallinvites  — wipe ALL invite stats for every member (Admin)."""
    d = load_data()
    count = len(d.get("invite_stats", {}))
    d["invite_stats"] = {}
    save_data(d)
    await ctx.send(embed=discord.Embed(
        description=f"✅  All invite stats wiped. **{count}** record(s) cleared.",
        color=C["success"]))

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━


async def setup(self, bot: commands.Bot):
    await bot.add_cog(Invites(bot))
