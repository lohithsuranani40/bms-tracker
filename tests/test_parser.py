"""Parser tests against a trimmed copy of a real BMS showtimes page (Dec 2026;
one Prasads show edited to sold out).
Run: python -m unittest discover tests"""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bms_tracker as t  # noqa: E402

STATE = json.loads((Path(__file__).parent / "fixture_20261218.json").read_text())


class ParserTest(unittest.TestCase):
    def setUp(self):
        self.shows = t.extract_shows(STATE)

    def test_extracts_all_shows(self):
        self.assertEqual(len(self.shows), 9)
        self.assertEqual({s["venue_code"] for s in self.shows}, {"AMBH", "PRHN", "ACAS"})
        amb = [s for s in self.shows if s["venue_code"] == "AMBH"][0]
        self.assertEqual(amb["time"], "09:50 AM")
        self.assertEqual(amb["status"], "fast filling")
        self.assertIn("DOLBY", amb["format"])

    def test_theatre_filter_by_name_and_code(self):
        w = {"theatres": ["amb", "PRHN"]}
        hits = [s for s in self.shows if t.matches(s, w, "20261218")]
        self.assertEqual({s["venue_code"] for s in hits}, {"AMBH", "PRHN"})
        self.assertEqual(len(hits), 7)  # sold-out shows are kept, for "available again"

    def test_other_date_never_matches(self):
        # BMS serves the nearest open date when the asked-for one isn't open.
        self.assertFalse(any(t.matches(s, {}, "20261225") for s in self.shows))

    def test_format_and_time_window(self):
        w = {"formats": ["laser"], "time_after": "18:00"}
        hits = [s for s in self.shows if t.matches(s, w, "20261218")]
        self.assertEqual([s["session_id"] for s in hits], ["40927"])
        w = {"theatres": ["AMB"], "time_after": "10:00", "time_before": "17:00"}
        hits = [s for s in self.shows if t.matches(s, w, "20261218")]
        self.assertEqual([s["time"] for s in hits], ["04:05 PM"])

    def test_rules_per_theatre_format(self):
        w = {"rules": ["AAA:LASER", "Prasads:*"]}
        hits = [s for s in self.shows if t.matches(s, w, "20261218")]
        self.assertEqual(sorted(s["session_id"] for s in hits), ["259348", "260181", "260211", "40927"])

    def test_time_presets(self):
        w = {"theatres": ["AMB"], "times": ["night"]}
        hits = [s for s in self.shows if t.matches(s, w, "20261218")]
        self.assertEqual([s["time"] for s in hits], ["10:15 PM"])

    def test_classify_changes(self):
        hits = [s for s in self.shows if t.matches(s, {}, "20261218")]
        first = t.classify_changes(hits, {})
        self.assertEqual(len(first["new_date"]), 8)          # all but the sold-out one
        prev = {t.show_key(s): s["status"] for s in hits}
        self.assertEqual(sum(map(len, t.classify_changes(hits, prev).values())), 0)
        # sold-out show frees up, a new theatre and a new show appear
        back = dict(next(s for s in hits if s["status"] == "sold out"), status="available")
        newv = dict(hits[0], venue_code="PVRX", venue_name="PVR Test", session_id="1")
        news = dict(hits[0], session_id="999")
        later = [back if s["session_id"] == back["session_id"] else s for s in hits] + [newv, news]
        c = t.classify_changes(later, prev)
        self.assertEqual([s["session_id"] for s in c["back"]], [back["session_id"]])
        self.assertEqual([s["venue_code"] for s in c["new_theatre"]], ["PVRX"])
        self.assertEqual([s["session_id"] for s in c["new_show"]], ["999"])
        self.assertEqual(c["new_date"], [])

    def test_urls(self):
        u = "https://in.bookmyshow.com/movies/hyderabad/avengers-doomsday/ET00439706"
        self.assertEqual(
            t.buytickets_url(u, t.to_date_code("2026-12-25")),
            "https://in.bookmyshow.com/movies/hyderabad/avengers-doomsday/buytickets/ET00439706/20261225",
        )
        u2 = "https://in.bookmyshow.com/movies/hyderabad/avengers-doomsday/buytickets/ET00439706/20261218"
        self.assertEqual(t.parse_movie_url(u2)["code"], "ET00439706")


if __name__ == "__main__":
    unittest.main()
