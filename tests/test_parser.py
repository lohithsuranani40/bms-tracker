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
        self.assertEqual(len(hits), 6)  # one Prasads show is sold out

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
