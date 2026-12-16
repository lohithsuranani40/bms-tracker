const $ = (s) => document.querySelector(s);

async function render() {
  const { logLines = [], lastCheck, failures = 0, config } =
    await chrome.storage.local.get(["logLines", "lastCheck", "failures", "config"]);
  const watching = ((config && config.watches) || []).filter((w) => w.enabled !== false).length;
  const tg = config && config.telegram && config.telegram.token && config.telegram.chatId;
  const parts = [
    `${watching} movie(s) watched`,
    lastCheck ? `last check ${new Date(lastCheck).toLocaleTimeString("en-IN")}` : "not checked yet",
    tg ? "Telegram on" : "Telegram not set",
  ];
  if (failures) parts.push(`${failures} failed load(s)`);
  $("#meta").textContent = parts.join(" · ");
  $("#log").textContent = logLines.slice(-15).reverse().join("\n") || "No activity yet.";
}

$("#check").onclick = async () => {
  await chrome.runtime.sendMessage({ type: "checkNow" });
  $("#meta").textContent = "Checking... (this takes a few seconds per date)";
};
$("#settings").onclick = () => chrome.runtime.openOptionsPage();
chrome.storage.onChanged.addListener(render);
render();
