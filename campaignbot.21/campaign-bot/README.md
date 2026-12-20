# TuneDrop Campaign Bot — pay-per-view TikTok campaigns on Discord

Post paid campaigns, let creators join and submit TikToks, approve or reject them,
and the bot tracks views and works out what everyone has earned.

## How it works

1. **You post a campaign** with `/campaign create`. It shows up with **🚀 Join / 🚪 Leave / 📈 Status** buttons.
2. **A creator presses Join.** The bot opens a private thread just for them with the brief, the rules and a **📤 Submit Video** button.
3. **They submit a TikTok link.** The bot checks it automatically:
   - wrong sound → auto-rejected (when you gave a `tiktok.com/music/...` link)
   - shorter than your minimum length → auto-rejected
   - same video submitted twice → blocked
   - posted before the campaign started → flagged for you
4. **It lands in your review channel** with **✅ Approve / ❌ Reject** buttons. If you reject it, you type a reason and the creator gets it in their thread.
5. **Approved videos get tracked.** Every hour (you can change this) the bot re-checks views and works out earnings:
   `views ÷ 1000 × CPM`, capped at the max payout per video. The total never goes past the pot.
6. **The campaign closes by itself** when the pot runs out or the end date passes, and the post switches to "🔒 Campaign Ended".
7. **You pay people.** `/payouts owed` shows who's owed what plus their PayPal, with a CSV download. After you've sent the money, run `/payouts markpaid`.
   The bot never moves money itself.

## Commands

| Who | Command | What it does |
|---|---|---|
| Admin | `/build-server` | Builds the whole server: categories, channels, Staff and Creator roles, verification, permissions, and welcome and rules posts. Add `refresh_permissions:True` to switch an older server over |
| Admin | `/setup` | Use instead of `/build-server` if you'd rather pick your own existing channels |
| Admin | `/status` / `/backup` | Health check, and back up the database right now |
| Admin | `/campaign create` | New campaign (a pop-up then asks for the brief and rules) |
| Admin | `/campaign list` / `end` / `refresh` | See campaigns and budgets, end one early, re-check views right now |
| Admin | `/campaign report` | Branded results report (HTML) to send to the artist or label |
| Admin | `/submission setviews` | Type in a video's views yourself if auto-tracking can't read it |
| Admin | `/submission flagged` / `clear` / `revoke` / `flag` | Handle videos with suspicious views |
| Admin | `/verify-tiktok` | Verify a creator by hand if bio checking fails (also gives them Creator) |
| Admin | `/payouts owed` / `markpaid` | Who to pay (with CSV), then mark them as paid by hand |
| Admin | `/payouts pay` / `batches` / `resolve` | Pay everyone through PayPal in one click, check status, settle unclear payouts |
| Creator | `/tiktok link` / `verify` / `accounts` / `unlink` | Link their TikTok account(s) |
| Creator | `/paypal` | Set the PayPal email to get paid to |
| Creator | `/earnings` | Earnings across all campaigns |
| Anyone | `/leaderboard` | Top earners in a campaign |

## Setup (about 10 minutes)

### 1. Create the bot on Discord
1. Go to <https://discord.com/developers/applications> → **New Application** and give it a name.
2. **Bot** tab → **Reset Token** → copy the token. Keep it secret.
3. **OAuth2 → URL Generator**: tick `bot` and `applications.commands`. Under bot permissions tick
   Manage Roles, Manage Channels, View Channels, Send Messages, Embed Links, Attach Files,
   Read Message History, Add Reactions, Mention Everyone, Create Public Threads,
   Create Private Threads, Send Messages in Threads and Manage Threads.
   Or swap in your client ID and use this link:
   `https://discord.com/oauth2/authorize?client_id=YOUR_CLIENT_ID&scope=bot+applications.commands&permissions=395405675600`
4. Open the link and add the bot to your server.

No privileged intents need turning on.

### 2. Run it
You need Python 3.10 or newer.

```bash
pip install -r requirements.txt
cp .env.example .env        # on Windows: copy .env.example .env
# open .env and paste your token (plus your server ID so commands show up instantly)
python bot.py
```

### 3. In Discord
1. Run **`/build-server`**. It creates:
   - **📢 START HERE** (everyone): welcome with the **Verify** button, rules, announcements, help
   - **💸 CAMPAIGNS** (verified creators only): campaigns, where creators talk in their private threads, and payouts
   - **💬 COMMUNITY** (verified creators only): general and wins
   - **🔒 STAFF** (staff only): submissions-review, staff-chat and backups
   - Roles: **TuneDrop Staff**, who can approve and reject, and **Creator**, given automatically on verification
     and pinged for new campaigns
2. Give yourself (and any helpers) the **TuneDrop Staff** role.
3. In Server Settings → Roles, make sure the bot's role sits **above Creator** so it can hand that role out.
4. Run `/campaign create`, fill it in, write the brief, and it's live. Creators get pinged automatically.

You can run `/build-server` again any time. It only adds what's missing and never touches channels
that already exist.

## Fake-view detection
Every time views are checked, the bot compares them to likes, comments and shares.
- **Low engagement:** fewer than 1% of viewers interacted once a video passes 5,000 views. Real TikToks are usually 2–15%.
- **View spike:** 50,000+ new views between two checks with almost no new likes, comments or shares.

A flagged video **stops earning** and staff get a 🚩 alert in the review channel with two buttons:
**Looks fine** (earnings catch up on the next check) or **Fake views, revoke** (the video is removed and its
money goes back into the pot). Flagged videos are left out of payouts and client reports. You can tune the
thresholds in `.env`.

## Verification and the Creator role
The **Creator** role means "verified TikTok creator", and verifying is the only way to get it.

1. New members only see **#welcome**, **#rules**, **#announcements** and **#help**.
2. In #welcome they press **✅ Verify** and type their TikTok username. The bot gives them a code like `TD-4F9A2C`.
3. They put the code in their TikTok bio and press **I've added the code**.
4. The bot checks the bio, links the account and gives them **Creator**, which unlocks the campaigns and community channels.

The same steps work with `/tiktok link` and `/tiktok verify`. Videos from any account they haven't verified are
auto-rejected, and they can't join a campaign before verifying. Each creator can verify up to 3 accounts. Removing
their last account with `/tiktok unlink` also removes the Creator role. If the bio check fails for someone (a
private account, say), staff can run `/verify-tiktok`, which also gives them Creator.

**Updating a server built by an older version:** run `/build-server refresh_permissions:True` once. It hides the
campaigns and community channels from unverified members, moves #help into START HERE so anyone can ask for help,
and swaps the old "Become a Creator" button for **Verify**. Old buttons that are still around start verification
too. People who got Creator from the old button keep it until you remove it, but they still have to verify before
they can join or submit.

## Client reports
`/campaign report` sends you an HTML file to open in any browser and forward to the artist or label. It shows
total views, videos, creators, engagement rate, cost per 1,000 views, a top-10 chart and every video with a
Watch link. Fill in `client_budget` with what the client paid you, so their cost per 1,000 views is right.
The report never shows creator payouts, PayPal emails or Discord names. Run `/campaign refresh` first for
the latest numbers.

## PayPal payouts (one click)
1. Get a **PayPal Business** account and ask PayPal to enable **Payouts** on it.
2. On <https://developer.paypal.com> → **Apps & Credentials**, create an app. Use the **Sandbox** tab to test first.
3. Put the app's Client ID and Secret in `.env` as `PAYPAL_CLIENT_ID` and `PAYPAL_CLIENT_SECRET`.
   Keep `PAYPAL_MODE=sandbox` and restart the bot.
4. Once a campaign has ended, run `/payouts pay`. You'll see exactly who gets what and who's left out, then press **Confirm and send**.
5. Once a sandbox test works, switch to your **Live** app's keys, set `PAYPAL_MODE=live` and restart.
   Make sure your PayPal balance covers the payouts plus fees.

Built-in safety:
- Only people with Manage Server can pay, and they always have to confirm.
- Videos are locked before PayPal is called, so nobody can be paid twice.
- If PayPal refuses, nothing is marked paid. If the answer is unclear (a timeout), the payout stays locked:
  check your PayPal activity, then run `/payouts resolve`.
- Flagged videos, creators without a PayPal email and amounts under `MIN_PAYOUT` are skipped.
- Creators get a Discord message when they're paid (live mode only).

## Keeping it online 24/7 (Railway)
Railway runs the bot on their servers so it never sleeps. It needs the **Hobby plan** (about $5 a month,
which includes $5 of usage, enough for this bot). The free plan puts services to sleep, so it won't work for a bot.

1. **Put the code on GitHub (private):** github.com → New repository → set it to **Private** → "uploading an existing file"
   → drag in everything from the `campaign-bot` folder **except `.env`, `campaigns.db` and the `backups` folder**.
2. **Create the service:** railway.com → New Project → **Deploy from GitHub repo** → pick your repo.
3. **Add the variables:** click the service → **Variables** → add `DISCORD_TOKEN`, `GUILD_ID`, `BRAND_NAME`,
   `ALERT_USER_ID` (and the PayPal keys if you use them). **Don't** add `DB_PATH`.
4. **Add a volume:** press Ctrl+K (or right-click the project canvas) → create a **Volume** → connect it to the bot service
   → mount path `/data`. The bot then stores the database and backups there automatically.
5. **Settings → Deploy:** set **Custom Start Command** to `python bot.py` and the **Restart Policy** to *On Failure*
   (or *Always*). Railway won't restart a crashed service unless you set this.
6. **Deploy.** The logs should show `Database: /data/campaigns.db` and `Logged in as ...`, and you get a 🟢 DM from the bot.
7. **Stop the copy on your PC** (Ctrl+C). Two copies at once means double messages.
8. Run `/build-server` once more. It adds the staff-only **#backups** channel. Then run `/status` to check everything.

To update the bot later, upload the changed files to the GitHub repo; Railway redeploys automatically and your data stays on the volume.

## Backups, alerts and /status
- **Backups:** every 24 hours the database is copied, compressed and saved (the newest 14 are kept) and posted
  in **#backups**. `/backup` makes one right now. To restore, download a backup, unzip it (7-Zip on Windows)
  and rename it to `campaigns.db`.
- **Alerts:** the bot DMs you (or `ALERT_USER_ID`) when it starts (so you'll notice a crash and restart), when
  TikTok view checks keep failing, when a backup fails, when a command crashes, or when it's on Railway
  without a volume. Each kind of alert is sent at most every few hours, so they don't spam you.
- **`/status`:** uptime, ping, last view check, last backup, database size and PayPal mode, at a glance.

## Things to know
- **View tracking is unofficial.** TikTok has no free official API for other people's video stats, so `tiktok.py`
  tries tikwm.com's free API first and then reads the TikTok page. Either can break or rate-limit you.
  When that happens the review shows "⚠️ Couldn't read the video", and you can use `/submission setviews`.
  For a bigger operation you could plug a paid TikTok data API into `tiktok.py`: only `_from_tikwm` needs replacing.
- Earnings never go down, even if a video's views drop or it gets deleted. Once a campaign ends, or a video is paid out, its earnings are frozen. That's why `/payouts pay` and `/payouts markpaid` only include campaigns that have ended: paying mid-campaign would stop those videos earning. End a campaign early with `/campaign end`.
- Creators who leave keep whatever their approved videos already earned.
- For the sound check, paste the full sound link (`tiktok.com/music/Name-1234567890...`).
  Short `vm.tiktok.com` links don't include the sound ID.
