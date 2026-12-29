"""What every tab shares: dates in Spanish, the lines of the markets and the icon."""

import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from bs4 import BeautifulSoup

import server

NOW = datetime(2026, 12, 29, 8, 0, tzinfo=timezone.utc)


def outcome(*prices, start=1):
    return {"label": "x", "dates": [f"2026-12-{d:02}" for d in range(start, start + len(prices))], "prices": list(prices)}


class DayTests(unittest.TestCase):
    def test_days_are_counted_in_madrid(self):
        for iso, label in {
            "2026-12-28T23:30:00+00:00": "hoy",  # already the 29th in Madrid
            "2026-12-28T22:30:00+00:00": "ayer",
            "2026-12-27T10:00:00+00:00": "domingo, 27 dic",
            "2026-12-27T10:00:00": "domingo, 27 dic",
            "": "", None: "", "ayer": "",
        }.items():
            with self.subTest(iso=iso):
                self.assertEqual(server.day_label(iso, NOW), label)

    def test_main_puts_its_articles_under_a_heading_per_day(self):
        def article(n, day):
            return {"title": f"T{n}", "source_url": f"https://x.org/{n}", "site_name": "Blog", "author": "Ann",
                    "published_date": day}
        stored = {"main.json": {"generated_at": "2026-12-10T02:08:00+00:00", "articles": [
            article(1, "2026-12-09T10:00:00+00:00"), article(2, "2026-12-09T08:00:00+00:00"),
            article(3, "2026-12-07T08:00:00+00:00"), article(4, "")]}}
        with patch.object(server.storage, "read_json", side_effect=stored.get), \
             patch.object(server.read_store, "load", return_value={}):
            page = BeautifulSoup(server.app.test_client().get("/main").data, "html.parser")
        groups = [(s.select_one(".section-title").get_text(), len(s.select(".card[data-url]")))
                  for s in page.select(".bubble-section")]
        self.assertEqual([n for _, n in groups], [2, 1, 1])
        self.assertEqual(groups[-1][0], "sin fecha")
        self.assertEqual(page.select_one("#unreadCount").get_text(), "4")
        self.assertEqual(page.select_one(".card-source").get_text(), "Blog · Ann")


class SparkTests(unittest.TestCase):
    def test_dates_are_shortened_and_the_rest_is_left_alone(self):
        for text, label in {"December 31, 2026": "31 dic 2026", "May 5": "5 may", "Jon Ossoff": "Jon Ossoff",
                            "March 2027": "March 2027", "": "Sí", None: "Sí"}.items():
            with self.subTest(text=text):
                self.assertEqual(server.outcome_label(text), label)

    def test_the_first_outcome_is_drawn_last_and_a_new_market_is_left_out(self):
        event = {"outcomes": [outcome(50, 60, 70, 80, 90), outcome(20, 20, 20, 20, 20), outcome(50, 7, start=4)]}
        lines = server.sparks(event)
        self.assertEqual([i for i, _ in lines], [1, 0])
        self.assertTrue(lines[1][1].startswith("M0.0 "))
        self.assertEqual(lines[1][1].count("L"), 4)
        heights = [float(p.split()[1]) for p in lines[1][1][1:].split("L")]
        self.assertEqual(heights, sorted(heights, reverse=True))  # it goes up
        self.assertTrue(all(0 <= y <= 40 for y in heights))

    def test_without_history_there_is_nothing_to_draw(self):
        self.assertEqual(server.sparks({"outcomes": [{"label": "", "dates": [], "prices": []}]}), [])


class PaperTests(unittest.TestCase):
    def test_nber_authors_leave_the_title(self):
        stored = {"papers.json": {"articles": [
            {"title": "Doing Designs -- by Ann Lee, Bob Ray", "url": "https://nber.org/1", "source": "NBER", "author": ""},
            {"title": "A column", "url": "https://cepr.org/1", "source": "VoxEU", "author": "Carl Fox"}]}}
        with patch.object(server.storage, "read_json", side_effect=stored.get), \
             patch.object(server.read_store, "load", return_value={}):
            page = BeautifulSoup(server.app.test_client().get("/papers").data, "html.parser")
        self.assertEqual([t.get_text() for t in page.select(".card-title")], ["Doing Designs", "A column"])
        self.assertEqual([t.get_text() for t in page.select(".card-source")], ["Ann Lee, Bob Ray", "Carl Fox"])


class StaticTests(unittest.TestCase):
    def test_files_with_their_print_are_kept_and_the_rest_are_asked_again(self):
        client = server.app.test_client()
        url = server.static_url("style.css")
        self.assertRegex(url, r"^/static/style\.css\?v=[0-9a-f]{8}$")
        for path, kept in ((url, True), ("/static/letras/dm-mono-400.woff2", True), ("/static/style.css", False)):
            with self.subTest(path=path), client.get(path) as response:
                self.assertEqual(response.status_code, 200)
                self.assertEqual("immutable" in response.headers["Cache-Control"], kept)


class IconTests(unittest.TestCase):
    def test_every_tab_has_the_icon_and_none_asks_to_open_as_an_app(self):
        client = server.app.test_client()
        with patch.object(server.storage, "read_json", return_value={}), \
             patch.object(server.read_store, "load", return_value={}):
            for route in ("/", "/main", "/espana", "/thinktanks", "/papers", "/ia", "/revista"):
                with self.subTest(route=route):
                    page = BeautifulSoup(client.get(route).data, "html.parser")
                    self.assertRegex(page.select_one('link[rel="apple-touch-icon"]')["href"], r"^/static/icono-180\.png\?v=")
                    self.assertIsNone(page.select_one('meta[name="apple-mobile-web-app-capable"]'))
        manifest = client.get("/static/readerme.webmanifest")
        self.assertEqual(manifest.get_json(force=True)["display"], "browser")
        for path in ("/static/icono-180.png", manifest.get_json(force=True)["icons"][0]["src"], "/static/icono.svg"):
            with client.get(path) as response:
                self.assertEqual(response.status_code, 200)
        manifest.close()


if __name__ == "__main__":
    unittest.main()
