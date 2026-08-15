import discord
from discord import app_commands
from discord.ext import commands
import datetime
import io
import asyncio
from config import PREFIX, LOG_CH_ID, STAFF_ROLE_ID
from core.database import load_data, save_data

class Moderation(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

@commands.command(name="kick")
@commands.has_permissions(kick_members=True)
async def kick_cmd(ctx, member: discord.Member, *, reason="No reason provided"):
    await try_dm(member, content=f"👢  You were **kicked** from **{ctx.guild.name}**.\n> {reason}")
    await member.kick(reason=reason)
    e = mod_embed("👢  Member Kicked", C["warn"],
                  User=f"{member}\n`{member.id}`", Moderator=ctx.author.mention, Reason=reason)
    await ctx.send(embed=e); await send_log(ctx.guild, e)


@commands.command(name="ban")
@commands.has_permissions(ban_members=True)
async def ban_cmd(ctx, member: discord.Member, *, reason="No reason provided"):
    await try_dm(member, content=f"🔨  You were **banned** from **{ctx.guild.name}**.\n> {reason}")
    await member.ban(reason=reason, delete_message_days=0)
    e = mod_embed("🔨  Member Banned", C["danger"],
                  User=f"{member}\n`{member.id}`", Moderator=ctx.author.mention, Reason=reason)
    await ctx.send(embed=e); await send_log(ctx.guild, e)


@commands.command(name="ipban")
@commands.has_permissions(ban_members=True)
async def ipban_cmd(ctx, member: discord.Member, *, reason="IP Ban"):
    await try_dm(member, content=f"🌐  You were **IP banned** from **{ctx.guild.name}**.\n> {reason}")
    await member.ban(reason=f"[IP BAN] {reason}", delete_message_days=7)
    e = mod_embed("🌐🔨  IP Banned", C["danger"],
                  User=f"{member}\n`{member.id}`", Moderator=ctx.author.mention, Reason=reason)
    e.set_footer(text=footer("7 days of messages deleted"))
    await ctx.send(embed=e); await send_log(ctx.guild, e)


@commands.command(name="unban")
@commands.has_permissions(ban_members=True)
async def unban_cmd(ctx, user_id: int):
    try:
        user = await bot.fetch_user(user_id)
        await ctx.guild.unban(user)
        e = mod_embed("✅  Unbanned", C["success"],
                      User=f"{user}\n`{user.id}`", Moderator=ctx.author.mention)
        await ctx.send(embed=e); await send_log(ctx.guild, e)
    except discord.NotFound:
        await ctx.send(embed=discord.Embed(
            description="❌  Not banned or user doesn't exist.", color=C["danger"]))


@commands.command(name="mute")
@commands.has_permissions(moderate_members=True)
async def mute_cmd(ctx, member: discord.Member, duration: int = 10, *, reason="No reason"):
    until = discord.utils.utcnow() + datetime.timedelta(minutes=duration)
    await member.timeout(until, reason=reason)
    e = mod_embed("🔇  Muted", C["warn"],
                  User=f"{member}\n`{member.id}`", Duration=f"{duration} min", Reason=reason)
    await ctx.send(embed=e); await send_log(ctx.guild, e)
    await try_dm(member, content=f"🔇  You were **muted** in **{ctx.guild.name}** for **{duration} min**.\n> {reason}")


@commands.command(name="unmute")
@commands.has_permissions(moderate_members=True)
async def unmute_cmd(ctx, member: discord.Member):
    await member.timeout(None)
    e = mod_embed("🔊  Unmuted", C["success"],
                  User=f"{member}\n`{member.id}`", Moderator=ctx.author.mention)
    await ctx.send(embed=e); await send_log(ctx.guild, e)


@commands.command(name="warn")
@commands.has_permissions(kick_members=True)
async def warn_cmd(ctx, member: discord.Member, *, reason="No reason"):
    data = load_data()
    data.setdefault("warnings", {}).setdefault(str(member.id), []).append(
        {"reason": reason, "by": str(ctx.author), "at": datetime.datetime.now(datetime.timezone.utc).isoformat()})
    save_data(data)
    count = len(data["warnings"][str(member.id)])
    e = mod_embed(f"⚠️  Warning #{count}", C["warn"],
                  User=f"{member}\n`{member.id}`", Warning=f"#{count}", Reason=reason)
    await ctx.send(embed=e); await send_log(ctx.guild, e)
    await try_dm(member, content=f"⚠️  You received **Warning #{count}** in **{ctx.guild.name}**.\n> {reason}")


@commands.command(name="warnings")
async def warnings_cmd(ctx, member: discord.Member = None):
    member = member or ctx.author
    warns  = load_data().get("warnings", {}).get(str(member.id), [])
    if not warns:
        await ctx.send(embed=discord.Embed(
            description=f"✅  {member.mention} has no warnings.", color=C["success"]))
        return
    e = discord.Embed(title=f"⚠️  Warnings — {member.display_name}", color=C["warn"],
                      timestamp=datetime.datetime.now(datetime.timezone.utc))
    for idx, w in enumerate(warns, 1):
        e.add_field(name=f"#{idx}  ·  {w['at'][:10]}",
                    value=f"**Reason:** {w['reason']}\n**By:** {w['by']}", inline=False)
    e.set_footer(text=footer(f"{len(warns)} warning(s)"))
    await ctx.send(embed=e)


@commands.command(name="clearwarn")
@commands.has_permissions(kick_members=True)
async def clearwarn_cmd(ctx, member: discord.Member):
    d = load_data()
    d.setdefault("warnings", {})[str(member.id)] = []
    save_data(d)
    await ctx.send(embed=discord.Embed(
        description=f"✅  Warnings cleared for {member.mention}.", color=C["success"]))


@commands.command(name="purge")
@commands.has_permissions(manage_messages=True)
async def purge_cmd(ctx, amount: int):
    if not 1 <= amount <= 1000:
        await ctx.send(embed=discord.Embed(description="❌  Amount must be 1–1000.", color=C["danger"]))
        return
    deleted = await ctx.channel.purge(limit=amount + 1)
    m = await ctx.send(embed=discord.Embed(
        description=f"🗑️  Deleted **{len(deleted)-1}** messages.", color=C["success"]))
    await asyncio.sleep(3)
    try:
        await m.delete()
    except discord.NotFound:
        pass


@commands.command(name="lock")
@commands.has_permissions(manage_channels=True)
async def lock_cmd(ctx):
    await ctx.channel.set_permissions(ctx.guild.default_role, send_messages=False)
    e = mod_embed("🔒  Channel Locked", C["danger"],
                  Channel=ctx.channel.mention, By=ctx.author.mention)
    await ctx.send(embed=e); await send_log(ctx.guild, e)


@commands.command(name="unlock")
@commands.has_permissions(manage_channels=True)
async def unlock_cmd(ctx):
    await ctx.channel.set_permissions(ctx.guild.default_role, send_messages=True)
    e = mod_embed("🔓  Channel Unlocked", C["success"],
                  Channel=ctx.channel.mention, By=ctx.author.mention)
    await ctx.send(embed=e); await send_log(ctx.guild, e)



@commands.command(name="quarantine")
@commands.has_permissions(administrator=True)
async def quarantine_cmd(ctx, member: discord.Member = None, *, reason: str = "No reason provided"):
    """,quarantine @user [reason] — quarantine a member (strip roles, apply quarantine role)."""
    if not member:
        await ctx.send(embed=discord.Embed(
            description=f"❌  Usage: `{P}quarantine @user [reason]`", color=C["danger"])); return
    if member.guild_permissions.administrator:
        await ctx.send(embed=discord.Embed(
            description="❌  Cannot quarantine an administrator.", color=C["danger"])); return

    ok = await _quarantine_member(ctx.guild, member, reason)
    if ok:
        e = discord.Embed(
            title="🔒  Member Quarantined",
            color=C["danger"],
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        e.add_field(name="Member",     value=f"{member.mention} (`{member.id}`)")
        e.add_field(name="By",         value=ctx.author.mention)
        e.add_field(name="Reason",     value=reason, inline=False)
        e.set_footer(text=footer("Use ,unquarantine to restore"))
        await ctx.send(embed=e)
        await _am_log(ctx.guild, e)
        await try_dm(member, content=(
            f"🔒  You have been **quarantined** in **{ctx.guild.name}**.\n"
            f"> **Reason:** {reason}\n"
            "Contact a staff member if you believe this is a mistake."
        ))
    else:
        await ctx.send(embed=discord.Embed(
            description="❌  Quarantine failed — check bot permissions and role hierarchy.",
            color=C["danger"]))


@commands.command(name="unquarantine")
@commands.has_permissions(administrator=True)
async def unquarantine_cmd(ctx, member: discord.Member = None):
    """,unquarantine @user — restore all roles and remove quarantine."""
    if not member:
        await ctx.send(embed=discord.Embed(
            description=f"❌  Usage: `{P}unquarantine @user`", color=C["danger"])); return

    ok = await _unquarantine_member(ctx.guild, member)
    if ok:
        e = discord.Embed(
            title="🔓  Member Unquarantined",
            color=C["success"],
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        e.add_field(name="Member", value=f"{member.mention} (`{member.id}`)")
        e.add_field(name="By",     value=ctx.author.mention)
        e.set_footer(text=footer("Original roles restored"))
        await ctx.send(embed=e)
        await _am_log(ctx.guild, e)
        await try_dm(member, content=(
            f"🔓  You have been **unquarantined** in **{ctx.guild.name}**. Your roles have been restored."
        ))
    else:
        await ctx.send(embed=discord.Embed(
            description="❌  That member is not quarantined or role restoration failed.",
            color=C["danger"]))


@commands.command(name="quarantinelist", aliases=["qlist"])
@commands.has_permissions(administrator=True)
async def quarantinelist_cmd(ctx):
    """,quarantinelist — show all currently quarantined members."""
    d           = load_automod()
    cfg         = d.get(str(ctx.guild.id), {})
    quarantined = cfg.get("quarantined", {})
    if not quarantined:
        await ctx.send(embed=discord.Embed(
            description="✅  No members are currently quarantined.", color=C["success"])); return
    e = discord.Embed(
        title="🔒  Quarantined Members",
        color=C["danger"],
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    for uid, info in list(quarantined.items())[:25]:
        m = ctx.guild.get_member(int(uid))
        name = str(m) if m else f"`{uid}`"
        e.add_field(
            name=name,
            value=(
                f"**Reason:** {info.get('reason','—')}\n"
                f"**When:** {info.get('time','?')[:10]}\n"
                f"**Roles saved:** {len(info.get('original_roles',[]))}"
            ),
            inline=False,
        )
    e.set_footer(text=footer(f"{len(quarantined)} quarantined member(s)"))
    await ctx.send(embed=e)


@commands.command(name="setquarantinerole")
@commands.has_permissions(administrator=True)
async def setquarantinerole_cmd(ctx, role: discord.Role = None):
    """,setquarantinerole @role — assign an existing role as the quarantine role."""
    if not role:
        await ctx.send(embed=discord.Embed(
            description=f"❌  Usage: `{P}setquarantinerole @role`", color=C["danger"])); return
    d   = load_automod()
    gid = str(ctx.guild.id)
    d.setdefault(gid, _default_am_config())["quarantine_role"] = role.id
    save_automod(d)
    await ctx.send(embed=discord.Embed(
        description=f"✅  **{role.name}** is now the quarantine role.", color=C["success"]))


async def setup(bot: commands.Bot):
    await bot.add_cog(Moderation(bot))

