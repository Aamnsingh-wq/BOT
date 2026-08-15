import discord
from discord.ext import commands
import datetime
import io
import asyncio
import json
from config import PREFIX, LOG_CH_ID, STAFF_ROLE_ID
from core.database import load_data, save_data

class Welcome(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

@commands.command(name="setwelcomechannel")
@commands.has_permissions(administrator=True)
async def setwelcomechannel_cmd(ctx, channel: discord.TextChannel = None):
    channel = channel or ctx.channel
    d = load_data(); d.setdefault("settings", {})["welcome_channel"] = channel.id; save_data(d)
    await ctx.send(embed=discord.Embed(
        description=f"✅  Welcome messages will be posted in {channel.mention}.", color=C["success"]))


@commands.command(name="setleavechannel")
@commands.has_permissions(administrator=True)
async def setleavechannel_cmd(ctx, channel: discord.TextChannel = None):
    channel = channel or ctx.channel
    d = load_data(); d.setdefault("settings", {})["leave_channel"] = channel.id; save_data(d)
    await ctx.send(embed=discord.Embed(
        description=f"✅  Leave messages will be posted in {channel.mention}.", color=C["success"]))


@bot.event
async def on_member_join(member: discord.Member):
    guild = member.guild

    # ── AutoMod Anti-Raid check ────────────────────────────────────────
    try:
        await _automod_anti_raid(member, guild)
    except Exception:
        pass

    # ── auto-role: assign if account is older than 4 months ───────────
    print(f"[AUTO-ROLE] on_member_join fired for {member} ({member.id})")
    if not member.bot:
        try:
            account_age = datetime.datetime.now(datetime.timezone.utc) - member.created_at
            print(f"[AUTO-ROLE] account age: {account_age.days} days  |  threshold: {AUTO_ROLE_MIN_DAYS} days")
            if account_age.days >= AUTO_ROLE_MIN_DAYS:
                me = guild.me
                print(f"[AUTO-ROLE] bot top role: {me.top_role} (pos {me.top_role.position})  |  manage_roles={me.guild_permissions.manage_roles}")
                roles_to_add = []
                for rid in AUTO_ROLE_IDS:
                    role = guild.get_role(rid)
                    if role is None:
                        print(f"[AUTO-ROLE] ❌ role id {rid} NOT FOUND in guild {guild.name}")
                        continue
                    if role >= me.top_role:
                        print(f"[AUTO-ROLE] ❌ role '{role.name}' (pos {role.position}) is ABOVE bot's top role — move bot role HIGHER")
                        continue
                    if role in member.roles:
                        print(f"[AUTO-ROLE] ↪ member already has '{role.name}', skipping")
                        continue
                    roles_to_add.append(role)
                if roles_to_add:
                    await member.add_roles(*roles_to_add, reason="Auto-role: account age ≥ 4 months")
                    print(f"[AUTO-ROLE] ✅ assigned {[r.name for r in roles_to_add]} to {member}")
                else:
                    print("[AUTO-ROLE] nothing to assign")
            else:
                print(f"[AUTO-ROLE] account too new ({account_age.days}d < {AUTO_ROLE_MIN_DAYS}d) — skipped")
        except discord.Forbidden as e:
            print(f"[AUTO-ROLE] ❌ Forbidden: {e}  →  bot lacks Manage Roles OR role is above bot")
        except discord.HTTPException as e:
            print(f"[AUTO-ROLE] ❌ HTTPException: {e}")
        except Exception as e:
            print(f"[AUTO-ROLE] ❌ Unexpected error: {type(e).__name__}: {e}")
    else:
        print("[AUTO-ROLE] member is a bot, skipped")

    old   = invite_cache.get(guild.id, {})
    await cache_invites(guild)
    new   = invite_cache.get(guild.id, {})

    used_code = None
    inviter   = None
    inviter_id = None
    for code, uses in new.items():
        if uses > old.get(code, 0):
            used_code = code
            try:
                invs = await guild.invites()
                inv  = next((x for x in invs if x.code == code), None)
                if inv and inv.inviter:
                    inviter    = inv.inviter
                    inviter_id = inv.inviter.id
            except discord.Forbidden:
                pass
            break

    # ── stat tracking (kept from original) ────────────────────────────
    d = load_data()
    d.setdefault("invite_map",  {})[str(member.id)] = str(inviter_id) if inviter_id else None
    d.setdefault("join_times",  {})[str(member.id)] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    if inviter_id:
        stats = d.setdefault("invite_stats", {}).setdefault(str(inviter_id), {
            "total": 0, "joined": [], "left": 0, "fake": 0, "rejoins": 0, "ever": []
        })
        if str(member.id) in stats.get("ever", []):
            stats["rejoins"] = stats.get("rejoins", 0) + 1
        else:
            stats["total"] = stats.get("total", 0) + 1
            stats.setdefault("ever", []).append(str(member.id))
        if str(member.id) not in stats.get("joined", []):
            stats.setdefault("joined", []).append(str(member.id))
    save_data(d)

    # ── welcome embed ─────────────────────────────────────────────────
    wch_id = d.get("settings", {}).get("welcome_channel")
    wch    = guild.get_channel(wch_id) if wch_id else None
    if not wch:
        return

    acct_age_days = (datetime.datetime.now(datetime.timezone.utc) - member.created_at).days
    joined_str    = member.joined_at.strftime("%d %b %Y · %H:%M UTC") if member.joined_at else "?"
    created_str   = member.created_at.strftime("%d %b %Y · %H:%M UTC")

    invite_link = f"https://discord.gg/{used_code}" if used_code else "—"
    inviter_str = (f"{inviter.mention}  (`{inviter}`)" if inviter else "Unknown / Vanity URL")

    e = discord.Embed(
        title=f"👋  Welcome to {guild.name}!",
        description=(
            f"Hey {member.mention}, glad to have you here! 🎉\n"
            f"You are member **#{guild.member_count}**."
        ),
        color=C["success"], timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    e.set_thumbnail(url=member.display_avatar.url)
    if guild.icon:
        e.set_author(name=guild.name, icon_url=guild.icon.url)
    e.add_field(name="🧑 Username",         value=f"`{member}`",            inline=True)
    e.add_field(name="🆔 User ID",          value=f"`{member.id}`",         inline=True)
    e.add_field(name="🤖 Bot?",             value=("Yes" if member.bot else "No"), inline=True)
    e.add_field(name="🎂 Account Created",  value=f"{created_str}\n*({acct_age_days} days ago)*", inline=False)
    e.add_field(name="📅 Joined Server",    value=joined_str,               inline=False)
    e.add_field(name="🎟️ Invite Code Used", value=f"`{used_code}`" if used_code else "—", inline=True)
    e.add_field(name="🔗 Invite Link",      value=invite_link,              inline=True)
    e.add_field(name="🙋 Invited By",       value=inviter_str,              inline=False)
    e.set_image(url=member.display_avatar.url)
    e.set_footer(text=footer(f"Member #{guild.member_count}"))

    try:
        await wch.send(content=member.mention, embed=e)
    except discord.Forbidden:
        pass


@bot.event
async def on_member_remove(member: discord.Member):
    d          = load_data()
    jt         = d.get("join_times", {}).get(str(member.id))
    inviter_id = d.get("invite_map",  {}).get(str(member.id))
    if inviter_id and inviter_id in d.get("invite_stats", {}):
        stats = d["invite_stats"][inviter_id]
        if str(member.id) in stats.get("joined", []):
            stats["joined"].remove(str(member.id))
        stats["left"] = stats.get("left", 0) + 1
        if jt:
            elapsed = (datetime.datetime.now(datetime.timezone.utc) - datetime.datetime.fromisoformat(jt)).total_seconds()
            if elapsed < 600:
                stats["fake"] = stats.get("fake", 0) + 1
        save_data(d)

    # ── leave embed ───────────────────────────────────────────────────
    lch_id = d.get("settings", {}).get("leave_channel")
    guild  = member.guild
    lch    = guild.get_channel(lch_id) if lch_id else None
    if not lch:
        return

    created_str = member.created_at.strftime("%d %b %Y · %H:%M UTC")
    joined_str  = member.joined_at.strftime("%d %b %Y · %H:%M UTC") if member.joined_at else "?"

    # time in server
    stay = "?"
    if member.joined_at:
        delta = datetime.datetime.now(datetime.timezone.utc) - member.joined_at
        days  = delta.days
        hours = (delta.seconds // 3600)
        stay  = f"{days}d {hours}h"

    inviter = None
    if inviter_id:
        inviter = guild.get_member(int(inviter_id))

    e = discord.Embed(
        title=f"👋  {member} Left the Server",
        description=f"We're sad to see you go, **{member.display_name}**.",
        color=C["danger"], timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    e.set_thumbnail(url=member.display_avatar.url)
    if guild.icon:
        e.set_author(name=guild.name, icon_url=guild.icon.url)
    e.add_field(name="🧑 Username",        value=f"`{member}`",     inline=True)
    e.add_field(name="🆔 User ID",         value=f"`{member.id}`",  inline=True)
    e.add_field(name="🤖 Bot?",            value=("Yes" if member.bot else "No"), inline=True)
    e.add_field(name="🎂 Account Created", value=created_str,        inline=False)
    e.add_field(name="📅 Joined Server",   value=joined_str,         inline=True)
    e.add_field(name="⏳ Stayed For",      value=stay,               inline=True)
    e.add_field(name="🙋 Invited By",
                value=(inviter.mention if inviter else (f"<@{inviter_id}>" if inviter_id else "Unknown")),
                inline=False)
    e.add_field(name="👥 Members Now",     value=str(guild.member_count), inline=True)
    e.set_image(url=member.display_avatar.url)
    e.set_footer(text=footer("Member Left"))

    try:
        await lch.send(embed=e)
    except discord.Forbidden:
        pass


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  DM ALL  —  ,dmall / ,dmmembers
#  Sends a custom DM to every non-bot member in the server (admin only).
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━



async def setup(self, bot: commands.Bot):
    await bot.add_cog(Welcome(bot))
