from __future__ import annotations

import datetime

import discord

from utils.constants import LOG_CH_ID


async def send_log(guild: discord.Guild, embed: discord.Embed) -> None:
    ch = guild.get_channel(LOG_CH_ID)
    if ch:
        try:
            await ch.send(embed=embed)
        except discord.Forbidden:
            pass


async def try_dm(member: discord.Member, **kwargs) -> bool:
    try:
        await member.send(**kwargs)
        return True
    except discord.Forbidden:
        return False


def footer(extra: str = "") -> str:
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%d %b %Y · %H:%M UTC")
    return f"{extra}  ·  {stamp}" if extra else stamp
