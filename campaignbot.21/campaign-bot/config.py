import os

from dotenv import load_dotenv

load_dotenv()

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN", "")
# Optional: your server ID. Slash commands sync instantly to this server.
# Leave empty to sync globally (can take up to an hour to show up).
GUILD_ID = int(os.getenv("GUILD_ID") or 0)
# On Railway, the database automatically goes on the attached volume (e.g. /data),
# so it survives redeploys. Locally it's campaigns.db next to bot.py.
RAILWAY_VOLUME = os.getenv("RAILWAY_VOLUME_MOUNT_PATH", "")
ON_RAILWAY = bool(os.getenv("RAILWAY_PROJECT_ID") or os.getenv("RAILWAY_ENVIRONMENT"))
DB_PATH = os.getenv("DB_PATH") or (os.path.join(RAILWAY_VOLUME, "campaigns.db") if RAILWAY_VOLUME else "campaigns.db")
# How often approved videos get their views re-checked.
CHECK_INTERVAL_MINUTES = int(os.getenv("CHECK_INTERVAL_MINUTES", "60"))
# Pause between TikTok lookups so the free view API doesn't rate-limit you.
REQUEST_DELAY_SECONDS = float(os.getenv("REQUEST_DELAY_SECONDS", "1.5"))
# Shown in embed footers, e.g. "🎯 Ghosty Campaigns".
BRAND_NAME = os.getenv("BRAND_NAME", "TuneDrop")

DEFAULT_RULES = """Sound must be audible and properly linked.
Video must be at least 9 seconds long.
Please strictly follow the brief.
Please avoid irrelevant texts such as "claim all / do all", "lets make a sticker shop" etc.
Content must be original."""

# ---- Fake-view detection ---------------------------------------------------
# Flag a video when fewer than this share of its viewers liked, commented or shared.
# Real TikToks usually sit between 2% and 15%; bought views drag it right down.
FRAUD_MIN_ENGAGEMENT = float(os.getenv("FRAUD_MIN_ENGAGEMENT", "0.01"))  # 1%
# ...but only once the video has at least this many views (small videos vary a lot).
FRAUD_MIN_VIEWS = int(os.getenv("FRAUD_MIN_VIEWS", "5000"))
# Flag a jump of at least this many views between two checks with almost no new engagement.
FRAUD_SPIKE_VIEWS = int(os.getenv("FRAUD_SPIKE_VIEWS", "50000"))

# ---- TikTok account linking ------------------------------------------------
# true = creators must link and verify their TikTok before submitting, and only
# videos from their own linked accounts are accepted.
REQUIRE_TIKTOK_LINK = os.getenv("REQUIRE_TIKTOK_LINK", "true").lower() in ("1", "true", "yes")
MAX_TIKTOK_ACCOUNTS = int(os.getenv("MAX_TIKTOK_ACCOUNTS", "3"))

# ---- PayPal payouts --------------------------------------------------------
# Leave empty to keep paying by hand. Needs a PayPal Business account with Payouts enabled.
PAYPAL_CLIENT_ID = os.getenv("PAYPAL_CLIENT_ID", "")
PAYPAL_CLIENT_SECRET = os.getenv("PAYPAL_CLIENT_SECRET", "")
# "sandbox" sends fake test money. Switch to "live" only when you're ready to pay for real.
PAYPAL_MODE = os.getenv("PAYPAL_MODE", "sandbox").lower()
PAYOUT_CURRENCY = os.getenv("PAYOUT_CURRENCY", "USD")
# Creators owed less than this are skipped until they've earned more (saves on fees).
MIN_PAYOUT = float(os.getenv("MIN_PAYOUT", "1"))

# ---- Backups and alerts ----------------------------------------------------
# Backups go next to the database (e.g. /data/backups on Railway) and to the
# staff-only #backups channel, so you still have them if the server is lost.
BACKUP_DIR = os.getenv("BACKUP_DIR") or os.path.join(os.path.dirname(os.path.abspath(DB_PATH)), "backups")
BACKUP_KEEP = int(os.getenv("BACKUP_KEEP", "14"))
BACKUP_EVERY_HOURS = float(os.getenv("BACKUP_EVERY_HOURS", "24"))
# Your Discord user ID for problem alerts (right-click yourself > Copy User ID).
# Leave empty to use the bot's owner from the Developer Portal.
ALERT_USER_ID = int(os.getenv("ALERT_USER_ID") or 0)
