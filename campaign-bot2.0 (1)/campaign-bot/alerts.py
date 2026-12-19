"""DMs you when something needs attention: a restart, failing TikTok checks, a failed
backup or a command that crashed. Each kind of alert is sent at most once per cooldown,
so a recurring problem doesn't flood your DMs."""
import logging
import time

import discord

import config

log = logging.getLogger("alerts")

COOLDOWN = {"restart": 0, "tiktok": 6 * 3600, "backup": 3600, "error": 600}
_last_sent: dict[str, float] = {}


async def _owner(bot) -> discord.abc.User | None:
    try:
        if config.ALERT_USER_ID:
            return await bot.fetch_user(config.ALERT_USER_ID)
        app = await bot.application_info()
        return app.team.owner if app.team and app.team.owner else app.owner
    except discord.HTTPException:
        return None


async def alert(bot, kind: str, text: str):
    now = time.time()
    if now - _last_sent.get(kind, 0) < COOLDOWN.get(kind, 600):
        return
    _last_sent[kind] = now
    log.warning("ALERT %s: %s", kind, text)
    user = await _owner(bot)
    if not user:
        return
    try:
        await user.send(f"**{config.BRAND_NAME} bot:** {text}"[:2000])
    except discord.HTTPException:
        log.info("Couldn't DM the alert (DMs closed?)")
