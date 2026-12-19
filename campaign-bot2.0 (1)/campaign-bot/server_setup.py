"""/build-server: creates the whole campaign server in one command.

Safe to run again: anything that already exists (same name) is reused and left
as it is, so nothing gets duplicated and your own permission tweaks are kept.
"""
import discord
from discord import app_commands
from discord.ext import commands

import config
import embeds

STAFF_ROLE = f"{config.BRAND_NAME} Staff"
CREATOR_ROLE = "Creator"

# (category, [(channel name, access type, topic)])
#   readonly  - everyone can read, only staff and the bot can post
#   campaigns - like readonly, but creators can talk inside their private campaign threads
#   open      - normal chat
#   staff     - hidden from everyone except staff and the bot
LAYOUT = [
    ("📢 START HERE", [
        ("👋・welcome", "readonly", "Start here: what this server is and how to get paid"),
        ("📜・rules", "readonly", "Server and campaign rules"),
        ("📣・announcements", "readonly", "News and updates"),
    ]),
    ("💸 CAMPAIGNS", [
        ("💸・campaigns", "campaigns", "Live paid campaigns. Press Join to start earning"),
        ("🧾・payouts", "readonly", "Payout proof and payment updates"),
    ]),
    ("💬 COMMUNITY", [
        ("💬・general", "open", "Chat with other creators"),
        ("🏆・wins", "open", "Share your best-performing videos"),
        ("❓・help", "open", "Questions about campaigns or payouts"),
    ]),
    ("🔒 STAFF", [
        ("📥・submissions-review", "staff", "New video submissions to approve or reject"),
        ("🛠️・staff-chat", "staff", "Staff only"),
        ("🗄️・backups", "staff", "Daily database backups. Contains PayPal emails, so staff only"),
    ]),
]


def _norm(name: str) -> str:
    """Discord may drop invisible emoji modifiers from names; compare without them."""
    return name.replace("\ufe0f", "").strip().lower()


def find_named(items, name):
    target = _norm(name)
    return next((x for x in items if _norm(x.name) == target), None)


# Channels the bot remembers by ID, so renaming them never makes /build-server create a second one.
REMEMBERED = {"💸・campaigns": "campaign_channel_id", "📥・submissions-review": "review_channel_id",
              "🗄️・backups": "backup_channel_id"}


def overwrites_for(kind, guild: discord.Guild, staff: discord.Role):
    everyone, me = guild.default_role, guild.me
    bot_perms = discord.PermissionOverwrite(
        view_channel=True, send_messages=True, embed_links=True, attach_files=True,
        read_message_history=True, manage_threads=True, create_private_threads=True,
        send_messages_in_threads=True, mention_everyone=True,
    )
    staff_perms = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True)
    if kind == "open":
        return {me: bot_perms}
    if kind == "staff":
        return {everyone: discord.PermissionOverwrite(view_channel=False), staff: staff_perms, me: bot_perms}
    readonly = discord.PermissionOverwrite(
        view_channel=True, send_messages=False, add_reactions=True,
        create_public_threads=False, create_private_threads=False,
        send_messages_in_threads=(kind == "campaigns"),
    )
    return {everyone: readonly, staff: staff_perms, me: bot_perms}


def welcome_embed(guild):
    e = discord.Embed(
        title=f"👋 Welcome to {config.BRAND_NAME}",
        description=(
            "Get paid to post TikToks with the sounds artists want pushed.\n\n"
            "**How it works**\n"
            "1️⃣ Press **Become a Creator** below to get campaign pings\n"
            "2️⃣ Link your TikTok with `/tiktok link`, then `/tiktok verify`\n"
            "3️⃣ Set your PayPal with `/paypal`\n"
            "4️⃣ Go to the campaigns channel and press **🚀 Join** on a campaign\n"
            "5️⃣ Post your video with the exact sound, then press **📤 Submit Video**\n"
            "6️⃣ Once approved, your views are tracked automatically and you earn per 1,000 views\n\n"
            "Check your progress any time with **📈 Status** or `/earnings`."
        ),
        color=embeds.RED,
    )
    if guild.icon:
        e.set_thumbnail(url=guild.icon.url)
    e.set_footer(text=embeds.footer("Drop your tune. We make it move."))
    return e


def rules_embed():
    return discord.Embed(
        title="📜 Rules",
        description=(
            "**Server**\n"
            "• Be respectful. No spam, scams or self-promo outside campaigns.\n"
            "• Don't DM staff about payouts; use the help channel.\n\n"
            "**Campaigns**\n"
            "• Use the exact sound linked in the campaign; other sounds are auto-rejected.\n"
            "• Follow the brief. Content must be original.\n"
            "• No bought views, bots or view farms. Fake views = removed from all campaigns, no payout.\n"
            "• Only videos from your own linked TikTok accounts count.\n"
            "• One account can't submit the same video twice.\n"
            "• Payouts go out after the campaign ends, to the PayPal you set with `/paypal`.\n"
            "• Staff decisions on submissions are final."
        ),
        color=embeds.RED,
    )


class CreatorRoleButton(discord.ui.DynamicItem[discord.ui.Button], template=r"role:creator"):
    def __init__(self):
        super().__init__(
            discord.ui.Button(
                label="Become a Creator", emoji="🎬", style=discord.ButtonStyle.blurple, custom_id="role:creator"
            )
        )

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls()

    async def callback(self, interaction: discord.Interaction):
        s = await interaction.client.db.get_settings(interaction.guild_id)
        role = interaction.guild.get_role(s["creator_role_id"]) if s and s.get("creator_role_id") else None
        if role is None:
            return await interaction.response.send_message("The Creator role is missing; ask an admin.", ephemeral=True)
        try:
            if role in interaction.user.roles:
                await interaction.user.remove_roles(role, reason="Creator role toggled off")
                msg = "Removed the Creator role. You won't get campaign pings any more."
            else:
                await interaction.user.add_roles(role, reason="Creator role toggled on")
                msg = "🎬 You're a Creator now! You'll be pinged when new campaigns go live."
        except discord.Forbidden:
            msg = "I can't give that role. An admin needs to drag my role above the Creator role."
        await interaction.response.send_message(msg, ephemeral=True)


class ServerSetup(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="build-server", description="Create all channels, roles and permissions for campaigns")
    @app_commands.default_permissions(administrator=True)
    @app_commands.guild_only()
    async def build_server(self, interaction: discord.Interaction):
        guild = interaction.guild
        me = guild.me
        if not (me.guild_permissions.manage_channels and me.guild_permissions.manage_roles):
            return await interaction.response.send_message(
                "I need the **Manage Channels** and **Manage Roles** permissions for this. "
                "Re-invite me with the link in the README, or give my role those permissions.",
                ephemeral=True,
            )
        await interaction.response.defer(ephemeral=True, thinking=True)
        made, reused = [], []

        async def get_role(name, **kw):
            role = find_named(guild.roles, name)
            if role:
                reused.append(f"@{name}")
                return role
            made.append(f"@{name}")
            return await guild.create_role(name=name, reason="TuneDrop server setup", **kw)

        known = await self.bot.db.get_settings(guild.id) or {}
        staff = guild.get_role(known.get("admin_role_id") or 0)
        if staff:
            reused.append(f"@{staff.name}")
        else:
            staff = await get_role(STAFF_ROLE, colour=discord.Colour(embeds.RED), hoist=True)
        creator = guild.get_role(known.get("creator_role_id") or 0)
        if creator:
            reused.append(f"@{creator.name}")
        else:
            creator = await get_role(CREATOR_ROLE, colour=discord.Colour(0xFF4D8D), mentionable=False)

        settings = await self.bot.db.get_settings(guild.id) or {}
        channels = {}
        for cat_name, chans in LAYOUT:
            category = find_named(guild.categories, cat_name)
            if category is None:
                category = await guild.create_category(cat_name, reason="TuneDrop server setup")
                made.append(cat_name)
            for name, kind, topic in chans:
                ow = overwrites_for(kind, guild, staff)
                ch = None
                if name in REMEMBERED and settings.get(REMEMBERED[name]):
                    ch = guild.get_channel(settings[REMEMBERED[name]])
                ch = ch or find_named(guild.text_channels, name)
                if ch is None:
                    ch = await guild.create_text_channel(
                        name, category=category, topic=topic, overwrites=ow, reason="TuneDrop server setup"
                    )
                    made.append(f"#{name}")
                else:
                    reused.append(f"#{name}")  # left untouched, so your own tweaks are kept
                channels[name] = ch

        campaigns = channels["💸・campaigns"]
        review = channels["📥・submissions-review"]
        await self.bot.db.save_settings(guild.id, campaigns.id, review.id, staff.id)
        await self.bot.db.set_creator_role(guild.id, creator.id)
        await self.bot.db.set_backup_channel(guild.id, channels["🗄️・backups"].id)

        # Post welcome + rules once (skip if the bot already posted there).
        welcome, rules = channels["👋・welcome"], channels["📜・rules"]
        if not [m async for m in welcome.history(limit=10) if m.author == me]:
            view = discord.ui.View(timeout=None)
            view.add_item(CreatorRoleButton())
            await welcome.send(embed=welcome_embed(guild), view=view)
        if not [m async for m in rules.history(limit=10) if m.author == me]:
            await rules.send(embed=rules_embed())

        role_note = ""
        if me.top_role <= creator:
            role_note = (
                "\n⚠️ In Server Settings → Roles, drag my role **above Creator**, "
                "otherwise I can't hand out the role."
            )
        await interaction.followup.send(
            "✅ **Server is ready!**\n"
            f"Created: {', '.join(made) or 'nothing new'}\n"
            f"Already there: {', '.join(reused) or '—'}\n\n"
            f"Campaigns post in {campaigns.mention}, submissions arrive in {review.mention}, "
            f"and anyone with {staff.mention} can approve or reject.\n"
            f"Give yourself and your helpers the {staff.mention} role, then run `/campaign create`."
            + role_note,
            ephemeral=True,
        )
