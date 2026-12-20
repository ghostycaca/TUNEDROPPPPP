"""/status: a quick health check you can run from Discord."""
import os
import time

import discord
from discord import app_commands
from discord.ext import commands

import backups
import config
import embeds


VOLUME_WARNING = (
    "You're on Railway but the database isn't on a volume, so it's wiped on every redeploy. "
    "Add a volume to the service with mount path `/data` and remove any `DB_PATH` variable."
)


def ago(ts: float | None) -> str:
    if not ts:
        return "never"
    s = int(time.time() - ts)
    if s < 120:
        return f"{s}s ago"
    if s < 7200:
        return f"{s // 60} min ago"
    if s < 172800:
        return f"{s // 3600} h ago"
    return f"{s // 86400} days ago"


class Health(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="status", description="Is the bot healthy? Uptime, view checks, backups, PayPal")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def status(self, interaction: discord.Interaction):
        b = self.bot
        up = int(time.time() - b.started_at)
        e = discord.Embed(title="🩺 Bot status", color=embeds.GREEN)
        e.add_field(name="Online for", value=f"{up // 86400}d {up % 86400 // 3600}h {up % 3600 // 60}m")
        e.add_field(name="Discord ping", value=f"{b.latency * 1000:.0f} ms")
        active = await b.db.list_campaigns(interaction.guild_id, active_only=True)
        e.add_field(name="Active campaigns", value=str(len(active)))

        if b.last_track:
            t, checked, failed = b.last_track
            ok = failed == 0 or checked >= failed
            e.add_field(name="Last view check", value=f"{'✅' if ok else '⚠️'} {ago(t)}: {checked} read, {failed} failed")
        else:
            e.add_field(name="Last view check", value="not yet since start-up")
        age = backups.newest_backup_age()
        e.add_field(name="Last backup", value=ago(time.time() - age) if age is not None else "none yet, run `/backup`")
        size = os.path.getsize(config.DB_PATH) if os.path.exists(config.DB_PATH) else 0
        e.add_field(name="Database", value=f"{size / 1024:.0f} KB at `{config.DB_PATH}`")
        pay = "off (paying by hand)" if not b.paypal else ("🧪 sandbox" if config.PAYPAL_MODE != "live" else "🔴 live")
        e.add_field(name="PayPal payouts", value=pay)
        e.add_field(name="TikTok linking", value="required" if config.REQUIRE_TIKTOK_LINK else "off")
        e.add_field(name="View checks every", value=f"{config.CHECK_INTERVAL_MINUTES} min")
        if config.ON_RAILWAY and not (config.RAILWAY_VOLUME and config.DB_PATH.startswith(config.RAILWAY_VOLUME)):
            e.color = embeds.RED
            e.add_field(name="⚠️ Warning", inline=False, value=VOLUME_WARNING)
        await interaction.response.send_message(embed=e, ephemeral=True)
