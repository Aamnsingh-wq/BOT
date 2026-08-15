from __future__ import annotations

import datetime
from typing import Any

import discord


class EmbedService:
    @staticmethod
    def success(title: str, description: str = "", **kwargs) -> discord.Embed:
        embed = discord.Embed(title=title, description=description, color=discord.Color.green(), **kwargs)
        return embed

    @staticmethod
    def info(title: str, description: str = "", **kwargs) -> discord.Embed:
        embed = discord.Embed(title=title, description=description, color=discord.Color.blurple(), **kwargs)
        return embed

    @staticmethod
    def warning(title: str, description: str = "", **kwargs) -> discord.Embed:
        embed = discord.Embed(title=title, description=description, color=discord.Color.gold(), **kwargs)
        return embed

    @staticmethod
    def error(title: str, description: str = "", **kwargs) -> discord.Embed:
        embed = discord.Embed(title=title, description=description, color=discord.Color.red(), **kwargs)
        return embed

    @staticmethod
    def ticket_log(title: str, *, channel_name: str = "", closed_by: str = "", opener_name: str = "", ticket_type: str = "") -> discord.Embed:
        embed = discord.Embed(title=title, color=discord.Color.orange(), timestamp=datetime.datetime.now(datetime.timezone.utc))
        if channel_name:
            embed.add_field(name="Channel", value=channel_name, inline=True)
        if closed_by:
            embed.add_field(name="Closed By", value=closed_by, inline=True)
        if opener_name:
            embed.add_field(name="Opened By", value=opener_name, inline=True)
        if ticket_type:
            embed.add_field(name="Type", value=ticket_type.title(), inline=True)
        return embed

    @staticmethod
    def footer(embed: discord.Embed, extra: str = "") -> discord.Embed:
        embed.set_footer(text=f"{extra} · {datetime.datetime.now(datetime.timezone.utc).strftime('%d %b %Y · %H:%M UTC')}" if extra else datetime.datetime.now(datetime.timezone.utc).strftime('%d %b %Y · %H:%M UTC'))
        return embed


embed_service = EmbedService()
