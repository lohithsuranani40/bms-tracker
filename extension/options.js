import { parseMovieUrl } from "./core.js";

const $ = (s, el = document) => el.querySelector(s);
const list = (s) => s.split(",").map((x) => x.trim()).filter(Boolean);
const status = (msg, ok = true) => {
  const el = $("#status");
  el.textContent = msg;
  el.className = `status ${ok ? "ok" : "err"}`;
};

async function getConfig() {
  // Ask the background worker so first-run defaults (incl. secrets.json) apply.
  await chrome.runtime.sendMessage({ type: "ping" }).catch(() => {});
  const { config } = await chrome.storage.local.get("config");
  return config || { intervalMin: 3, desktop: true, openTab: true, telegram: {}, watches: [] };
}

function addWatch(w = { enabled: true }) {
  const node = $("#watch-tpl").content.firstElementChild.cloneNode(true);
  $(".w-enabled", node).checked = w.enabled !== false;
  $(".w-name", node).value = w.name || "";
  $(".w-url", node).value = w.url || "";
  $(".w-dates", node).value = (w.dates || []).join(", ");
  $(".w-rules", node).value = (w.rules || []).join(", ");
  for (const cb of node.querySelectorAll(".w-times input")) cb.checked = (w.times || []).includes(cb.value);
  $(".w-remove", node).onclick = () => node.remove();
  $("#watches").append(node);
}

function readForm() {
  const watches = [];
  for (const node of document.querySelectorAll(".watch")) {
    const url = $(".w-url", node).value.trim();
    if (!url) continue;
    parseMovieUrl(url); // throws a readable error for a wrong link
    const dates = list($(".w-dates", node).value);
    for (const d of dates) {
      if (!/^\d{4}-\d{2}-\d{2}$/.test(d)) throw new Error(`Date "${d}" should look like 2026-12-25`);
    }
    watches.push({
      name: $(".w-name", node).value.trim() || url,
      url,
      dates,
      rules: list($(".w-rules", node).value),
      times: [...node.querySelectorAll(".w-times input:checked")].map((c) => c.value),
      enabled: $(".w-enabled", node).checked,
    });
  }
  return {
    intervalMin: Math.max(1, Math.min(60, Number($("#interval").value) || 3)),
    desktop: $("#desktop").checked,
    openTab: $("#openTab").checked,
    telegram: { token: $("#token").value.trim(), chatId: $("#chat").value.trim() },
    watches,
  };
}

async function init() {
  const cfg = await getConfig();
  $("#token").value = (cfg.telegram && cfg.telegram.token) || "";
  $("#chat").value = (cfg.telegram && cfg.telegram.chatId) || "";
  $("#interval").value = cfg.intervalMin || 3;
  $("#desktop").checked = cfg.desktop !== false;
  $("#openTab").checked = cfg.openTab !== false;
  (cfg.watches || []).forEach(addWatch);
  if (!(cfg.watches || []).length) addWatch();

  $("#add").onclick = () => addWatch();
  $("#save").onclick = async () => {
    try {
      await chrome.storage.local.set({ config: readForm() });
      status("Saved. Checking now.");
    } catch (e) {
      status(e.message, false);
    }
  };
  $("#test").onclick = async () => {
    status("Sending...");
    const r = await chrome.runtime.sendMessage({ type: "testAlert" });
    status(r && r.ok ? "Test alert sent to Telegram." : `Failed: ${r && r.error}`, !!(r && r.ok));
  };
  $("#reset").onclick = async () => {
    await chrome.runtime.sendMessage({ type: "resetMemory" });
    status("Alert memory cleared.");
  };
}

init();
