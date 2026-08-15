from __future__ import annotations

from typing import Any

import discord


class GuildService:
    @staticmethod
    async def cache_invites(guild: discord.Guild):
        invites = await guild.invites()
        return {invite.code: invite.uses for invite in invites}

    @staticmethod
    async def update_invite_cache(cache: dict[int, dict[str, int]], guild: discord.Guild):
        cache[guild.id] = await GuildService.cache_invites(guild)
        return cache

    @staticmethod
    def find_member(guild: discord.Guild, user_id: int | None):
        if not guild or user_id is None:
            return None
        return guild.get_member(user_id)


guild_service = GuildService()
