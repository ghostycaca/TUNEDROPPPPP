import discord

import config

RED = 0xED4245
GREEN = 0x57F287
YELLOW = 0xFEE75C
BLURPLE = 0x5865F2
GREY = 0x4F545C


def money(x) -> str:
    x = float(x or 0)
    return f"${x:,.0f}" if x == int(x) else f"${x:,.2f}"


def num(x) -> str:
    return f"{int(x or 0):,}"


def footer(text: str | None = None) -> str:
    base = f"🎯 {config.BRAND_NAME} Campaigns"
    return f"{base} • {text}" if text else base


def campaign_embed(c: dict, joined: int | None = None) -> discord.Embed:
    ended = c["status"] != "active"
    e = discord.Embed(color=GREY if ended else RED)
    e.set_author(name="🔒 Campaign Ended" if ended else "💸 New Campaign Live")
    e.title = f"💰 Get Paid {money(c['cpm'])} CPM To Post {c['title']} on {c['platform']}!"[:256]

    intro = (
        "This campaign has ended. Thanks to everyone who took part!"
        if ended
        else "🚀 Click **Join** below and follow the campaign details to begin earning!"
    )
    e.description = f"{intro}\n\n🎬 **Brief**\n{c['brief']}"[:4096]

    pot = money(c["pot"])
    if c["spent"] > 0:
        pot += f"\n{money(max(0, c['pot'] - c['spent']))} left"
    e.add_field(name="💰 CPM (Pay Rate)", value=f"{money(c['cpm'])} / 1,000 views")
    e.add_field(name="🤑 Pot", value=pot)
    e.add_field(name="📱 Platform", value=c["platform"])
    e.add_field(name="⬇️ Min Views / Video", value=num(c["min_views"]))
    e.add_field(
        name="⬆️ Max Payout / Video", value=money(c["max_payout"]) if c["max_payout"] else "No cap"
    )
    e.add_field(name="💵 Payment Method", value=c["payment_method"])
    e.add_field(
        name="🗓️ End Date",
        value=f"{c['end_date']} or when pot's emptied — whichever comes first",
        inline=False,
    )
    if c["sound_url"]:
        e.add_field(
            name="🎵 Required Sound",
            value=f"[Use this exact sound]({c['sound_url']}) — submissions with a different sound are auto-rejected.",
            inline=False,
        )
    extra = f"{joined} creators joined" if joined else None
    e.set_footer(text=footer(extra if ended else "Tap Join below to start earning now!"))
    return e


def rules_embed(c: dict) -> discord.Embed:
    lines = [ln.strip() for ln in (c["rules"] or "").splitlines() if ln.strip()]
    lines = [ln if ln.startswith("•") else f"• {ln}" for ln in lines]
    if c["min_duration"]:
        lines.append(f"• Videos shorter than {c['min_duration']}s are auto-rejected.")
    return discord.Embed(title="❌ Rules", description="\n".join(lines)[:4096] or "• Follow the brief.", color=RED)


def submit_embed() -> discord.Embed:
    e = discord.Embed(
        title="🎥 Submit Your Video",
        description="✅ Posted your TikTok using the campaign sound?\n📤 Click below and drop the link to submit it for review.",
        color=RED,
    )
    e.set_footer(text=footer())
    return e


STATUS_ICON = {"pending": "⏳ Pending", "approved": "✅ Approved", "rejected": "❌ Rejected"}


def status_embed(c: dict, subs: list[dict], paypal: str | None) -> discord.Embed:
    e = discord.Embed(title=f"📈 Your status — {c['title']}", color=BLURPLE)
    if not subs:
        e.description = "You haven't submitted any videos for this campaign yet."
    else:
        rows = []
        for s in subs[:15]:
            line = f"**#{s['id']}** {STATUS_ICON[s['status']]} — [video]({s['url']})"
            if s["status"] == "approved":
                line += f" • {num(s['views'])} views • {money(s['earnings'])}"
                if s["flagged"]:
                    line += " • 🚩 on hold (under review)"
                if s["paid"] == 1:
                    line += " • 💸 paid"
                elif s["paid"] == 2:
                    line += " • 💸 payout sending"
            elif s["status"] == "rejected" and s["reason"]:
                line += f"\n  ↳ {s['reason']}"
            rows.append(line)
        e.description = "\n".join(rows)[:4096]
    total = sum(s["earnings"] for s in subs if s["status"] == "approved")
    e.add_field(name="Total earned", value=money(total))
    e.add_field(name="Pot left", value=money(max(0, c["pot"] - c["spent"])))
    e.add_field(name="PayPal", value=paypal or "Not set — use `/paypal`")
    e.set_footer(text=footer(f"Views refresh every {config.CHECK_INTERVAL_MINUTES} min"))
    return e


def review_embed(sub_id: int, c: dict, user: discord.abc.User, url: str, info, checks: list[str]) -> discord.Embed:
    e = discord.Embed(title=f"📥 New submission #{sub_id}", color=YELLOW, url=url)
    e.add_field(name="Campaign", value=f"#{c['id']} {c['title']}", inline=False)
    e.add_field(name="Creator", value=f"{user.mention} (`{user}`)")
    e.add_field(name="Link", value=f"[Open video]({url})")
    if info:
        e.add_field(name="TikTok account", value=f"@{info.author}" if info.author else "?")
        e.add_field(name="Views now", value=num(info.views))
        e.add_field(name="Length", value=f"{info.duration}s" if info.duration else "?")
    e.add_field(name="Auto-checks", value="\n".join(checks) or "—", inline=False)
    e.set_footer(text=footer("Approve to start tracking views"))
    return e
