from __future__ import annotations

import io
import datetime

import discord

from services.embed_service import embed_service
from services.logging_service import footer, send_log, try_dm


async def build_transcript(channel: discord.TextChannel, opener) -> bytes:
    msgs = [m async for m in channel.history(limit=None, oldest_first=True)]
    now_s = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    rows = ""
    for m in msgs:
        av = m.author.display_avatar.url if m.author.display_avatar else ""
        txt = discord.utils.escape_mentions(m.content or "")
        att = " ".join(f'<a href="{a.url}">[{a.filename}]</a>' for a in m.attachments)
        rows += (
            f'<div class="msg">'
            f'<img class="av" src="{av}" onerror="this.style.display=\'none\'">'
            f'<div class="body">'
            f'<span class="name">{discord.utils.escape_mentions(m.author.display_name)}</span>'
            f'<span class="ts">{m.created_at.strftime("%H:%M")}</span>'
            f'<div class="text">{txt} {att}</div>'
            f'</div></div>\n'
        )
    html = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="UTF-8"><title>Transcript — #{channel.name}</title>
<style>
*{{box-sizing:border-box;margin:0;padding:0}}
body{{background:#1e1f22;color:#dbdee1;font-family:'Segoe UI',sans-serif;padding:28px}}
h1{{color:#fff;font-size:22px;margin-bottom:6px}}
.meta{{color:#949ba4;font-size:13px;border-bottom:1px solid #3b3d44;padding-bottom:14px;margin-bottom:22px}}
.msg{{display:flex;gap:14px;padding:5px 8px;border-radius:6px}}
.msg:hover{{background:#2b2d31}}
.av{{width:40px;height:40px;border-radius:50%;object-fit:cover;flex-shrink:0;margin-top:3px}}
.body{{flex:1}}.name{{font-weight:700;color:#fff;font-size:14px;margin-right:8px}}
.ts{{color:#949ba4;font-size:11px}}
.text{{color:#dbdee1;font-size:14px;margin-top:3px;line-height:1.6;word-break:break-word}}
a{{color:#00a8fc}}
</style></head><body>
<h1>📋 Ticket Transcript — #{channel.name}</h1>
<div class="meta">Opened by <strong>{opener}</strong> &nbsp;·&nbsp; {now_s} &nbsp;·&nbsp; {len(msgs)} messages</div>
{rows}</body></html>"""
    return html.encode("utf-8")


async def close_ticket(channel: discord.TextChannel, closed_by, guild: discord.Guild, data: dict, transcript_channel_id: int) -> None:
    info = data.get("tickets", {}).get(str(channel.id))
    if not info:
        await channel.delete(reason="Ticket closed")
        return

    opener = guild.get_member(info.get("opener_id", 0))
    html = await build_transcript(channel, opener or closed_by)

    tr_ch = guild.get_channel(transcript_channel_id)
    if tr_ch:
        embed = embed_service.ticket_log("📋  Ticket Transcript", channel_name=f"#{channel.name}", closed_by=str(closed_by), opener_name=info.get("opener_name", "?"), ticket_type=info.get("type", "—"))
        await tr_ch.send(embed=embed, file=discord.File(io.BytesIO(html), f"transcript-{channel.name}.html"))

    if opener:
        dm = embed_service.info("📋  Your Ticket Has Been Closed", description=f"Your ticket **#{channel.name}** was closed by **{closed_by}**.\nA full transcript is attached below for your records.")
        dm.set_footer(text=footer())
        await try_dm(opener, embed=dm, file=discord.File(io.BytesIO(html), f"transcript-{channel.name}.html"))

    log_embed = embed_service.ticket_log("🔒  Ticket Closed", channel_name=channel.name, closed_by=str(closed_by), opener_name=info.get("opener_name", "?"), ticket_type=info.get("type", "—"))
    await send_log(guild, log_embed)

    data["tickets"].pop(str(channel.id), None)
    await channel.delete(reason=f"Ticket closed by {closed_by}")
    return data
