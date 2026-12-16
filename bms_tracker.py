"""BookMyShow show-release tracker.

Watches BookMyShow movie pages for the theatres, dates, formats and times you
configure in config.yaml, and alerts you (desktop toast, phone push via ntfy,
Telegram) the moment a matching show opens for booking.

Usage:
    python bms_tracker.py                      # run forever, polling
    python bms_tracker.py --once               # one check, then exit
    python bms_tracker.py --test-notify        # send a test alert on every channel
    python bms_tracker.py theatres <movie-url> [YYYY-MM-DD]
                                               # list theatres + shows for a date
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import random
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
STATE_FILE = HERE / "state.json"

# BMS "availStatus" codes as seen on the showtimes page (pill colours).
AVAIL = {"0": "sold out", "1": "available", "2": "fast filling", "3": "almost full"}

MOVIE_URL_RE = re.compile(
    r"bookmyshow\.com/movies/(?P<city>[^/]+)/(?P<slug>[^/]+)/(?:buytickets/)?(?P<code>ET\d+)",
    re.I,
)


def log(msg: str) -> None:
    print(f"[{dt.datetime.now():%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


# --------------------------------------------------------------------------- #
# URLs
# --------------------------------------------------------------------------- #
def parse_movie_url(url: str) -> dict:
    m = MOVIE_URL_RE.search(url)
    if not m:
        raise ValueError(
            f"Not a BookMyShow movie URL: {url}\n"
            "Expected something like https://in.bookmyshow.com/movies/hyderabad/<movie>/ET00123456"
        )
    return m.groupdict()


def buytickets_url(movie_url: str, date_code: str) -> str:
    p = parse_movie_url(movie_url)
    return (
        f"https://in.bookmyshow.com/movies/{p['city']}/{p['slug']}"
        f"/buytickets/{p['code']}/{date_code}"
    )


def to_date_code(d) -> str:
    if isinstance(d, (dt.date, dt.datetime)):
        return d.strftime("%Y%m%d")
    s = str(d).strip()
    return dt.datetime.strptime(s, "%Y-%m-%d").strftime("%Y%m%d") if "-" in s else s


# --------------------------------------------------------------------------- #
# Parsing the page's embedded state (pure functions, unit-tested)
# --------------------------------------------------------------------------- #
def _walk(node):
    """Yield every dict inside a nested JSON structure."""
    stack = [node]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            yield cur
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)


def extract_shows(state: dict) -> list:
    """Turn window.__INITIAL_STATE__ (or just its showtimesFunctionalApi part)
    into a flat list of shows: venue, time, date, format, availability."""
    api = state.get("showtimesFunctionalApi", state)
    queries = (api or {}).get("queries", {}) or {}
    shows, seen = [], set()
    for key, q in queries.items():
        if not key.startswith("fetchPrimaryDynamic"):
            continue
        for node in _walk((q or {}).get("data")):
            if node.get("type") != "venue-card":
                continue
            v = node.get("additionalData") or {}
            for s in _walk(node):
                ad = s.get("additionalData")
                if not isinstance(ad, dict) or not ad.get("sessionId"):
                    continue
                uid = (v.get("venueCode"), ad["sessionId"])
                if uid in seen:
                    continue
                seen.add(uid)
                shows.append(
                    {
                        "venue_code": v.get("venueCode", ""),
                        "venue_name": v.get("venueName", ""),
                        "session_id": str(ad["sessionId"]),
                        "date_code": ad.get("showDateCode", ""),
                        "time_code": ad.get("showTimeCode", ""),
                        "time": ad.get("showTime") or s.get("title", ""),
                        "format": ad.get("attributes") or s.get("screenAttr") or "",
                        "status": AVAIL.get(str(ad.get("availStatus")), str(ad.get("availStatus"))),
                    }
                )
    shows.sort(key=lambda s: (s["venue_name"], s["date_code"], s["time_code"]))
    return shows


def _hhmm(s) -> str:
    s = str(s).strip().replace(":", "")
    return s.zfill(4)


def matches(show: dict, watch: dict, date_code: str) -> bool:
    # BMS quietly serves the nearest open date when the requested one isn't
    # open yet, so every show must be checked against the date we asked for.
    if show["date_code"] != date_code:
        return False
    if show["status"] == "sold out" and not watch.get("include_sold_out", False):
        return False
    theatres = [t.lower() for t in (watch.get("theatres") or [])]
    if theatres:
        name, code = show["venue_name"].lower(), show["venue_code"].lower()
        if not any(t in name or t == code for t in theatres):
            return False
    formats = [f.lower() for f in (watch.get("formats") or [])]
    if formats and not any(f in show["format"].lower() for f in formats):
        return False
    if watch.get("time_after") and show["time_code"] < _hhmm(watch["time_after"]):
        return False
    if watch.get("time_before") and show["time_code"] > _hhmm(watch["time_before"]):
        return False
    return True


# --------------------------------------------------------------------------- #
# Fetching: drives your real Edge/Chrome via Playwright, like a normal visit
# --------------------------------------------------------------------------- #
class Browser:
    def __init__(self, cfg: dict):
        self.cfg = cfg or {}
        self._pw = self._ctx = self._page = None

    def __enter__(self):
        from playwright.sync_api import sync_playwright

        # In the cloud, use Playwright's bundled Chromium (no Edge installed there).
        channel = os.environ.get("BMS_BROWSER_CHANNEL")
        if channel is None:
            channel = "" if IN_CLOUD else self.cfg.get("channel", "msedge")
        self._pw = sync_playwright().start()
        self._ctx = self._pw.chromium.launch_persistent_context(
            user_data_dir=str(HERE / "browser-profile"),
            channel=channel or None,
            headless=True if IN_CLOUD else bool(self.cfg.get("headless", True)),
            viewport={"width": 1280, "height": 900},
        )
        self._page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()
        return self

    def __exit__(self, *exc):
        try:
            self._ctx.close()
        finally:
            self._pw.stop()

    def fetch_state(self, url: str):
        page = self._page
        resp = page.goto(url, wait_until="domcontentloaded", timeout=60_000)
        try:
            page.wait_for_function("() => !!window.__INITIAL_STATE__", timeout=30_000)
        except Exception:
            # Say what came back instead, so a block is distinguishable from a layout change.
            try:
                body = page.evaluate("() => document.body ? document.body.innerText.slice(0, 200) : ''")
                log(f"  got HTTP {resp.status if resp else '?'}, server={resp.headers.get('server') if resp else '?'}, "
                    f"cf-ray={'yes' if resp and resp.headers.get('cf-ray') else 'no'}, "
                    f"title={page.title()!r}, text={' '.join(body.split())!r}")
            except Exception as e:
                log(f"  (couldn't inspect page: {e!r})")
            return None
        return page.evaluate(
            "() => ({showtimesFunctionalApi: window.__INITIAL_STATE__.showtimesFunctionalApi})"
        )


# --------------------------------------------------------------------------- #
# Notifications
# --------------------------------------------------------------------------- #
def _post(url: str, data: bytes, headers: dict) -> None:
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    urllib.request.urlopen(req, timeout=15).read()


def notify_desktop(title: str, body: str) -> None:
    if os.name != "nt":
        return
    esc = lambda s: (
        s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("'", "''")
    )
    ps = f"""
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml('<toast scenario="reminder"><visual><binding template="ToastGeneric"><text>{esc(title)}</text><text>{esc(body)}</text></binding></visual><audio src="ms-winsoundevent:Notification.Looping.Alarm" loop="false"/><actions><action content="Dismiss" arguments="dismiss" activationType="system"/></actions></toast>')
$app = '{{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}}\\WindowsPowerShell\\v1.0\\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show([Windows.UI.Notifications.ToastNotification]::new($xml))
"""
    subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
        capture_output=True,
        timeout=30,
    )


IN_CLOUD = bool(os.environ.get("CI") or os.environ.get("GITHUB_ACTIONS"))


def load_dotenv(path: Path = HERE / ".env") -> None:
    """Load KEY=VALUE lines from a local, git-ignored .env file so tokens
    never go in config.yaml (which is pushed to the public repo)."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def notify_settings(cfg: dict) -> dict:
    """Config file settings, overridden by environment variables (used for
    secrets in the cloud so tokens never sit in the repo)."""
    n = dict(cfg.get("notify", {}) or {})
    tg = dict(n.get("telegram") or {})
    wa = dict(n.get("whatsapp") or {})
    env = os.environ.get
    tg["bot_token"] = env("TELEGRAM_BOT_TOKEN") or tg.get("bot_token", "")
    tg["chat_id"] = env("TELEGRAM_CHAT_ID") or tg.get("chat_id", "")
    wa["phone"] = env("WHATSAPP_PHONE") or wa.get("phone", "")
    wa["callmebot_apikey"] = env("CALLMEBOT_APIKEY") or wa.get("callmebot_apikey", "")
    n["telegram"], n["whatsapp"] = tg, wa
    n["ntfy_topic"] = env("NTFY_TOPIC") or n.get("ntfy_topic", "")
    if IN_CLOUD:  # no screen to show a toast or open a browser on
        n["desktop"] = n["open_browser"] = False
    return n


def notify(cfg: dict, title: str, body: str, url: str) -> None:
    n = notify_settings(cfg)
    if n.get("desktop", True):
        try:
            notify_desktop(title, body)
        except Exception as e:
            log(f"desktop notification failed: {e}")
    wa = n["whatsapp"]
    if wa.get("phone") and wa.get("callmebot_apikey"):
        try:
            q = urllib.parse.urlencode(
                {"phone": wa["phone"], "text": f"{title}\n{body}\n{url}",
                 "apikey": wa["callmebot_apikey"]}
            )
            urllib.request.urlopen(f"https://api.callmebot.com/whatsapp.php?{q}", timeout=30).read()
        except Exception as e:
            log(f"whatsapp failed: {e}")
    if n.get("ntfy_topic"):
        try:
            server = n.get("ntfy_server", "https://ntfy.sh").rstrip("/")
            _post(
                f"{server}/{n['ntfy_topic']}",
                body.encode("utf-8"),
                {
                    "Title": title.encode("ascii", "ignore").decode(),
                    "Priority": "urgent",
                    "Tags": "ticket,movie_camera",
                    "Click": url,
                },
            )
        except Exception as e:
            log(f"ntfy failed: {e}")
    tg = n["telegram"]
    if tg.get("bot_token") and tg.get("chat_id"):
        try:
            _post(
                f"https://api.telegram.org/bot{tg['bot_token']}/sendMessage",
                urllib.parse.urlencode(
                    {"chat_id": tg["chat_id"], "text": f"{title}\n{body}\n{url}"}
                ).encode(),
                {"Content-Type": "application/x-www-form-urlencoded"},
            )
        except Exception as e:
            log(f"telegram failed: {e}")
    if n.get("open_browser", True) and url:
        webbrowser.open(url)


# --------------------------------------------------------------------------- #
# Main loop
# --------------------------------------------------------------------------- #
def load_config(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, indent=1), encoding="utf-8")


def fmt_date(code: str) -> str:
    return dt.datetime.strptime(code, "%Y%m%d").strftime("%a %d %b")


FAILURE_ALERT_AFTER = 5  # consecutive failed page loads before warning you


def record_failure(cfg: dict, state: dict, url: str) -> None:
    """Running unattended, silence would look like "no shows yet". So warn
    once when page loads keep failing; the count resets on the next success."""
    state["_failures"] = state.get("_failures", 0) + 1
    if state["_failures"] == FAILURE_ALERT_AFTER:
        notify(cfg, "BMS tracker is NOT working",
               f"{FAILURE_ALERT_AFTER} page loads in a row failed (blocked or BMS changed). "
               "Shows may open without an alert. Check the run logs.", url)
    save_state(state)


def check_once(cfg: dict, browser: Browser, state: dict) -> None:
    today = dt.date.today().strftime("%Y%m%d")
    for watch in cfg.get("watches", []) or []:
        if not watch.get("enabled", True):
            continue
        name = watch.get("name") or watch["url"]
        for d in watch.get("dates") or []:
            date_code = to_date_code(d)
            if date_code < today:
                continue
            url = buytickets_url(watch["url"], date_code)
            try:
                data = browser.fetch_state(url)
            except Exception as e:
                log(f"{name} {fmt_date(date_code)}: load error {e!r}")
                data = None
            if data is None:
                log(f"{name} {fmt_date(date_code)}: page didn't load showtimes "
                    "(blocked or changed?). Try browser.headless: false.")
                record_failure(cfg, state, url)
                continue
            if state.get("_failures"):
                state["_failures"] = 0
                save_state(state)
            all_shows = extract_shows(data)
            hits = [s for s in all_shows if matches(s, watch, date_code)]
            key = f"{name}|{date_code}"
            known = set(state.get(key, []))
            new = [s for s in hits if f"{s['venue_code']}:{s['session_id']}" not in known]
            opened = any(s["date_code"] == date_code for s in all_shows)
            log(f"{name} {fmt_date(date_code)}: "
                f"{'open' if opened else 'not open yet'}, "
                f"{len(hits)} matching show(s), {len(new)} new")
            if new:
                lines = [f"{s['venue_name']} {s['time']}"
                         f"{' ' + s['format'] if s['format'] else ''} ({s['status']})"
                         for s in new[:12]]
                if len(new) > 12:
                    lines.append(f"... and {len(new) - 12} more")
                notify(cfg, f"BMS: {name} - {fmt_date(date_code)}", "\n".join(lines), url)
                state[key] = sorted(known | {f"{s['venue_code']}:{s['session_id']}" for s in new})
                save_state(state)
            time.sleep(random.uniform(3, 8))  # be gentle between page loads


def run(cfg_path: Path, once: bool) -> None:
    cfg = load_config(cfg_path)
    state = load_state()
    poll = float(cfg.get("poll_minutes", 3))
    with Browser(cfg.get("browser")) as browser:
        while True:
            try:
                check_once(cfg, browser, state)
            except Exception as e:
                log(f"check failed: {e!r}")
            if once:
                return
            wait = poll * 60 * random.uniform(0.85, 1.15)
            log(f"next check in {wait / 60:.1f} min")
            time.sleep(wait)
            cfg = load_config(cfg_path)  # pick up config edits without restart


def list_theatres(cfg_path: Path, url: str, date: str | None) -> None:
    cfg = load_config(cfg_path) if cfg_path.exists() else {}
    date_code = to_date_code(date) if date else dt.date.today().strftime("%Y%m%d")
    with Browser(cfg.get("browser")) as b:
        data = b.fetch_state(buytickets_url(url, date_code))
    if data is None:
        sys.exit("Showtimes didn't load. Try browser.headless: false in config.yaml.")
    shows = extract_shows(data)
    dates = sorted({s["date_code"] for s in shows})
    if date_code not in dates:
        print(f"{fmt_date(date_code)} is not open yet; BMS showed {', '.join(map(fmt_date, dates))} instead.\n")
    by_venue = {}
    for s in shows:
        by_venue.setdefault((s["venue_code"], s["venue_name"]), []).append(s)
    for (code, vname), ss in by_venue.items():
        print(f"{code:6} {vname}")
        for s in ss:
            print(f"         {s['time']:9} {s['format'] or '-':35} {s['status']}")


def main() -> None:
    ap = argparse.ArgumentParser(description="BookMyShow show-release tracker")
    ap.add_argument("--config", default=str(HERE / "config.yaml"))
    ap.add_argument("--once", action="store_true", help="check once and exit")
    ap.add_argument("--test-notify", action="store_true", help="send a test alert")
    ap.add_argument("cmd", nargs="*", help="theatres <movie-url> [YYYY-MM-DD]")
    a = ap.parse_args()
    load_dotenv()
    cfg_path = Path(a.config)
    if a.test_notify:
        notify(load_config(cfg_path), "BMS tracker test",
               "If you can read this, alerts work.", "https://in.bookmyshow.com")
        return
    if a.cmd and a.cmd[0] == "telegram-chat-id":
        token = a.cmd[1] if len(a.cmd) > 1 else notify_settings(load_config(cfg_path))["telegram"]["bot_token"]
        if not token:
            ap.error("usage: telegram-chat-id <bot-token>")
        with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/getUpdates", timeout=15) as r:
            updates = json.load(r).get("result", [])
        chats = {(m["chat"]["id"], m["chat"].get("first_name") or m["chat"].get("title", ""))
                 for u in updates for m in [u.get("message") or u.get("channel_post") or {}] if m}
        if not chats:
            print("No messages yet. Send any message to your bot in Telegram, then run this again.")
        for cid, who in chats:
            print(f"chat_id: {cid}  ({who})")
        return
    if a.cmd:
        if a.cmd[0] != "theatres" or len(a.cmd) < 2:
            ap.error("usage: theatres <movie-url> [YYYY-MM-DD] | telegram-chat-id <bot-token>")
        list_theatres(cfg_path, a.cmd[1], a.cmd[2] if len(a.cmd) > 2 else None)
        return
    run(cfg_path, a.once)


if __name__ == "__main__":
    main()
