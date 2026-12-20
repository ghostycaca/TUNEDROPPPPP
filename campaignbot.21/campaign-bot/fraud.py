"""Spots videos that look like they have bought or botted views.

Nothing here rejects a video by itself: a flag holds the video's earnings and asks
staff to look. Staff then clear it (earnings catch up) or revoke it (money goes
back into the pot).
"""
import config
from embeds import num


def check(info, previous: dict | None = None) -> str | None:
    """Returns a reason if the video looks suspicious, otherwise None.

    info      -- fresh VideoInfo from TikTok
    previous  -- the submission row as it was before this check (for spike detection)
    """
    if info is None or not info.views:
        return None

    if info.views >= config.FRAUD_MIN_VIEWS and info.engagement < config.FRAUD_MIN_ENGAGEMENT:
        return (
            f"Very low engagement: only {info.engagement:.2%} of {num(info.views)} viewers liked, "
            f"commented or shared (real videos are usually 2–15%)."
        )

    if previous and previous.get("views"):
        new_views = info.views - previous["views"]
        if new_views >= config.FRAUD_SPIKE_VIEWS:
            before = (previous.get("likes") or 0) + (previous.get("comments") or 0) + (previous.get("shares") or 0)
            after = info.likes + info.comments + info.shares
            new_eng = max(0, after - before)
            if new_eng / new_views < config.FRAUD_MIN_ENGAGEMENT / 2:
                return (
                    f"View spike: +{num(new_views)} views since the last check, "
                    f"but only +{num(new_eng)} likes, comments and shares."
                )
    return None


def engagement_line(info) -> str:
    return (
        f"❤️ {num(info.likes)} • 💬 {num(info.comments)} • 🔁 {num(info.shares)} "
        f"({info.engagement:.1%} engagement)"
    )
