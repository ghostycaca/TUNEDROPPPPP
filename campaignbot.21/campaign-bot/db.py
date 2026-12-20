import asyncio
import time

import aiosqlite

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    guild_id            INTEGER PRIMARY KEY,
    campaign_channel_id INTEGER,
    review_channel_id   INTEGER,
    admin_role_id       INTEGER,
    creator_role_id     INTEGER,
    backup_channel_id   INTEGER
);

CREATE TABLE IF NOT EXISTS campaigns (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id       INTEGER NOT NULL,
    title          TEXT NOT NULL,
    brief          TEXT NOT NULL,
    rules          TEXT NOT NULL,
    cpm            REAL NOT NULL,
    pot            REAL NOT NULL,
    spent          REAL NOT NULL DEFAULT 0,
    platform       TEXT NOT NULL DEFAULT 'TikTok',
    min_views      INTEGER NOT NULL DEFAULT 0,
    max_payout     REAL NOT NULL DEFAULT 0,
    min_duration   INTEGER NOT NULL DEFAULT 0,
    payment_method TEXT NOT NULL DEFAULT 'PayPal',
    end_date       TEXT NOT NULL,
    sound_url      TEXT,
    sound_id       TEXT,
    status         TEXT NOT NULL DEFAULT 'active',
    channel_id     INTEGER,
    message_id     INTEGER,
    created_at     INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS participants (
    campaign_id INTEGER NOT NULL,
    user_id     INTEGER NOT NULL,
    thread_id   INTEGER,
    joined_at   INTEGER NOT NULL,
    left_campaign INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (campaign_id, user_id)
);

CREATE TABLE IF NOT EXISTS submissions (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    campaign_id       INTEGER NOT NULL,
    user_id           INTEGER NOT NULL,
    url               TEXT NOT NULL,
    video_id          TEXT,
    tiktok_author     TEXT,
    status            TEXT NOT NULL DEFAULT 'pending',
    views             INTEGER NOT NULL DEFAULT 0,
    earnings          REAL NOT NULL DEFAULT 0,
    reason            TEXT,
    review_message_id INTEGER,
    reviewed_by       INTEGER,
    submitted_at      INTEGER NOT NULL,
    approved_at       INTEGER,
    last_checked      INTEGER,
    paid              INTEGER NOT NULL DEFAULT 0,   -- 0 unpaid, 1 paid, 2 payout in progress
    likes             INTEGER NOT NULL DEFAULT 0,
    comments          INTEGER NOT NULL DEFAULT 0,
    shares            INTEGER NOT NULL DEFAULT 0,
    flagged           INTEGER NOT NULL DEFAULT 0,
    flag_reason       TEXT,
    payout_batch      TEXT
);

CREATE TABLE IF NOT EXISTS payout_info (
    user_id INTEGER PRIMARY KEY,
    paypal  TEXT
);

CREATE TABLE IF NOT EXISTS tiktok_accounts (
    username   TEXT PRIMARY KEY,   -- lowercase, without @
    user_id    INTEGER NOT NULL,
    code       TEXT NOT NULL,
    verified   INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS payouts (
    batch_id   TEXT PRIMARY KEY,
    guild_id   INTEGER NOT NULL,
    created_by INTEGER NOT NULL,
    total      REAL NOT NULL,
    items      INTEGER NOT NULL,
    status     TEXT NOT NULL,
    paypal_id  TEXT,
    mode       TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
"""

# Columns added after the first release, so older databases get upgraded in place.
MIGRATIONS = [
    "ALTER TABLE settings ADD COLUMN creator_role_id INTEGER",
    "ALTER TABLE submissions ADD COLUMN likes INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE submissions ADD COLUMN comments INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE submissions ADD COLUMN shares INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE submissions ADD COLUMN flagged INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE submissions ADD COLUMN flag_reason TEXT",
    "ALTER TABLE submissions ADD COLUMN payout_batch TEXT",
    "ALTER TABLE settings ADD COLUMN backup_channel_id INTEGER",
]


def calc_earnings(views: int, campaign) -> float:
    """What one video has earned at this view count, before the pot limit."""
    if views < (campaign["min_views"] or 0):
        return 0.0
    raw = views / 1000 * campaign["cpm"]
    if campaign["max_payout"] and campaign["max_payout"] > 0:
        raw = min(raw, campaign["max_payout"])
    return round(raw, 2)


class Database:
    def __init__(self, path: str):
        self.path = path
        self.conn: aiosqlite.Connection | None = None
        # Serialises every change to money so the pot can never be overspent.
        self.money_lock = asyncio.Lock()

    async def connect(self):
        self.conn = await aiosqlite.connect(self.path)
        self.conn.row_factory = aiosqlite.Row
        await self.conn.executescript(SCHEMA)
        for stmt in MIGRATIONS:
            try:
                await self.conn.execute(stmt)
            except aiosqlite.OperationalError:
                pass  # column already exists
        await self.conn.commit()

    async def close(self):
        if self.conn:
            await self.conn.close()

    # ---- low level -------------------------------------------------------
    async def one(self, q, *args):
        async with self.conn.execute(q, args) as cur:
            row = await cur.fetchone()
        return dict(row) if row else None

    async def all(self, q, *args):
        async with self.conn.execute(q, args) as cur:
            rows = await cur.fetchall()
        return [dict(r) for r in rows]

    async def run(self, q, *args):
        cur = await self.conn.execute(q, args)
        await self.conn.commit()
        return cur.lastrowid

    # ---- settings --------------------------------------------------------
    async def get_settings(self, guild_id):
        return await self.one("SELECT * FROM settings WHERE guild_id=?", guild_id)

    async def save_settings(self, guild_id, campaign_channel_id, review_channel_id, admin_role_id):
        await self.run(
            """INSERT INTO settings (guild_id, campaign_channel_id, review_channel_id, admin_role_id)
               VALUES (?,?,?,?)
               ON CONFLICT(guild_id) DO UPDATE SET campaign_channel_id=excluded.campaign_channel_id,
               review_channel_id=excluded.review_channel_id, admin_role_id=excluded.admin_role_id""",
            guild_id, campaign_channel_id, review_channel_id, admin_role_id,
        )

    async def set_creator_role(self, guild_id, role_id):
        await self.run(
            """INSERT INTO settings (guild_id, creator_role_id) VALUES (?,?)
               ON CONFLICT(guild_id) DO UPDATE SET creator_role_id=excluded.creator_role_id""",
            guild_id, role_id,
        )

    async def set_backup_channel(self, guild_id, channel_id):
        await self.run("UPDATE settings SET backup_channel_id=? WHERE guild_id=?", channel_id, guild_id)

    # ---- campaigns -------------------------------------------------------
    async def create_campaign(self, **f):
        f.setdefault("created_at", int(time.time()))
        cols = ",".join(f)
        marks = ",".join("?" for _ in f)
        return await self.run(f"INSERT INTO campaigns ({cols}) VALUES ({marks})", *f.values())

    async def get_campaign(self, cid):
        return await self.one("SELECT * FROM campaigns WHERE id=?", cid)

    async def list_campaigns(self, guild_id, active_only=False):
        q = "SELECT * FROM campaigns WHERE guild_id=?"
        if active_only:
            q += " AND status='active'"
        return await self.all(q + " ORDER BY id DESC", guild_id)

    async def active_campaigns(self):
        return await self.all("SELECT * FROM campaigns WHERE status='active'")

    async def set_campaign_message(self, cid, channel_id, message_id):
        await self.run("UPDATE campaigns SET channel_id=?, message_id=? WHERE id=?", channel_id, message_id, cid)

    async def set_campaign_status(self, cid, status):
        await self.run("UPDATE campaigns SET status=? WHERE id=?", status, cid)

    # ---- participants ----------------------------------------------------
    async def get_participant(self, cid, uid):
        return await self.one("SELECT * FROM participants WHERE campaign_id=? AND user_id=?", cid, uid)

    async def add_participant(self, cid, uid, thread_id):
        await self.run(
            """INSERT INTO participants (campaign_id, user_id, thread_id, joined_at, left_campaign)
               VALUES (?,?,?,?,0)
               ON CONFLICT(campaign_id, user_id) DO UPDATE SET thread_id=excluded.thread_id, left_campaign=0""",
            cid, uid, thread_id, int(time.time()),
        )

    async def leave_participant(self, cid, uid):
        await self.run("UPDATE participants SET left_campaign=1 WHERE campaign_id=? AND user_id=?", cid, uid)

    async def participant_count(self, cid):
        row = await self.one(
            "SELECT COUNT(*) AS n FROM participants WHERE campaign_id=? AND left_campaign=0", cid
        )
        return row["n"]

    # ---- submissions -----------------------------------------------------
    async def create_submission(self, cid, uid, url, video_id, author, status="pending", reason=None):
        return await self.run(
            """INSERT INTO submissions (campaign_id, user_id, url, video_id, tiktok_author, status, reason, submitted_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            cid, uid, url, video_id, author, status, reason, int(time.time()),
        )

    async def get_submission(self, sid):
        return await self.one("SELECT * FROM submissions WHERE id=?", sid)

    async def find_duplicate(self, cid, url, video_id):
        if video_id:
            return await self.one(
                "SELECT * FROM submissions WHERE campaign_id=? AND video_id=? AND status!='rejected'", cid, video_id
            )
        return await self.one(
            "SELECT * FROM submissions WHERE campaign_id=? AND url=? AND status!='rejected'", cid, url
        )

    async def set_review_message(self, sid, message_id):
        await self.run("UPDATE submissions SET review_message_id=? WHERE id=?", message_id, sid)

    async def approve_submission(self, sid, reviewer_id) -> bool:
        """Pending -> approved. False if someone else already reviewed it (two admins clicking at once)."""
        cur = await self.conn.execute(
            "UPDATE submissions SET status='approved', reviewed_by=?, approved_at=? WHERE id=? AND status='pending'",
            (reviewer_id, int(time.time()), sid),
        )
        await self.conn.commit()
        return cur.rowcount == 1

    async def reject_submission(self, sid, reviewer_id, reason) -> bool:
        cur = await self.conn.execute(
            "UPDATE submissions SET status='rejected', reviewed_by=?, reason=? WHERE id=? AND status='pending'",
            (reviewer_id, reason, sid),
        )
        await self.conn.commit()
        return cur.rowcount == 1

    async def same_video_elsewhere(self, video_id, exclude_sid):
        """Other live submissions of the same TikTok video, in any campaign."""
        return await self.all(
            """SELECT s.id, s.campaign_id, s.status FROM submissions s
               WHERE s.video_id=? AND s.id!=? AND s.status!='rejected'""",
            video_id, exclude_sid,
        )

    async def set_video_id(self, sid, video_id, author=None):
        await self.run(
            "UPDATE submissions SET video_id=?, tiktok_author=COALESCE(?, tiktok_author) WHERE id=?",
            video_id, author, sid,
        )

    async def approved_submissions(self, cid):
        return await self.all(
            "SELECT * FROM submissions WHERE campaign_id=? AND status='approved' ORDER BY approved_at", cid
        )

    async def user_submissions(self, uid, cid=None):
        if cid is None:
            return await self.all("SELECT * FROM submissions WHERE user_id=? ORDER BY id DESC", uid)
        return await self.all(
            "SELECT * FROM submissions WHERE user_id=? AND campaign_id=? ORDER BY id DESC", uid, cid
        )

    async def leaderboard(self, cid, limit=10):
        return await self.all(
            """SELECT user_id, SUM(views) AS views, SUM(earnings) AS earnings, COUNT(*) AS videos
               FROM submissions WHERE campaign_id=? AND status='approved'
               GROUP BY user_id ORDER BY earnings DESC, views DESC LIMIT ?""",
            cid, limit,
        )

    async def apply_views(self, sid, views: int, likes=None, comments=None, shares=None) -> float:
        """Store fresh stats and top up earnings. Returns the amount added.

        Earnings only ever go up, each video is capped at the campaign's max payout,
        the total can never go past the pot, and flagged videos earn nothing until
        staff clear them (they catch up on the next check once cleared).
        """
        async with self.money_lock:
            sub = await self.get_submission(sid)
            c = await self.get_campaign(sub["campaign_id"])
            delta = 0.0
            if c["status"] == "active" and sub["status"] == "approved" and not sub["flagged"] and sub["paid"] == 0:
                target = calc_earnings(views, c)
                delta = max(0.0, target - sub["earnings"])
                remaining = max(0.0, c["pot"] - c["spent"])
                delta = round(min(delta, remaining), 2)
            await self.conn.execute(
                """UPDATE submissions SET views=?, earnings=earnings+?, last_checked=?,
                   likes=COALESCE(?, likes), comments=COALESCE(?, comments), shares=COALESCE(?, shares)
                   WHERE id=?""",
                (views, delta, int(time.time()), likes, comments, shares, sid),
            )
            if delta:
                await self.conn.execute("UPDATE campaigns SET spent=spent+? WHERE id=?", (delta, c["id"]))
            await self.conn.commit()
            return delta

    # ---- fraud flags -----------------------------------------------------
    async def set_flag(self, sid, reason):
        await self.run("UPDATE submissions SET flagged=1, flag_reason=? WHERE id=?", reason, sid)

    async def clear_flag(self, sid):
        await self.run("UPDATE submissions SET flagged=0, flag_reason=NULL WHERE id=?", sid)

    async def revoke_submission(self, sid, reviewer_id, reason) -> float:
        """Reject an approved, unpaid video and put its earnings back in the pot. Returns the refund."""
        async with self.money_lock:
            sub = await self.get_submission(sid)
            if sub["paid"] != 0:
                return -1.0
            refund = sub["earnings"]
            await self.conn.execute(
                "UPDATE submissions SET status='rejected', earnings=0, reason=?, reviewed_by=?, flagged=0 WHERE id=?",
                (reason, reviewer_id, sid),
            )
            if refund:
                await self.conn.execute(
                    "UPDATE campaigns SET spent=MAX(0, spent-?) WHERE id=?", (refund, sub["campaign_id"])
                )
            await self.conn.commit()
            return refund

    async def flagged_submissions(self, guild_id):
        return await self.all(
            """SELECT s.* FROM submissions s JOIN campaigns c ON c.id=s.campaign_id
               WHERE c.guild_id=? AND s.flagged=1 AND s.status='approved' ORDER BY s.id""",
            guild_id,
        )

    # ---- tiktok accounts -------------------------------------------------
    async def get_tiktok(self, username):
        return await self.one("SELECT * FROM tiktok_accounts WHERE username=?", username.lower())

    async def user_tiktoks(self, uid, verified_only=False):
        q = "SELECT * FROM tiktok_accounts WHERE user_id=?"
        if verified_only:
            q += " AND verified=1"
        return await self.all(q + " ORDER BY username", uid)

    async def start_tiktok_link(self, uid, username, code):
        await self.run(
            """INSERT INTO tiktok_accounts (username, user_id, code, verified, created_at) VALUES (?,?,?,0,?)
               ON CONFLICT(username) DO UPDATE SET user_id=excluded.user_id, code=excluded.code, verified=0""",
            username.lower(), uid, code, int(time.time()),
        )

    async def verify_tiktok(self, uid, username):
        await self.run(
            """INSERT INTO tiktok_accounts (username, user_id, code, verified, created_at) VALUES (?,?,'manual',1,?)
               ON CONFLICT(username) DO UPDATE SET user_id=excluded.user_id, verified=1""",
            username.lower(), uid, int(time.time()),
        )

    async def unlink_tiktok(self, uid, username):
        cur = await self.conn.execute(
            "DELETE FROM tiktok_accounts WHERE username=? AND user_id=?", (username.lower(), uid)
        )
        await self.conn.commit()
        return cur.rowcount

    # ---- reports ---------------------------------------------------------
    async def report_rows(self, cid):
        return await self.all(
            """SELECT * FROM submissions WHERE campaign_id=? AND status='approved' AND flagged=0
               ORDER BY views DESC""",
            cid,
        )

    # ---- payouts ---------------------------------------------------------
    async def set_paypal(self, uid, email):
        await self.run(
            "INSERT INTO payout_info (user_id, paypal) VALUES (?,?) ON CONFLICT(user_id) DO UPDATE SET paypal=excluded.paypal",
            uid, email,
        )

    async def get_paypal(self, uid):
        row = await self.one("SELECT paypal FROM payout_info WHERE user_id=?", uid)
        return row["paypal"] if row else None

    async def owed(self, guild_id, cid=None):
        q = """SELECT s.user_id, s.campaign_id, c.title, c.status AS campaign_status, SUM(s.views) AS views,
                      SUM(s.earnings) AS earnings, COUNT(*) AS videos, p.paypal
               FROM submissions s JOIN campaigns c ON c.id = s.campaign_id
               LEFT JOIN payout_info p ON p.user_id = s.user_id
               WHERE c.guild_id=? AND s.status='approved' AND s.paid=0 AND s.flagged=0 AND s.earnings > 0"""
        args = [guild_id]
        if cid is not None:
            q += " AND s.campaign_id=?"
            args.append(cid)
        q += " GROUP BY s.user_id, s.campaign_id ORDER BY earnings DESC"
        return await self.all(q, *args)

    async def mark_paid(self, guild_id, uid, cid=None):
        q = """UPDATE submissions SET paid=1 WHERE user_id=? AND status='approved' AND paid=0 AND flagged=0
               AND campaign_id IN (SELECT id FROM campaigns WHERE guild_id=? AND status!='active')"""
        args = [uid, guild_id]
        if cid is not None:
            q += " AND campaign_id=?"
            args.append(cid)
        cur = await self.conn.execute(q, args)
        await self.conn.commit()
        return cur.rowcount

    async def held_total(self, guild_id, cid=None):
        q = """SELECT COUNT(*) AS n, COALESCE(SUM(s.earnings),0) AS amount FROM submissions s
               JOIN campaigns c ON c.id=s.campaign_id
               WHERE c.guild_id=? AND s.status='approved' AND s.paid=0 AND s.flagged=1"""
        args = [guild_id]
        if cid is not None:
            q += " AND s.campaign_id=?"
            args.append(cid)
        return await self.one(q, *args)

    async def payable_submissions(self, guild_id, cid=None):
        q = """SELECT s.id, s.user_id, s.campaign_id, s.earnings, c.title, p.paypal
               FROM submissions s JOIN campaigns c ON c.id=s.campaign_id
               LEFT JOIN payout_info p ON p.user_id=s.user_id
               WHERE c.guild_id=? AND c.status!='active'
                 AND s.status='approved' AND s.paid=0 AND s.flagged=0 AND s.earnings > 0"""
        args = [guild_id]
        if cid is not None:
            q += " AND s.campaign_id=?"
            args.append(cid)
        return await self.all(q + " ORDER BY s.user_id, s.campaign_id", *args)

    async def lock_for_payout(self, sub_ids, batch_id) -> int:
        """Mark submissions as 'payout in progress' so they can never be paid twice."""
        marks = ",".join("?" for _ in sub_ids)
        cur = await self.conn.execute(
            f"UPDATE submissions SET paid=2, payout_batch=? WHERE id IN ({marks}) AND paid=0 AND flagged=0",
            (batch_id, *sub_ids),
        )
        await self.conn.commit()
        return cur.rowcount

    async def finish_payout(self, batch_id, success: bool, paypal_id=None, status=None):
        if success:
            await self.conn.execute("UPDATE submissions SET paid=1 WHERE payout_batch=? AND paid=2", (batch_id,))
        else:
            await self.conn.execute(
                "UPDATE submissions SET paid=0, payout_batch=NULL WHERE payout_batch=? AND paid=2", (batch_id,)
            )
        await self.conn.execute(
            "UPDATE payouts SET status=?, paypal_id=COALESCE(?, paypal_id) WHERE batch_id=?",
            (status or ("SENT" if success else "FAILED"), paypal_id, batch_id),
        )
        await self.conn.commit()

    async def record_payout(self, batch_id, guild_id, uid, total, items, mode):
        await self.run(
            """INSERT INTO payouts (batch_id, guild_id, created_by, total, items, status, mode, created_at)
               VALUES (?,?,?,?,?,'PROCESSING',?,?)""",
            batch_id, guild_id, uid, total, items, mode, int(time.time()),
        )

    async def set_payout_status(self, batch_id, status):
        await self.run("UPDATE payouts SET status=? WHERE batch_id=?", status, batch_id)

    async def recent_payouts(self, guild_id, limit=10):
        return await self.all(
            "SELECT * FROM payouts WHERE guild_id=? ORDER BY created_at DESC LIMIT ?", guild_id, limit
        )

    async def running_unpaid(self, guild_id, cid=None):
        """Money earned in campaigns that are still running (paid out once they end)."""
        q = """SELECT COUNT(DISTINCT c.id) AS campaigns, COALESCE(SUM(s.earnings),0) AS amount
               FROM submissions s JOIN campaigns c ON c.id=s.campaign_id
               WHERE c.guild_id=? AND c.status='active' AND s.status='approved' AND s.paid=0 AND s.earnings > 0"""
        args = [guild_id]
        if cid is not None:
            q += " AND c.id=?"
            args.append(cid)
        return await self.one(q, *args)
