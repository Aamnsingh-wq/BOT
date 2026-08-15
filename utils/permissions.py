from __future__ import annotations

from discord.ext import commands


def has_manage_messages(member) -> bool:
    if member is None:
        return False
    perms = getattr(member, "guild_permissions", None)
    return bool(perms and perms.manage_messages)


def is_admin(member) -> bool:
    if member is None:
        return False
    perms = getattr(member, "guild_permissions", None)
    return bool(perms and perms.administrator)


def admin_or_staff_check():
    async def predicate(ctx):
        if is_admin(ctx.author) or has_manage_messages(ctx.author):
            return True
        raise commands.MissingPermissions(["administrator", "manage_messages"])

    return commands.check(predicate)
