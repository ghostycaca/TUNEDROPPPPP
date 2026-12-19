"""Builds a branded, self-contained HTML campaign report to send to the artist or label.

It only shows results (views, videos, engagement, cost per 1,000 views), never
creator payouts, PayPal emails or Discord names.
"""
import datetime as dt
import html
import re

import config

PINK = "#FF4D8D"
DARK = "#14121F"

LOGO = (
    '<svg viewBox="-40 -6 80 112" width="34" height="46" aria-hidden="true">'
    f'<path d="M0 0 C12 20 36 42 36 65 A36 36 0 0 1 -36 65 C-36 42 -12 20 0 0Z" fill="{PINK}"/>'
    '<rect x="-19" y="48" width="38" height="8" rx="2" fill="#fff"/>'
    '<rect x="-4" y="55" width="8" height="30" rx="1" fill="#fff"/></svg>'
)


def _num(n) -> str:
    n = int(n or 0)
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M".replace(".0M", "M")
    if n >= 10_000:
        return f"{n / 1000:.0f}K"
    return f"{n:,}"


def _money(x) -> str:
    x = float(x or 0)
    return f"${x:,.0f}" if x >= 100 else f"${x:,.2f}"


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:50] or "campaign"


def build_report(c: dict, rows: list[dict], client_budget: float | None = None) -> str:
    e = html.escape
    views = sum(r["views"] for r in rows)
    eng = sum(r["likes"] + r["comments"] + r["shares"] for r in rows)
    creators = len({r["user_id"] for r in rows})
    budget = client_budget if client_budget else c["spent"]
    cpm = budget / views * 1000 if views else 0
    eng_rate = eng / views if views else 0
    start = dt.datetime.fromtimestamp(c["created_at"], dt.timezone.utc).date()
    end = dt.date.fromisoformat(c["end_date"])
    updated = max((r["last_checked"] or 0 for r in rows), default=0)
    updated_txt = (
        dt.datetime.fromtimestamp(updated, dt.timezone.utc).strftime("%d %b %Y, %H:%M UTC") if updated else "—"
    )
    status = "Live" if c["status"] == "active" else "Completed"

    tiles = [
        ("Total views", _num(views)),
        ("Videos posted", f"{len(rows):,}"),
        ("Creators", f"{creators:,}"),
        ("Avg views per video", _num(views / len(rows)) if rows else "0"),
        ("Engagement rate", f"{eng_rate:.1%}"),
        ("Cost per 1,000 views", _money(cpm) if views else "—"),
    ]
    tiles_html = "".join(f'<div class="tile"><div class="k">{e(k)}</div><div class="v">{e(v)}</div></div>' for k, v in tiles)

    # Horizontal bar chart of the top 10 videos.
    top = rows[:10]
    chart = ""
    if top:
        mx = max(r["views"] for r in top) or 1
        bar_h, gap, label_w, w = 26, 10, 150, 720
        h = len(top) * (bar_h + gap)
        bars = []
        for i, r in enumerate(top):
            y = i * (bar_h + gap)
            bw = max(4, (w - label_w - 70) * r["views"] / mx)
            name = e("@" + r["tiktok_author"]) if r["tiktok_author"] else f"Video {i + 1}"
            bars.append(
                f'<text x="{label_w - 10}" y="{y + bar_h * 0.68}" text-anchor="end" class="lbl">{name}</text>'
                f'<rect x="{label_w}" y="{y}" width="{bw:.1f}" height="{bar_h}" rx="5" fill="{PINK}"/>'
                f'<text x="{label_w + bw + 8:.1f}" y="{y + bar_h * 0.68}" class="val">{_num(r["views"])}</text>'
            )
        chart = (
            f'<h2>Top videos by views</h2><svg class="chart" viewBox="0 0 {w} {h}" role="img" '
            f'aria-label="Views of the top {len(top)} videos">{"".join(bars)}</svg>'
        )

    table_rows = []
    for i, r in enumerate(rows[:50], 1):
        name = e("@" + r["tiktok_author"]) if r["tiktok_author"] else "—"
        er = (r["likes"] + r["comments"] + r["shares"]) / r["views"] if r["views"] else 0
        table_rows.append(
            f"<tr><td>{i}</td><td>{name}</td><td class='n'>{r['views']:,}</td><td class='n'>{r['likes']:,}</td>"
            f"<td class='n'>{r['comments']:,}</td><td class='n'>{r['shares']:,}</td><td class='n'>{er:.1%}</td>"
            f"<td><a href=\"{e(r['url'])}\" target=\"_blank\" rel=\"noopener\">Watch</a></td></tr>"
        )
    table = (
        "<h2>All videos</h2><div class='tw'><table><thead><tr><th>#</th><th>Creator</th><th class='n'>Views</th>"
        "<th class='n'>Likes</th><th class='n'>Comments</th><th class='n'>Shares</th><th class='n'>Engagement</th>"
        f"<th></th></tr></thead><tbody>{''.join(table_rows)}</tbody></table></div>"
        if rows else "<p class='muted'>No approved videos yet.</p>"
    )
    budget_line = (
        f"Budget {_money(budget)}" if client_budget else f"Creator budget used {_money(c['spent'])} of {_money(c['pot'])}"
    )

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(c['title'])} — {e(config.BRAND_NAME)} campaign report</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;background:{DARK};color:#F4F2FA;font:16px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}}
.wrap{{max-width:880px;margin:0 auto;padding:40px 24px 56px}}
header{{display:flex;align-items:center;gap:14px;margin-bottom:28px}}
.brand{{font-weight:700;font-size:20px;letter-spacing:.2px}}.brand small{{display:block;font-weight:400;font-size:13px;color:#A9A3BD}}
h1{{font-size:30px;line-height:1.2;margin:0 0 6px}}.meta{{color:#A9A3BD;font-size:14px;margin-bottom:28px}}
.pill{{display:inline-block;background:{PINK}22;color:{PINK};border-radius:99px;padding:2px 10px;font-size:13px;font-weight:600;margin-right:8px}}
.tiles{{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin-bottom:36px}}
@media(max-width:620px){{.tiles{{grid-template-columns:repeat(2,1fr)}}}}
.tile{{background:#1E1B2C;border:1px solid #2C2840;border-radius:14px;padding:16px 18px}}
.tile .k{{color:#A9A3BD;font-size:13px}}.tile .v{{font-size:28px;font-weight:700;margin-top:2px}}
.tile:first-child .v{{color:{PINK}}}
h2{{font-size:18px;margin:34px 0 14px}}.chart{{width:100%;height:auto}}
.lbl{{fill:#D9D5E6;font-size:13px}}.val{{fill:#A9A3BD;font-size:13px}}
.tw{{overflow-x:auto}}table{{width:100%;border-collapse:collapse;font-size:14px}}
th,td{{padding:9px 10px;border-bottom:1px solid #2C2840;text-align:left;white-space:nowrap}}th{{color:#A9A3BD;font-weight:600}}
.n{{text-align:right;font-variant-numeric:tabular-nums}}a{{color:{PINK};text-decoration:none}}a:hover{{text-decoration:underline}}
.muted{{color:#A9A3BD}}footer{{margin-top:40px;color:#7E7894;font-size:13px}}
</style></head><body><div class="wrap">
<header>{LOGO}<div class="brand">{e(config.BRAND_NAME)}<small>Campaign report</small></div></header>
<h1>{e(c['title'])}</h1>
<div class="meta"><span class="pill">{status}</span>{e(c['platform'])} • {start:%d %b %Y} – {end:%d %b %Y} • {budget_line}</div>
<div class="tiles">{tiles_html}</div>
{chart}
{table}
<footer>Views and engagement checked directly on {e(c['platform'])} by {e(config.BRAND_NAME)}. Last updated {updated_txt}.
Videos flagged for suspicious views are left out of this report.</footer>
</div></body></html>"""
