// Pure logic shared by the extension and its tests (no chrome.* calls here).
// Mirrors bms_tracker.py so both trackers behave the same.

export const AVAIL = { "0": "sold out", "1": "available", "2": "fast filling", "3": "almost full" };

export const TIME_PRESETS = {
  morning: ["0600", "1200"],
  afternoon: ["1200", "1600"],
  evening: ["1600", "1900"],
  night: ["1900", "2400"],
  "late night": ["0000", "0600"],
};

export const ALERT_TITLES = {
  new_date: "Bookings OPEN",
  new_theatre: "New theatre open",
  back: "Available again",
  new_show: "New shows",
};
export const URGENT = new Set(["new_date", "new_theatre", "back"]);

const MOVIE_RE = /bookmyshow\.com\/movies\/([^/]+)\/([^/]+)\/(?:buytickets\/)?(ET\d+)/i;

export function parseMovieUrl(url) {
  const m = MOVIE_RE.exec(url || "");
  if (!m) throw new Error(`Not a BookMyShow movie URL: ${url}`);
  return { city: m[1], slug: m[2], code: m[3].toUpperCase() };
}

export function buyticketsUrl(movieUrl, dateCode) {
  const p = parseMovieUrl(movieUrl);
  return `https://in.bookmyshow.com/movies/${p.city}/${p.slug}/buytickets/${p.code}/${dateCode}`;
}

export function ymd(d) {
  return `${d.getFullYear()}${String(d.getMonth() + 1).padStart(2, "0")}${String(d.getDate()).padStart(2, "0")}`;
}

export function toDateCode(d) {
  if (d instanceof Date) return ymd(d);
  return String(d).trim().replace(/-/g, "");
}

export function fmtDate(code) {
  const d = new Date(+code.slice(0, 4), +code.slice(4, 6) - 1, +code.slice(6, 8));
  return d.toLocaleDateString("en-IN", { weekday: "short", day: "2-digit", month: "short" });
}

/** Dates to check for a watch: its list, or the next `daysAhead` days. Past dates dropped. */
export function watchDates(watch, today = new Date()) {
  const todayCode = ymd(today);
  let codes = (watch.dates || []).map(toDateCode).filter(Boolean);
  if (!codes.length) {
    const n = Number(watch.daysAhead) || 7;
    codes = Array.from({ length: n }, (_, i) => ymd(new Date(today.getFullYear(), today.getMonth(), today.getDate() + i)));
  }
  return codes.filter((c) => c >= todayCode);
}

function* walk(node) {
  const stack = [node];
  while (stack.length) {
    const cur = stack.pop();
    if (Array.isArray(cur)) stack.push(...cur);
    else if (cur && typeof cur === "object") {
      yield cur;
      stack.push(...Object.values(cur));
    }
  }
}

/** window.__INITIAL_STATE__ (or its showtimesFunctionalApi part) -> flat list of shows. */
export function extractShows(state) {
  const api = (state && state.showtimesFunctionalApi) || state || {};
  const queries = api.queries || {};
  const shows = [];
  const seen = new Set();
  for (const [key, q] of Object.entries(queries)) {
    if (!key.startsWith("fetchPrimaryDynamic")) continue;
    for (const node of walk(q && q.data)) {
      if (node.type !== "venue-card") continue;
      const v = node.additionalData || {};
      for (const s of walk(node)) {
        const ad = s.additionalData;
        if (!ad || typeof ad !== "object" || !ad.sessionId) continue;
        const uid = `${v.venueCode}:${ad.sessionId}`;
        if (seen.has(uid)) continue;
        seen.add(uid);
        const st = String(ad.availStatus);
        shows.push({
          venue_code: v.venueCode || "",
          venue_name: v.venueName || "",
          session_id: String(ad.sessionId),
          date_code: ad.showDateCode || "",
          time_code: ad.showTimeCode || "",
          time: ad.showTime || s.title || "",
          format: ad.attributes || s.screenAttr || "",
          status: AVAIL[st] || st,
        });
      }
    }
  }
  shows.sort((a, b) =>
    (a.venue_name + a.date_code + a.time_code).localeCompare(b.venue_name + b.date_code + b.time_code));
  return shows;
}

const hhmm = (s) => String(s).trim().replace(":", "").padStart(4, "0");
const theatreHit = (show, t) => {
  t = t.trim().toLowerCase();
  return !!t && (show.venue_name.toLowerCase().includes(t) || show.venue_code.toLowerCase() === t);
};
const ruleHit = (show, rule) => {
  const i = rule.indexOf(":");
  const theatre = i < 0 ? rule : rule.slice(0, i);
  const fmt = i < 0 ? "" : rule.slice(i + 1).trim();
  if (!theatreHit(show, theatre)) return false;
  return fmt === "" || fmt === "*" || show.format.toLowerCase().includes(fmt.toLowerCase());
};

export function matches(show, watch, dateCode) {
  // BMS quietly serves the nearest open date when the asked-for one isn't open
  // yet, so every show must be checked against the date we asked for.
  if (show.date_code !== dateCode) return false;
  const rules = (watch.rules || []).filter((r) => r.trim());
  if (rules.length && !rules.some((r) => ruleHit(show, r))) return false;
  const tc = show.time_code;
  if (watch.timeAfter && tc < hhmm(watch.timeAfter)) return false;
  if (watch.timeBefore && tc > hhmm(watch.timeBefore)) return false;
  const times = (watch.times || []).map((t) => t.toLowerCase()).filter((t) => TIME_PRESETS[t]);
  if (times.length && !times.some((t) => TIME_PRESETS[t][0] <= tc && tc < TIME_PRESETS[t][1])) return false;
  return true;
}

export const showKey = (s) => `${s.venue_code}:${s.session_id}`;

/** Compare matching shows with the previous check. prev: {showKey: status}. */
export function classifyChanges(hits, prev) {
  const out = { new_date: [], new_theatre: [], back: [], new_show: [] };
  const prevKeys = Object.keys(prev);
  const seenVenues = new Set(prevKeys.map((k) => k.split(":")[0]));
  for (const s of hits) {
    const k = showKey(s);
    if (k in prev) {
      if (prev[k] === "sold out" && s.status !== "sold out") out.back.push(s);
      continue;
    }
    if (s.status === "sold out") continue; // remembered silently; may alert later as "back"
    if (!prevKeys.length) out.new_date.push(s);
    else if (!seenVenues.has(s.venue_code)) out.new_theatre.push(s);
    else out.new_show.push(s);
  }
  return out;
}

/** Turn changes into {title, body, urgent} or null if nothing changed. */
export function formatAlert(changes, watchName, dateCode) {
  const kinds = Object.keys(changes).filter((k) => changes[k].length);
  if (!kinds.length) return null;
  const sections = kinds.map((kind) => {
    const shows = changes[kind];
    const lines = shows.slice(0, 10).map(
      (s) => `  ${s.venue_name} ${s.time}${s.format ? " " + s.format : ""} (${s.status})`);
    if (shows.length > 10) lines.push(`  ... and ${shows.length - 10} more`);
    return `${ALERT_TITLES[kind]}:\n${lines.join("\n")}`;
  });
  return {
    title: `${ALERT_TITLES[kinds[0]]}: ${watchName} - ${fmtDate(dateCode)}`,
    body: sections.join("\n\n"),
    urgent: kinds.some((k) => URGENT.has(k)),
  };
}
