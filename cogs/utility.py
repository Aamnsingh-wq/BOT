import discord
from discord import app_commands
from discord.ext import commands
import datetime
import io
import asyncio
import json
import math
import re
import aiohttp
from config import PREFIX, LOG_CH_ID, FEEDBACK_CH_ID, STAFF_ROLE_ID, AUTOBUY_STAFF_ROLE_ID
from core.database import load_data, save_data, _pending_vouches
from utils.cog_shared import (
    bot, C, P, _IA, _IC, footer, send_log, staff_check, _bot_icon,
    register_module_commands, register_module_app_commands,
)

STATUS_ICON = {
    discord.Status.online: ("🟢", "Online"),
    discord.Status.idle: ("🟡", "Idle"),
    discord.Status.dnd: ("🔴", "Do Not Disturb"),
    discord.Status.offline: ("⚫", "Offline"),
}


def _resolve_custom_emojis(text: str) -> str:
    """Resolve :emoji_name: where possible while preserving Discord emoji markup."""
    return text


def _safe_calc(expression: str) -> float:
    """Safely evaluate basic arithmetic without using eval()."""
    expression = expression.strip()
    if not expression or len(expression) > 100:
        raise ValueError("Invalid expression")

    expression = (
        expression.replace("×", "*")
        .replace("÷", "/")
        .replace("−", "-")
        .replace(",", "")
    )

    if not re.fullmatch(r"[0-9. +\-*/()]+", expression):
        raise ValueError("Invalid characters")

    import ast

    tree = ast.parse(expression, mode="eval")

    def evaluate(node):
        if isinstance(node, ast.Expression):
            return evaluate(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            value = evaluate(node.operand)
            return value if isinstance(node.op, ast.UAdd) else -value
        if isinstance(node, ast.BinOp) and isinstance(
            node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)
        ):
            left = evaluate(node.left)
            right = evaluate(node.right)
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if right == 0:
                raise ZeroDivisionError
            return left / right
        raise ValueError("Unsupported expression")

    result = evaluate(tree)
    if not math.isfinite(result):
        raise ValueError("Invalid result")
    return result


async def _eur_to_usd(amount: float) -> float | None:
    """Fetch a live EUR/USD conversion rate and return USD amount."""
    try:
        url = "https://open.er-api.com/v6/latest/EUR"
        timeout = aiohttp.ClientTimeout(total=10)
        async with aiohttp.ClientSession() as session:
            async with session.get(url, timeout=timeout) as response:
                if response.status != 200:
                    return None
                data = await response.json()
                rate = float(data.get("rates", {}).get("USD", 0))
                if rate <= 0:
                    return None
                return amount * rate
    except Exception:
        return None


def _loading_embed(title: str, description: str) -> discord.Embed:
    return discord.Embed(
        title=f"⏳  {title}",
        description=description,
        color=C["brand"],
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )


def _err_embed(description: str) -> discord.Embed:
    return discord.Embed(
        title="❌  Error",
        description=description,
        color=C["danger"],
    )


async def try_dm(member: discord.abc.User, **kwargs) -> bool:
    try:
        await member.send(**kwargs)
        return True
    except (discord.Forbidden, discord.HTTPException):
        return False


def _steal_asset_name(name: str | None, fallback: str = "stolen_emoji") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_]", "_", name or "").strip("_")[:32]
    return cleaned if len(cleaned) >= 2 else fallback


_STEAL_EMOJI_URL_RE = re.compile(
    r"^https?://(?:cdn|media)\.discordapp\.com/emojis/"
    r"(?P<id>\d+)\.(?P<ext>png|gif|webp)(?:\?[^\s]*)?$",
    re.IGNORECASE,
)


async def _download_steal_source(raw_value: str) -> tuple[str, str, bool, bytes]:
    raw_value = raw_value.strip()
    url_match = _STEAL_EMOJI_URL_RE.fullmatch(raw_value)

    if url_match:
        emoji_id = int(url_match.group("id"))
        extension = url_match.group("ext").lower()
        source_name = f"stolen_{emoji_id}"
        animated = extension == "gif"
    else:
        parsed = discord.PartialEmoji.from_str(raw_value)
        if parsed.id is None:
            raise ValueError(
                "Send a custom Discord emoji such as `<:name:id>` or its Discord CDN URL."
            )
        emoji_id = int(parsed.id)
        source_name = parsed.name or f"stolen_{emoji_id}"
        animated = bool(parsed.animated)
        extension = "gif" if animated else "png"

    url = (
        f"https://cdn.discordapp.com/emojis/{emoji_id}."
        f"{extension}?size=1024&quality=lossless"
    )

    try:
        timeout = aiohttp.ClientTimeout(total=15)
        async with aiohttp.ClientSession(
            headers={"User-Agent": "BloodOathBot/1.0"}
        ) as session:
            async with session.get(url, timeout=timeout) as response:
                if response.status != 200:
                    raise ValueError(
                        f"Discord CDN returned HTTP {response.status} for that emoji."
                    )
                data = await response.read()
    except aiohttp.ClientError as exc:
        raise ValueError(
            "The emoji could not be downloaded from Discord."
        ) from exc

    if not data:
        raise ValueError("Discord returned an empty emoji file.")
    if len(data) > 5 * 1024 * 1024:
        raise ValueError("That emoji file is too large to copy safely.")

    return (
        _steal_asset_name(source_name),
        url,
        animated,
        data,
    )


HELP = {
    "home": {
        "emoji": "🏠",
        "label": "Home",
        "title": "📖  Command Reference",
        "description": (
            f"**Prefix:** `{P}`\n\n"
            f"{P}help · {P}ping · {P}serverinfo · {P}userinfo · {P}avatar · {P}status\n"
            f"{P}dm · {P}say · {P}announce · {P}embed · {P}dmall · {P}steal"
        ),
    },
}


def help_embed(category: str = "home") -> discord.Embed:
    data = HELP.get(category, HELP["home"])
    embed = discord.Embed(
        title=data["title"],
        description=data["description"],
        color=C["brand"],
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    embed.set_footer(text=footer())
    return embed


class HelpSelect(discord.ui.Select):
    def __init__(self, author_id: int):
        self.author_id = author_id
        opts = [
            discord.SelectOption(label=v["label"], value=k, emoji=v["emoji"],
                                 description=v["title"].split("  ", 1)[-1].strip())
            for k, v in HELP.items()
        ]
        super().__init__(placeholder="📂  Choose a category …", options=opts)

    async def callback(self, i: discord.Interaction):
        if i.user.id != self.author_id:
            await i.response.send_message("❌  This menu isn't yours.", ephemeral=True)
            return
        await i.response.edit_message(embed=help_embed(self.values[0]), view=self.view)


class HelpView(discord.ui.View):
    def __init__(self, author_id: int):
        super().__init__(timeout=120)
        self.add_item(HelpSelect(author_id))

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  DM FEEDBACK SYSTEM  ·  Auto-attach feedback button to every bot DM
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

class FeedbackModal(discord.ui.Modal, title="💬  Bot Feedback"):
    rating = discord.ui.TextInput(
        label="Rating (1-5 stars)",
        placeholder="Enter a number from 1 to 5",
        max_length=1,
        required=True,
    )
    description = discord.ui.TextInput(
        label="Description / Feedback",
        style=discord.TextStyle.paragraph,
        placeholder="Tell us about your experience...",
        max_length=2000,
        required=True,
    )

    async def on_submit(self, i: discord.Interaction):
        try:
            rating_val = int(self.rating.value.strip())
            assert 1 <= rating_val <= 5
        except (ValueError, AssertionError):
            await i.response.send_message(embed=discord.Embed(
                description="❌  Rating must be a number between **1 and 5**.",
                color=C["danger"]), ephemeral=True)
            return

        ch = i.client.get_channel(FEEDBACK_CH_ID)
        if not ch:
            try:
                ch = await i.client.fetch_channel(FEEDBACK_CH_ID)
            except Exception:
                ch = None
        if not ch:
            await i.response.send_message(embed=discord.Embed(
                description="❌  Feedback channel is not accessible. Please contact an admin.",
                color=C["danger"]), ephemeral=True)
            return

        stars = "⭐" * rating_val + "▫️" * (5 - rating_val)
        e = discord.Embed(
            title="💬  New Bot Feedback (DM)",
            color=C["pink"],
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        e.set_author(name=str(i.user), icon_url=i.user.display_avatar.url)
        e.add_field(name="⭐ Rating",   value=f"{stars}  **({rating_val}/5)**", inline=False)
        e.add_field(name="💬 Feedback", value=self.description.value,           inline=False)
        e.add_field(name="👤 From",     value=f"{i.user.mention} (`{i.user.id}`)", inline=False)
        e.set_footer(text=footer("DM Feedback"))

        try:
            await ch.send(embed=e)
        except discord.Forbidden:
            await i.response.send_message(embed=discord.Embed(
                description="❌  I don't have permission to post in the feedback channel.",
                color=C["danger"]), ephemeral=True)
            return
        except Exception:
            await i.response.send_message(embed=discord.Embed(
                description="❌  Something went wrong while submitting your feedback.",
                color=C["danger"]), ephemeral=True)
            return

        await i.response.send_message(embed=discord.Embed(
            title="✅  Thank You!",
            description="Your feedback has been submitted. We appreciate your time! 💖",
            color=C["success"]), ephemeral=True)


class DMFeedbackView(discord.ui.View):
    """Persistent view — attached automatically to every DM the bot sends."""
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="💬 Give Feedback",
        style=discord.ButtonStyle.primary,
        custom_id="dm:feedback:open",
    )
    async def feedback_btn(self, i: discord.Interaction, _):
        await i.response.send_modal(FeedbackModal())


# ── Monkey-patch Messageable.send so every DM gets the feedback button ──────
_orig_messageable_send = discord.abc.Messageable.send

async def _patched_messageable_send(self, content=None, **kwargs):
    # Detect if destination is a DM channel
    is_dm = False
    try:
        channel = await self._get_channel()
        is_dm = isinstance(channel, discord.DMChannel)
    except Exception:
        is_dm = False

    if is_dm:
        existing = kwargs.get("view")
        if existing is None:
            kwargs["view"] = DMFeedbackView()
        else:
            # Best-effort: append feedback button to existing view if room & not already present
            try:
                already = any(getattr(c, "custom_id", None) == "dm:feedback:open"
                              for c in existing.children)
                if not already and len(existing.children) < 25:
                    existing.add_item(discord.ui.Button(
                        label="💬 Give Feedback",
                        style=discord.ButtonStyle.primary,
                        custom_id="dm:feedback:open",
                    ))
            except Exception:
                pass

    return await _orig_messageable_send(self, content, **kwargs)

discord.abc.Messageable.send = _patched_messageable_send


class StealEmojiView(discord.ui.View):
    """Private confirmation choices for copying one custom emoji."""

    def __init__(
        self,
        owner_id: int,
        guild: discord.Guild,
        asset_name: str,
        source_url: str,
        animated: bool,
        data: bytes,
    ):
        super().__init__(timeout=120)
        self.owner_id = owner_id
        self.guild = guild
        self.asset_name = asset_name
        self.source_url = source_url
        self.animated = animated
        self.data = data

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "❌ Only the person who ran `,steal` can confirm this copy.",
                ephemeral=True,
            )
            return False
        return True

    async def _save(self, interaction: discord.Interaction, as_sticker: bool):
        if as_sticker and self.animated:
            await interaction.response.send_message(
                "❌ Animated emojis cannot be uploaded as Discord stickers here. "
                "Choose **Save as Emoji** instead.",
                ephemeral=True,
            )
            return

        try:
            if as_sticker:
                sticker_file = discord.File(
                    io.BytesIO(self.data),
                    filename=f"{self.asset_name}.png",
                )
                created = await self.guild.create_sticker(
                    name=self.asset_name,
                    description=f"Copied from {self.asset_name}",
                    emoji="🙂",
                    file=sticker_file,
                    reason=f"Emoji copied by {interaction.user}",
                )
                result = f"✅ Sticker added successfully: **{created.name}**"
            else:
                created = await self.guild.create_custom_emoji(
                    name=self.asset_name,
                    image=self.data,
                    reason=f"Emoji copied by {interaction.user}",
                )
                result = f"✅ Emoji added successfully: {created}"
        except discord.Forbidden:
            result = (
                "❌ Discord denied the upload. Give the bot **Manage Expressions** "
                "(Manage Emojis and Stickers) permission and try again."
            )
        except discord.HTTPException as exc:
            result = (
                "❌ Discord rejected that upload. It may be over the server's "
                "size/slot limit or the name may already exist.\n"
                f"Details: `{exc}`"
            )
        except Exception as exc:
            print(f"⚠️  Emoji/sticker steal failed: {exc!r}")
            result = "❌ The asset could not be added. Check the bot console for details."

        self.stop()
        for child in self.children:
            child.disabled = True
        await interaction.response.edit_message(
            embed=discord.Embed(
                title="🧩  Emoji Copier",
                description=result,
                color=C["success"] if result.startswith("✅") else C["danger"],
            ),
            view=None,
        )

    @discord.ui.button(
        label="Save as Emoji",
        emoji="😀",
        style=discord.ButtonStyle.success,
        custom_id="steal:emoji",
    )
    async def save_emoji(self, interaction: discord.Interaction, _):
        await self._save(interaction, as_sticker=False)

    @discord.ui.button(
        label="Save as Sticker",
        emoji="🧩",
        style=discord.ButtonStyle.primary,
        custom_id="steal:sticker",
    )
    async def save_sticker(self, interaction: discord.Interaction, _):
        await self._save(interaction, as_sticker=True)

    @discord.ui.button(
        label="Cancel",
        style=discord.ButtonStyle.danger,
        custom_id="steal:cancel",
    )
    async def cancel(self, interaction: discord.Interaction, _):
        self.stop()
        await interaction.response.edit_message(
            embed=discord.Embed(
                title="🧩  Emoji Copier",
                description="Copy cancelled.",
                color=C["warn"],
            ),
            view=None,
        )


@commands.command(name="steal")
async def steal_emoji_cmd(ctx, emoji_value: str = None):
    """,steal <custom emoji> — copy an emoji as a server emoji or sticker."""
    if not ctx.guild:
        await ctx.send("❌ This command can only be used inside a server.")
        return

    perms = ctx.author.guild_permissions
    if not (
        getattr(perms, "administrator", False)
        or getattr(perms, "manage_emojis_and_stickers", False)
    ):
        await ctx.send(embed=discord.Embed(
            description=(
                "❌ You need **Manage Expressions** permission to copy emojis "
                "into this server."
            ),
            color=C["danger"],
        ))
        return

    if not emoji_value:
        await ctx.send(embed=discord.Embed(
            title="🧩  Emoji Copier",
            description=(
                f"Usage: `{P}steal <custom emoji>`\n\n"
                "Example: `,steal <:party:123456789012345678>`\n"
                "You can also paste the emoji's Discord CDN URL."
            ),
            color=C["warn"],
        ))
        return

    try:
        asset_name, source_url, animated, data = await _download_steal_source(emoji_value)
    except ValueError as exc:
        await ctx.send(embed=discord.Embed(
            description=f"❌ {exc}",
            color=C["danger"],
        ))
        return

    try:
        await ctx.message.delete()
    except (discord.Forbidden, discord.HTTPException):
        pass

    preview = discord.Embed(
        title="🧩  Copy this emoji?",
        description=(
            f"Source: {asset_name}\n"
            "Choose how to save it in this server:"
        ),
        color=C["orange"],
    )
    preview.add_field(
        name="Available actions",
        value="😀 **Save as Emoji**\n🧩 **Save as Sticker**",
        inline=False,
    )
    preview.set_thumbnail(url=source_url)
    preview.set_footer(text="Only the command author can confirm this action.")

    await ctx.send(
        embed=preview,
        view=StealEmojiView(
            ctx.author.id,
            ctx.guild,
            asset_name,
            source_url,
            animated,
            data,
        ),
    )


# The shop panel is a persistent view. Registering a blank instance on startup
# lets buttons on panels created before a restart keep working; every callback
# reloads the current stock from disk before acting.
_AUTOBUY_SHOP_VIEW_REGISTERED = False


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# ── AutoBuy stock admin commands ───────────────────────────────────────────────────────────────

def _require_autobuy_staff(ctx) -> bool:
    """Return True if the invoker has AUTOBUY_STAFF_ROLE_ID."""
    role = discord.utils.get(ctx.guild.roles, id=AUTOBUY_STAFF_ROLE_ID)
    return role in ctx.author.roles if role else False




class Utility(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

@commands.command(name="help")
async def help_cmd(ctx):
    await ctx.send(embed=help_embed("home"), view=HelpView(ctx.author.id))

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  TICKET COMMANDS
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━



@commands.command(name="ping")
async def ping_cmd(ctx):
    ms    = round(ctx.bot.latency * 1000)
    color = C["success"] if ms < 100 else C["warn"] if ms < 200 else C["danger"]
    if ms < 80:
        quality = "🟢  **Excellent**";  signal = "📶📶📶📶"
    elif ms < 150:
        quality = "🟢  **Good**";       signal = "📶📶📶"
    elif ms < 250:
        quality = "🟡  **Moderate**";   signal = "📶📶"
    elif ms < 400:
        quality = "🟠  **Poor**";       signal = "📶"
    else:
        quality = "🔴  **Critical**";   signal = "📵"
    e = discord.Embed(
        title="🏓  Pong!",
        description=(
            f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"> 📡  **Latency:** `{ms} ms`\n"
            f"> {signal}  **Connection:** {quality}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
        ),
        color=color,
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    e.set_author(name="Blood Oath Bot", icon_url=_bot_icon())
    e.set_footer(text=footer(), icon_url=_bot_icon())
    await ctx.send(embed=e)


@commands.command(name="dm")
@staff_check()
async def dm_cmd(ctx, member: discord.Member, *, message: str):
    e = discord.Embed(title=f"📬  Message from {ctx.guild.name}", description=message,
                      color=C["brand"], timestamp=datetime.datetime.now(datetime.timezone.utc))
    e.set_footer(text=f"Sent by {ctx.author}")
    sent = await try_dm(member, embed=e)
    await ctx.send(embed=discord.Embed(
        description=f"{'✅  DM sent to' if sent else '❌  Could not DM'} {member.mention}.",
        color=C["success"] if sent else C["danger"]))
    log_e = discord.Embed(title="📬  DM Sent", color=C["brand"], timestamp=datetime.datetime.now(datetime.timezone.utc))
    log_e.add_field(name="To", value=f"{member} (`{member.id}`)")
    log_e.add_field(name="By", value=ctx.author.mention)
    log_e.add_field(name="Message", value=message[:500], inline=False)
    log_e.set_footer(text=footer())
    await send_log(ctx.guild, log_e)


@commands.command(name="say")
@staff_check()
async def say_cmd(ctx, *, message: str):
    await ctx.message.delete()
    await ctx.send(_resolve_custom_emojis(message))


@commands.command(name="pingevery", aliases=["pingeveryone"])
@commands.has_permissions(mention_everyone=True)
async def pingevery_cmd(ctx, *, message: str = ""):
    await ctx.message.delete()
    await ctx.send(f"@everyone {message}")


@commands.command(name="announce")
@commands.has_permissions(manage_guild=True)
async def announce_cmd(ctx, *, message: str):
    await ctx.message.delete()
    e = discord.Embed(title="📢  Announcement",
                      description=_resolve_custom_emojis(message), color=C["gold"],
                      timestamp=datetime.datetime.now(datetime.timezone.utc))
    e.set_footer(text=f"— {ctx.author.display_name}", icon_url=ctx.author.display_avatar.url)
    await ctx.send(embed=e)


@commands.command(name="embed")
@staff_check()
async def embed_cmd(ctx, *, args: str):
    title, _, desc = args.partition("|")
    e = discord.Embed(title=title.strip(), description=desc.strip(), color=C["brand"],
                      timestamp=datetime.datetime.now(datetime.timezone.utc))
    e.set_footer(text=ctx.author.display_name, icon_url=ctx.author.display_avatar.url)
    await ctx.message.delete()
    await ctx.send(embed=e)


@commands.command(name="serverinfo")
async def serverinfo_cmd(ctx):
    g = ctx.guild
    e = discord.Embed(title=f"🏰  {g.name}", color=C["brand"], timestamp=datetime.datetime.now(datetime.timezone.utc))
    if g.icon:
        e.set_thumbnail(url=g.icon.url)
    e.add_field(name="👑 Owner",       value=g.owner.mention if g.owner else "?")
    e.add_field(name="👥 Members",     value=f"{g.member_count:,}")
    e.add_field(name="📁 Channels",    value=str(len(g.channels)))
    e.add_field(name="🎭 Roles",       value=str(len(g.roles)))
    e.add_field(name="💎 Boost Level", value=f"Level {g.premium_tier}")
    e.add_field(name="📅 Created",     value=g.created_at.strftime("%d %b %Y"))
    e.set_footer(text=footer())
    await ctx.send(embed=e)


@commands.command(name="userinfo")
async def userinfo_cmd(ctx, member: discord.Member = None):
    member = member or ctx.author
    icon, label = STATUS_ICON.get(member.status, ("⚫", "Offline"))
    e = discord.Embed(title=f"👤  {member}", color=member.color or C["brand"],
                      timestamp=datetime.datetime.now(datetime.timezone.utc))
    e.set_thumbnail(url=member.display_avatar.url)
    e.add_field(name="🆔 ID",              value=f"`{member.id}`")
    e.add_field(name="🏷️ Nickname",        value=member.nick or "None")
    e.add_field(name=f"{icon} Status",      value=label)
    e.add_field(name="📅 Joined Server",    value=member.joined_at.strftime("%d %b %Y") if member.joined_at else "N/A")
    e.add_field(name="🎂 Account Created",  value=member.created_at.strftime("%d %b %Y"))
    roles = [r.mention for r in member.roles if r.name != "@everyone"]
    e.add_field(name=f"🎭 Roles ({len(roles)})",
                value=" ".join(roles[-10:]) if roles else "None", inline=False)
    e.set_footer(text=footer())
    await ctx.send(embed=e)


@commands.command(name="avatar")
async def avatar_cmd(ctx, member: discord.Member = None):
    member = member or ctx.author
    e = discord.Embed(title=f"🖼️  {member.display_name}'s Avatar", color=C["brand"])
    e.set_image(url=member.display_avatar.url)
    e.set_footer(text=footer())
    await ctx.send(embed=e)


@commands.command(name="status")
async def status_cmd(ctx, member: discord.Member = None):
    member     = member or ctx.author
    icon, lbl  = STATUS_ICON.get(member.status, ("⚫", "Offline"))
    activities = ""
    for act in member.activities:
        if isinstance(act, discord.Game):
            activities += f"🎮 Playing **{act.name}**\n"
        elif isinstance(act, discord.Streaming):
            activities += f"📡 Streaming **{act.name}**\n"
        elif isinstance(act, discord.Spotify):
            activities += f"🎵 **{act.title}** — {act.artist}\n"
        elif isinstance(act, discord.CustomActivity) and act.name:
            activities += f"💬 `{act.name}`\n"
    e = discord.Embed(
        title=f"{icon}  {member.display_name}  ·  {lbl}",
        color=C["brand"], timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    e.set_thumbnail(url=member.display_avatar.url)
    e.add_field(name="Status",  value=f"{icon}  **{lbl}**", inline=True)
    e.add_field(name="Mobile?", value="📱 Yes" if member.mobile_status != discord.Status.offline else "💻 No", inline=True)
    if activities:
        e.add_field(name="Activity", value=activities.strip(), inline=False)
    e.set_footer(text=footer())
    await ctx.send(embed=e)

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  INVITE COMMANDS
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def _status_str(m: discord.Member) -> str:
    """Return emoji + label for a member's current Discord status."""
    icon, label = STATUS_ICON.get(m.status, ("⚫", "Offline"))
    return f"{icon} {label}"




@commands.command(name="dmall", aliases=["dmmembers", "dmeveryone"])
@commands.has_permissions(administrator=True)
async def dmall_cmd(ctx, *, message: str):
    """,dmall <message>  — DM every non-bot member in this server (admin only)."""
    members = [m for m in ctx.guild.members if not m.bot and m != ctx.author]
    total   = len(members)

    status_e = discord.Embed(
        title="📨  DM Broadcast Starting …",
        description=(
            f"**Message:**\n> {message}\n\n"
            f"Sending to **{total}** member(s). This may take a while.\n"
            f"I'll update you when done."
        ),
        color=C["brand"],
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    status_e.set_footer(text=footer(f"Requested by {ctx.author}"))
    status_msg = await ctx.send(embed=status_e)

    sent = failed = blocked = 0
    dm_embed = discord.Embed(
        description=message,
        color=C["brand"],
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    dm_embed.set_author(name=ctx.guild.name,
                        icon_url=ctx.guild.icon.url if ctx.guild.icon else None)
    dm_embed.set_footer(text=f"Message from {ctx.guild.name}")

    for member in members:
        try:
            await member.send(embed=dm_embed)
            sent += 1
        except discord.Forbidden:
            blocked += 1
        except discord.HTTPException:
            failed += 1
        await asyncio.sleep(1.1)   # stay well under Discord's DM rate-limit

    done_e = discord.Embed(
        title="✅  DM Broadcast Complete",
        color=C["success"],
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    done_e.add_field(name="👥 Total Members",  value=str(total),   inline=True)
    done_e.add_field(name="✅ Delivered",       value=str(sent),    inline=True)
    done_e.add_field(name="🔕 DMs Closed",     value=str(blocked), inline=True)
    done_e.add_field(name="❌ Failed",          value=str(failed),  inline=True)
    done_e.add_field(name="📝 Message Sent",
                     value=f"> {message[:300]}{'…' if len(message) > 300 else ''}",
                     inline=False)
    done_e.set_footer(text=footer(f"Broadcast by {ctx.author}"))
    await status_msg.edit(embed=done_e)

    log_e = discord.Embed(
        title="📨  DM Broadcast",
        color=C["brand"],
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    log_e.add_field(name="By",        value=ctx.author.mention)
    log_e.add_field(name="Delivered", value=str(sent))
    log_e.add_field(name="Blocked",   value=str(blocked))
    log_e.add_field(name="Message",
                    value=f"> {message[:200]}{'…' if len(message) > 200 else ''}",
                    inline=False)
    log_e.set_footer(text=footer())
    await send_log(ctx.guild, log_e)


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  VOUCH SYSTEM
#  Flow: seller runs ,vouch in ticket → clicks button → fills modal
#        → bot posts ⭐ Vouch button for client
#        → client clicks → gets format + temp role → vouch channel unlocks
#        → client pastes +rep → bot detects → removes role automatically
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

VOUCH_CHANNEL_ID = 1464195077097259009
VOUCH_ROLE_NAME  = "✅ Voucher"   # temporary role — auto-created if missing


# ── helpers ───────────────────────────────────────────────────────────────

async def _ensure_vouch_role(guild: discord.Guild) -> discord.Role | None:
    """Get or create the Voucher role and wire it to the vouch channel."""
    role = discord.utils.get(guild.roles, name=VOUCH_ROLE_NAME)
    if not role:
        try:
            role = await guild.create_role(
                name=VOUCH_ROLE_NAME,
                color=discord.Color.green(),
                mentionable=False,
                reason="Vouch system: auto-created temporary access role",
            )
        except discord.Forbidden:
            return None

    # make sure the vouch channel's default perms DENY @everyone, ALLOW this role
    vouch_ch = guild.get_channel(VOUCH_CHANNEL_ID)
    if vouch_ch:
        # deny @everyone view  (only if not already set)
        ew_ow = vouch_ch.overwrites_for(guild.default_role)
        if ew_ow.view_channel is not False:
            try:
                await vouch_ch.set_permissions(
                    guild.default_role,
                    view_channel=False,
                    send_messages=False,
                    reason="Vouch system: lock channel to @everyone",
                )
            except discord.Forbidden:
                pass
        # allow Voucher role
        role_ow = vouch_ch.overwrites_for(role)
        if not role_ow.send_messages:
            try:
                await vouch_ch.set_permissions(
                    role,
                    view_channel=True,
                    send_messages=True,
                    read_message_history=True,
                    reason="Vouch system: grant temporary access",
                )
            except discord.Forbidden:
                pass
    return role


# ── modal: seller fills in product info ──────────────────────────────────



@app_commands.command(name="say", description="Make the bot send a message in the current chat")
@_IA
@_IC
@discord.app_commands.describe(message="The message to send")
async def slash_say(i: discord.Interaction, message: str):
    message = _resolve_custom_emojis(message)
    if i.guild is None:
        await i.response.send_message(message)
    else:
        await i.response.defer(ephemeral=True)
        try:
            await i.channel.send(message)
            await i.followup.send("✅ Sent.", ephemeral=True)
        except Exception as ex:
            try:
                await i.followup.send(f"❌ Failed: `{ex}`", ephemeral=True)
            except Exception:
                pass


# ── /afkset ────────────────────────────────────────────────────────────────



@app_commands.command(name="calc", description="Calculate a math expression  ( + − * / and parentheses )")
@_IA
@_IC
@discord.app_commands.describe(expression="e.g.  100 * 2 + 50 / 5")
async def slash_calc(i: discord.Interaction, expression: str):
    try:
        result = _safe_calc(expression)
        if result == int(result):
            result_str = f"{int(result):,}"
        else:
            result_str = f"{result:,.8f}".rstrip("0").rstrip(".")
        e = discord.Embed(
            title="🧮  Calculator",
            description=(
                f"```\n{'─' * 30}\n```\n"
                f"📥  **Input**\n> `{expression}`\n\n"
                f"📤  **Result**\n> `= {result_str}`\n"
                f"```\n{'─' * 30}\n```"
            ),
            color=0x3498DB,
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        e.set_author(name="Blood Oath Bot", icon_url=_bot_icon())
        e.set_footer(text="🧮 Supports  +  −  *  /  and  ( ) parentheses", icon_url=_bot_icon())
        await i.response.send_message(embed=e)
    except ZeroDivisionError:
        await i.response.send_message(embed=discord.Embed(
            title="❌  Division by Zero",
            description="Cannot divide by zero. Please check your expression.",
            color=0xFF4444,
        ), ephemeral=True)
    except Exception:
        await i.response.send_message(embed=discord.Embed(
            title="❌  Invalid Expression",
            description=(
                "Could not parse that expression.\n\n"
                "**Supported operators:** `+`  `-`  `*`  `/`  `( )`\n"
                "**Example:** `/calc 100 * 2 + 50 / 5`"
            ),
            color=0xFF4444,
        ), ephemeral=True)


# ── /convert ───────────────────────────────────────────────────────────────

@app_commands.command(name="convert", description="Convert Euro (€) to US Dollar ($) at live rate")
@_IA
@_IC
@discord.app_commands.describe(amount="Amount or expression in EUR (e.g. 100  or  0.25 * 400)")
async def slash_convert(i: discord.Interaction, amount: str):
    await i.response.defer()
    lm = await i.followup.send(
        embed=_loading_embed("Currency Conversion", "Fetching live EUR/USD exchange rate…"),
        wait=True,
    )
    try:
        try:
            eur = _safe_calc(amount)
        except Exception:
            eur = float(amount.replace(",", "").strip())
        if eur < 0:
            raise ValueError
    except (ValueError, ZeroDivisionError):
        await lm.edit(embed=discord.Embed(
            title="❌  Invalid Input",
            description=(
                "Please enter a positive number or math expression.\n\n"
                "**Examples:**\n"
                "> `100` · `0.25 * 400` · `1500 / 3`"
            ),
            color=0xFF4444,
        ))
        return
    usd = await _eur_to_usd(eur)
    if usd is None:
        await lm.edit(embed=_err_embed("Could not fetch live EUR/USD rate. Please try again."))
        return
    rate = usd / eur if eur else 0
    expr_note = f"\n> *Expression:* `{amount.strip()}`" if any(c in amount for c in "*/+^×÷()") else ""
    e = discord.Embed(
        title="💱  EUR → USD Conversion",
        description=(
            f"```\n{'━' * 28}\n```\n"
            f"💶  **Euro (€)**  →  💵  **US Dollar ($)**\n\n"
            f"> **€ {eur:,.4f}**  =  **$ {usd:,.4f}**\n"
            f"{expr_note}\n"
            f"```\n{'━' * 28}\n```\n"
            f"📊  Live Rate: `1 EUR = {rate:.6f} USD`"
        ),
        color=0x27AE60,
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    e.set_author(name="Blood Oath Bot", icon_url=_bot_icon())
    e.set_footer(text="💱 Live rate via Open Exchange Rates  ·  Refreshed on each command", icon_url=_bot_icon())
    await lm.edit(embed=e)


# ── /help ──────────────────────────────────────────────────────────────────

@app_commands.command(name="help", description="Show all available slash commands")
@_IA
@_IC
async def slash_help(i: discord.Interaction):
    e = discord.Embed(
        title="📖  Bot Command Reference",
        description=(
            "All commands work in **servers**, **bot DMs**, and **user-to-user DMs**.\n"
            "Commands are split into categories below.\n\n"
            f"```\n{'━' * 36}\n```"
        ),
        color=0x5865F2,
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    e.add_field(
        name="🪙  Crypto Address Setup",
        value=(
            "> `/setltc <address>` — Save your LTC wallet\n"
            "> `/setsol <address>` — Save your SOL wallet\n"
            "> `/setusdt <address> <network>` — Save USDT *(ERC20 / TRC20 / POL)*\n"
            "> `/setupi <upi_id>` — Save your UPI ID"
        ),
        inline=False,
    )
    e.add_field(
        name="🗑️  Address Removal",
        value=(
            "> `/removeltc`  ·  `/removesol`  ·  `/removeusdt`  ·  `/removeupi`"
        ),
        inline=False,
    )
    e.add_field(
        name="💼  Wallet Balances",
        value=(
            "> `/mybal <currency>` — Live balance of your saved wallet\n"
            "> *For USDT, pick the network in the options drop-down*"
        ),
        inline=False,
    )
    e.add_field(
        name="📜  Transactions",
        value=(
            "> `/txh <currency>` — Last 7 on-chain transactions\n"
            "> `/txid <hash> <currency>` — Look up any TX by hash / signature\n"
            "> `/verify <coin> [address]` — Watch & confirm incoming LTC / SOL payment"
        ),
        inline=False,
    )
    e.add_field(
        name="💰  Payments",
        value=(
            "> `/pay` — Show your payment address *(LTC · SOL · USDT · UPI)*\n"
            "> `/payqr <currency>` — Generate a payment QR code sent straight to your DMs"
        ),
        inline=False,
    )
    e.add_field(
        name="🛠️  Utilities",
        value=(
            "> `/say <message>` — Bot posts a message in chat\n"
            "> `/afkset <reason>` — Go AFK with a reason\n"
            "> `/afkremove` — Remove AFK status manually\n"
            "> `/calc <expression>` — Smart calculator  *(e.g. `100 * 2 + 50 / 5`)*\n"
            "> `/convert <amount>` — Convert EUR → USD at live rate\n"
            "> `/help` — This help panel"
        ),
        inline=False,
    )
    icon_url = i.client.user.display_avatar.url if i.client.user else None
    e.set_author(name="Blood Oath Bot", icon_url=icon_url)
    e.set_footer(text="User-installable  ·  Add to your account via bot profile → Add App", icon_url=icon_url)
    await i.response.send_message(embed=e)


@app_commands.command(name="synccmds", description="Force re-sync slash commands — use this after the bot updates to see new commands")
@_IA
@_IC
async def slash_synccmds(i: discord.Interaction):
    """
    Re-syncs the slash command tree globally and (if in a guild) for that guild.
    Works in servers AND in all DM types so you can always force a refresh.
    In guilds: requires Administrator.  In DMs: open to anyone.
    """
    # Permission check — only enforce in guilds; anyone may trigger from a DM
    if i.guild:
        member = i.guild.get_member(i.user.id) or i.user
        has_perm = getattr(member, "guild_permissions", None)
        if has_perm is None or not has_perm.administrator:
            await i.response.send_message(
                embed=discord.Embed(
                    description="❌  Administrator permission required in servers.",
                    color=C["danger"],
                ),
                ephemeral=True,
            )
            return

    await i.response.defer(ephemeral=True)
    results = []

    # Global sync — makes commands visible in DMs and propagates to all guilds
    try:
        global_synced = await i.client.tree.sync()
        names = ", ".join(f"`/{c.name}`" for c in global_synced[:10])
        if len(global_synced) > 10:
            names += f" … (+{len(global_synced) - 10} more)"
        results.append(
            f"🌐 **Global sync:** {len(global_synced)} command(s)\n"
            f"　{names}"
        )
    except Exception as exc:
        results.append(f"⚠️  Global sync failed: `{exc}`")

    # Per-guild sync — makes commands available INSTANTLY in this server
    if i.guild:
        try:
            guild_synced = await i.client.tree.sync(guild=i.guild)
            results.append(
                f"🏠 **Guild sync:** {len(guild_synced)} command(s) — "
                f"visible in this server **right now**"
            )
        except Exception as exc:
            results.append(f"⚠️  Guild sync failed: `{exc}`")

    e = discord.Embed(
        title="🔄  Commands Re-synced",
        description=(
            "\n\n".join(results) + "\n\n"
            "**Still not seeing new commands?**\n"
            "Close and fully reopen Discord (or press `Ctrl+R` on desktop). "
            "User-app / DM commands can take up to **1 hour** to propagate "
            "on Discord's side — this is a Discord limitation, not a bot issue."
        ),
        color=C["success"],
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    await i.followup.send(embed=e, ephemeral=True)


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  /imgsv  — save an image  ·  /img  — post it  ·  /imgdel  — delete it
#
#  Works in:  guild channels  |  bot DMs  |  user-to-user DMs  (user app)
#
#  Root fix for DMs: in DM / private-channel contexts the bot has no write
#  access to the channel itself — the only valid reply surface is the
#  interaction response.  We detect the context and branch accordingly:
#    • guild channel  → post to target channel, confirm ephemerally
#    • any DM         → post directly as the interaction response (public)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

# Storage key inside data.json: data["saved_images"][name] = {...}

def _load_saved_images() -> dict:
    d = load_data()
    return d.get("saved_images", {})

def _save_saved_images(images: dict) -> None:
    d = load_data()
    d["saved_images"] = images
    save_data(d)

async def _image_name_autocomplete(i: discord.Interaction,
    current: str,) -> list[discord.app_commands.Choice[str]]:
    """Autocomplete helper — returns matching saved image names."""
    saved = _load_saved_images()
    current_lower = current.lower()
    matches = [k for k in saved if current_lower in k.lower()][:25]
    return [discord.app_commands.Choice(name=k, value=k) for k in matches]

def _is_dm_context(i: discord.Interaction) -> bool:
    """True when the interaction is in any DM or private-channel context."""
    if i.guild is not None:
        return False
    ch = i.channel
    if ch is None:
        # channel is None in user-to-user DMs for user-installable apps
        return True
    return isinstance(ch, (discord.DMChannel, discord.GroupChannel))

def _channel_display(ch) -> str:
    """Safe channel label — works for guild channels, DMs, and partial channels."""
    if ch is None:
        return "this conversation"
    if isinstance(ch, discord.DMChannel):
        return "this DM"
    if isinstance(ch, discord.GroupChannel):
        return "this Group DM"
    try:
        return ch.mention
    except AttributeError:
        return f"channel `{getattr(ch, 'name', getattr(ch, 'id', '?'))}`"


# ── /imgsv ────────────────────────────────────────────────────────────────


async def setup(bot: commands.Bot):
    await bot.add_cog(Utility(bot))
    register_module_commands(bot, globals())
  