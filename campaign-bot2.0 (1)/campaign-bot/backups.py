"""Daily database backups: a compressed copy on disk (newest BACKUP_KEEP kept) and one
uploaded to the staff-only backups channel, so a lost server never means lost records."""
import asyncio
import datetime as dt
import gzip
import logging
import os
import shutil
import sqlite3
import time

import discord
from discord import app_commands
from discord.ext import commands, tasks

import alerts
import config

log = logging.getLogger("backups")
UPLOAD_LIMIT = 9 * 1024 * 1024  # stay under Discord's upload limit for bots


def make_backup() -> str:
    """Copy the live database safely (even while the bot writes to it) and gzip it. Returns the file path."""
    os.makedirs(config.BACKUP_DIR, exist_ok=True)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d_%H%M")
    raw = os.path.join(config.BACKUP_DIR, f"campaigns-{stamp}.db")
    src, dst = sqlite3.connect(config.DB_PATH), sqlite3.connect(raw)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    gz = raw + ".gz"
    with open(raw, "rb") as fin, gzip.open(gz, "wb") as fout:
        shutil.copyfileobj(fin, fout)
    os.remove(raw)
    prune()
    return gz


def prune():
    files = sorted(f for f in os.listdir(config.BACKUP_DIR) if f.startswith("campaigns-") and f.endswith(".db.gz"))
    for old in files[:-config.BACKUP_KEEP]:
        os.remove(os.path.join(config.BACKUP_DIR, old))


def newest_backup_age() -> float | None:
    if not os.path.isdir(config.BACKUP_DIR):
        return None
    files = [os.path.join(config.BACKUP_DIR, f) for f in os.listdir(config.BACKUP_DIR) if f.endswith(".db.gz")]
    return time.time() - max(map(os.path.getmtime, files)) if files else None


async def run_backup(bot) -> tuple[bool, str]:
    try:
        path = await asyncio.to_thread(make_backup)
    except Exception as e:
        log.exception("Backup failed")
        bot.last_backup = (time.time(), False, str(e))
        await alerts.alert(bot, "backup", f"⚠️ Database backup failed: `{e}`")
        return False, f"Backup failed: {e}"

    size = os.path.getsize(path)
    uploaded = 0
    rows = await bot.db.all("SELECT * FROM settings WHERE backup_channel_id IS NOT NULL")
    for s in rows:
        ch = bot.get_channel(s["backup_channel_id"])
        if ch is None or size > UPLOAD_LIMIT:
            continue
        try:
            await ch.send(
                f"🗄️ Backup {os.path.basename(path)} ({size / 1024:.0f} KB). "
                "Contains creators' PayPal emails, so keep this channel staff-only.",
                file=discord.File(path),
            )
            uploaded += 1
        except discord.HTTPException as e:
            log.warning("Couldn't upload backup to %s: %s", ch, e)
    bot.last_backup = (time.time(), True, os.path.basename(path))
    where = "saved" + (" and posted to the backups channel" if uploaded else "")
    return True, f"✅ Backup `{os.path.basename(path)}` ({size / 1024:.0f} KB) {where}."


class Backups(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.loop.change_interval(hours=config.BACKUP_EVERY_HOURS)
        self.loop.start()

    def cog_unload(self):
        self.loop.cancel()

    @tasks.loop(hours=24)
    async def loop(self):
        try:
            age = newest_backup_age()
            # Right after a restart, only back up if the last backup is getting old.
            if self.loop.current_loop == 0 and age is not None and age < config.BACKUP_EVERY_HOURS * 3600 * 0.9:
                return
            await run_backup(self.bot)
        except Exception as e:  # never let an error stop the daily loop for good
            log.exception("Backup round failed")
            await alerts.alert(self.bot, "backup", f"⚠️ Database backup failed: `{e}`")

    @loop.before_loop
    async def before(self):
        await self.bot.wait_until_ready()

    @app_commands.command(name="backup", description="Back up the database right now")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def backup_now(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        ok, msg = await run_backup(self.bot)
        await interaction.followup.send(msg, ephemeral=True)
