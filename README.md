# BMS show-release tracker

Alerts you when BookMyShow opens shows for the movie, theatres, dates, formats
and time window you choose, so you can book right away.

## Recommended: the browser extension (`extension/`)

BookMyShow blocks automated browsers (Playwright, headless or not) and cloud
servers like GitHub Actions. The extension avoids both: it runs inside your own
Edge or Chrome and reloads the showtimes page in a minimized window every few
minutes, the same as pressing F5. Same filters and alert types as the Python
tracker, with alerts on Telegram and as desktop pop-ups.

**Install (once):**
1. Open `edge://extensions` (or `chrome://extensions`).
2. Turn on **Developer mode**.
3. Click **Load unpacked** and pick the `extension` folder.
4. Click the extension's icon, then **Settings**: add your movie link, dates,
   theatres (`AMB, Prasads:PCX`) and show times, and enter your Telegram bot token
   and chat id. You can also put them in `extension/secrets.json` (copy
   `secrets.example.json`; it's git-ignored) before loading.
5. Click **Send test alert**, then **Save**.

It only checks while that browser is open. To keep checking when no Edge window
is open, turn on Edge > Settings > System > "Continue running background
extensions and apps when Microsoft Edge is closed".

Run the extension's logic tests with `node --test extension/test/`.

## How it works

- It opens the movie's BookMyShow showtimes page for each date in your **own
  Edge browser** (through Playwright, in the background) and reads the
  showtimes data embedded in the page.
- If a date isn't open yet, BMS quietly shows the nearest open date instead.
  The tracker checks each show's own date, so this never causes a false alert.
- It compares each check with the last one (saved in `state.json`) and alerts on:
  - **Bookings OPEN**: the first matching shows for a date (loud)
  - **New theatre open**: a theatre you want starts selling (loud)
  - **Available again**: a sold-out show has seats again (loud)
  - **New shows**: more show times added (normal)
- Filters: per-theatre format rules (`"Prasads:PCX"`, `"AMB:*"`), time presets
  (`morning`, `evening`, `night`...), and dates (or the next 7 days by default).
- Alerts: a Windows toast with an alarm sound, the booking page opens in your
  browser, and optionally a phone push (ntfy) or a Telegram message.

## Run it in the cloud (PC can be off)

> **Status (16 Dec 2026): BookMyShow blocks GitHub's servers.** The first cloud
> run couldn't load any showtimes page, so the schedule is disabled in the
> Actions tab. Run the tracker on a machine on a home internet connection
> instead (your PC, or an always-on device like a Raspberry Pi). The steps below
> are kept in case BookMyShow stops blocking GitHub.

GitHub Actions runs a check every ~5 minutes on GitHub's servers for free and
sends alerts to Telegram and/or WhatsApp.

1. Create a **public** GitHub repo and push this folder to it. Public repos get
   unlimited free Actions minutes. A private repo's 2,000 free minutes/month run
   out in about 2 days at this schedule. Only your movie choices are visible;
   tokens go in Secrets, never in files.
2. Set up alerts:
   - **Telegram** (most reliable): in Telegram, message @BotFather, send
     `/newbot`, and copy the token. Send any message to your new bot, then run
     `python bms_tracker.py telegram-chat-id <token>` to get your chat id.
   - **WhatsApp** (via CallMeBot, free for personal use): follow the steps at
     callmebot.com (WhatsApp section) to get an API key for your number.
3. In the repo, go to **Settings > Secrets and variables > Actions** and add
   any of: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `WHATSAPP_PHONE` (e.g.
   `+919876543210`), `CALLMEBOT_APIKEY`, `NTFY_TOPIC`.
4. Edit `config.yaml` in the repo (the GitHub website editor works, including
   from your phone) to set your movie, dates and theatres.
5. Open the **Actions** tab, enable workflows, and click **Run workflow** once.
   Check the log: each date should say `open` or `not open yet`.

Things to know:
- Runs can start a few minutes late when GitHub is busy, so expect an alert
  5 to 15 minutes after shows open.
- If BookMyShow blocks GitHub's servers, the log says "page didn't load showtimes".
  After 5 failures in a row you get a **"BMS tracker is NOT working"** alert,
  so you're never left waiting on a silent tracker.
- GitHub pauses scheduled workflows in repos with no activity for 60 days.
  Re-enable from the Actions tab if that happens.

## Run it on your PC

### Alert tokens (keep them out of the public repo)

Copy `.env.example` to `.env` and fill in your Telegram and/or WhatsApp
details. `.env` is git-ignored, so it never gets pushed. Don't put tokens in
`config.yaml`: that file is public.

### Setup (once)

```powershell
python -m pip install -r requirements.txt
```

Playwright uses your installed Edge (`channel: msedge`), so there's no browser download.

## Configure

1. Find the movie on BookMyShow in your city and language, and copy its URL,
   e.g. `https://in.bookmyshow.com/movies/hyderabad/avengers-doomsday/ET00439706`.
   Different languages and formats (Telugu vs. English, 3D) can have different
   URLs; use the one you want.
2. See which theatres exist and how they're named:

```powershell
python bms_tracker.py theatres https://in.bookmyshow.com/movies/hyderabad/avengers-doomsday/ET00439706 2026-12-18
```

3. Edit `config.yaml`: add a `watches` entry with `url`, `dates`, `theatres`
   (part of a name like `AMB`, or a code like `AMBH`), and optionally
   `formats` (`IMAX`, `DOLBY`, `4DX`), `time_after` and `time_before`.

## Phone alerts (recommended)

- **ntfy** (free, no account): install the ntfy app, subscribe to a long random
  topic name, and put that name in `notify.ntfy_topic`. Tapping the alert opens
  the booking page.
- **Telegram**: create a bot with @BotFather, then fill in `bot_token` and `chat_id`.

Test every channel:

```powershell
python bms_tracker.py --test-notify
```

## Run

```powershell
python bms_tracker.py
```

It checks every `poll_minutes` (default 3) and reloads `config.yaml` before
each check. Use `--once` for a single check.

The PC has to be on and awake for it to run. To start it at login, add a Windows
Task Scheduler task that runs `pythonw bms_tracker.py` in this folder.

## If it stops finding shows

- A log line saying "page didn't load showtimes" means BMS showed a check page
  or changed its layout. Set `browser.headless: false` to see what the page shows,
  and complete any check yourself in that window. The browser profile in
  `browser-profile/` is reused, so this usually lasts.
- Keep `poll_minutes` at 2 or more. Checking more often won't help much and
  makes blocking more likely.

## Tests

```powershell
python -m unittest discover tests
```
