import logging
import time

import aiohttp
import discord
from discord.ext import commands

import config
from slash_commands import AdminCommands, CreatorCommands
import alerts
from backups import Backups
from db import Database
from health import Health
from paypal import PayPalClient
from tiktok import TikTokClient
from tracker import Tracker
from server_setup import ServerSetup
from verify import DYNAMIC_ITEMS as VERIFY_ITEMS
from ui import DYNAMIC_ITEMS

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("bot")


class CampaignBot(commands.Bot):
    def __init__(self):
        # Only default intents: no privileged intents need switching on in the portal.
        super().__init__(command_prefix=commands.when_mentioned, intents=discord.Intents.default())
        self.db = Database(config.DB_PATH)
        self.http_session: aiohttp.ClientSession | None = None
        self.tiktok: TikTokClient | None = None
        self.paypal: PayPalClient | None = None
        self.started_at = time.time()
        self.last_track = None   # (time, videos read, videos failed)
        self.last_backup = None  # (time, ok, file or error)
        self._announced = False

    async def setup_hook(self):
        await self.db.connect()
        self.http_session = aiohttp.ClientSession()
        self.tiktok = TikTokClient(self.http_session)
        if config.PAYPAL_CLIENT_ID and config.PAYPAL_CLIENT_SECRET:
            self.paypal = PayPalClient(
                self.http_session, config.PAYPAL_CLIENT_ID, config.PAYPAL_CLIENT_SECRET, config.PAYPAL_MODE
            )
            log.info("PayPal payouts enabled (%s mode)", config.PAYPAL_MODE)

        self.add_dynamic_items(*DYNAMIC_ITEMS, *VERIFY_ITEMS)  # keeps old buttons working after restarts
        await self.add_cog(AdminCommands(self))
        await self.add_cog(CreatorCommands(self))
        await self.add_cog(Tracker(self))
        await self.add_cog(ServerSetup(self))
        await self.add_cog(Backups(self))
        await self.add_cog(Health(self))
        self.tree.on_error = self.on_app_command_error

        if config.GUILD_ID:
            guild = discord.Object(id=config.GUILD_ID)
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
        else:
            synced = await self.tree.sync()
        log.info("Synced %d slash commands", len(synced))
        log.info("Database: %s", config.DB_PATH)

    async def on_ready(self):
        log.info("Logged in as %s (%s)", self.user, self.user.id)
        if not self._announced:  # on_ready can fire again after a reconnect; only DM once per start
            self._announced = True
            await alerts.alert(self, "restart", "🟢 Started. If you didn't restart me, I crashed and came back on my own.")
            if config.ON_RAILWAY and not (config.RAILWAY_VOLUME and config.DB_PATH.startswith(config.RAILWAY_VOLUME)):
                from health import VOLUME_WARNING
                await alerts.alert(self, "backup", "🔴 " + VOLUME_WARNING)

    async def on_app_command_error(self, interaction: discord.Interaction, error: Exception):
        original = getattr(error, "original", error)
        if isinstance(error, discord.app_commands.CheckFailure):
            msg = "You don't have permission to use this."
        else:
            log.exception("Command /%s failed", interaction.command.qualified_name if interaction.command else "?",
                          exc_info=original)
            msg = "Something went wrong. The owner has been notified."
            name = interaction.command.qualified_name if interaction.command else "?"
            await alerts.alert(self, "error", f"⚠️ `/{name}` crashed: `{type(original).__name__}: {original}`")
        try:
            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)
        except discord.HTTPException:
            pass

    async def close(self):
        if self.http_session:
            await self.http_session.close()
        await self.db.close()
        await super().close()


if __name__ == "__main__":
    if not config.DISCORD_TOKEN:
        raise SystemExit("Put your bot token in .env as DISCORD_TOKEN=... (see README.md)")
    CampaignBot().run(config.DISCORD_TOKEN, log_handler=None)
