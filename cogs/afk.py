import discord
from discord import app_commands
from discord.ext import commands
import datetime
import io
import asyncio
from config import PREFIX
from core.database import load_data, save_data
from utils.cog_shared import (
    _IA, _IC, load_user_data, save_user_data, register_module_app_commands,
)

_afk_users = {}

class AFK(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

@app_commands.command(name="afkset", description="Set yourself as AFK — bot auto-replies when you're mentioned")
@_IA
@_IC
@discord.app_commands.describe(reason="Why are you AFK?")
async def slash_afkset(i: discord.Interaction, reason: str = "No reason provided"):
    uid  = str(i.user.id)
    now  = datetime.datetime.now(datetime.timezone.utc).isoformat()
    d    = load_user_data()
    d.setdefault(uid, {}).update({
        "afk_active": True,
        "afk": {"reason": reason, "set_at": now},
    })
    save_user_data(d)
    e = discord.Embed(
        title="💤  AFK Mode Activated",
        description=(
            f"You are now marked as **AFK**.\n\n"
            f"📝  **Reason:**\n> {reason}\n\n"
            f"Anyone who mentions you will automatically be notified.\n"
            f"Use `/afkremove` to come back at any time."
        ),
        color=0xF39C12,
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    e.set_author(name=i.user.display_name, icon_url=i.user.display_avatar.url)
    e.set_footer(text="💤 AFK  ·  You'll be marked back online when you send a message")
    await i.response.send_message(embed=e, ephemeral=True)


# ── /afkremove ─────────────────────────────────────────────────────────────

@app_commands.command(name="afkremove", description="Remove your AFK status manually")
@_IA
@_IC
async def slash_afkremove(i: discord.Interaction):
    uid = str(i.user.id)
    d   = load_user_data()
    if d.get(uid, {}).get("afk_active"):
        d[uid]["afk_active"] = False
        save_user_data(d)
        e = discord.Embed(
            title="✅  Welcome Back!",
            description=(
                "Your **AFK status** has been removed.\n\n"
                "You are now marked as active again."
            ),
            color=0x2ECC71,
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        e.set_author(name=i.user.display_name, icon_url=i.user.display_avatar.url)
        e.set_footer(text="✅ AFK removed")
        await i.response.send_message(embed=e, ephemeral=True)
    else:
        await i.response.send_message(
            embed=discord.Embed(
                title="ℹ️  Not AFK",
                description="You are not currently AFK.",
                color=0x95A5A6,
            ),
            ephemeral=True)


# ── /calc ──────────────────────────────────────────────────────────────────



async def setup(bot: commands.Bot):
    await bot.add_cog(AFK(bot))
    await register_module_app_commands(bot, globals())
