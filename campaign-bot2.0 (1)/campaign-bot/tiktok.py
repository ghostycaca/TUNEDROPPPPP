"""TikTok video lookups: view count, sound ID, length and author.

TikTok has no free official API for other people's video stats, so this uses
two unofficial sources and falls back from one to the other:
  1. tikwm.com's public API (fast, free, rate-limited to roughly 1 request/second)
  2. reading the stats straight out of the TikTok video page
If both fail, the bot still works: you can enter views by hand with /submission setviews.
"""
import json
import logging
import re
from dataclasses import dataclass

import aiohttp
from yarl import URL

log = logging.getLogger("tiktok")

TIKWM_API = "https://www.tikwm.com/api/"
TIKWM_USER_API = "https://www.tikwm.com/api/user/info"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)
TIKTOK_URL_RE = re.compile(r"^https?://([a-z]+\.)?tiktok\.com/\S+$", re.I)
VIDEO_ID_RE = re.compile(r"/(?:video|photo)/(\d+)")
MUSIC_ID_RE = re.compile(r"(\d{12,})")
USERNAME_RE = re.compile(r"^[a-z0-9._]{2,24}$")


@dataclass
class VideoInfo:
    video_id: str | None
    views: int
    music_id: str | None
    duration: int | None  # seconds
    author: str | None
    create_time: int | None
    likes: int = 0
    comments: int = 0
    shares: int = 0

    @property
    def engagement(self) -> float:
        """(likes + comments + shares) / views. Real videos usually sit between 2% and 15%."""
        return (self.likes + self.comments + self.shares) / self.views if self.views else 0.0


def is_tiktok_url(url: str) -> bool:
    return bool(TIKTOK_URL_RE.match(url.strip()))


def is_tiktok_host(url: str) -> bool:
    """True only for tiktok.com itself or its subdomains (www., vm., vt., m.)."""
    try:
        host = (URL(url).host or "").lower()
    except ValueError:
        return False
    return URL(url).scheme in ("http", "https") and (host == "tiktok.com" or host.endswith(".tiktok.com"))


def video_id_from_url(url: str) -> str | None:
    m = VIDEO_ID_RE.search(url)
    return m.group(1) if m else None


def music_id_from_url(url: str | None) -> str | None:
    """Pulls the sound ID out of a link like tiktok.com/music/Sleigh-Ride-7123456789012345678."""
    if not url:
        return None
    m = MUSIC_ID_RE.search(url.split("?")[0])
    return m.group(1) if m else None


def clean_username(name: str) -> str | None:
    """'@Rodney.Ghosty ' -> 'rodney.ghosty'. None if it can't be a TikTok username."""
    name = name.strip().lstrip("@").lower()
    if "tiktok.com/@" in name:
        name = name.split("tiktok.com/@", 1)[1].split("/")[0].split("?")[0]
    return name if USERNAME_RE.match(name) else None


def _s(v):
    return str(v) if v not in (None, "", 0) else None


class TikTokClient:
    def __init__(self, session: aiohttp.ClientSession):
        self.session = session
        self.timeout = aiohttp.ClientTimeout(total=20)

    async def fetch(self, url: str) -> VideoInfo | None:
        for source in (self._from_tikwm, self._from_page):
            try:
                info = await source(url)
                if info:
                    return info
            except Exception as e:  # network errors, layout changes, bad JSON...
                log.warning("%s failed for %s: %s", source.__name__, url, e)
        return None

    async def _from_tikwm(self, url: str) -> VideoInfo | None:
        async with self.session.post(
            TIKWM_API, data={"url": url, "hd": "0"}, headers={"User-Agent": UA}, timeout=self.timeout
        ) as r:
            js = await r.json(content_type=None)
        if js.get("code") != 0 or not js.get("data"):
            return None
        d = js["data"]
        music = d.get("music_info") or {}
        return VideoInfo(
            video_id=_s(d.get("id")) or video_id_from_url(url),
            views=int(d.get("play_count") or 0),
            music_id=_s(music.get("id")),
            duration=d.get("duration"),
            author=(d.get("author") or {}).get("unique_id"),
            create_time=d.get("create_time"),
            likes=int(d.get("digg_count") or 0),
            comments=int(d.get("comment_count") or 0),
            shares=int(d.get("share_count") or 0),
        )

    async def _get_tiktok_page(self, url: str) -> dict | None:
        """Load a tiktok.com page and return its embedded data.

        Redirects are followed by hand and only ever to tiktok.com, so a trick link
        can't bounce your computer to someone else's site.
        """
        headers = {"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"}
        html = None
        for _ in range(5):
            if not is_tiktok_host(url):
                log.warning("Refusing to fetch non-TikTok address: %s", url)
                return None
            async with self.session.get(url, headers=headers, allow_redirects=False, timeout=self.timeout) as r:
                if r.status in (301, 302, 303, 307, 308) and r.headers.get("Location"):
                    url = str(r.url.join(URL(r.headers["Location"])))
                    continue
                html = await r.text()
                break
        if html is None:
            return None
        m = re.search(r'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>', html, re.S)
        if not m:
            return None
        return json.loads(m.group(1)).get("__DEFAULT_SCOPE__", {})

    async def _from_page(self, url: str) -> VideoInfo | None:
        data = await self._get_tiktok_page(url)
        if not data:
            return None
        item = data["webapp.video-detail"]["itemInfo"]["itemStruct"]
        stats = item.get("stats") or {}
        return VideoInfo(
            video_id=_s(item.get("id")),
            views=int(stats["playCount"]),
            music_id=_s((item.get("music") or {}).get("id")),
            duration=(item.get("video") or {}).get("duration"),
            author=(item.get("author") or {}).get("uniqueId"),
            create_time=int(item.get("createTime") or 0) or None,
            likes=int(stats.get("diggCount") or 0),
            comments=int(stats.get("commentCount") or 0),
            shares=int(stats.get("shareCount") or 0),
        )

    # ---- profiles (for account linking) -----------------------------------
    async def fetch_bio(self, username: str) -> str | None:
        """The profile bio of a TikTok account, or None if it couldn't be read."""
        for source in (self._bio_from_tikwm, self._bio_from_page):
            try:
                bio = await source(username)
                if bio is not None:
                    return bio
            except Exception as e:
                log.warning("%s failed for @%s: %s", source.__name__, username, e)
        return None

    async def _bio_from_tikwm(self, username: str) -> str | None:
        async with self.session.get(
            TIKWM_USER_API, params={"unique_id": username}, headers={"User-Agent": UA}, timeout=self.timeout
        ) as r:
            js = await r.json(content_type=None)
        if js.get("code") != 0:
            return None
        return ((js.get("data") or {}).get("user") or {}).get("signature") or ""

    async def _bio_from_page(self, username: str) -> str | None:
        data = await self._get_tiktok_page(f"https://www.tiktok.com/@{username}")
        if not data:
            return None
        user = data["webapp.user-detail"]["userInfo"]["user"]
        return user.get("signature") or ""
