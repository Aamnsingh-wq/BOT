from __future__ import annotations

import os

from discord.ext import commands

from utils.constants import STAFF_ROLE_ID


def is_staff(member) -> bool:
    if member is None:
        return False
    if getattr(member, "guild_permissions", None) and member.guild_permissions.administrator:
        return True
    role_id = STAFF_ROLE_ID
    return any(getattr(role, "id", None) == role_id for role in getattr(member, "roles", []))


def staff_check():
    async def predicate(ctx):
        if is_staff(ctx.author):
            return True
        raise commands.MissingPermissions(["staff"])

    return commands.check(predicate)
