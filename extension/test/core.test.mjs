import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import * as c from "../core.js";

const state = JSON.parse(readFileSync(new URL("../../tests/fixture_20261218.json", import.meta.url)));
const shows = c.extractShows(state);
const D = "20261218";

test("extracts the same 9 shows as the Python tracker", () => {
  assert.equal(shows.length, 9);
  const amb = shows.find((s) => s.venue_code === "AMBH" && s.session_id === "124219");
  assert.equal(amb.status, "fast filling");
  assert.match(amb.format, /DOLBY/);
});

test("rules: per-theatre format", () => {
  const hits = shows.filter((s) => c.matches(s, { rules: ["AAA:LASER", "Prasads:*"] }, D));
  assert.deepEqual(hits.map((s) => s.session_id).sort(), ["259348", "260181", "260211", "40927"]);
});

test("other date never matches (BMS shows nearest open date)", () => {
  assert.equal(shows.filter((s) => c.matches(s, {}, "20261225")).length, 0);
});

test("time presets", () => {
  const hits = shows.filter((s) => c.matches(s, { rules: ["AMB"], times: ["night"] }, D));
  assert.deepEqual(hits.map((s) => s.time), ["10:15 PM"]);
});

test("change classification and alert text", () => {
  const hits = shows.filter((s) => c.matches(s, {}, D));
  const first = c.classifyChanges(hits, {});
  assert.equal(first.new_date.length, 8);
  const a = c.formatAlert(first, "Avengers", D);
  assert.ok(a.urgent);
  assert.match(a.title, /^Bookings OPEN: Avengers - /);
  const prev = Object.fromEntries(hits.map((s) => [c.showKey(s), s.status]));
  assert.equal(c.formatAlert(c.classifyChanges(hits, prev), "Avengers", D), null);
  const sold = hits.find((s) => s.status === "sold out");
  const later = hits.map((s) => (s === sold ? { ...s, status: "available" } : s))
    .concat([{ ...hits[0], venue_code: "PVRX", session_id: "1" }, { ...hits[0], session_id: "999" }]);
  const ch = c.classifyChanges(later, prev);
  assert.deepEqual(ch.back.map((s) => s.session_id), [sold.session_id]);
  assert.deepEqual(ch.new_theatre.map((s) => s.venue_code), ["PVRX"]);
  assert.deepEqual(ch.new_show.map((s) => s.session_id), ["999"]);
});

test("urls and dates", () => {
  const u = "https://in.bookmyshow.com/movies/hyderabad/avengers-doomsday/ET00439706";
  assert.equal(c.buyticketsUrl(u, "20261225"),
    "https://in.bookmyshow.com/movies/hyderabad/avengers-doomsday/buytickets/ET00439706/20261225");
  const today = new Date(2026, 11, 16);
  assert.deepEqual(c.watchDates({ dates: ["2026-12-10", "2026-12-25"] }, today), ["20261225"]);
  assert.equal(c.watchDates({}, today).length, 7);
  assert.throws(() => c.parseMovieUrl("https://example.com"));
});
