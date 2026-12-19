import csv
import datetime as dt
import io
import re
import secrets

import discord
from discord import app_commands
from discord.ext import commands

import config
import embeds
import payouts
import report
import ui
from tiktok import clean_username, is_tiktok_url, music_id_from_url

ADMIN_PERMS = discord.Permissions(manage_guild=True)
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


async def campaign_autocomplete(interaction: discord.Interaction, current: str):
    rows = await interaction.client.db.list_campaigns(interaction.guild_id)
    out = []
    for c in rows:
        label = f"#{c['id']} {c['title']}" + (" (ended)" if c["status"] != "active" else "")
        if current.lower() in label.lower():
            out.append(app_commands.Choice(name=label[:100], value=c["id"]))
    return out[:25]


async def load_campaign(interaction, cid):
    c = await interaction.client.db.get_campaign(cid)
    if not c or c["guild_id"] != interaction.guild_id:
        await interaction.response.send_message("Campaign not found.", ephemeral=True)
        return None
    return c


class AdminCommands(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    # ---- /setup ---------------------------------------------------------
    @app_commands.command(name="setup", description="Choose where campaigns are posted and where you review videos")
    @app_commands.describe(
        campaign_channel="Channel where campaigns are announced (creators' private threads open here)",
        review_channel="Private staff channel where submissions arrive for approval",
        admin_role="Optional role that can approve/reject (besides people with Manage Server)",
    )
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def setup_cmd(
        self,
        interaction: discord.Interaction,
        campaign_channel: discord.TextChannel,
        review_channel: discord.TextChannel,
        admin_role: discord.Role | None = None,
    ):
        await self.bot.db.save_settings(
            interaction.guild_id, campaign_channel.id, review_channel.id, admin_role.id if admin_role else None
        )
        await interaction.response.send_message(
            f"✅ Saved. Campaigns go to {campaign_channel.mention}, reviews to {review_channel.mention}"
            + (f", reviewers: {admin_role.mention}" if admin_role else "")
            + ".\nNext: `/campaign create`.",
            ephemeral=True,
        )

    # ---- /campaign ... --------------------------------------------------
    campaign = app_commands.Group(
        name="campaign", description="Manage campaigns", guild_only=True, default_permissions=ADMIN_PERMS
    )

    @campaign.command(name="create", description="Post a new paid campaign")
    @app_commands.describe(
        name="What to post, e.g. 'Sleigh Ride - Ronettes Phase2'",
        cpm="Pay per 1,000 views in $, e.g. 1",
        pot="Total budget in $, e.g. 1000",
        max_payout="Max $ one video can earn (0 = no cap)",
        end_date="Last day, as YYYY-MM-DD",
        sound_url="TikTok sound link creators must use (leave empty for no sound check)",
        min_views="Views a video needs before it earns anything",
        min_duration="Minimum video length in seconds (0 = no check)",
        platform="Platform shown on the campaign",
        payment_method="How you pay creators",
        channel="Post somewhere other than the default campaign channel",
    )
    async def create(
        self,
        interaction: discord.Interaction,
        name: app_commands.Range[str, 1, 150],
        cpm: app_commands.Range[float, 0.01, 1000.0],
        pot: app_commands.Range[float, 1.0, 1_000_000.0],
        max_payout: app_commands.Range[float, 0.0, 1_000_000.0],
        end_date: str,
        sound_url: str | None = None,
        min_views: app_commands.Range[int, 0] = 0,
        min_duration: app_commands.Range[int, 0, 600] = 0,
        platform: str = "TikTok",
        payment_method: str = "PayPal",
        channel: discord.TextChannel | None = None,
    ):
        try:
            end = dt.date.fromisoformat(end_date.strip())
        except ValueError:
            return await interaction.response.send_message("End date must look like 2026-12-07.", ephemeral=True)
        if end < dt.datetime.now(dt.timezone.utc).date():
            return await interaction.response.send_message("End date is in the past.", ephemeral=True)

        sound_id, note = None, None
        if sound_url:
            sound_url = sound_url.strip()
            if not is_tiktok_url(sound_url):
                return await interaction.response.send_message("The sound link must be a TikTok link.", ephemeral=True)
            if "/video/" in sound_url or "/photo/" in sound_url:
                # A video's ID would be mistaken for the sound's, and every submission would be auto-rejected.
                return await interaction.response.send_message(
                    "That's a link to a **video**, not a sound. On TikTok, tap the spinning sound icon on the video, "
                    "then **Share → Copy link**. It should look like `tiktok.com/music/Song-Name-7123...`.",
                    ephemeral=True,
                )
            if "/music/" in sound_url:
                sound_id = music_id_from_url(sound_url)
            if not sound_id:
                note = ("⚠️ I couldn't read a sound ID from that link, so the automatic sound check is off for this "
                        "campaign. Use the full `tiktok.com/music/...` link to turn it on.")

        if channel is None:
            s = await self.bot.db.get_settings(interaction.guild_id)
            if not s:
                return await interaction.response.send_message("Run `/setup` first.", ephemeral=True)
            channel = interaction.guild.get_channel(s["campaign_channel_id"])
            if channel is None:
                return await interaction.response.send_message(
                    "The campaign channel from `/setup` no longer exists. Run `/setup` again.", ephemeral=True
                )

        fields = dict(
            guild_id=interaction.guild_id, title=name, cpm=cpm, pot=pot, max_payout=max_payout,
            end_date=end.isoformat(), sound_url=sound_url, sound_id=sound_id, min_views=min_views,
            min_duration=min_duration, platform=platform, payment_method=payment_method,
        )
        # A modal must be the only response here, so the sound warning is shown once the campaign is posted.
        await interaction.response.send_modal(ui.CampaignModal(fields, channel, note))

    @campaign.command(name="list", description="List campaigns and their budgets")
    async def list_(self, interaction: discord.Interaction):
        rows = await self.bot.db.list_campaigns(interaction.guild_id)
        if not rows:
            return await interaction.response.send_message("No campaigns yet.", ephemeral=True)
        lines = []
        for c in rows[:20]:
            icon = "🟢" if c["status"] == "active" else "🔒"
            lines.append(
                f"{icon} **#{c['id']} {c['title']}** — {embeds.money(c['spent'])} / {embeds.money(c['pot'])} spent, ends {c['end_date']}"
            )
        await interaction.response.send_message(
            embed=discord.Embed(title="Campaigns", description="\n".join(lines), color=embeds.BLURPLE), ephemeral=True
        )

    @campaign.command(name="end", description="End a campaign now")
    @app_commands.autocomplete(campaign_id=campaign_autocomplete)
    async def end(self, interaction: discord.Interaction, campaign_id: int):
        c = await load_campaign(interaction, campaign_id)
        if not c:
            return
        if c["status"] != "active":
            return await interaction.response.send_message("Already ended.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        await ui.end_campaign(self.bot, campaign_id, f"ended by {interaction.user}")
        await interaction.followup.send(f"🔒 Campaign #{campaign_id} ended.", ephemeral=True)

    @campaign.command(name="refresh", description="Re-check views for a campaign right now")
    @app_commands.autocomplete(campaign_id=campaign_autocomplete)
    async def refresh(self, interaction: discord.Interaction, campaign_id: int):
        c = await load_campaign(interaction, campaign_id)
        if not c:
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        checked, failed = await ui.track_campaign(self.bot, campaign_id)
        c = await self.bot.db.get_campaign(campaign_id)
        msg = f"🔄 Checked {checked} videos" + (f", {failed} couldn't be read" if failed else "")
        msg += f". Spent {embeds.money(c['spent'])} of {embeds.money(c['pot'])}."
        await interaction.followup.send(msg, ephemeral=True)

    @campaign.command(name="report", description="A branded results report to send to the artist or label")
    @app_commands.describe(
        campaign_id="Which campaign",
        client_budget="What the client paid you, in $ (sets their cost per 1,000 views). Leave empty to use creator spend.",
    )
    @app_commands.autocomplete(campaign_id=campaign_autocomplete)
    async def report_cmd(
        self, interaction: discord.Interaction, campaign_id: int,
        client_budget: app_commands.Range[float, 0.0, 10_000_000.0] | None = None,
    ):
        c = await load_campaign(interaction, campaign_id)
        if not c:
            return
        rows = await self.bot.db.report_rows(campaign_id)
        page = report.build_report(c, rows, client_budget or None)
        file = discord.File(io.BytesIO(page.encode()), filename=f"{report.slug(c['title'])}-report.html")
        views = sum(r["views"] for r in rows)
        await interaction.response.send_message(
            f"📊 **{c['title']}**: {embeds.num(views)} views from {len(rows)} videos.\n"
            "Open the file in a browser to check it, then send it to your client. "
            "Tip: run `/campaign refresh` first for the latest numbers.",
            file=file, ephemeral=True,
        )

    # ---- /submission ... ------------------------------------------------
    submission = app_commands.Group(
        name="submission", description="Fix individual submissions", guild_only=True, default_permissions=ADMIN_PERMS
    )

    @submission.command(name="setviews", description="Enter a video's views by hand (if auto-tracking can't read it)")
    async def setviews(
        self, interaction: discord.Interaction, submission_id: int, views: app_commands.Range[int, 0]
    ):
        sub = await self.bot.db.get_submission(submission_id)
        c = await self.bot.db.get_campaign(sub["campaign_id"]) if sub else None
        if not sub or c["guild_id"] != interaction.guild_id:
            return await interaction.response.send_message("Submission not found.", ephemeral=True)
        if sub["status"] != "approved":
            return await interaction.response.send_message("Only approved submissions earn.", ephemeral=True)
        added = await self.bot.db.apply_views(submission_id, views)
        await ui.refresh_campaign_message(self.bot, c["id"])
        await interaction.response.send_message(
            f"Set #{submission_id} to {embeds.num(views)} views (+{embeds.money(added)}).", ephemeral=True
        )

    async def _own_submission(self, interaction, submission_id):
        sub = await self.bot.db.get_submission(submission_id)
        c = await self.bot.db.get_campaign(sub["campaign_id"]) if sub else None
        if not sub or c["guild_id"] != interaction.guild_id:
            await interaction.response.send_message("Submission not found.", ephemeral=True)
            return None, None
        return sub, c

    @submission.command(name="flag", description="Put a video's earnings on hold while you check it")
    async def flag(self, interaction: discord.Interaction, submission_id: int, reason: str):
        sub, c = await self._own_submission(interaction, submission_id)
        if not sub:
            return
        if sub["status"] != "approved":
            return await interaction.response.send_message("Only approved videos can be flagged.", ephemeral=True)
        await self.bot.db.set_flag(submission_id, reason)
        await interaction.response.send_message(f"🚩 #{submission_id} is on hold: {reason}", ephemeral=True)

    @submission.command(name="clear", description="Clear a flag; the video's earnings catch up on the next check")
    async def clear(self, interaction: discord.Interaction, submission_id: int):
        sub, c = await self._own_submission(interaction, submission_id)
        if not sub:
            return
        await self.bot.db.clear_flag(submission_id)
        await interaction.response.send_message(
            f"✅ #{submission_id} cleared. Run `/campaign refresh` to update its earnings now.", ephemeral=True
        )

    @submission.command(name="revoke", description="Remove an approved video (e.g. fake views) and refund its earnings to the pot")
    async def revoke(self, interaction: discord.Interaction, submission_id: int):
        sub, c = await self._own_submission(interaction, submission_id)
        if not sub:
            return
        if sub["status"] != "approved":
            return await interaction.response.send_message("Only approved videos can be revoked.", ephemeral=True)
        await interaction.response.send_modal(ui.RevokeModal(submission_id))

    @submission.command(name="flagged", description="List videos that are on hold for suspicious views")
    async def flagged(self, interaction: discord.Interaction):
        rows = await self.bot.db.flagged_submissions(interaction.guild_id)
        if not rows:
            return await interaction.response.send_message("No flagged videos. 👍", ephemeral=True)
        lines = [
            f"**#{r['id']}** <@{r['user_id']}> — [video]({r['url']}) • {embeds.num(r['views'])} views • "
            f"{embeds.money(r['earnings'])} held\n↳ {r['flag_reason']}"
            for r in rows[:15]
        ]
        e = discord.Embed(title="🚩 Flagged videos", description="\n".join(lines)[:4096], color=embeds.RED)
        e.set_footer(text="Use /submission clear or /submission revoke")
        await interaction.response.send_message(embed=e, ephemeral=True)

    @app_commands.command(name="verify-tiktok", description="Link a TikTok account to a creator by hand (if bio checking fails)")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def verify_tiktok(self, interaction: discord.Interaction, user: discord.User, username: str):
        name = clean_username(username)
        if not name:
            return await interaction.response.send_message("That isn't a valid TikTok username.", ephemeral=True)
        await self.bot.db.verify_tiktok(user.id, name)
        await interaction.response.send_message(f"✅ @{name} is now linked to {user.mention}.", ephemeral=True)

    # ---- /payouts ... ---------------------------------------------------
    payouts = app_commands.Group(
        name="payouts", description="See and settle what you owe creators", guild_only=True,
        default_permissions=ADMIN_PERMS,
    )

    @payouts.command(name="owed", description="Who you need to pay, with a CSV export")
    @app_commands.autocomplete(campaign_id=campaign_autocomplete)
    async def owed(self, interaction: discord.Interaction, campaign_id: int | None = None):
        rows = await self.bot.db.owed(interaction.guild_id, campaign_id)
        if not rows:
            return await interaction.response.send_message("Nothing owed right now. 🎉", ephemeral=True)
        lines, total = [], 0.0
        for r in rows[:25]:
            total += r["earnings"]
            running = " • ⏳ campaign still running" if r["campaign_status"] == "active" else ""
            lines.append(
                f"<@{r['user_id']}> — **{embeds.money(r['earnings'])}** ({r['videos']} videos, #{r['campaign_id']}) • "
                f"{r['paypal'] or '⚠️ no PayPal set'}{running}"
            )
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["user_id", "campaign_id", "campaign", "campaign_status", "videos", "views", "amount_usd", "paypal"])
        for r in rows:
            w.writerow([r["user_id"], r["campaign_id"], r["title"],
                        "running" if r["campaign_status"] == "active" else "ended", r["videos"], r["views"],
                        f"{r['earnings']:.2f}", r["paypal"] or ""])
        file = discord.File(io.BytesIO(buf.getvalue().encode()), filename="payouts_owed.csv")
        e = discord.Embed(title=f"💵 Owed: {embeds.money(sum(r['earnings'] for r in rows))}",
                          description="\n".join(lines), color=embeds.GREEN)
        held = await self.bot.db.held_total(interaction.guild_id, campaign_id)
        if held["n"]:
            e.add_field(name="On hold", value=f"🚩 {held['n']} flagged videos ({embeds.money(held['amount'])}) aren't included",
                        inline=False)
        e.set_footer(text="Pay once a campaign has ended: /payouts pay, or by hand and then /payouts markpaid")
        await interaction.response.send_message(embed=e, file=file, ephemeral=True)

    @payouts.command(name="markpaid", description="Mark a creator as paid")
    @app_commands.autocomplete(campaign_id=campaign_autocomplete)
    async def markpaid(self, interaction: discord.Interaction, user: discord.User, campaign_id: int | None = None):
        n = await self.bot.db.mark_paid(interaction.guild_id, user.id, campaign_id)
        msg = f"Marked {n} submissions from {user.mention} as paid."
        running = await self.bot.db.running_unpaid(interaction.guild_id, campaign_id)
        if running["amount"]:
            msg += ("\n⏳ Videos in campaigns that are still running weren't touched. They keep earning until "
                    "the campaign ends, so pay those afterwards.")
        await interaction.response.send_message(msg, ephemeral=True)


    @payouts.command(name="pay", description="Pay everyone what they're owed through PayPal (you confirm first)")
    @app_commands.autocomplete(campaign_id=campaign_autocomplete)
    async def pay(self, interaction: discord.Interaction, campaign_id: int | None = None):
        if not interaction.user.guild_permissions.manage_guild:
            return await interaction.response.send_message("Only people with Manage Server can send payouts.", ephemeral=True)
        if not self.bot.paypal:
            return await interaction.response.send_message(
                "PayPal payouts aren't set up yet. Add `PAYPAL_CLIENT_ID` and `PAYPAL_CLIENT_SECRET` to `.env` "
                "and restart (see the README). Until then, pay by hand using `/payouts owed`.",
                ephemeral=True,
            )
        if campaign_id is not None:
            c = await load_campaign(interaction, campaign_id)
            if not c:
                return
            if c["status"] == "active":
                return await interaction.response.send_message(
                    "This campaign is still running, and its videos are still earning. "
                    "End it first with `/campaign end` (or wait for its end date), then pay.",
                    ephemeral=True,
                )
        plan = await payouts.build_plan(self.bot.db, interaction.guild_id, campaign_id)
        if not plan.items:
            e = payouts.plan_embed(plan)
            return await interaction.response.send_message("Nobody can be paid right now.", embed=e, ephemeral=True)
        view = payouts.ConfirmPayoutView(self.bot, interaction.user.id, interaction.guild_id, campaign_id, plan)
        await interaction.response.send_message(embed=payouts.plan_embed(plan), view=view, ephemeral=True)

    @payouts.command(name="batches", description="Recent PayPal payouts and their status")
    async def batches(self, interaction: discord.Interaction):
        rows = await self.bot.db.recent_payouts(interaction.guild_id)
        if not rows:
            return await interaction.response.send_message("No PayPal payouts sent yet.", ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)
        lines = []
        for r in rows:
            status = r["status"]
            if self.bot.paypal and r["paypal_id"] and status not in ("SUCCESS", "DENIED", "CANCELED", "FAILED"):
                try:
                    js = await self.bot.paypal.batch_status(r["paypal_id"])
                    status = js.get("batch_header", {}).get("batch_status", status)
                    await self.bot.db.set_payout_status(r["batch_id"], status)
                except Exception:
                    pass
            when = dt.datetime.fromtimestamp(r["created_at"], dt.timezone.utc).strftime("%d %b %H:%M")
            mode = "🧪" if r["mode"] != "live" else "🔴"
            lines.append(f"{mode} `{r['batch_id']}` • {when} • {embeds.money(r['total'])} to {r['items']} • **{status}**")
        e = discord.Embed(title="💸 Payout batches", description="\n".join(lines), color=embeds.BLURPLE)
        e.set_footer(text="🧪 sandbox (test money) • 🔴 live")
        await interaction.followup.send(embed=e, ephemeral=True)

    @payouts.command(name="resolve", description="Settle a payout whose result was unclear, after checking PayPal")
    @app_commands.choices(outcome=[
        app_commands.Choice(name="sent: the money went out, mark everyone as paid", value="sent"),
        app_commands.Choice(name="failed: nothing went out, unlock so I can retry", value="failed"),
    ])
    async def resolve(self, interaction: discord.Interaction, batch_id: str, outcome: app_commands.Choice[str]):
        if not interaction.user.guild_permissions.manage_guild:
            return await interaction.response.send_message("Only people with Manage Server can do this.", ephemeral=True)
        rows = [r for r in await self.bot.db.recent_payouts(interaction.guild_id, 50) if r["batch_id"] == batch_id]
        if not rows:
            return await interaction.response.send_message("I can't find that batch in this server.", ephemeral=True)
        ok = outcome.value == "sent"
        await self.bot.db.finish_payout(batch_id, success=ok, status="SENT (confirmed by hand)" if ok else "FAILED")
        await interaction.response.send_message(
            f"✅ Batch `{batch_id}` marked as paid." if ok else f"🔓 Batch `{batch_id}` unlocked. You can run `/payouts pay` again.",
            ephemeral=True,
        )


class CreatorCommands(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    # ---- /tiktok ... (account linking) -----------------------------------
    tiktok = app_commands.Group(name="tiktok", description="Link your TikTok account", guild_only=True)

    @tiktok.command(name="link", description="Step 1: get a code to put in your TikTok bio")
    @app_commands.describe(username="Your TikTok username, e.g. @yourname")
    async def tiktok_link(self, interaction: discord.Interaction, username: str):
        db = self.bot.db
        name = clean_username(username)
        if not name:
            return await interaction.response.send_message(
                "That doesn't look like a TikTok username. Use the part after the @.", ephemeral=True
            )
        existing = await db.get_tiktok(name)
        if existing and existing["verified"] and existing["user_id"] != interaction.user.id:
            return await interaction.response.send_message(
                f"@{name} is already linked to someone else. If it's yours, ask staff for help.", ephemeral=True
            )
        if existing and existing["verified"] and existing["user_id"] == interaction.user.id:
            return await interaction.response.send_message(f"@{name} is already linked to you. ✅", ephemeral=True)
        mine = await db.user_tiktoks(interaction.user.id, verified_only=True)
        if len(mine) >= config.MAX_TIKTOK_ACCOUNTS:
            return await interaction.response.send_message(
                f"You can link up to {config.MAX_TIKTOK_ACCOUNTS} accounts. Remove one with `/tiktok unlink` first.",
                ephemeral=True,
            )
        code = "TD-" + secrets.token_hex(3).upper()
        await db.start_tiktok_link(interaction.user.id, name, code)
        e = discord.Embed(title="🔗 Link your TikTok", color=embeds.BLURPLE)
        e.description = (
            f"**1.** Open TikTok → your profile → **Edit profile** → **Bio**\n"
            f"**2.** Add this code anywhere in your bio and save:\n# `{code}`\n"
            f"**3.** Run `/tiktok verify username:{name}`\n\n"
            "You can remove the code from your bio once you're verified."
        )
        e.set_footer(text=embeds.footer(f"Linking @{name}"))
        await interaction.response.send_message(embed=e, ephemeral=True)

    @tiktok.command(name="verify", description="Step 2: check your bio and finish linking")
    async def tiktok_verify(self, interaction: discord.Interaction, username: str):
        db = self.bot.db
        name = clean_username(username)
        row = await db.get_tiktok(name) if name else None
        if not row or row["user_id"] != interaction.user.id:
            return await interaction.response.send_message(
                "Start with `/tiktok link` for that account first.", ephemeral=True
            )
        if row["verified"]:
            return await interaction.response.send_message(f"@{name} is already verified. ✅", ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)
        bio = await self.bot.tiktok.fetch_bio(name)
        if bio is None:
            return await interaction.followup.send(
                "I couldn't load that profile right now. Check the username is right and the account is public, "
                "wait a minute and try again. If it keeps failing, ask staff to verify you by hand.",
                ephemeral=True,
            )
        if row["code"].lower() not in bio.lower():
            return await interaction.followup.send(
                f"I can't see `{row['code']}` in @{name}'s bio yet. TikTok can take a minute to update. "
                "Save your bio, wait a bit, then run this again.",
                ephemeral=True,
            )
        await db.verify_tiktok(interaction.user.id, name)
        await interaction.followup.send(
            f"✅ **@{name} is linked!** You can remove the code from your bio now. "
            "Only videos from your linked accounts are accepted.",
            ephemeral=True,
        )

    @tiktok.command(name="accounts", description="See which TikTok accounts are linked to you")
    async def tiktok_accounts(self, interaction: discord.Interaction):
        rows = await self.bot.db.user_tiktoks(interaction.user.id)
        if not rows:
            return await interaction.response.send_message("No accounts linked yet. Start with `/tiktok link`.", ephemeral=True)
        lines = [f"{'✅' if r['verified'] else '⏳ waiting for verify'} @{r['username']}" for r in rows]
        await interaction.response.send_message("\n".join(lines), ephemeral=True)

    @tiktok.command(name="unlink", description="Remove a linked TikTok account")
    async def tiktok_unlink(self, interaction: discord.Interaction, username: str):
        name = clean_username(username) or ""
        n = await self.bot.db.unlink_tiktok(interaction.user.id, name)
        await interaction.response.send_message(
            f"Removed @{name}." if n else "That account isn't linked to you.", ephemeral=True
        )

    @app_commands.command(name="paypal", description="Set the PayPal email you get paid to")
    async def paypal(self, interaction: discord.Interaction, email: str):
        email = email.strip()
        if not EMAIL_RE.match(email):
            return await interaction.response.send_message("That doesn't look like an email address.", ephemeral=True)
        await self.bot.db.set_paypal(interaction.user.id, email)
        await interaction.response.send_message(f"✅ Payouts will go to **{email}**.", ephemeral=True)

    @app_commands.command(name="earnings", description="Your earnings across all campaigns")
    @app_commands.guild_only()
    async def earnings(self, interaction: discord.Interaction):
        subs = await self.bot.db.user_submissions(interaction.user.id)
        approved = [s for s in subs if s["status"] == "approved"]
        total = sum(s["earnings"] for s in approved)
        unpaid = sum(s["earnings"] for s in approved if not s["paid"])
        e = discord.Embed(title="💰 Your earnings", color=embeds.BLURPLE)
        e.add_field(name="Total earned", value=embeds.money(total))
        e.add_field(name="Waiting to be paid", value=embeds.money(unpaid))
        e.add_field(name="Approved videos", value=str(len(approved)))
        e.add_field(name="Total views", value=embeds.num(sum(s["views"] for s in approved)))
        e.add_field(name="PayPal", value=await self.bot.db.get_paypal(interaction.user.id) or "Not set — use `/paypal`")
        await interaction.response.send_message(embed=e, ephemeral=True)

    @app_commands.command(name="leaderboard", description="Top earners in a campaign")
    @app_commands.guild_only()
    @app_commands.autocomplete(campaign_id=campaign_autocomplete)
    async def leaderboard(self, interaction: discord.Interaction, campaign_id: int):
        c = await load_campaign(interaction, campaign_id)
        if not c:
            return
        rows = await self.bot.db.leaderboard(campaign_id)
        medals = ["🥇", "🥈", "🥉"]
        lines = [
            f"{medals[i] if i < 3 else f'`{i + 1}.`'} <@{r['user_id']}> — {embeds.money(r['earnings'])} • "
            f"{embeds.num(r['views'])} views ({r['videos']} videos)"
            for i, r in enumerate(rows)
        ]
        e = discord.Embed(
            title=f"🏆 {c['title']} leaderboard",
            description="\n".join(lines) or "No approved videos yet.",
            color=embeds.YELLOW,
        )
        e.set_footer(text=embeds.footer(f"{embeds.money(max(0, c['pot'] - c['spent']))} left in the pot"))
        await interaction.response.send_message(embed=e, allowed_mentions=discord.AllowedMentions.none())
