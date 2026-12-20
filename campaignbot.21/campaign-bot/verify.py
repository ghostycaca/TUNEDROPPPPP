"""Verification: a member proves a TikTok account is theirs and gets the Creator role.

The Creator role means "verified TikTok creator", so it's never handed out any other
way. The same steps work from the Verify button in #welcome and from /tiktok link + verify.
"""
import logging
import secrets

import discord

import config
import embeds
from tiktok import clean_username

log = logging.getLogger("verify")


# --------------------------------------------------------------------------
# Creator role
# --------------------------------------------------------------------------
async def creator_role(bot, guild: discord.Guild) -> discord.Role | None:
    s = await bot.db.get_settings(guild.id)
    return guild.get_role(s["creator_role_id"]) if s and s.get("creator_role_id") else None


async def grant_creator(bot, member: discord.Member) -> str:
    """Give the Creator role. Returns a line for the reply ('' if all went fine)."""
    role = await creator_role(bot, member.guild)
    if role is None:
        return "\n⚠️ The Creator role isn't set up yet. Ask an admin to run `/build-server`."
    if role in member.roles:
        return ""
    try:
        await member.add_roles(role, reason="Verified a TikTok account")
        return ""
    except discord.Forbidden:
        return ("\n⚠️ I couldn't give you the Creator role. An admin needs to drag my role above "
                "Creator in Server Settings → Roles.")


async def remove_creator_if_unverified(bot, member: discord.Member):
    """After unlinking: no verified accounts left means no Creator role."""
    if await bot.db.user_tiktoks(member.id, verified_only=True):
        return
    role = await creator_role(bot, member.guild)
    if role and role in member.roles:
        try:
            await member.remove_roles(role, reason="No verified TikTok account left")
        except discord.Forbidden:
            pass


# --------------------------------------------------------------------------
# The two steps, shared by buttons and slash commands
# --------------------------------------------------------------------------
async def start_link(bot, member: discord.Member, username: str):
    """Step 1. Returns (embed or None, error text or None, cleaned username)."""
    db = bot.db
    name = clean_username(username)
    if not name:
        return None, "That doesn't look like a TikTok username. Use the part after the @, e.g. `yourname`.", None
    existing = await db.get_tiktok(name)
    if existing and existing["verified"] and existing["user_id"] != member.id:
        return None, f"@{name} is already verified by someone else. If it's yours, ask staff in #help.", name
    if existing and existing["verified"]:
        return None, "already", name
    if len(await db.user_tiktoks(member.id, verified_only=True)) >= config.MAX_TIKTOK_ACCOUNTS:
        return None, (f"You can link up to {config.MAX_TIKTOK_ACCOUNTS} accounts. "
                      "Remove one with `/tiktok unlink` first."), name
    code = "TD-" + secrets.token_hex(3).upper()
    await db.start_tiktok_link(member.id, name, code)
    e = discord.Embed(title=f"🔗 Verify @{name}", color=embeds.BLURPLE)
    e.description = (
        "**1.** Open TikTok → your profile → **Edit profile** → **Bio**\n"
        f"**2.** Add this code anywhere in your bio and save:\n# `{code}`\n"
        "**3.** Press **I've added the code** below\n\n"
        "TikTok can take a minute to show a new bio. You can remove the code once you're verified."
    )
    e.set_footer(text=embeds.footer(f"Your account must be public while we check • {name}"))
    return e, None, name


async def check_link(bot, member: discord.Member, username: str) -> tuple[bool, str]:
    """Step 2: look for the code in the bio. Returns (verified, message)."""
    db = bot.db
    name = clean_username(username)
    row = await db.get_tiktok(name) if name else None
    if not row or row["user_id"] != member.id:
        return False, "Start again with the **Verify** button (or `/tiktok link`) for that account."
    if row["verified"]:
        note = await grant_creator(bot, member)
        return True, f"✅ @{name} is already verified.{note}"
    bio = await bot.tiktok.fetch_bio(name)
    if bio is None:
        return False, ("I couldn't load that profile right now. Check the username is right and the account is "
                       "public, wait a minute and press the button again. If it keeps failing, ask in #help.")
    if row["code"].lower() not in bio.lower():
        return False, (f"I can't see `{row['code']}` in @{name}'s bio yet. Save your bio, wait a minute, "
                       "then press the button again.")
    await db.verify_tiktok(member.id, name)
    note = await grant_creator(bot, member)
    return True, (f"🎉 **You're verified as @{name}!** You now have the **Creator** role and can see the "
                  "campaigns. Set your PayPal with `/paypal`, then press **Join** on a campaign. "
                  f"You can remove the code from your bio now.{note}")


# --------------------------------------------------------------------------
# Buttons and the username pop-up
# --------------------------------------------------------------------------
def verify_view() -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(VerifyButton())
    return view


async def open_verify(interaction: discord.Interaction):
    bot = interaction.client
    accounts = await bot.db.user_tiktoks(interaction.user.id, verified_only=True)
    if accounts:
        note = await grant_creator(bot, interaction.user)
        names = ", ".join(f"@{a['username']}" for a in accounts)
        return await interaction.response.send_message(
            f"✅ You're already verified ({names}).{note}\nTo add another account, use `/tiktok link`.",
            ephemeral=True,
        )
    await interaction.response.send_modal(VerifyModal())


class VerifyButton(discord.ui.DynamicItem[discord.ui.Button], template=r"verify:start"):
    def __init__(self):
        super().__init__(
            discord.ui.Button(label="Verify", emoji="✅", style=discord.ButtonStyle.green, custom_id="verify:start")
        )

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls()

    async def callback(self, interaction: discord.Interaction):
        await open_verify(interaction)


class LegacyCreatorButton(discord.ui.DynamicItem[discord.ui.Button], template=r"role:creator"):
    """The old 'Become a Creator' button from earlier versions now starts verification instead."""

    def __init__(self):
        super().__init__(
            discord.ui.Button(label="Verify", emoji="✅", style=discord.ButtonStyle.green, custom_id="role:creator")
        )

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls()

    async def callback(self, interaction: discord.Interaction):
        await open_verify(interaction)


class VerifyModal(discord.ui.Modal, title="Verify your TikTok"):
    username = discord.ui.TextInput(label="Your TikTok username", placeholder="@yourname", max_length=40)

    async def on_submit(self, interaction: discord.Interaction):
        embed, error, name = await start_link(interaction.client, interaction.user, self.username.value)
        if error == "already":
            ok, msg = await check_link(interaction.client, interaction.user, name)
            return await interaction.response.send_message(msg, ephemeral=True)
        if error:
            return await interaction.response.send_message(error, ephemeral=True)
        view = discord.ui.View(timeout=None)
        view.add_item(CheckCodeButton(name))
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


class CheckCodeButton(discord.ui.DynamicItem[discord.ui.Button], template=r"verify:check:(?P<name>[a-z0-9._]{2,24})"):
    def __init__(self, name: str):
        super().__init__(
            discord.ui.Button(label="I've added the code", emoji="🔍", style=discord.ButtonStyle.blurple,
                              custom_id=f"verify:check:{name}")
        )
        self.name = name

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["name"])

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        ok, msg = await check_link(interaction.client, interaction.user, self.name)
        await interaction.followup.send(msg, ephemeral=True)


DYNAMIC_ITEMS = (VerifyButton, LegacyCreatorButton, CheckCodeButton)
