"""Buttons, pop-up forms and the actions behind them.

Buttons are "dynamic items": the campaign/submission ID lives in the button's
custom_id, so every button keeps working after the bot restarts.
"""
import asyncio
import datetime as dt
import logging

import discord

import config
import embeds
import fraud
from tiktok import is_tiktok_url, video_id_from_url

log = logging.getLogger("ui")


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
async def is_admin(interaction: discord.Interaction) -> bool:
    member = interaction.user
    if not isinstance(member, discord.Member):
        return False
    if member.guild_permissions.manage_guild:
        return True
    s = await interaction.client.db.get_settings(interaction.guild_id)
    return bool(s and s["admin_role_id"] and member.get_role(s["admin_role_id"]))


def past_end_date(c: dict) -> bool:
    end = dt.date.fromisoformat(c["end_date"])
    return dt.datetime.now(dt.timezone.utc).date() > end


async def get_channel(bot, channel_id):
    if not channel_id:
        return None
    ch = bot.get_channel(channel_id)
    if ch is None:
        try:
            ch = await bot.fetch_channel(channel_id)
        except discord.HTTPException:
            return None
    return ch


def campaign_view(cid: int, ended: bool = False) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    join, leave = JoinButton(cid), LeaveButton(cid)
    join.item.disabled = ended
    leave.item.disabled = ended
    view.add_item(join)
    view.add_item(leave)
    view.add_item(StatusButton(cid))
    return view


def submit_view(cid: int) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(SubmitButton(cid))
    return view


def review_view(sid: int) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(ApproveButton(sid))
    view.add_item(RejectButton(sid))
    return view


async def notify_user(bot, campaign_id: int, user_id: int, content: str):
    """Message the creator in their private campaign thread, or DM them if that fails."""
    p = await bot.db.get_participant(campaign_id, user_id)
    # Mentioning someone in a private thread adds them back, so people who left get a DM instead.
    if p and p["thread_id"] and not p["left_campaign"]:
        thread = await get_channel(bot, p["thread_id"])
        if thread:
            try:
                await thread.send(
                    f"<@{user_id}> {content}", allowed_mentions=discord.AllowedMentions(users=True)
                )
                return
            except discord.HTTPException:
                pass
    try:
        user = await bot.fetch_user(user_id)
        await user.send(content)
    except discord.HTTPException:
        log.info("Could not notify user %s", user_id)


async def refresh_campaign_message(bot, cid: int):
    c = await bot.db.get_campaign(cid)
    ch = await get_channel(bot, c["channel_id"])
    if not ch or not c["message_id"]:
        return
    joined = await bot.db.participant_count(cid)
    ended = c["status"] != "active"
    try:
        await ch.get_partial_message(c["message_id"]).edit(
            embed=embeds.campaign_embed(c, joined), view=campaign_view(cid, ended)
        )
    except discord.HTTPException as e:
        log.warning("Could not edit campaign message %s: %s", cid, e)


async def end_campaign(bot, cid: int, reason: str):
    c = await bot.db.get_campaign(cid)
    if not c or c["status"] != "active":
        return
    await bot.db.set_campaign_status(cid, "ended")
    await refresh_campaign_message(bot, cid)
    s = await bot.db.get_settings(c["guild_id"])
    review = await get_channel(bot, s["review_channel_id"]) if s else None
    if review:
        await review.send(
            f"🔒 Campaign **#{cid} {c['title']}** ended ({reason}). "
            f"Spent {embeds.money(c['spent'])} of {embeds.money(c['pot'])}. Use `/payouts owed` to see who to pay."
        )


async def track_campaign(bot, cid: int) -> tuple[int, int]:
    """Re-check views on every approved video. Returns (checked, failed)."""
    checked = failed = 0
    for sub in await bot.db.approved_submissions(cid):
        c = await bot.db.get_campaign(cid)
        if c["status"] != "active" or c["spent"] >= c["pot"]:
            break
        info = await bot.tiktok.fetch(sub["url"])
        if info:
            reason = fraud.check(info, sub)
            if reason and not sub["flagged"]:
                await bot.db.set_flag(sub["id"], reason)
                await alert_flag(bot, sub, c, reason, info)
            await bot.db.apply_views(sub["id"], info.views, info.likes, info.comments, info.shares)
            checked += 1
        else:
            failed += 1
        await asyncio.sleep(config.REQUEST_DELAY_SECONDS)

    c = await bot.db.get_campaign(cid)
    if c["status"] == "active" and c["spent"] >= c["pot"] - 0.005:
        await end_campaign(bot, cid, "pot emptied")
    else:
        await refresh_campaign_message(bot, cid)
    return checked, failed


async def alert_flag(bot, sub: dict, c: dict, reason: str, info=None):
    """Tell staff a video looks suspicious, with buttons to clear or revoke it."""
    s = await bot.db.get_settings(c["guild_id"])
    review = await get_channel(bot, s["review_channel_id"]) if s else None
    if not review:
        return
    e = discord.Embed(title=f"🚩 Suspicious views on submission #{sub['id']}", color=embeds.RED, url=sub["url"])
    e.add_field(name="Campaign", value=f"#{c['id']} {c['title']}", inline=False)
    e.add_field(name="Creator", value=f"<@{sub['user_id']}>")
    e.add_field(name="Link", value=f"[Open video]({sub['url']})")
    if info:
        e.add_field(name="Stats", value=f"{embeds.num(info.views)} views\n{fraud.engagement_line(info)}", inline=False)
    e.add_field(name="Why", value=reason, inline=False)
    e.set_footer(text=embeds.footer("Earnings are on hold until you decide"))
    view = discord.ui.View(timeout=None)
    view.add_item(ClearFlagButton(sub["id"]))
    view.add_item(RevokeButton(sub["id"]))
    ping = f"<@&{s['admin_role_id']}>" if s["admin_role_id"] else None
    await review.send(content=ping, embed=e, view=view, allowed_mentions=discord.AllowedMentions(roles=True))


class ClearFlagButton(discord.ui.DynamicItem[discord.ui.Button], template=r"flag:ok:(?P<sid>\d+)"):
    def __init__(self, sid: int):
        super().__init__(
            discord.ui.Button(label="Looks fine — clear flag", emoji="✅", style=discord.ButtonStyle.green,
                              custom_id=f"flag:ok:{sid}")
        )
        self.sid = sid

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["sid"]))

    async def callback(self, interaction: discord.Interaction):
        if not await is_admin(interaction):
            return await interaction.response.send_message("Only campaign admins can do this.", ephemeral=True)
        bot = interaction.client
        sub = await bot.db.get_submission(self.sid)
        if not sub or not sub["flagged"]:
            return await interaction.response.send_message("This video isn't flagged any more.", ephemeral=True)
        await bot.db.clear_flag(self.sid)
        await interaction.response.defer()
        await _close_review_message(interaction.message, embeds.GREEN,
                                    f"✅ Cleared by {interaction.user.mention} — earnings catch up on the next check")


class RevokeButton(discord.ui.DynamicItem[discord.ui.Button], template=r"flag:no:(?P<sid>\d+)"):
    def __init__(self, sid: int):
        super().__init__(
            discord.ui.Button(label="Fake views — revoke", emoji="⛔", style=discord.ButtonStyle.red,
                              custom_id=f"flag:no:{sid}")
        )
        self.sid = sid

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["sid"]))

    async def callback(self, interaction: discord.Interaction):
        if not await is_admin(interaction):
            return await interaction.response.send_message("Only campaign admins can do this.", ephemeral=True)
        sub = await interaction.client.db.get_submission(self.sid)
        if not sub or sub["status"] != "approved":
            return await interaction.response.send_message("This video was already handled.", ephemeral=True)
        await interaction.response.send_modal(RevokeModal(self.sid, interaction.message))


class RevokeModal(discord.ui.Modal, title="Revoke submission"):
    reason = discord.ui.TextInput(
        label="Reason (the creator sees this)",
        style=discord.TextStyle.paragraph,
        default="Views look bought or botted, which is against the rules.",
        max_length=500,
    )

    def __init__(self, sid: int, message: discord.Message | None = None):
        super().__init__()
        self.sid = sid
        self.message = message

    async def on_submit(self, interaction: discord.Interaction):
        bot = interaction.client
        reason = self.reason.value.strip()
        refund = await bot.db.revoke_submission(self.sid, interaction.user.id, reason)
        if refund < 0:
            return await interaction.response.send_message(
                "This video was already paid out, so it can't be revoked here.", ephemeral=True
            )
        await interaction.response.defer()
        sub = await bot.db.get_submission(self.sid)
        if self.message:
            await _close_review_message(
                self.message, embeds.RED,
                f"⛔ Revoked by {interaction.user.mention}: {reason} ({embeds.money(refund)} back in the pot)",
            )
        c = await bot.db.get_campaign(sub["campaign_id"])
        await notify_user(
            bot, sub["campaign_id"], sub["user_id"],
            f"⛔ Your submission **#{self.sid}** for **{c['title']}** was removed.\n**Reason:** {reason}",
        )
        await refresh_campaign_message(bot, c["id"])


# --------------------------------------------------------------------------
# Campaign buttons: Join / Leave / Status
# --------------------------------------------------------------------------
class JoinButton(discord.ui.DynamicItem[discord.ui.Button], template=r"camp:join:(?P<cid>\d+)"):
    def __init__(self, cid: int):
        super().__init__(
            discord.ui.Button(
                label="Join", emoji="🚀", style=discord.ButtonStyle.blurple, custom_id=f"camp:join:{cid}"
            )
        )
        self.cid = cid

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["cid"]))

    async def callback(self, interaction: discord.Interaction):
        bot = interaction.client
        c = await bot.db.get_campaign(self.cid)
        if not c or c["status"] != "active" or past_end_date(c):
            return await interaction.response.send_message("This campaign isn't open any more.", ephemeral=True)

        if config.REQUIRE_TIKTOK_LINK and not await bot.db.user_tiktoks(interaction.user.id, verified_only=True):
            return await interaction.response.send_message(
                "✅ Verify your TikTok first: press **Verify** in the welcome channel (or use `/tiktok link`). "
                "Then come back and join.",
                ephemeral=True,
            )

        p = await bot.db.get_participant(self.cid, interaction.user.id)
        if p and not p["left_campaign"] and p["thread_id"]:
            thread = await get_channel(bot, p["thread_id"])
            if thread:
                try:
                    await thread.add_user(interaction.user)
                except discord.HTTPException:
                    pass
                return await interaction.response.send_message(
                    f"You're already in! Your submission space: {thread.mention}", ephemeral=True
                )

        await interaction.response.defer(ephemeral=True, thinking=True)
        channel = await get_channel(bot, c["channel_id"])
        if not isinstance(channel, discord.TextChannel):
            return await interaction.followup.send("Campaign channel is missing — ask an admin.", ephemeral=True)
        try:
            thread = await channel.create_thread(
                name=f"{c['title'][:60]} • {interaction.user.display_name}"[:100],
                type=discord.ChannelType.private_thread,
                invitable=False,
                auto_archive_duration=10080,
            )
            await thread.add_user(interaction.user)
            await thread.send(embed=embeds.campaign_embed(c))
            await thread.send(embed=embeds.rules_embed(c))
            await thread.send(embed=embeds.submit_embed(), view=submit_view(self.cid))
        except discord.Forbidden:
            return await interaction.followup.send(
                "I don't have permission to create private threads here — ask an admin to fix my permissions.",
                ephemeral=True,
            )

        await bot.db.add_participant(self.cid, interaction.user.id, thread.id)
        await interaction.followup.send(
            f"🎉 You joined **{c['title']}**! Head to {thread.mention} for the rules and to submit your video.",
            ephemeral=True,
        )
        await refresh_campaign_message(bot, self.cid)


class LeaveButton(discord.ui.DynamicItem[discord.ui.Button], template=r"camp:leave:(?P<cid>\d+)"):
    def __init__(self, cid: int):
        super().__init__(
            discord.ui.Button(label="Leave", emoji="🚪", style=discord.ButtonStyle.red, custom_id=f"camp:leave:{cid}")
        )
        self.cid = cid

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["cid"]))

    async def callback(self, interaction: discord.Interaction):
        bot = interaction.client
        p = await bot.db.get_participant(self.cid, interaction.user.id)
        if not p or p["left_campaign"]:
            return await interaction.response.send_message("You're not in this campaign.", ephemeral=True)
        await bot.db.leave_participant(self.cid, interaction.user.id)
        thread = await get_channel(bot, p["thread_id"])
        if thread:
            try:
                await thread.remove_user(interaction.user)
            except discord.HTTPException:
                pass
        await interaction.response.send_message(
            "You left the campaign. Videos that were already approved keep earning until it ends.", ephemeral=True
        )
        await refresh_campaign_message(bot, self.cid)


class StatusButton(discord.ui.DynamicItem[discord.ui.Button], template=r"camp:status:(?P<cid>\d+)"):
    def __init__(self, cid: int):
        super().__init__(
            discord.ui.Button(
                label="Status", emoji="📈", style=discord.ButtonStyle.grey, custom_id=f"camp:status:{cid}"
            )
        )
        self.cid = cid

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["cid"]))

    async def callback(self, interaction: discord.Interaction):
        bot = interaction.client
        c = await bot.db.get_campaign(self.cid)
        subs = await bot.db.user_submissions(interaction.user.id, self.cid)
        paypal = await bot.db.get_paypal(interaction.user.id)
        await interaction.response.send_message(embed=embeds.status_embed(c, subs, paypal), ephemeral=True)


# --------------------------------------------------------------------------
# Submitting a video
# --------------------------------------------------------------------------
class SubmitButton(discord.ui.DynamicItem[discord.ui.Button], template=r"sub:new:(?P<cid>\d+)"):
    def __init__(self, cid: int):
        super().__init__(
            discord.ui.Button(
                label="Submit Video", emoji="📤", style=discord.ButtonStyle.blurple, custom_id=f"sub:new:{cid}"
            )
        )
        self.cid = cid

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["cid"]))

    async def callback(self, interaction: discord.Interaction):
        bot = interaction.client
        c = await bot.db.get_campaign(self.cid)
        if not c or c["status"] != "active" or past_end_date(c):
            return await interaction.response.send_message("This campaign has ended.", ephemeral=True)
        p = await bot.db.get_participant(self.cid, interaction.user.id)
        if not p or p["left_campaign"]:
            return await interaction.response.send_message("Join the campaign first.", ephemeral=True)
        if config.REQUIRE_TIKTOK_LINK and not await bot.db.user_tiktoks(interaction.user.id, verified_only=True):
            return await interaction.response.send_message(
                "✅ Verify your TikTok first so we know the videos are yours: press **Verify** in the welcome "
                "channel (or use `/tiktok link`), then come back and submit.",
                ephemeral=True,
            )
        await interaction.response.send_modal(SubmitModal(self.cid))


class SubmitModal(discord.ui.Modal, title="Submit your TikTok"):
    link = discord.ui.TextInput(
        label="TikTok video link",
        placeholder="https://www.tiktok.com/@you/video/123...",
        max_length=300,
    )

    def __init__(self, cid: int):
        super().__init__()
        self.cid = cid

    async def on_submit(self, interaction: discord.Interaction):
        bot = interaction.client
        url = self.link.value.strip()
        if not is_tiktok_url(url):
            return await interaction.response.send_message(
                "That doesn't look like a TikTok link. Copy it from the Share button on your video.", ephemeral=True
            )
        c = await bot.db.get_campaign(self.cid)
        p = await bot.db.get_participant(self.cid, interaction.user.id)
        if not c or c["status"] != "active" or past_end_date(c):
            return await interaction.response.send_message("This campaign has ended, so it can't take new videos.", ephemeral=True)
        if not p or p["left_campaign"]:
            return await interaction.response.send_message("You left this campaign. Join again to submit.", ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)

        info = await bot.tiktok.fetch(url)
        video_id = (info.video_id if info else None) or video_id_from_url(url)

        if await bot.db.find_duplicate(self.cid, url, video_id):
            return await interaction.followup.send("That video was already submitted to this campaign.", ephemeral=True)

        # Automatic checks — a confirmed failure rejects straight away.
        checks, auto_reject = [], None
        linked = [a["username"] for a in await bot.db.user_tiktoks(interaction.user.id, verified_only=True)]
        if info is None:
            checks.append("⚠️ Couldn't read the video automatically — check it by hand.")
            if linked:
                checks.append("⚠️ Check it was posted by " + ", ".join(f"@{u}" for u in linked))
        else:
            if linked or config.REQUIRE_TIKTOK_LINK:
                if info.author and info.author.lower() in linked:
                    checks.append(f"✅ Posted by their linked account @{info.author}")
                elif info.author:
                    auto_reject = (
                        f"This video was posted by @{info.author}, which isn't linked to your Discord. "
                        "Link it with `/tiktok link` first."
                    )
                else:
                    checks.append("⚠️ Couldn't read who posted it — check it's " + ", ".join(f"@{u}" for u in linked))
            if info.views:
                checks.append(fraud.engagement_line(info))
            suspicious = fraud.check(info)
            if suspicious:
                checks.append(f"🚩 {suspicious}")
            if c["sound_id"]:
                if info.music_id == c["sound_id"]:
                    checks.append("✅ Correct sound")
                elif info.music_id:
                    auto_reject = auto_reject or "Wrong sound — use the exact sound linked in the campaign."
                else:
                    checks.append("⚠️ Couldn't read the sound — check it by hand.")
            if c["min_duration"]:
                if info.duration and info.duration < c["min_duration"]:
                    auto_reject = auto_reject or f"Video is shorter than {c['min_duration']} seconds."
                elif info.duration:
                    checks.append(f"✅ Length OK ({info.duration}s)")
            if info.create_time and info.create_time < c["created_at"] - 3600:
                checks.append("⚠️ Video was posted before this campaign started.")
            if video_id:
                elsewhere = [r for r in await bot.db.same_video_elsewhere(video_id, -1) if r["campaign_id"] != self.cid]
                if elsewhere:
                    checks.append(
                        "⚠️ This same video is also submitted to campaign "
                        + ", ".join(f"#{r['campaign_id']}" for r in elsewhere) + ", so it could earn twice."
                    )

        if auto_reject:
            sid = await bot.db.create_submission(
                self.cid, interaction.user.id, url, video_id, info.author if info else None, "rejected", auto_reject
            )
            return await interaction.followup.send(f"❌ Submission #{sid} was auto-rejected: {auto_reject}", ephemeral=True)

        sid = await bot.db.create_submission(
            self.cid, interaction.user.id, url, video_id, info.author if info else None
        )
        s = await bot.db.get_settings(interaction.guild_id)
        review = await get_channel(bot, s["review_channel_id"]) if s else None
        if review:
            ping = f"<@&{s['admin_role_id']}>" if s["admin_role_id"] else None
            msg = await review.send(
                content=ping,
                embed=embeds.review_embed(sid, c, interaction.user, url, info, checks),
                view=review_view(sid),
                allowed_mentions=discord.AllowedMentions(roles=True),
            )
            await bot.db.set_review_message(sid, msg.id)
        await interaction.followup.send(
            f"📨 Submission **#{sid}** sent for review! You'll get a message here once it's checked.", ephemeral=True
        )


# --------------------------------------------------------------------------
# Reviewing: Approve / Reject
# --------------------------------------------------------------------------
async def _close_review_message(message: discord.Message, color: int, decision: str):
    if not message or not message.embeds:
        return
    e = message.embeds[0]
    e.color = color
    e.add_field(name="Decision", value=decision, inline=False)
    await message.edit(content=None, embed=e, view=None)


class ApproveButton(discord.ui.DynamicItem[discord.ui.Button], template=r"rev:ok:(?P<sid>\d+)"):
    def __init__(self, sid: int):
        super().__init__(
            discord.ui.Button(label="Approve", emoji="✅", style=discord.ButtonStyle.green, custom_id=f"rev:ok:{sid}")
        )
        self.sid = sid

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["sid"]))

    async def callback(self, interaction: discord.Interaction):
        bot = interaction.client
        if not await is_admin(interaction):
            return await interaction.response.send_message("Only campaign admins can review.", ephemeral=True)
        sub = await bot.db.get_submission(self.sid)
        if not sub or sub["status"] != "pending":
            return await interaction.response.send_message("This one was already reviewed.", ephemeral=True)
        await interaction.response.defer()

        info = await bot.tiktok.fetch(sub["url"])
        # A short vm.tiktok.com link and the full link are the same video: check with the real video ID.
        if info and info.video_id:
            dupes = [r for r in await bot.db.same_video_elsewhere(info.video_id, self.sid)
                     if r["campaign_id"] == sub["campaign_id"]]
            if dupes:
                await bot.db.reject_submission(self.sid, interaction.user.id,
                                               f"Same video as submission #{dupes[0]['id']}.")
                await _close_review_message(
                    interaction.message, embeds.RED,
                    f"❌ Auto-rejected: it's the same video as submission #{dupes[0]['id']} (different link).",
                )
                return
            await bot.db.set_video_id(self.sid, info.video_id, info.author)

        if not await bot.db.approve_submission(self.sid, interaction.user.id):
            return await interaction.followup.send("Someone else reviewed this one at the same moment.", ephemeral=True)
        earned, flag_reason = 0.0, None
        if info:
            flag_reason = fraud.check(info)
            if flag_reason:
                await bot.db.set_flag(self.sid, flag_reason)
            earned = await bot.db.apply_views(self.sid, info.views, info.likes, info.comments, info.shares)
        c = await bot.db.get_campaign(sub["campaign_id"])

        views_txt = f"{embeds.num(info.views)} views so far ({embeds.money(earned)} earned)" if info else "views will be tracked"
        if flag_reason:
            views_txt += f"\n🚩 Flagged, earnings on hold: {flag_reason} Use `/submission clear {self.sid}` if it's fine."
        await _close_review_message(
            interaction.message, embeds.GREEN, f"✅ Approved by {interaction.user.mention} — {views_txt}"
        )
        await notify_user(
            bot, sub["campaign_id"], sub["user_id"],
            f"✅ Your submission **#{self.sid}** for **{c['title']}** was approved! "
            f"Views are tracked automatically — press **Status** on the campaign to see your earnings.",
        )
        if c["status"] == "active" and c["spent"] >= c["pot"] - 0.005:
            await end_campaign(bot, c["id"], "pot emptied")
        else:
            await refresh_campaign_message(bot, c["id"])


class RejectButton(discord.ui.DynamicItem[discord.ui.Button], template=r"rev:no:(?P<sid>\d+)"):
    def __init__(self, sid: int):
        super().__init__(
            discord.ui.Button(label="Reject", emoji="❌", style=discord.ButtonStyle.red, custom_id=f"rev:no:{sid}")
        )
        self.sid = sid

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["sid"]))

    async def callback(self, interaction: discord.Interaction):
        if not await is_admin(interaction):
            return await interaction.response.send_message("Only campaign admins can review.", ephemeral=True)
        sub = await interaction.client.db.get_submission(self.sid)
        if not sub or sub["status"] != "pending":
            return await interaction.response.send_message("This one was already reviewed.", ephemeral=True)
        await interaction.response.send_modal(RejectModal(self.sid, interaction.message))


class RejectModal(discord.ui.Modal, title="Reject submission"):
    reason = discord.ui.TextInput(
        label="Reason (the creator sees this)",
        style=discord.TextStyle.paragraph,
        default="Didn't follow the brief.",
        max_length=500,
    )

    def __init__(self, sid: int, message: discord.Message):
        super().__init__()
        self.sid = sid
        self.message = message

    async def on_submit(self, interaction: discord.Interaction):
        bot = interaction.client
        sub = await bot.db.get_submission(self.sid)
        if sub["status"] != "pending":
            return await interaction.response.send_message("This one was already reviewed.", ephemeral=True)
        reason = self.reason.value.strip()
        if not await bot.db.reject_submission(self.sid, interaction.user.id, reason):
            return await interaction.response.send_message("This one was already reviewed.", ephemeral=True)
        await interaction.response.defer()
        await _close_review_message(self.message, embeds.RED, f"❌ Rejected by {interaction.user.mention}: {reason}")
        c = await bot.db.get_campaign(sub["campaign_id"])
        await notify_user(
            bot, sub["campaign_id"], sub["user_id"],
            f"❌ Your submission **#{self.sid}** for **{c['title']}** was rejected.\n**Reason:** {reason}\n"
            "You can fix it and submit a new video.",
        )


# --------------------------------------------------------------------------
# Creating a campaign: the brief + rules pop-up
# --------------------------------------------------------------------------
class CampaignModal(discord.ui.Modal, title="Campaign brief & rules"):
    brief = discord.ui.TextInput(
        label="Brief",
        style=discord.TextStyle.paragraph,
        placeholder="movie/ series/ tv edits around Christmas\nmoodboard videos around Christmas",
        max_length=1500,
    )
    rules = discord.ui.TextInput(
        label="Rules (one per line)",
        style=discord.TextStyle.paragraph,
        default=config.DEFAULT_RULES,
        max_length=1500,
    )

    def __init__(self, fields: dict, channel: discord.TextChannel, note: str | None = None):
        super().__init__()
        self.fields = fields
        self.channel = channel
        self.note = note

    async def on_submit(self, interaction: discord.Interaction):
        bot = interaction.client
        await interaction.response.defer(ephemeral=True, thinking=True)
        cid = await bot.db.create_campaign(
            **self.fields, brief=self.brief.value.strip(), rules=self.rules.value.strip()
        )
        c = await bot.db.get_campaign(cid)
        try:
            s = await bot.db.get_settings(interaction.guild_id)
            ping = f"<@&{s['creator_role_id']}>" if s and s.get("creator_role_id") else None
            msg = await self.channel.send(
                content=ping, embed=embeds.campaign_embed(c), view=campaign_view(cid),
                allowed_mentions=discord.AllowedMentions(roles=True),
            )
        except discord.HTTPException as e:
            await bot.db.set_campaign_status(cid, "ended")
            return await interaction.followup.send(
                f"I couldn't post in {self.channel.mention} ({e.text or e}). Check my permissions there and try again.",
                ephemeral=True,
            )
        await bot.db.set_campaign_message(cid, self.channel.id, msg.id)
        text = f"✅ Campaign **#{cid}** is live: {msg.jump_url}"
        if self.note:
            text += f"\n{self.note}"
        await interaction.followup.send(text, ephemeral=True)


DYNAMIC_ITEMS = (
    JoinButton, LeaveButton, StatusButton, SubmitButton, ApproveButton, RejectButton,
    ClearFlagButton, RevokeButton,
)
