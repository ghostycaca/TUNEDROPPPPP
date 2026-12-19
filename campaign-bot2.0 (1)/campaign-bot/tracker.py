import logging
import time

from discord.ext import commands, tasks

import alerts
import config
import ui

log = logging.getLogger("tracker")


class Tracker(commands.Cog):
    """Every CHECK_INTERVAL_MINUTES: re-check views, pay out, and close finished campaigns."""

    def __init__(self, bot):
        self.bot = bot
        self.check_views.change_interval(minutes=config.CHECK_INTERVAL_MINUTES)
        self.check_views.start()

    def cog_unload(self):
        self.check_views.cancel()

    @tasks.loop(minutes=60)
    async def check_views(self):
        # An error that escapes a tasks.loop stops it for good, so nothing is allowed to escape.
        try:
            await self._check_views()
        except Exception as e:
            log.exception("View check round failed")
            await alerts.alert(self.bot, "error", f"⚠️ A view-check round failed: `{e}`. I'll try again next round.")

    async def _check_views(self):
        total_ok = total_failed = 0
        for c in await self.bot.db.active_campaigns():
            try:
                if ui.past_end_date(c):
                    await ui.end_campaign(self.bot, c["id"], "end date reached")
                    continue
                checked, failed = await ui.track_campaign(self.bot, c["id"])
                total_ok += checked
                total_failed += failed
                log.info("Campaign #%s: checked %s, failed %s", c["id"], checked, failed)
            except Exception as e:
                log.exception("Tracking failed for campaign #%s", c["id"])
                await alerts.alert(self.bot, "error", f"⚠️ View tracking crashed for campaign #{c['id']}: `{e}`")
        self.bot.last_track = (time.time(), total_ok, total_failed)
        if total_failed >= 3 and total_failed > total_ok:
            await alerts.alert(
                self.bot, "tiktok",
                f"⚠️ TikTok view checks are failing: {total_failed} of {total_ok + total_failed} videos couldn't be read. "
                "The free view checker may be down or blocked. Earnings pause for those videos until it recovers; "
                "use `/submission setviews` if it lasts.",
            )

    @check_views.before_loop
    async def before(self):
        await self.bot.wait_until_ready()
