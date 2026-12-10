import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from bs4 import BeautifulSoup

import audio_ai
import server

NOW = datetime(2026, 12, 10, 8, 0, tzinfo=timezone.utc)


def main_item(i, hours_ago):
    return {"title": f"Post {i}", "source_url": f"https://ex.com/{i}", "summary": "x",
            "_added_at": (NOW - timedelta(hours=hours_ago)).isoformat()}


class NewItemsTests(unittest.TestCase):
    def test_skips_covered_and_stale_items_newest_first(self):
        data = {"articles": [main_item(1, 200), main_item(2, 5), main_item(3, 2), main_item(4, 1)]}
        got = audio_ai.new_items("main", data, {"https://ex.com/4"}, NOW)
        self.assertEqual([i["title"] for i in got], ["Post 3", "Post 2"])

    def test_undated_papers_count_and_rfc822_dates_parse(self):
        data = {"articles": [{"title": "A", "url": "u1", "date": ""},
                             {"title": "B", "url": "u2", "date": "Mon, 01 Jun 2026 10:00:00 GMT"},
                             {"title": "C", "url": "u3", "date": "Tue, 08 Dec 2026 10:00:00 GMT"}]}
        got = audio_ai.new_items("papers", data, set(), NOW)
        self.assertEqual([i["title"] for i in got], ["A", "C"])


class BudgetTests(unittest.TestCase):
    SUB = {"tier": "creator", "used": 10_000, "limit": 100_000, "reset": 1}

    def test_all_tabs_fit(self):
        scripts = {s: "a" * 1000 for s in audio_ai.SECTIONS}
        chosen, skipped = audio_ai.plan_budget(scripts, self.SUB, {"reset": 1, "credits": 0})
        self.assertEqual(chosen, list(audio_ai.SECTIONS))
        self.assertEqual(skipped, [])

    def test_reserve_protects_the_rest_of_the_plan(self):
        sub = {**self.SUB, "used": 59_000}  # 41 000 left, floor 40 000
        scripts = {"espana": "a" * 1000, "main": "a" * 2000}
        chosen, skipped = audio_ai.plan_budget(scripts, sub, {"reset": 1, "credits": 0})
        self.assertEqual((chosen, skipped), (["espana"], ["main"]))

    def test_monthly_cap_and_new_period(self):
        scripts = {"espana": "a" * 1000}
        with patch.object(audio_ai, "CAP", 1000):
            self.assertEqual(audio_ai.plan_budget(scripts, self.SUB, {"reset": 1, "credits": 900})[0], [])
            self.assertEqual(audio_ai.plan_budget(scripts, self.SUB, {"reset": 0, "credits": 900})[0], ["espana"])


class PageTests(unittest.TestCase):
    def entry(self, at):
        return {"papers": {"name": "audio/papers-x.mp3", "url": "https://blob/p.mp3",
                           "text": "Uno.\n\nDos.", "at": at.isoformat()}}

    def test_audio_only_shows_on_its_madrid_day(self):
        with patch.object(server.storage, "read_json", return_value=self.entry(NOW)):
            self.assertEqual(server.audio_for("papers", NOW)["src"], "https://blob/p.mp3")
            self.assertIsNone(server.audio_for("papers", NOW + timedelta(days=1)))
            self.assertIsNone(server.audio_for("main", NOW))

    def test_papers_page_renders_player(self):
        def read_json(name):
            if name == "audio.json":
                return self.entry(datetime.now(timezone.utc))
            if name == "papers.json":
                return {"generated_at": NOW.isoformat(), "articles": []}
        with patch.object(server.storage, "read_json", side_effect=read_json):
            html = server.app.test_client().get("/papers").get_data(as_text=True)
        soup = BeautifulSoup(html, "lxml")
        self.assertEqual(soup.select_one("audio.audio-player")["src"], "https://blob/p.mp3")
        self.assertEqual([p.text for p in soup.select(".audio-text p")], ["Uno.", "Dos."])

    def test_dev_route_rejects_other_paths(self):
        self.assertEqual(server.app.test_client().get("/audio/../data/feeds.json").status_code, 404)


if __name__ == "__main__":
    unittest.main()
