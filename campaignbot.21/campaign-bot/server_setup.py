"""/build-server: creates the whole campaign server in one command.

New members only see START HERE and #help. Pressing Verify in #welcome and proving
a TikTok account is theirs gives them the Creator role, which unlocks the campaigns
and community channels.

Running it again only adds what's missing. Existing channels keep their permissions,
unless you choose refresh_permissions, which resets them to this layout (use that
once to switch a server built by an older version over to verification).
"""
import discord
from discord import app_commands
from discord.ext import commands

import config
import embeds
from verify import verify_view

STAFF_ROLE = f"{config.BRAND_NAME} Staff"
CREATOR_ROLE = "Creator"

# Who can see and post in each kind of channel:
#   public    - everyone reads, only staff and the bot post (welcome, rules, announcements)
#   help      - everyone reads and posts, so unverified people can ask for help
#   campaigns - verified creators read; they talk inside their private campaign threads
#   creators  - verified creators read, only staff and the bot post (payouts)
#   community - verified creators read and chat
#   staff     - hidden from everyone except staff and the bot
LAYOUT = [
    ("📢 START HERE", [
        ("👋・welcome", "public", "Start here: verify your TikTok to unlock the campaigns"),
        ("📜・rules", "public", "Server and campaign rules"),
        ("📣・announcements", "public", "News and updates"),
        ("❓・help", "help", "Stuck verifying or have a question? Ask here"),
    ]),
    ("💸 CAMPAIGNS", [
        ("💸・campaigns", "campaigns", "Live paid campaigns. Press Join to start earning"),
        ("🧾・payouts", "creators", "Payout proof and payment updates"),
    ]),
    ("💬 COMMUNITY", [
        ("💬・general", "community", "Chat with other creators"),
        ("🏆・wins", "community", "Share your best-performing videos"),
    ]),
    ("🔒 STAFF", [
        ("📥・submissions-review", "staff", "New video submissions to approve or reject"),
        ("🛠️・staff-chat", "staff", "Staff only"),
        ("🗄️・backups", "staff", "Daily database backups. Contains PayPal emails, so staff only"),
    ]),
]

# Channels the bot remembers by ID, so renaming them never makes /build-server create a second one.
REMEMBERED = {"💸・campaigns": "campaign_channel_id", "📥・submissions-review": "review_channel_id",
              "🗄️・backups": "backup_channel_id"}


def _norm(name: str) -> str:
    """Discord may drop invisible emoji modifiers from names; compare without them."""
    return name.replace("\ufe0f", "").strip().lower()


def find_named(items, name):
    target = _norm(name)
    return next((x for x in items if _norm(x.name) == target), None)


def overwrites_for(kind, guild: discord.Guild, staff: discord.Role, creator: discord.Role):
    everyone, me = guild.default_role, guild.me
    P = discord.PermissionOverwrite
    bot_perms = P(
        view_channel=True, send_messages=True, embed_links=True, attach_files=True,
        read_message_history=True, manage_threads=True, create_private_threads=True,
        send_messages_in_threads=True, mention_everyone=True,
    )
    staff_perms = P(view_channel=True, send_messages=True, read_message_history=True)
    hidden = P(view_channel=False)
    read_only = dict(send_messages=False, add_reactions=True, create_public_threads=False, create_private_threads=False)

    if kind == "public":
        return {everyone: P(view_channel=True, **read_only), staff: staff_perms, me: bot_perms}
    if kind == "help":
        return {everyone: P(view_channel=True, send_messages=True), staff: staff_perms, me: bot_perms}
    if kind == "campaigns":
        return {everyone: hidden, creator: P(view_channel=True, send_messages_in_threads=True, **read_only),
                staff: staff_perms, me: bot_perms}
    if kind == "creators":
        return {everyone: hidden, creator: P(view_channel=True, **read_only), staff: staff_perms, me: bot_perms}
    if kind == "community":
        return {everyone: hidden, creator: P(view_channel=True, send_messages=True), staff: staff_perms,
                me: bot_perms}
    return {everyone: hidden, staff: staff_perms, me: bot_perms}  # staff


def welcome_embed(guild):
    e = discord.Embed(
        title=f"👋 Welcome to {config.BRAND_NAME}",
        description=(
            "Get paid to post TikToks with the sounds artists want pushed.\n\n"
            "**Unlock the campaigns**\n"
            "1️⃣ Press **✅ Verify** below and type your TikTok username\n"
            "2️⃣ Put the code you get in your TikTok bio\n"
            "3️⃣ Press **I've added the code**. You get the **Creator** role and the campaigns appear\n\n"
            "**Then start earning**\n"
            "4️⃣ Set your PayPal with `/paypal`\n"
            "5️⃣ Press **🚀 Join** on a campaign\n"
            "6️⃣ Post your video with the exact sound, then press **📤 Submit Video**\n"
            "7️⃣ Once approved, your views are tracked automatically and you earn per 1,000 views\n\n"
            "Stuck? Ask in the help channel. Check your progress any time with **📈 Status** or `/earnings`."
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
            "• Verify your own TikTok. Only videos from your verified accounts count.\n"
            "• Use the exact sound linked in the campaign; other sounds are auto-rejected.\n"
            "• Follow the brief. Content must be original.\n"
            "• No bought views, bots or view farms. Fake views = removed from all campaigns, no payout.\n"
            "• One video can't be submitted twice.\n"
            "• Payouts go out after the campaign ends, to the PayPal you set with `/paypal`.\n"
            "• Staff decisions on submissions are final."
        ),
        color=embeds.RED,
    )


async def _post_or_update(channel, me, **content):
    """Edit the bot's own message in a channel, or post one if there isn't one yet."""
    async for m in channel.history(limit=20):
        if m.author == me:
            await m.edit(**content)
            return "updated"
    await channel.send(**content)
    return "posted"


class ServerSetup(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="build-server", description="Create the channels, roles, verification and permissions")
    @app_commands.describe(
        refresh_permissions="Reset permissions on existing channels to the verified-creator layout (use once after updating)"
    )
    @app_commands.default_permissions(administrator=True)
    @app_commands.guild_only()
    async def build_server(self, interaction: discord.Interaction, refresh_permissions: bool = False):
        guild = interaction.guild
        me = guild.me
        if not (me.guild_permissions.manage_channels and me.guild_permissions.manage_roles):
            return await interaction.response.send_message(
                "I need the **Manage Channels** and **Manage Roles** permissions for this. "
                "Re-invite me with the link in the README, or give my role those permissions.",
                ephemeral=True,
            )
        await interaction.response.defer(ephemeral=True, thinking=True)
        made, reused, refreshed = [], [], []
        known = await self.bot.db.get_settings(guild.id) or {}

        async def get_role(known_key, name, **kw):
            role = guild.get_role(known.get(known_key) or 0) or find_named(guild.roles, name)
            if role:
                reused.append(f"@{role.name}")
                return role
            made.append(f"@{name}")
            return await guild.create_role(name=name, reason="TuneDrop server setup", **kw)

        staff = await get_role("admin_role_id", STAFF_ROLE, colour=discord.Colour(embeds.RED), hoist=True)
        creator = await get_role("creator_role_id", CREATOR_ROLE, colour=discord.Colour(0xFF4D8D), mentionable=False)

        channels = {}
        for cat_name, chans in LAYOUT:
            category = find_named(guild.categories, cat_name)
            if category is None:
                category = await guild.create_category(cat_name, reason="TuneDrop server setup")
                made.append(cat_name)
            for name, kind, topic in chans:
                ow = overwrites_for(kind, guild, staff, creator)
                ch = None
                if name in REMEMBERED and known.get(REMEMBERED[name]):
                    ch = guild.get_channel(known[REMEMBERED[name]])
                ch = ch or find_named(guild.text_channels, name)
                if ch is None:
                    ch = await guild.create_text_channel(
                        name, category=category, topic=topic, overwrites=ow, reason="TuneDrop server setup"
                    )
                    made.append(f"#{name}")
                elif refresh_permissions:
                    await ch.edit(category=category, overwrites=ow, topic=topic,
                                  reason="TuneDrop: switch to verified-creator layout")
                    refreshed.append(f"#{ch.name}")
                else:
                    reused.append(f"#{ch.name}")  # left untouched, so your own tweaks are kept
                channels[name] = ch

        campaigns = channels["💸・campaigns"]
        review = channels["📥・submissions-review"]
        await self.bot.db.save_settings(guild.id, campaigns.id, review.id, staff.id)
        await self.bot.db.set_creator_role(guild.id, creator.id)
        await self.bot.db.set_backup_channel(guild.id, channels["🗄️・backups"].id)

        # The welcome post always gets the current text and the Verify button (old posts are replaced).
        await _post_or_update(channels["👋・welcome"], me, embed=welcome_embed(guild), view=verify_view())
        await _post_or_update(channels["📜・rules"], me, embed=rules_embed())

        notes = []
        if me.top_role <= creator:
            notes.append("⚠️ In Server Settings → Roles, drag my role **above Creator**, otherwise I can't give it "
                         "to people who verify.")
        if not refresh_permissions and reused and not made:
            notes.append("Built by an older version? Run `/build-server refresh_permissions:True` once to hide the "
                         "campaigns and community channels until people verify.")
        notes.append("People who got Creator from the old \"Become a Creator\" button keep it until you remove it. "
                     "They still have to verify before they can join or submit.")
        await interaction.followup.send(
            "✅ **Server is ready!**\n"
            f"Created: {', '.join(made) or 'nothing new'}\n"
            + (f"Permissions reset: {', '.join(refreshed)}\n" if refreshed else "")
            + f"Already there: {', '.join(reused) or '—'}\n\n"
            f"New members see the welcome, rules, announcements and help channels. Pressing **Verify** in the welcome "
            f"channel gives them {creator.mention} and unlocks {campaigns.mention}.\n"
            f"Give yourself and your helpers {staff.mention}, then run `/campaign create`.\n\n"
            + "\n".join(notes),
            ephemeral=True,
        )
