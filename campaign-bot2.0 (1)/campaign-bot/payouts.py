"""The 'Pay all' flow: work out who gets what, ask for confirmation, send through PayPal.

Safety rules built in:
- Only people with Manage Server can pay, and they must press Confirm.
- Submissions are locked as 'sending' before PayPal is called, so they can never be paid twice.
- If PayPal clearly refuses, everything is unlocked again. If the answer is unclear
  (timeout, PayPal error 5xx), the batch stays locked until you check PayPal and run
  /payouts resolve, because retrying blindly could pay people twice.
- Flagged videos, creators without a PayPal email and tiny amounts are left out.
"""
import logging
import secrets
import time
from collections import defaultdict
from dataclasses import dataclass, field

import discord

import config
import embeds
import ui
from paypal import PayPalError

log = logging.getLogger("payouts")


@dataclass
class PayoutPlan:
    items: list[dict] = field(default_factory=list)  # {user_id, campaign_id, title, email, amount, sub_ids}
    no_email: list[dict] = field(default_factory=list)
    too_small: list[dict] = field(default_factory=list)
    held: dict = field(default_factory=dict)
    running: dict = field(default_factory=dict)

    @property
    def total(self) -> float:
        return round(sum(i["amount"] for i in self.items), 2)

    @property
    def sub_ids(self) -> list[int]:
        return sorted(sid for i in self.items for sid in i["sub_ids"])


async def build_plan(db, guild_id: int, cid: int | None) -> PayoutPlan:
    groups = defaultdict(lambda: {"amount": 0.0, "sub_ids": []})
    for r in await db.payable_submissions(guild_id, cid):
        g = groups[(r["user_id"], r["campaign_id"])]
        g.update(user_id=r["user_id"], campaign_id=r["campaign_id"], title=r["title"], email=r["paypal"])
        g["amount"] = round(g["amount"] + r["earnings"], 2)
        g["sub_ids"].append(r["id"])
    plan = PayoutPlan(held=await db.held_total(guild_id, cid), running=await db.running_unpaid(guild_id, cid))
    for g in groups.values():
        if not g["email"]:
            plan.no_email.append(g)
        elif g["amount"] < config.MIN_PAYOUT:
            plan.too_small.append(g)
        else:
            plan.items.append(g)
    plan.items.sort(key=lambda i: -i["amount"])
    return plan


def plan_embed(plan: PayoutPlan) -> discord.Embed:
    live = config.PAYPAL_MODE == "live"
    e = discord.Embed(
        title=f"💸 Send {embeds.money(plan.total)} to {_people(len(plan.items))}?",
        color=embeds.RED if live else embeds.YELLOW,
    )
    lines = [
        f"<@{i['user_id']}> — **{embeds.money(i['amount'])}** • #{i['campaign_id']} {i['title'][:30]} • {i['email']}"
        for i in plan.items[:20]
    ]
    if len(plan.items) > 20:
        lines.append(f"…and {len(plan.items) - 20} more")
    e.description = "\n".join(lines) or "Nobody to pay."
    skipped = []
    if plan.no_email:
        skipped.append(
            f"⚠️ {len(plan.no_email)} without a PayPal email ({embeds.money(sum(g['amount'] for g in plan.no_email))}): "
            + ", ".join(f"<@{g['user_id']}>" for g in plan.no_email[:10])
        )
    if plan.too_small:
        skipped.append(f"⏳ {len(plan.too_small)} under the {embeds.money(config.MIN_PAYOUT)} minimum, kept for next time")
    if plan.running and plan.running["amount"]:
        skipped.append(
            f"⏳ {embeds.money(plan.running['amount'])} in {plan.running['campaigns']} campaign(s) still running. "
            "Paid once they end, because paying now would stop those videos earning."
        )
    if plan.held and plan.held["n"]:
        skipped.append(f"🚩 {plan.held['n']} flagged videos on hold ({embeds.money(plan.held['amount'])})")
    if skipped:
        e.add_field(name="Left out", value="\n".join(skipped)[:1024], inline=False)
    e.add_field(
        name="Mode",
        value="🔴 **LIVE: this sends real money.**" if live else "🧪 Sandbox: test money only, nobody really gets paid.",
        inline=False,
    )
    e.set_footer(text=f"{config.PAYOUT_CURRENCY} • PayPal fees come out of your balance • This button expires in 5 minutes")
    return e


class ConfirmPayoutView(discord.ui.View):
    def __init__(self, bot, admin_id: int, guild_id: int, cid: int | None, plan: PayoutPlan):
        super().__init__(timeout=300)
        self.bot, self.admin_id, self.guild_id, self.cid = bot, admin_id, guild_id, cid
        self.snapshot = plan.sub_ids
        self.total = plan.total

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.admin_id:
            await interaction.response.send_message("Only the person who started this payout can confirm it.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Confirm and send", emoji="💸", style=discord.ButtonStyle.green)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(content="⏳ Sending payouts…", embed=None, view=None)
        text = await run_payout(self.bot, interaction, self.guild_id, self.cid, self.snapshot)
        await interaction.edit_original_response(content=text)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.grey)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(content="Cancelled. Nothing was sent.", embed=None, view=None)


async def run_payout(bot, interaction, guild_id, cid, snapshot) -> str:
    db = bot.db
    plan = await build_plan(db, guild_id, cid)
    if plan.sub_ids != snapshot:
        return "Amounts changed since you opened this (views were updated or someone was paid). Run `/payouts pay` again."
    if not plan.items:
        return "Nothing to pay."

    batch_id = f"TD-{guild_id}-{int(time.time())}-{secrets.token_hex(3)}"
    if await db.lock_for_payout(plan.sub_ids, batch_id) != len(plan.sub_ids):
        await db.finish_payout(batch_id, success=False)
        return "Some of these were changed at the same moment. Nothing was sent. Try `/payouts pay` again."
    await db.record_payout(batch_id, guild_id, interaction.user.id, plan.total, len(plan.items), config.PAYPAL_MODE)

    items = [
        {
            "email": i["email"],
            "amount": i["amount"],
            "note": f"{config.BRAND_NAME} payout for '{i['title']}'. Thanks for posting!",
            "item_id": f"{i['campaign_id']}-{i['user_id']}",
        }
        for i in plan.items
    ]
    try:
        header = await bot.paypal.send_payout(
            batch_id, items, config.PAYOUT_CURRENCY,
            subject=f"You've been paid by {config.BRAND_NAME}! 💸",
            message=f"Thanks for posting in our campaign. Here's your {config.BRAND_NAME} payout.",
        )
    except PayPalError as e:
        if e.definitely_not_sent:
            await db.finish_payout(batch_id, success=False)
            return f"❌ PayPal refused the payout, so nothing was sent and nobody is marked as paid.\n`{e}`"
        await db.set_payout_status(batch_id, "UNKNOWN")
        return _unknown_text(batch_id, e)
    except Exception as e:  # timeout / connection dropped: PayPal may or may not have received it
        log.exception("Payout %s: unclear result", batch_id)
        await db.set_payout_status(batch_id, "UNKNOWN")
        return _unknown_text(batch_id, e)

    await db.finish_payout(batch_id, success=True, paypal_id=header.get("payout_batch_id"),
                           status=header.get("batch_status", "PENDING"))
    if config.PAYPAL_MODE == "live":
        for i in plan.items:
            await ui.notify_user(
                bot, i["campaign_id"], i["user_id"],
                f"💸 You've been paid **{embeds.money(i['amount'])}** for **{i['title']}**! "
                f"It's on its way to your PayPal ({i['email']}).",
            )
    note = "" if config.PAYPAL_MODE == "live" else "\n🧪 Sandbox mode: this was test money, and creators weren't messaged."
    return (
        f"✅ Sent **{embeds.money(plan.total)}** to {_people(len(plan.items))}. "
        f"PayPal status: {header.get('batch_status', 'PENDING')}. Check progress with `/payouts batches`.{note}"
    )


def _people(n: int) -> str:
    return f"{n} creator" if n == 1 else f"{n} creators"


def _unknown_text(batch_id, err) -> str:
    return (
        f"⚠️ I couldn't confirm whether PayPal received payout `{batch_id}` ({err}).\n"
        "To be safe, these creators stay locked so they can't be paid twice. "
        "Check **Activity** in your PayPal account, then run:\n"
        f"• `/payouts resolve batch_id:{batch_id} outcome:sent` if the money went out\n"
        f"• `/payouts resolve batch_id:{batch_id} outcome:failed` if it didn't, so you can try again"
    )
