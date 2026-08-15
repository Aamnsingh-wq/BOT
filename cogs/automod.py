import discord
from discord.ext import commands
import datetime
import io
import asyncio
import json
import time as _tm
import re
from config import PREFIX, LOG_CH_ID, STAFF_ROLE_ID
from core.database import load_data, save_data


async def _automod_check_message(self, message: discord.Message) -> bool:
    if not message.guild:
        return False
    cfg = _am_cfg(message.guild.id)
    if not cfg.get("enabled"):
        return False
    member = message.author
    if _am_is_whitelisted(cfg, member, message.channel):
        return False

    now   = datetime.datetime.now(datetime.timezone.utc).timestamp()
    guild = message.guild

    # ── Anti-Spam ─────────────────────────────────────────────────────────
    as_cfg = cfg.get("anti_spam", {})
    if as_cfg.get("enabled"):
        threshold = as_cfg.get("threshold", 5)
        window    = as_cfg.get("window", 5)
        _spam_tracker.setdefault(guild.id, {}).setdefault(member.id, [])
        _spam_tracker[guild.id][member.id] = [
            t for t in _spam_tracker[guild.id][member.id] if now - t < window
        ]
        _spam_tracker[guild.id][member.id].append(now)
        count = len(_spam_tracker[guild.id][member.id])
        if count >= threshold:
            _spam_tracker[guild.id][member.id] = []
            mute_d = as_cfg.get("mute_duration", 10)
            result = await _am_action(guild, member, as_cfg.get("action", "mute"),
                                      "Anti-Spam: message flooding", mute_d)
            try:
                await message.delete()
            except Exception:
                pass
            try:
                await message.channel.send(
                    embed=discord.Embed(
                        description=f"🛡️  {member.mention} has been **{result}** for spamming.",
                        color=C["danger"]), delete_after=6)
            except Exception:
                pass
            e = discord.Embed(title="🛡️  AutoMod — Anti-Spam", color=C["warn"],
                              timestamp=datetime.datetime.now(datetime.timezone.utc))
            e.add_field(name="User",    value=f"{member} (`{member.id}`)")
            e.add_field(name="Channel", value=message.channel.mention)
            e.add_field(name="Trigger", value=f"{count} msgs in {window}s")
            e.add_field(name="Action",  value=result)
            e.set_footer(text=footer("AutoMod"))
            await _am_log(guild, e)
            return True

    # ── Anti-Mention Spam ─────────────────────────────────────────────────
    am_cfg = cfg.get("anti_mention", {})
    if am_cfg.get("enabled"):
        mention_count = len(message.mentions) + len(message.role_mentions)
        threshold     = am_cfg.get("threshold", 5)
        if mention_count >= threshold:
            mute_d = am_cfg.get("mute_duration", 10)
            result = await _am_action(guild, member, am_cfg.get("action", "mute"),
                                      f"Anti-Mention: {mention_count} mentions in one message", mute_d)
            try:
                await message.delete()
            except Exception:
                pass
            try:
                await message.channel.send(
                    embed=discord.Embed(
                        description=f"🛡️  {member.mention} — mention spam is not allowed!",
                        color=C["danger"]), delete_after=6)
            except Exception:
                pass
            e = discord.Embed(title="🛡️  AutoMod — Anti-Mention Spam", color=C["warn"],
                              timestamp=datetime.datetime.now(datetime.timezone.utc))
            e.add_field(name="User",     value=f"{member} (`{member.id}`)")
            e.add_field(name="Channel",  value=message.channel.mention)
            e.add_field(name="Mentions", value=str(mention_count))
            e.add_field(name="Action",   value=result)
            e.set_footer(text=footer("AutoMod"))
            await _am_log(guild, e)
            return True

    # ── Anti-Everyone ─────────────────────────────────────────────────────
    ae_cfg = cfg.get("anti_everyone", {})
    if ae_cfg.get("enabled") and message.mention_everyone:
        action = ae_cfg.get("action", "delete")
        try:
            await message.delete()
        except Exception:
            pass
        if action not in ("delete", "warn"):
            await _am_action(guild, member, action, "Anti-Everyone: @everyone/@here ping")
        e = discord.Embed(title="🛡️  AutoMod — Anti-Everyone", color=C["warn"],
                          timestamp=datetime.datetime.now(datetime.timezone.utc))
        e.add_field(name="User",    value=f"{member} (`{member.id}`)")
        e.add_field(name="Channel", value=message.channel.mention)
        e.add_field(name="Action",  value=action)
        e.set_footer(text=footer("AutoMod"))
        await _am_log(guild, e)
        return True

    # ── Anti-Caps ─────────────────────────────────────────────────────────
    ac_cfg = cfg.get("anti_caps", {})
    if ac_cfg.get("enabled") and message.content:
        min_len   = ac_cfg.get("min_length", 10)
        threshold = ac_cfg.get("threshold", 70)
        text      = message.content
        if len(text) >= min_len:
            letters = [c for c in text if c.isalpha()]
            if letters:
                caps_pct = (sum(1 for c in letters if c.isupper()) / len(letters)) * 100
                if caps_pct >= threshold:
                    action = ac_cfg.get("action", "delete")
                    try:
                        await message.delete()
                    except Exception:
                        pass
                    if action not in ("delete",):
                        await _am_action(guild, member, action,
                                         f"Anti-Caps: {caps_pct:.0f}% caps")
                    try:
                        await message.channel.send(
                            embed=discord.Embed(
                                description=f"🛡️  {member.mention} — please don't use excessive caps!",
                                color=C["warn"]), delete_after=5)
                    except Exception:
                        pass
                    e = discord.Embed(title="🛡️  AutoMod — Anti-Caps", color=C["warn"],
                                      timestamp=datetime.datetime.now(datetime.timezone.utc))
                    e.add_field(name="User",    value=f"{member} (`{member.id}`)")
                    e.add_field(name="Channel", value=message.channel.mention)
                    e.add_field(name="Caps %",  value=f"{caps_pct:.0f}%")
                    e.add_field(name="Action",  value=action)
                    e.set_footer(text=footer("AutoMod"))
                    await _am_log(guild, e)
                    return True

    # ── Anti-Link ─────────────────────────────────────────────────────────
    al_cfg = cfg.get("anti_link", {})
    if al_cfg.get("enabled") and message.content:
        _url_re = re.compile(
            r"(https?://[^\s<>\"]+|discord\.gg/[^\s<>\"]+|discord\.com/invite/[^\s<>\"]+)",
            re.IGNORECASE,
        )
        urls = _url_re.findall(message.content)
        if urls:
            allow_inv = al_cfg.get("allow_discord_invites", False)
            wl_links  = [x.lower() for x in al_cfg.get("whitelist_links", [])]
            blocked   = []
            for url in urls:
                ul = url.lower()
                if allow_inv and ("discord.gg/" in ul or "discord.com/invite/" in ul):
                    continue
                if any(wl in ul for wl in wl_links):
                    continue
                blocked.append(url)
            if blocked:
                action = al_cfg.get("action", "delete")
                try:
                    await message.delete()
                except Exception:
                    pass
                if action not in ("delete",):
                    await _am_action(guild, member, action, "Anti-Link: unauthorized link")
                try:
                    await message.channel.send(
                        embed=discord.Embed(
                            description=f"🛡️  {member.mention} — links are not allowed here!",
                            color=C["warn"]), delete_after=5)
                except Exception:
                    pass
                e = discord.Embed(title="🛡️  AutoMod — Anti-Link", color=C["warn"],
                                  timestamp=datetime.datetime.now(datetime.timezone.utc))
                e.add_field(name="User",    value=f"{member} (`{member.id}`)")
                e.add_field(name="Channel", value=message.channel.mention)
                e.add_field(name="Link(s)", value="\n".join(blocked[:3])[:500])
                e.add_field(name="Action",  value=action)
                e.set_footer(text=footer("AutoMod"))
                await _am_log(guild, e)
                return True

    # ── Anti-Bad-Words ────────────────────────────────────────────────────
    abw_cfg = cfg.get("anti_badwords", {})
    if abw_cfg.get("enabled") and message.content:
        words   = [w.lower() for w in abw_cfg.get("words", [])]
        content = message.content.lower()
        found   = [w for w in words if re.search(r'\b' + re.escape(w) + r'\b', content)]
        if found:
            action = abw_cfg.get("action", "delete")
            try:
                await message.delete()
            except Exception:
                pass
            if action not in ("delete",):
                await _am_action(guild, member, action, "Anti-BadWords: prohibited word")
            try:
                await message.channel.send(
                    embed=discord.Embed(
                        description=f"🛡️  {member.mention} — that language is not allowed here!",
                        color=C["warn"]), delete_after=5)
            except Exception:
                pass
            e = discord.Embed(title="🛡️  AutoMod — Anti-BadWords", color=C["warn"],
                              timestamp=datetime.datetime.now(datetime.timezone.utc))
            e.add_field(name="User",    value=f"{member} (`{member.id}`)")
            e.add_field(name="Channel", value=message.channel.mention)
            e.add_field(name="Word(s)", value=", ".join(f"`{w}`" for w in found[:5]))
            e.add_field(name="Action",  value=action)
            e.set_footer(text=footer("AutoMod"))
            await _am_log(guild, e)
            return True

    return False


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  AUTOMOD — GUILD AUDIT LOG EVENT HOOKS
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

@bot.event
async def on_guild_channel_delete(channel):
    guild = channel.guild
    cfg   = _am_cfg(guild.id)
    if not cfg.get("enabled"):
        return
    executor = await _get_audit_executor(guild, discord.AuditLogAction.channel_delete)
    if not executor or executor.bot or executor.id == bot.user.id:
        return
    m = guild.get_member(executor.id)
    if m and _am_is_whitelisted(cfg, m):
        return

    ac = cfg.get("anti_channel", {})
    an = cfg.get("anti_nuke", {})

    if ac.get("enabled") and m:
        count = _rate_track(_nuke_channel_tracker, guild.id, executor.id, ac.get("window", 10))
        if count >= ac.get("threshold", 3):
            result = await _am_action(guild, m, ac.get("action", "ban"),
                                      f"Anti-Channel: {count} channel deletions in {ac.get('window',10)}s")
            e = discord.Embed(title="🛡️  AutoMod — Anti-Channel Triggered", color=C["danger"],
                              timestamp=datetime.datetime.now(datetime.timezone.utc))
            e.add_field(name="Offender", value=f"{executor.mention} (`{executor.id}`)")
            e.add_field(name="Trigger",  value=f"{count} deletions in {ac.get('window',10)}s")
            e.add_field(name="Channel",  value=channel.name)
            e.add_field(name="Action",   value=result)
            e.set_footer(text=footer("AutoMod"))
            await _am_log(guild, e)
            return

    if an.get("enabled") and m:
        count = _rate_track(_nuke_channel_tracker, guild.id, executor.id, an.get("window", 10))
        if count >= an.get("channel_threshold", 3):
            result = await _am_action(guild, m, an.get("action", "ban"),
                                      f"Anti-Nuke: mass channel deletion ({count})")
            e = discord.Embed(title="🚨  AutoMod — Anti-Nuke (Channel Deletion)", color=C["danger"],
                              timestamp=datetime.datetime.now(datetime.timezone.utc))
            e.add_field(name="Offender", value=f"{executor.mention} (`{executor.id}`)")
            e.add_field(name="Trigger",  value=f"{count} channels in {an.get('window',10)}s")
            e.add_field(name="Action",   value=result)
            e.set_footer(text=footer("AutoMod"))
            await _am_log(guild, e)


@bot.event
async def on_guild_role_delete(role):
    guild = role.guild
    cfg   = _am_cfg(guild.id)
    if not cfg.get("enabled"):
        return
    executor = await _get_audit_executor(guild, discord.AuditLogAction.role_delete)
    if not executor or executor.bot or executor.id == bot.user.id:
        return
    m = guild.get_member(executor.id)
    if m and _am_is_whitelisted(cfg, m):
        return

    ar = cfg.get("anti_role", {})
    an = cfg.get("anti_nuke", {})

    if ar.get("enabled") and m:
        count = _rate_track(_nuke_role_tracker, guild.id, executor.id, ar.get("window", 10))
        if count >= ar.get("threshold", 3):
            result = await _am_action(guild, m, ar.get("action", "ban"),
                                      f"Anti-Role: {count} role deletions in {ar.get('window',10)}s")
            e = discord.Embed(title="🛡️  AutoMod — Anti-Role Triggered", color=C["danger"],
                              timestamp=datetime.datetime.now(datetime.timezone.utc))
            e.add_field(name="Offender", value=f"{executor.mention} (`{executor.id}`)")
            e.add_field(name="Trigger",  value=f"{count} deletions in {ar.get('window',10)}s")
            e.add_field(name="Role",     value=role.name)
            e.add_field(name="Action",   value=result)
            e.set_footer(text=footer("AutoMod"))
            await _am_log(guild, e)
            return

    if an.get("enabled") and m:
        count = _rate_track(_nuke_role_tracker, guild.id, executor.id, an.get("window", 10))
        if count >= an.get("role_threshold", 3):
            result = await _am_action(guild, m, an.get("action", "ban"),
                                      f"Anti-Nuke: mass role deletion ({count})")
            e = discord.Embed(title="🚨  AutoMod — Anti-Nuke (Role Deletion)", color=C["danger"],
                              timestamp=datetime.datetime.now(datetime.timezone.utc))
            e.add_field(name="Offender", value=f"{executor.mention} (`{executor.id}`)")
            e.add_field(name="Trigger",  value=f"{count} roles in {an.get('window',10)}s")
            e.add_field(name="Action",   value=result)
            e.set_footer(text=footer("AutoMod"))
            await _am_log(guild, e)


@bot.event
async def on_member_ban(guild: discord.Guild, user: discord.User):
    cfg = _am_cfg(guild.id)
    if not cfg.get("enabled"):
        return
    executor = await _get_audit_executor(guild, discord.AuditLogAction.ban)
    if not executor or executor.bot or executor.id == bot.user.id:
        return
    m = guild.get_member(executor.id)
    if m and _am_is_whitelisted(cfg, m):
        return

    ab = cfg.get("anti_ban", {})
    an = cfg.get("anti_nuke", {})

    if ab.get("enabled") and m:
        count = _rate_track(_audit_ban_tracker, guild.id, executor.id, ab.get("window", 10))
        if count >= ab.get("threshold", 3):
            result = await _am_action(guild, m, ab.get("action", "quarantine"),
                                      f"Anti-Ban: {count} bans in {ab.get('window',10)}s")
            e = discord.Embed(title="🛡️  AutoMod — Anti-Ban Triggered", color=C["danger"],
                              timestamp=datetime.datetime.now(datetime.timezone.utc))
            e.add_field(name="Offender", value=f"{executor.mention} (`{executor.id}`)")
            e.add_field(name="Trigger",  value=f"{count} bans in {ab.get('window',10)}s")
            e.add_field(name="Victim",   value=f"{user} (`{user.id}`)")
            e.add_field(name="Action",   value=result)
            e.set_footer(text=footer("AutoMod"))
            await _am_log(guild, e)
            return

    if an.get("enabled") and m:
        count = _rate_track(_nuke_ban_tracker, guild.id, executor.id, an.get("window", 10))
        if count >= an.get("ban_threshold", 3):
            result = await _am_action(guild, m, an.get("action", "ban"),
                                      f"Anti-Nuke: mass banning ({count})")
            e = discord.Embed(title="🚨  AutoMod — Anti-Nuke (Mass Ban)", color=C["danger"],
                              timestamp=datetime.datetime.now(datetime.timezone.utc))
            e.add_field(name="Offender", value=f"{executor.mention} (`{executor.id}`)")
            e.add_field(name="Trigger",  value=f"{count} bans in {an.get('window',10)}s")
            e.add_field(name="Action",   value=result)
            e.set_footer(text=footer("AutoMod"))
            await _am_log(guild, e)


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  AUTOMOD — ANTI-RAID (in-join logic inserted via on_member_join hook)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

async def _automod_anti_raid(self, member: discord.Member, guild: discord.Guild):
    cfg = _am_cfg(guild.id)
    if not cfg.get("enabled"):
        return
    ar = cfg.get("anti_raid", {})
    if not ar.get("enabled"):
        return

    now_ts = datetime.datetime.now(datetime.timezone.utc).timestamp()
    window = ar.get("join_window", 10)
    _raid_tracker.setdefault(guild.id, [])
    _raid_tracker[guild.id] = [t for t in _raid_tracker[guild.id] if now_ts - t < window]
    _raid_tracker[guild.id].append(now_ts)
    count     = len(_raid_tracker[guild.id])
    threshold = ar.get("join_threshold", 10)

    if count >= threshold:
        action = ar.get("action", "lockdown")
        if action == "lockdown":
            # Lock all text channels for @everyone
            for ch in guild.text_channels:
                try:
                    ow = ch.overwrites_for(guild.default_role)
                    ow.send_messages = False
                    await ch.set_permissions(guild.default_role, overwrite=ow,
                                             reason="AutoMod: Anti-Raid lockdown")
                except Exception:
                    pass
            # Mark raid active
            d   = load_automod()
            d.setdefault(str(guild.id), _default_am_config())["anti_raid"]["raid_active"] = True
            save_automod(d)
            e = discord.Embed(
                title="🚨  AutoMod — RAID DETECTED — Server Locked Down",
                color=C["danger"],
                timestamp=datetime.datetime.now(datetime.timezone.utc),
            )
            e.description = (
                f"**{count}** members joined in the last **{window}s** — possible raid!\n"
                "All text channels have been **locked** for @everyone.\n\n"
                f"Use `,antiraidoff` to lift the lockdown once the raid is over."
            )
            e.set_footer(text=footer("AutoMod"))
            await _am_log(guild, e)

        elif action == "kick":
            if not member.bot:
                try:
                    await member.kick(reason="AutoMod: Anti-Raid — mass join detected")
                except Exception:
                    pass
            e = discord.Embed(title="🚨  AutoMod — Anti-Raid (Auto-Kick)", color=C["danger"],
                              timestamp=datetime.datetime.now(datetime.timezone.utc))
            e.add_field(name="Kicked",  value=f"{member} (`{member.id}`)")
            e.add_field(name="Trigger", value=f"{count} joins in {window}s")
            e.set_footer(text=footer("AutoMod"))
            await _am_log(guild, e)

        elif action == "ban":
            if not member.bot:
                try:
                    await member.ban(reason="AutoMod: Anti-Raid — mass join detected",
                                     delete_message_days=0)
                except Exception:
                    pass
            e = discord.Embed(title="🚨  AutoMod — Anti-Raid (Auto-Ban)", color=C["danger"],
                              timestamp=datetime.datetime.now(datetime.timezone.utc))
            e.add_field(name="Banned",  value=f"{member} (`{member.id}`)")
            e.add_field(name="Trigger", value=f"{count} joins in {window}s")
            e.set_footer(text=footer("AutoMod"))
            await _am_log(guild, e)


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  AUTOMOD COMMANDS  (prefix: ,)
#  All commands require administrator permission.
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def _am_status_line(enabled: bool) -> str:
    return "🟢 Enabled" if enabled else "🔴 Disabled"


@commands.command(name="automod")
@commands.has_permissions(administrator=True)
async def automod_cmd(ctx, sub: str = None):
    """
    ,automod            — show full automod status panel
    ,automod enable     — enable automod globally
    ,automod disable    — disable automod globally
    ,automod log #ch    — set the automod log channel
    """
    d   = load_automod()
    gid = str(ctx.guild.id)
    cfg = d.setdefault(gid, _default_am_config())

    if sub is None:
        e = discord.Embed(
            title="🛡️  AutoMod — Status Panel",
            color=C["brand"],
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        _lch = cfg.get("log_channel")
        _qr  = cfg.get("quarantine_role")
        _log_str = f"<#{_lch}>" if _lch else f"<#{LOG_CH_ID}> (default)"
        _qr_str  = f"<@&{_qr}>" if _qr else "auto-created on first use"
        e.description = (
            f"**Global:** {_am_status_line(cfg.get('enabled', False))}\n"
            f"**Log Channel:** {_log_str}\n"
            f"**Quarantine Role:** {_qr_str}\n"
            f"**Quarantined Members:** {len(cfg.get('quarantined', {}))}"
        )
        modules = [
            ("🗨️  Anti-Spam",          "anti_spam"),
            ("📣  Anti-Mention Spam",   "anti_mention"),
            ("🚨  Anti-Raid",           "anti_raid"),
            ("🎭  Anti-Role Deletion",  "anti_role"),
            ("📁  Anti-Channel Delete", "anti_channel"),
            ("💣  Anti-Nuke",           "anti_nuke"),
            ("🔨  Anti-Ban",            "anti_ban"),
            ("🔗  Anti-Link",           "anti_link"),
            ("🤬  Anti-Bad-Words",      "anti_badwords"),
            ("🔡  Anti-Caps",           "anti_caps"),
            ("📢  Anti-Everyone",       "anti_everyone"),
        ]
        for label, key in modules:
            sub_cfg = cfg.get(key, {})
            en      = _am_status_line(sub_cfg.get("enabled", False))
            action  = sub_cfg.get("action", "—")
            extra   = ""
            if key == "anti_spam":
                extra = f"  `{sub_cfg.get('threshold',5)} msgs/{sub_cfg.get('window',5)}s`"
            elif key == "anti_mention":
                extra = f"  `>{sub_cfg.get('threshold',5)} mentions`"
            elif key == "anti_raid":
                extra = f"  `{sub_cfg.get('join_threshold',10)} joins/{sub_cfg.get('join_window',10)}s`"
                if sub_cfg.get("raid_active"):
                    extra += "  ⚠️ **LOCKDOWN ACTIVE**"
            elif key in ("anti_role", "anti_channel", "anti_ban"):
                extra = f"  `{sub_cfg.get('threshold',3)} in {sub_cfg.get('window',10)}s`"
            elif key == "anti_nuke":
                extra = f"  `bans:{sub_cfg.get('ban_threshold',3)} ch:{sub_cfg.get('channel_threshold',3)} roles:{sub_cfg.get('role_threshold',3)}`"
            elif key == "anti_badwords":
                extra = f"  `{len(sub_cfg.get('words',[]))} word(s)`"
            elif key == "anti_caps":
                extra = f"  `>{sub_cfg.get('threshold',70)}% caps`"
            e.add_field(name=f"{label}", value=f"{en}  ·  action: `{action}`{extra}", inline=False)

        wl = cfg.get("whitelist", {})
        wl_info = (f"Users: {len(wl.get('users',[]))}  ·  "
                   f"Roles: {len(wl.get('roles',[]))}  ·  "
                   f"Channels: {len(wl.get('channels',[]))}")
        e.add_field(name="⬜  Whitelist", value=wl_info, inline=False)
        e.set_footer(text=footer("Use ,automod enable/disable to toggle · ,automodhelp for all commands"))
        await ctx.send(embed=e)
        return

    sub = sub.lower()
    if sub == "enable":
        cfg["enabled"] = True
        d[gid] = cfg
        save_automod(d)
        await ctx.send(embed=discord.Embed(
            description="✅  AutoMod **enabled** globally.", color=C["success"]))
    elif sub == "disable":
        cfg["enabled"] = False
        d[gid] = cfg
        save_automod(d)
        await ctx.send(embed=discord.Embed(
            description="✅  AutoMod **disabled** globally.", color=C["warn"]))
    elif sub == "log":
        await ctx.send(embed=discord.Embed(
            description=f"💡  Usage: `,automod log #channel` — mention the channel.",
            color=C["brand"]))
    else:
        await ctx.send(embed=discord.Embed(
            description=f"❌  Unknown subcommand. Use `,automod` for status or `,automodhelp` for all commands.",
            color=C["danger"]))


@commands.command(name="automodlog")
@commands.has_permissions(administrator=True)
async def automodlog_cmd(ctx, channel: discord.TextChannel = None):
    """,automodlog #channel — set the automod log channel."""
    channel = channel or ctx.channel
    d   = load_automod()
    gid = str(ctx.guild.id)
    d.setdefault(gid, _default_am_config())["log_channel"] = channel.id
    save_automod(d)
    await ctx.send(embed=discord.Embed(
        description=f"✅  AutoMod logs will be sent to {channel.mention}.", color=C["success"]))


@commands.command(name="automodhelp")
@commands.has_permissions(administrator=True)
async def automodhelp_cmd(ctx):
    """,automodhelp — full command reference for the automod system."""
    P2 = PREFIX
    e  = discord.Embed(
        title="🛡️  AutoMod — Full Command Reference",
        color=C["brand"],
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    e.add_field(name="⚙️  Global", value=(
        f"`{P2}automod` — status panel\n"
        f"`{P2}automod enable / disable`\n"
        f"`{P2}automodlog [#ch]` — set log channel"
    ), inline=False)
    e.add_field(name="🗨️  Anti-Spam", value=(
        f"`{P2}antispam on/off`\n"
        f"`{P2}antispam set threshold <n>` — messages allowed (default 5)\n"
        f"`{P2}antispam set window <secs>` — time window (default 5)\n"
        f"`{P2}antispam set action mute/kick/ban/quarantine`\n"
        f"`{P2}antispam set mute <mins>` — mute duration (default 10)"
    ), inline=False)
    e.add_field(name="📣  Anti-Mention", value=(
        f"`{P2}antimention on/off`\n"
        f"`{P2}antimention set threshold <n>` — max mentions/msg (default 5)\n"
        f"`{P2}antimention set action mute/kick/ban`\n"
        f"`{P2}antimention set mute <mins>`"
    ), inline=False)
    e.add_field(name="🚨  Anti-Raid", value=(
        f"`{P2}antiraid on/off`\n"
        f"`{P2}antiraid set threshold <n>` — joins to trigger (default 10)\n"
        f"`{P2}antiraid set window <secs>` — time window (default 10)\n"
        f"`{P2}antiraid set action lockdown/kick/ban`\n"
        f"`{P2}antiraidoff` — lift active lockdown"
    ), inline=False)
    e.add_field(name="🎭  Anti-Role / 📁  Anti-Channel", value=(
        f"`{P2}antirole on/off` · `{P2}antichannel on/off`\n"
        f"`{P2}antirole set threshold <n>` (default 3)\n"
        f"`{P2}antirole set window <secs>` (default 10)\n"
        f"`{P2}antirole set action ban/kick/quarantine`\n"
        f"Same flags apply to `,antichannel set ...`"
    ), inline=False)
    e.add_field(name="💣  Anti-Nuke", value=(
        f"`{P2}antinuke on/off`\n"
        f"`{P2}antinuke set ban <n>` — ban threshold (default 3)\n"
        f"`{P2}antinuke set channel <n>` — channel del threshold (default 3)\n"
        f"`{P2}antinuke set role <n>` — role del threshold (default 3)\n"
        f"`{P2}antinuke set window <secs>` (default 10)\n"
        f"`{P2}antinuke set action ban/kick/quarantine`"
    ), inline=False)
    e.add_field(name="🔨  Anti-Ban", value=(
        f"`{P2}antiban on/off`\n"
        f"`{P2}antiban set threshold <n>` (default 3)\n"
        f"`{P2}antiban set window <secs>` (default 10)\n"
        f"`{P2}antiban set action quarantine/ban/kick`"
    ), inline=False)
    e.add_field(name="🔗  Anti-Link", value=(
        f"`{P2}antilink on/off`\n"
        f"`{P2}antilink set action delete/warn/mute`\n"
        f"`{P2}antilink invites on/off` — allow Discord invites\n"
        f"`{P2}antilink whitelist add <url>`\n"
        f"`{P2}antilink whitelist remove <url>`\n"
        f"`{P2}antilink whitelist list`"
    ), inline=False)
    e.add_field(name="🤬  Anti-Bad-Words", value=(
        f"`{P2}badwords add <word>`\n"
        f"`{P2}badwords remove <word>`\n"
        f"`{P2}badwords list`\n"
        f"`{P2}badwords clear`\n"
        f"`{P2}badwords action delete/warn/mute`\n"
        f"`{P2}badwords on/off`"
    ), inline=False)
    e.add_field(name="🔡  Anti-Caps / 📢  Anti-Everyone", value=(
        f"`{P2}anticaps on/off`\n"
        f"`{P2}anticaps set threshold <pct>` — % caps (default 70)\n"
        f"`{P2}anticaps set minlen <n>` — min msg length (default 10)\n"
        f"`{P2}anticaps set action delete/warn/mute`\n\n"
        f"`{P2}antieveryone on/off`\n"
        f"`{P2}antieveryone set action delete/warn/mute`"
    ), inline=False)
    e.add_field(name="⬜  Whitelist", value=(
        f"`{P2}amwhitelist add user @user`\n"
        f"`{P2}amwhitelist add role @role`\n"
        f"`{P2}amwhitelist add channel #ch`\n"
        f"`{P2}amwhitelist remove user/role/channel <id>`\n"
        f"`{P2}amwhitelist list`"
    ), inline=False)
    e.add_field(name="🔒  Quarantine", value=(
        f"`{P2}quarantine @user [reason]` — quarantine a member\n"
        f"`{P2}unquarantine @user` — restore roles & remove quarantine\n"
        f"`{P2}quarantinelist` — list all quarantined members\n"
        f"`{P2}setquarantinerole @role` — use existing role as quarantine role"
    ), inline=False)
    e.set_footer(text=footer("All automod commands require Administrator"))
    await ctx.send(embed=e)


# ── Anti-Spam commands ────────────────────────────────────────────────────

@commands.command(name="antispam")
@commands.has_permissions(administrator=True)
async def antispam_cmd(ctx, sub: str = None, key: str = None, *, value: str = None):
    """,antispam on/off | set threshold/window/action/mute <value>"""
    d   = load_automod()
    gid = str(ctx.guild.id)
    cfg = d.setdefault(gid, _default_am_config())
    sec = cfg.setdefault("anti_spam", _default_am_config()["anti_spam"])
    if sub is None or sub.lower() in ("status", "show"):
        e = discord.Embed(title="🗨️  Anti-Spam Config", color=C["brand"])
        e.add_field(name="Status",    value=_am_status_line(sec.get("enabled")))
        e.add_field(name="Threshold", value=f"{sec.get('threshold',5)} msgs")
        e.add_field(name="Window",    value=f"{sec.get('window',5)}s")
        e.add_field(name="Action",    value=sec.get("action","mute"))
        e.add_field(name="Mute Dur",  value=f"{sec.get('mute_duration',10)} min")
        await ctx.send(embed=e); return
    if sub.lower() in ("on", "enable"):
        sec["enabled"] = True
    elif sub.lower() in ("off", "disable"):
        sec["enabled"] = False
    elif sub.lower() == "set" and key and value:
        key = key.lower()
        if key == "threshold":
            sec["threshold"] = max(2, int(value))
        elif key == "window":
            sec["window"] = max(1, int(value))
        elif key == "action":
            if value.lower() not in ("mute","kick","ban","quarantine","warn"):
                await ctx.send(embed=discord.Embed(description="❌  Valid actions: `mute kick ban quarantine warn`", color=C["danger"])); return
            sec["action"] = value.lower()
        elif key == "mute":
            sec["mute_duration"] = max(1, int(value))
        else:
            await ctx.send(embed=discord.Embed(description="❌  Valid keys: `threshold window action mute`", color=C["danger"])); return
    else:
        await ctx.send(embed=discord.Embed(description=f"❌  Usage: `,antispam on/off` or `,antispam set <key> <value>`", color=C["danger"])); return
    d[gid] = cfg; save_automod(d)
    await ctx.send(embed=discord.Embed(description=f"✅  Anti-Spam updated.", color=C["success"]))


# ── Anti-Mention commands ─────────────────────────────────────────────────

@commands.command(name="antimention")
@commands.has_permissions(administrator=True)
async def antimention_cmd(ctx, sub: str = None, key: str = None, *, value: str = None):
    """,antimention on/off | set threshold/action/mute <value>"""
    d   = load_automod()
    gid = str(ctx.guild.id)
    cfg = d.setdefault(gid, _default_am_config())
    sec = cfg.setdefault("anti_mention", _default_am_config()["anti_mention"])
    if sub is None or sub.lower() in ("status", "show"):
        e = discord.Embed(title="📣  Anti-Mention Config", color=C["brand"])
        e.add_field(name="Status",    value=_am_status_line(sec.get("enabled")))
        e.add_field(name="Threshold", value=f"{sec.get('threshold',5)} mentions/msg")
        e.add_field(name="Action",    value=sec.get("action","mute"))
        e.add_field(name="Mute Dur",  value=f"{sec.get('mute_duration',10)} min")
        await ctx.send(embed=e); return
    if sub.lower() in ("on", "enable"):   sec["enabled"] = True
    elif sub.lower() in ("off", "disable"): sec["enabled"] = False
    elif sub.lower() == "set" and key and value:
        key = key.lower()
        if key == "threshold":   sec["threshold"]    = max(2, int(value))
        elif key == "action":    sec["action"]        = value.lower()
        elif key == "mute":      sec["mute_duration"] = max(1, int(value))
        else:
            await ctx.send(embed=discord.Embed(description="❌  Valid keys: `threshold action mute`", color=C["danger"])); return
    else:
        await ctx.send(embed=discord.Embed(description="❌  Usage: `,antimention on/off` or `,antimention set <key> <value>`", color=C["danger"])); return
    d[gid] = cfg; save_automod(d)
    await ctx.send(embed=discord.Embed(description="✅  Anti-Mention updated.", color=C["success"]))


# ── Anti-Raid commands ────────────────────────────────────────────────────

@commands.command(name="antiraid")
@commands.has_permissions(administrator=True)
async def antiraid_cmd(ctx, sub: str = None, key: str = None, *, value: str = None):
    """,antiraid on/off | set threshold/window/action <value>"""
    d   = load_automod()
    gid = str(ctx.guild.id)
    cfg = d.setdefault(gid, _default_am_config())
    sec = cfg.setdefault("anti_raid", _default_am_config()["anti_raid"])
    if sub is None or sub.lower() in ("status", "show"):
        e = discord.Embed(title="🚨  Anti-Raid Config", color=C["brand"])
        e.add_field(name="Status",      value=_am_status_line(sec.get("enabled")))
        e.add_field(name="Threshold",   value=f"{sec.get('join_threshold',10)} joins")
        e.add_field(name="Window",      value=f"{sec.get('join_window',10)}s")
        e.add_field(name="Action",      value=sec.get("action","lockdown"))
        e.add_field(name="Raid Active", value="⚠️ YES" if sec.get("raid_active") else "✅ No")
        await ctx.send(embed=e); return
    if sub.lower() in ("on", "enable"):   sec["enabled"] = True
    elif sub.lower() in ("off", "disable"): sec["enabled"] = False
    elif sub.lower() == "set" and key and value:
        key = key.lower()
        if key == "threshold":
            sec["join_threshold"] = max(2, int(value))
        elif key == "window":
            sec["join_window"] = max(1, int(value))
        elif key == "action":
            if value.lower() not in ("lockdown","kick","ban"):
                await ctx.send(embed=discord.Embed(description="❌  Valid actions: `lockdown kick ban`", color=C["danger"])); return
            sec["action"] = value.lower()
        else:
            await ctx.send(embed=discord.Embed(description="❌  Valid keys: `threshold window action`", color=C["danger"])); return
    else:
        await ctx.send(embed=discord.Embed(description="❌  Usage: `,antiraid on/off` or `,antiraid set <key> <value>`", color=C["danger"])); return
    d[gid] = cfg; save_automod(d)
    await ctx.send(embed=discord.Embed(description="✅  Anti-Raid updated.", color=C["success"]))


@commands.command(name="antiraidoff")
@commands.has_permissions(administrator=True)
async def antiraidoff_cmd(ctx):
    """,antiraidoff — lift active raid lockdown and unlock all channels."""
    guild = ctx.guild
    unlocked = 0
    for ch in guild.text_channels:
        try:
            ow = ch.overwrites_for(guild.default_role)
            if ow.send_messages is False:
                ow.send_messages = None
                await ch.set_permissions(guild.default_role, overwrite=ow if ow.is_empty() is False else None,
                                         reason="AutoMod: raid lockdown lifted")
                unlocked += 1
        except Exception:
            pass
    d   = load_automod()
    gid = str(guild.id)
    if gid in d:
        d[gid].setdefault("anti_raid", {})["raid_active"] = False
        save_automod(d)
    _raid_tracker[guild.id] = []
    e = discord.Embed(
        title="✅  Raid Lockdown Lifted",
        description=f"Unlocked **{unlocked}** channel(s). Server is back to normal.",
        color=C["success"],
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    e.set_footer(text=footer(f"Lifted by {ctx.author}"))
    await ctx.send(embed=e)
    await _am_log(guild, e)


# ── Anti-Role commands ────────────────────────────────────────────────────

@commands.command(name="antirole")
@commands.has_permissions(administrator=True)
async def antirole_cmd(ctx, sub: str = None, key: str = None, *, value: str = None):
    """,antirole on/off | set threshold/window/action <value>"""
    d   = load_automod()
    gid = str(ctx.guild.id)
    cfg = d.setdefault(gid, _default_am_config())
    sec = cfg.setdefault("anti_role", _default_am_config()["anti_role"])
    if sub is None or sub.lower() in ("status", "show"):
        e = discord.Embed(title="🎭  Anti-Role Config", color=C["brand"])
        e.add_field(name="Status",    value=_am_status_line(sec.get("enabled")))
        e.add_field(name="Threshold", value=str(sec.get("threshold",3)))
        e.add_field(name="Window",    value=f"{sec.get('window',10)}s")
        e.add_field(name="Action",    value=sec.get("action","ban"))
        await ctx.send(embed=e); return
    if sub.lower() in ("on","enable"):    sec["enabled"] = True
    elif sub.lower() in ("off","disable"): sec["enabled"] = False
    elif sub.lower() == "set" and key and value:
        key = key.lower()
        if key == "threshold": sec["threshold"] = max(1, int(value))
        elif key == "window":  sec["window"]    = max(1, int(value))
        elif key == "action":  sec["action"]    = value.lower()
        else:
            await ctx.send(embed=discord.Embed(description="❌  Valid keys: `threshold window action`", color=C["danger"])); return
    else:
        await ctx.send(embed=discord.Embed(description="❌  Usage: `,antirole on/off` or `,antirole set <key> <value>`", color=C["danger"])); return
    d[gid] = cfg; save_automod(d)
    await ctx.send(embed=discord.Embed(description="✅  Anti-Role updated.", color=C["success"]))


# ── Anti-Channel commands ─────────────────────────────────────────────────

@commands.command(name="antichannel")
@commands.has_permissions(administrator=True)
async def antichannel_cmd(ctx, sub: str = None, key: str = None, *, value: str = None):
    """,antichannel on/off | set threshold/window/action <value>"""
    d   = load_automod()
    gid = str(ctx.guild.id)
    cfg = d.setdefault(gid, _default_am_config())
    sec = cfg.setdefault("anti_channel", _default_am_config()["anti_channel"])
    if sub is None or sub.lower() in ("status","show"):
        e = discord.Embed(title="📁  Anti-Channel Config", color=C["brand"])
        e.add_field(name="Status",    value=_am_status_line(sec.get("enabled")))
        e.add_field(name="Threshold", value=str(sec.get("threshold",3)))
        e.add_field(name="Window",    value=f"{sec.get('window',10)}s")
        e.add_field(name="Action",    value=sec.get("action","ban"))
        await ctx.send(embed=e); return
    if sub.lower() in ("on","enable"):    sec["enabled"] = True
    elif sub.lower() in ("off","disable"): sec["enabled"] = False
    elif sub.lower() == "set" and key and value:
        key = key.lower()
        if key == "threshold": sec["threshold"] = max(1, int(value))
        elif key == "window":  sec["window"]    = max(1, int(value))
        elif key == "action":  sec["action"]    = value.lower()
        else:
            await ctx.send(embed=discord.Embed(description="❌  Valid keys: `threshold window action`", color=C["danger"])); return
    else:
        await ctx.send(embed=discord.Embed(description="❌  Usage: `,antichannel on/off` or `,antichannel set <key> <value>`", color=C["danger"])); return
    d[gid] = cfg; save_automod(d)
    await ctx.send(embed=discord.Embed(description="✅  Anti-Channel updated.", color=C["success"]))


# ── Anti-Nuke commands ────────────────────────────────────────────────────

@commands.command(name="antinuke")
@commands.has_permissions(administrator=True)
async def antinuke_cmd(ctx, sub: str = None, key: str = None, *, value: str = None):
    """,antinuke on/off | set ban/channel/role/window/action <value>"""
    d   = load_automod()
    gid = str(ctx.guild.id)
    cfg = d.setdefault(gid, _default_am_config())
    sec = cfg.setdefault("anti_nuke", _default_am_config()["anti_nuke"])
    if sub is None or sub.lower() in ("status","show"):
        e = discord.Embed(title="💣  Anti-Nuke Config", color=C["brand"])
        e.add_field(name="Status",             value=_am_status_line(sec.get("enabled")))
        e.add_field(name="Ban Threshold",      value=str(sec.get("ban_threshold",3)))
        e.add_field(name="Channel Threshold",  value=str(sec.get("channel_threshold",3)))
        e.add_field(name="Role Threshold",     value=str(sec.get("role_threshold",3)))
        e.add_field(name="Kick Threshold",     value=str(sec.get("kick_threshold",5)))
        e.add_field(name="Window",             value=f"{sec.get('window',10)}s")
        e.add_field(name="Action",             value=sec.get("action","ban"))
        await ctx.send(embed=e); return
    if sub.lower() in ("on","enable"):    sec["enabled"] = True
    elif sub.lower() in ("off","disable"): sec["enabled"] = False
    elif sub.lower() == "set" and key and value:
        key = key.lower()
        if key == "ban":       sec["ban_threshold"]     = max(1, int(value))
        elif key == "channel": sec["channel_threshold"] = max(1, int(value))
        elif key == "role":    sec["role_threshold"]    = max(1, int(value))
        elif key == "kick":    sec["kick_threshold"]    = max(1, int(value))
        elif key == "window":  sec["window"]            = max(1, int(value))
        elif key == "action":  sec["action"]            = value.lower()
        else:
            await ctx.send(embed=discord.Embed(
                description="❌  Valid keys: `ban channel role kick window action`", color=C["danger"])); return
    else:
        await ctx.send(embed=discord.Embed(
            description="❌  Usage: `,antinuke on/off` or `,antinuke set <key> <value>`", color=C["danger"])); return
    d[gid] = cfg; save_automod(d)
    await ctx.send(embed=discord.Embed(description="✅  Anti-Nuke updated.", color=C["success"]))


# ── Anti-Ban commands ─────────────────────────────────────────────────────

@commands.command(name="antiban")
@commands.has_permissions(administrator=True)
async def antiban_cmd(ctx, sub: str = None, key: str = None, *, value: str = None):
    """,antiban on/off | set threshold/window/action <value>"""
    d   = load_automod()
    gid = str(ctx.guild.id)
    cfg = d.setdefault(gid, _default_am_config())
    sec = cfg.setdefault("anti_ban", _default_am_config()["anti_ban"])
    if sub is None or sub.lower() in ("status","show"):
        e = discord.Embed(title="🔨  Anti-Ban Config", color=C["brand"])
        e.add_field(name="Status",    value=_am_status_line(sec.get("enabled")))
        e.add_field(name="Threshold", value=str(sec.get("threshold",3)))
        e.add_field(name="Window",    value=f"{sec.get('window',10)}s")
        e.add_field(name="Action",    value=sec.get("action","quarantine"))
        await ctx.send(embed=e); return
    if sub.lower() in ("on","enable"):    sec["enabled"] = True
    elif sub.lower() in ("off","disable"): sec["enabled"] = False
    elif sub.lower() == "set" and key and value:
        key = key.lower()
        if key == "threshold": sec["threshold"] = max(1, int(value))
        elif key == "window":  sec["window"]    = max(1, int(value))
        elif key == "action":  sec["action"]    = value.lower()
        else:
            await ctx.send(embed=discord.Embed(description="❌  Valid keys: `threshold window action`", color=C["danger"])); return
    else:
        await ctx.send(embed=discord.Embed(description="❌  Usage: `,antiban on/off` or `,antiban set <key> <value>`", color=C["danger"])); return
    d[gid] = cfg; save_automod(d)
    await ctx.send(embed=discord.Embed(description="✅  Anti-Ban updated.", color=C["success"]))


# ── Anti-Link commands ────────────────────────────────────────────────────

@commands.command(name="antilink")
@commands.has_permissions(administrator=True)
async def antilink_cmd(ctx, sub: str = None, sub2: str = None, *, value: str = None):
    """
    ,antilink on/off
    ,antilink set action delete/warn/mute
    ,antilink invites on/off
    ,antilink whitelist add <url>
    ,antilink whitelist remove <url>
    ,antilink whitelist list
    """
    d   = load_automod()
    gid = str(ctx.guild.id)
    cfg = d.setdefault(gid, _default_am_config())
    sec = cfg.setdefault("anti_link", _default_am_config()["anti_link"])

    if sub is None or sub.lower() in ("status","show"):
        e = discord.Embed(title="🔗  Anti-Link Config", color=C["brand"])
        e.add_field(name="Status",           value=_am_status_line(sec.get("enabled")))
        e.add_field(name="Action",           value=sec.get("action","delete"))
        e.add_field(name="Allow Invites",    value="✅ Yes" if sec.get("allow_discord_invites") else "❌ No")
        e.add_field(name="Whitelisted URLs", value="\n".join(sec.get("whitelist_links",[])) or "None", inline=False)
        await ctx.send(embed=e); return

    sub = sub.lower()
    if sub in ("on","enable"):    sec["enabled"] = True
    elif sub in ("off","disable"): sec["enabled"] = False
    elif sub == "invites":
        if sub2 and sub2.lower() in ("on","enable"):   sec["allow_discord_invites"] = True
        elif sub2 and sub2.lower() in ("off","disable"): sec["allow_discord_invites"] = False
        else:
            await ctx.send(embed=discord.Embed(description="❌  Usage: `,antilink invites on/off`", color=C["danger"])); return
    elif sub == "set" and sub2 and value:
        if sub2.lower() == "action":
            if value.lower() not in ("delete","warn","mute","kick","ban"):
                await ctx.send(embed=discord.Embed(description="❌  Valid actions: `delete warn mute kick ban`", color=C["danger"])); return
            sec["action"] = value.lower()
        else:
            await ctx.send(embed=discord.Embed(description="❌  Usage: `,antilink set action <value>`", color=C["danger"])); return
    elif sub == "whitelist":
        if not sub2 or not value:
            await ctx.send(embed=discord.Embed(description="❌  Usage: `,antilink whitelist add/remove/list <url>`", color=C["danger"])); return
        sub2 = sub2.lower()
        if sub2 == "add":
            url = value.strip().lower()
            if url not in sec.setdefault("whitelist_links",[]):
                sec["whitelist_links"].append(url)
            await ctx.send(embed=discord.Embed(description=f"✅  `{url}` added to link whitelist.", color=C["success"]))
        elif sub2 == "remove":
            url = value.strip().lower()
            if url in sec.get("whitelist_links",[]):
                sec["whitelist_links"].remove(url)
            await ctx.send(embed=discord.Embed(description=f"✅  `{url}` removed from link whitelist.", color=C["success"]))
        elif sub2 == "list":
            urls = sec.get("whitelist_links",[])
            await ctx.send(embed=discord.Embed(
                title="🔗  Whitelisted Links",
                description="\n".join(f"`{u}`" for u in urls) or "None",
                color=C["brand"]))
        else:
            await ctx.send(embed=discord.Embed(description="❌  Use `add`, `remove`, or `list`.", color=C["danger"])); return
        d[gid] = cfg; save_automod(d); return
    else:
        await ctx.send(embed=discord.Embed(description="❌  Unknown antilink subcommand. Use `,antilink` for help.", color=C["danger"])); return

    d[gid] = cfg; save_automod(d)
    await ctx.send(embed=discord.Embed(description="✅  Anti-Link updated.", color=C["success"]))


# ── Bad-words commands ────────────────────────────────────────────────────

@commands.command(name="badwords")
@commands.has_permissions(administrator=True)
async def badwords_cmd(ctx, sub: str = None, *, value: str = None):
    """
    ,badwords add <word>
    ,badwords remove <word>
    ,badwords list
    ,badwords clear
    ,badwords action delete/warn/mute
    ,badwords on/off
    """
    d   = load_automod()
    gid = str(ctx.guild.id)
    cfg = d.setdefault(gid, _default_am_config())
    sec = cfg.setdefault("anti_badwords", _default_am_config()["anti_badwords"])

    if sub is None or sub.lower() in ("status","show"):
        words = sec.get("words",[])
        e = discord.Embed(title="🤬  Anti-Bad-Words Config", color=C["brand"])
        e.add_field(name="Status", value=_am_status_line(sec.get("enabled")))
        e.add_field(name="Action", value=sec.get("action","delete"))
        e.add_field(name=f"Words ({len(words)})",
                    value=(", ".join(f"`{w}`" for w in words[:30]) or "None"), inline=False)
        await ctx.send(embed=e); return

    sub = sub.lower()
    if sub in ("on","enable"):    sec["enabled"] = True
    elif sub in ("off","disable"): sec["enabled"] = False
    elif sub == "add" and value:
        for w in value.lower().split():
            w = w.strip()
            if w and w not in sec.setdefault("words",[]):
                sec["words"].append(w)
        await ctx.send(embed=discord.Embed(
            description=f"✅  Word(s) added to bad-words list.", color=C["success"]))
    elif sub == "remove" and value:
        word = value.lower().strip()
        if word in sec.get("words",[]):
            sec["words"].remove(word)
        await ctx.send(embed=discord.Embed(
            description=f"✅  `{word}` removed from bad-words list.", color=C["success"]))
    elif sub == "clear":
        sec["words"] = []
        await ctx.send(embed=discord.Embed(description="✅  Bad-words list cleared.", color=C["success"]))
    elif sub == "action" and value:
        if value.lower() not in ("delete","warn","mute","kick","ban"):
            await ctx.send(embed=discord.Embed(description="❌  Valid actions: `delete warn mute kick ban`", color=C["danger"])); return
        sec["action"] = value.lower()
        await ctx.send(embed=discord.Embed(description=f"✅  Bad-words action set to `{value.lower()}`.", color=C["success"]))
    elif sub == "list":
        words = sec.get("words",[])
        await ctx.send(embed=discord.Embed(
            title="🤬  Bad-Words List",
            description=(", ".join(f"`{w}`" for w in words) or "No words configured."),
            color=C["brand"]))
        return
    else:
        await ctx.send(embed=discord.Embed(
            description="❌  Usage: `,badwords add/remove/list/clear/action/on/off`", color=C["danger"])); return

    d[gid] = cfg; save_automod(d)


# ── Anti-Caps commands ────────────────────────────────────────────────────

@commands.command(name="anticaps")
@commands.has_permissions(administrator=True)
async def anticaps_cmd(ctx, sub: str = None, key: str = None, *, value: str = None):
    """,anticaps on/off | set threshold/minlen/action <value>"""
    d   = load_automod()
    gid = str(ctx.guild.id)
    cfg = d.setdefault(gid, _default_am_config())
    sec = cfg.setdefault("anti_caps", _default_am_config()["anti_caps"])
    if sub is None or sub.lower() in ("status","show"):
        e = discord.Embed(title="🔡  Anti-Caps Config", color=C["brand"])
        e.add_field(name="Status",     value=_am_status_line(sec.get("enabled")))
        e.add_field(name="Threshold",  value=f"{sec.get('threshold',70)}% caps")
        e.add_field(name="Min Length", value=f"{sec.get('min_length',10)} chars")
        e.add_field(name="Action",     value=sec.get("action","delete"))
        await ctx.send(embed=e); return
    if sub.lower() in ("on","enable"):    sec["enabled"] = True
    elif sub.lower() in ("off","disable"): sec["enabled"] = False
    elif sub.lower() == "set" and key and value:
        key = key.lower()
        if key == "threshold": sec["threshold"]  = max(1, min(100, int(value)))
        elif key == "minlen":  sec["min_length"] = max(1, int(value))
        elif key == "action":  sec["action"]     = value.lower()
        else:
            await ctx.send(embed=discord.Embed(description="❌  Valid keys: `threshold minlen action`", color=C["danger"])); return
    else:
        await ctx.send(embed=discord.Embed(description="❌  Usage: `,anticaps on/off` or `,anticaps set <key> <value>`", color=C["danger"])); return
    d[gid] = cfg; save_automod(d)
    await ctx.send(embed=discord.Embed(description="✅  Anti-Caps updated.", color=C["success"]))


# ── Anti-Everyone commands ────────────────────────────────────────────────

@commands.command(name="antieveryone")
@commands.has_permissions(administrator=True)
async def antieveryone_cmd(ctx, sub: str = None, key: str = None, *, value: str = None):
    """,antieveryone on/off | set action delete/warn/mute"""
    d   = load_automod()
    gid = str(ctx.guild.id)
    cfg = d.setdefault(gid, _default_am_config())
    sec = cfg.setdefault("anti_everyone", _default_am_config()["anti_everyone"])
    if sub is None or sub.lower() in ("status","show"):
        e = discord.Embed(title="📢  Anti-Everyone Config", color=C["brand"])
        e.add_field(name="Status", value=_am_status_line(sec.get("enabled")))
        e.add_field(name="Action", value=sec.get("action","delete"))
        await ctx.send(embed=e); return
    if sub.lower() in ("on","enable"):    sec["enabled"] = True
    elif sub.lower() in ("off","disable"): sec["enabled"] = False
    elif sub.lower() == "set" and key and value:
        if key.lower() == "action": sec["action"] = value.lower()
        else:
            await ctx.send(embed=discord.Embed(description="❌  Valid key: `action`", color=C["danger"])); return
    else:
        await ctx.send(embed=discord.Embed(description="❌  Usage: `,antieveryone on/off` or `,antieveryone set action <value>`", color=C["danger"])); return
    d[gid] = cfg; save_automod(d)
    await ctx.send(embed=discord.Embed(description="✅  Anti-Everyone updated.", color=C["success"]))


# ── Whitelist commands ────────────────────────────────────────────────────

@commands.command(name="amwhitelist", aliases=["automodwhitelist"])
@commands.has_permissions(administrator=True)
async def amwhitelist_cmd(ctx, sub: str = None, kind: str = None, *, target: str = None):
    """
    ,amwhitelist add user @user
    ,amwhitelist add role @role
    ,amwhitelist add channel #ch
    ,amwhitelist remove user/role/channel <id>
    ,amwhitelist list
    """
    d   = load_automod()
    gid = str(ctx.guild.id)
    cfg = d.setdefault(gid, _default_am_config())
    wl  = cfg.setdefault("whitelist", {"users":[],"roles":[],"channels":[]})

    if sub is None or sub.lower() == "list":
        e = discord.Embed(title="⬜  AutoMod Whitelist", color=C["brand"])
        users    = [f"<@{x}>"  for x in wl.get("users",[])]
        roles    = [f"<@&{x}>" for x in wl.get("roles",[])]
        channels = [f"<#{x}>"  for x in wl.get("channels",[])]
        e.add_field(name=f"Users ({len(users)})",    value=" ".join(users)    or "None", inline=False)
        e.add_field(name=f"Roles ({len(roles)})",    value=" ".join(roles)    or "None", inline=False)
        e.add_field(name=f"Channels ({len(channels)})", value=" ".join(channels) or "None", inline=False)
        await ctx.send(embed=e); return

    if not kind or not target:
        await ctx.send(embed=discord.Embed(description="❌  Usage: `,amwhitelist add/remove user/role/channel <mention or id>`", color=C["danger"])); return

    sub  = sub.lower()
    kind = kind.lower()

    # Parse the ID from mention or raw
    raw  = target.strip().replace("<@","").replace("<@&","").replace("<#","").replace("!","").replace(">","")
    try:
        obj_id = int(raw)
    except ValueError:
        await ctx.send(embed=discord.Embed(description="❌  Could not parse ID. Mention or paste the ID.", color=C["danger"])); return

    key_map = {"user":"users","role":"roles","channel":"channels"}
    if kind not in key_map:
        await ctx.send(embed=discord.Embed(description="❌  Kind must be `user`, `role`, or `channel`.", color=C["danger"])); return
    list_key = key_map[kind]

    if sub == "add":
        if obj_id not in wl.setdefault(list_key,[]):
            wl[list_key].append(obj_id)
        await ctx.send(embed=discord.Embed(
            description=f"✅  Added `{obj_id}` to whitelist **{kind}s**.", color=C["success"]))
    elif sub == "remove":
        if obj_id in wl.get(list_key,[]):
            wl[list_key].remove(obj_id)
        await ctx.send(embed=discord.Embed(
            description=f"✅  Removed `{obj_id}` from whitelist **{kind}s**.", color=C["success"]))
    else:
        await ctx.send(embed=discord.Embed(description="❌  Use `add` or `remove`.", color=C["danger"])); return

    cfg["whitelist"] = wl
    d[gid] = cfg; save_automod(d)


# ── Quarantine commands ───────────────────────────────────────────────────



class AutoMod(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

async def setup(self, bot: commands.Bot):
    await bot.add_cog(AutoMod(bot))
