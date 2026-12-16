// Service worker: on a timer, reloads each BookMyShow showtimes page in a normal
// (minimized) browser tab, reads the showtimes the page already contains, and
// sends Telegram + desktop alerts for new matches. It's your own browser making
// ordinary page visits, like pressing F5 every few minutes.
import {
  buyticketsUrl, classifyChanges, extractShows, fmtDate, formatAlert,
  matches, showKey, watchDates,
} from "./core.js";

const FAILURE_ALERT_AFTER = 5;
const DEFAULT_CONFIG = {
  intervalMin: 3,
  desktop: true,
  openTab: true,
  telegram: { token: "", chatId: "" },
  watches: [
    {
      name: "Avengers Doomsday",
      url: "https://in.bookmyshow.com/movies/hyderabad/avengers-doomsday/ET00439706",
      dates: ["2026-12-25", "2026-12-26"],
      rules: ["AMB:*", "Prasads:PCX", "Allu:*"],
      times: [],
      enabled: true,
    },
  ],
};

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// ---------------------------------------------------------------- config / log
export async function getConfig() {
  const { config } = await chrome.storage.local.get("config");
  if (config) return config;
  const c = structuredClone(DEFAULT_CONFIG);
  try {
    // Optional, git-ignored file with your Telegram details (see secrets.example.json).
    const r = await fetch(chrome.runtime.getURL("secrets.json"));
    if (r.ok) {
      const s = await r.json();
      c.telegram = { token: s.telegramToken || "", chatId: String(s.telegramChatId || "") };
    }
  } catch (_) { /* no secrets file: fill them in on the settings page */ }
  await chrome.storage.local.set({ config: c });
  return c;
}

async function log(msg) {
  const line = `${new Date().toLocaleString("en-IN", { hour12: false })}  ${msg}`;
  console.log(line);
  const { logLines = [] } = await chrome.storage.local.get("logLines");
  logLines.push(line);
  await chrome.storage.local.set({ logLines: logLines.slice(-40) });
}

async function schedule() {
  const cfg = await getConfig();
  const period = Math.max(1, Number(cfg.intervalMin) || 3);
  await chrome.alarms.clear("check");
  chrome.alarms.create("check", { delayInMinutes: 0.1, periodInMinutes: period });
}

// --------------------------------------------------------------------- alerts
async function sendTelegram(cfg, text, silent) {
  const { token, chatId } = cfg.telegram || {};
  if (!token || !chatId) return false;
  const body = new URLSearchParams({
    chat_id: chatId, text, disable_notification: silent ? "true" : "false",
  });
  const r = await fetch(`https://api.telegram.org/bot${token}/sendMessage`, { method: "POST", body });
  if (!r.ok) throw new Error(`Telegram HTTP ${r.status}: ${(await r.text()).slice(0, 120)}`);
  return true;
}

async function alertUser(cfg, { title, body, url, level = "high" }) {
  try {
    await sendTelegram(cfg, `${title}\n${body}\n${url}`, level === "silent");
  } catch (e) {
    await log(`Telegram failed: ${e.message}`);
  }
  if (cfg.desktop !== false && level !== "silent") {
    const id = `bms-${Date.now()}`;
    await chrome.storage.session.set({ [id]: url });
    chrome.notifications.create(id, {
      type: "basic", iconUrl: "icon128.png", title, message: body.slice(0, 400),
      priority: 2, requireInteraction: level === "high",
    });
  }
  if (cfg.openTab !== false && level === "high" && url) {
    chrome.tabs.create({ url, active: true });
  }
}

chrome.notifications.onClicked.addListener(async (id) => {
  const got = await chrome.storage.session.get(id);
  if (got[id]) chrome.tabs.create({ url: got[id], active: true });
  chrome.notifications.clear(id);
});

// --------------------------------------------------------------- page reading
async function workerTab() {
  const { workerTabId } = await chrome.storage.session.get("workerTabId");
  if (workerTabId != null) {
    try {
      await chrome.tabs.get(workerTabId);
      return workerTabId;
    } catch (_) { /* closed by the user; make a new one */ }
  }
  const w = await chrome.windows.create({ url: "about:blank", focused: false, state: "minimized" });
  const id = w.tabs[0].id;
  await chrome.storage.session.set({ workerTabId: id });
  return id;
}

async function waitLoaded(tabId, timeoutMs) {
  const end = Date.now() + timeoutMs;
  await sleep(500);
  while (Date.now() < end) {
    const t = await chrome.tabs.get(tabId);
    if (t.status === "complete") return;
    await sleep(500);
  }
}

/** Load the page and return {state} or {error}. */
async function readShowtimes(url) {
  const tabId = await workerTab();
  await chrome.tabs.update(tabId, { url });
  await waitLoaded(tabId, 60000);
  let last = null;
  for (let i = 0; i < 30; i++) {
    const [res] = await chrome.scripting.executeScript({
      target: { tabId },
      world: "MAIN",
      func: () => {
        const s = window.__INITIAL_STATE__;
        const q = s && s.showtimesFunctionalApi && s.showtimesFunctionalApi.queries;
        if (q) {
          const out = {};
          for (const k of Object.keys(q)) if (k.startsWith("fetchPrimaryDynamic")) out[k] = { data: q[k].data };
          if (Object.keys(out).length) return { ok: true, state: { showtimesFunctionalApi: { queries: out } } };
        }
        return {
          ok: false,
          title: document.title,
          text: (document.body ? document.body.innerText : "").replace(/\s+/g, " ").slice(0, 160),
        };
      },
    });
    last = res && res.result;
    if (last && last.ok) return { state: last.state };
    if (last && /Attention Required|blocked|Just a moment/i.test(last.title + last.text)) break;
    await sleep(1000);
  }
  return { error: last ? `${last.title} | ${last.text}` : "no response from page" };
}

// ---------------------------------------------------------------- main check
let running = false;

async function checkAll(reason) {
  if (running) return;
  running = true;
  try {
    const cfg = await getConfig();
    let { state = {}, failures = 0 } = await chrome.storage.local.get(["state", "failures"]);
    for (const watch of cfg.watches || []) {
      if (watch.enabled === false || !watch.url) continue;
      const name = watch.name || watch.url;
      for (const dateCode of watchDates(watch)) {
        let url;
        try {
          url = buyticketsUrl(watch.url, dateCode);
        } catch (e) {
          await log(`${name}: ${e.message}`);
          break;
        }
        const res = await readShowtimes(url);
        if (res.error) {
          failures += 1;
          await log(`${name} ${fmtDate(dateCode)}: couldn't read showtimes (${res.error})`);
          if (failures === FAILURE_ALERT_AFTER) {
            await alertUser(cfg, {
              title: "BMS tracker is NOT working",
              body: `${FAILURE_ALERT_AFTER} page loads in a row failed. Shows may open without an alert. Open the extension to see why.`,
              url, level: "normal",
            });
          }
          await chrome.storage.local.set({ failures });
          continue;
        }
        failures = 0;
        const shows = extractShows(res.state);
        const hits = shows.filter((s) => matches(s, watch, dateCode));
        const key = `${name}|${dateCode}`;
        const prev = state[key] || {};
        const changes = classifyChanges(hits, prev);
        const open = shows.some((s) => s.date_code === dateCode);
        const nChanges = Object.values(changes).reduce((a, v) => a + v.length, 0);
        await log(`${name} ${fmtDate(dateCode)}: ${open ? "open" : "not open yet"}, ` +
          `${shows.length} shows read, ${hits.length} matching, ${nChanges} change(s)`);
        const alert = formatAlert(changes, name, dateCode);
        if (alert) {
          await alertUser(cfg, { title: alert.title, body: alert.body, url, level: alert.urgent ? "high" : "normal" });
        }
        const now = Object.fromEntries(hits.map((s) => [showKey(s), s.status]));
        state[key] = { ...prev, ...now };
        await chrome.storage.local.set({ state, failures });
        await sleep(3000 + Math.random() * 3000); // gentle pace between page loads
      }
    }
    await chrome.storage.local.set({ lastCheck: Date.now(), lastReason: reason });
  } catch (e) {
    await log(`check failed: ${e.message}`);
  } finally {
    running = false;
  }
}

// ------------------------------------------------------------------- wiring
chrome.runtime.onInstalled.addListener(schedule);
chrome.runtime.onStartup.addListener(schedule);
chrome.alarms.onAlarm.addListener((a) => { if (a.name === "check") checkAll("timer"); });
chrome.storage.onChanged.addListener((ch, area) => {
  if (area === "local" && ch.config) schedule();
});
chrome.runtime.onMessage.addListener((msg, _sender, reply) => {
  (async () => {
    if (msg.type === "checkNow") {
      checkAll("manual");
      reply({ ok: true });
    } else if (msg.type === "testAlert") {
      const cfg = await getConfig();
      try {
        const sent = await sendTelegram(cfg, "BMS Ticket Alerts (browser extension) test: alerts are working.", false);
        reply({ ok: sent, error: sent ? "" : "Telegram bot token or chat id is missing" });
      } catch (e) {
        reply({ ok: false, error: e.message });
      }
    } else if (msg.type === "resetMemory") {
      await chrome.storage.local.set({ state: {}, failures: 0 });
      reply({ ok: true });
    } else if (msg.type === "ping") {
      await getConfig(); // makes sure first-run defaults exist
      reply({ ok: true });
    } else {
      reply({ ok: false, error: "unknown message" });
    }
  })();
  return true;
});
