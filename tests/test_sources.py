import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from bs4 import BeautifulSoup

import ia
import rss
import server
import spain
import substack


class Page:
    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass


def next_page(*articles):
    """A listing page as Next.js serves it: JSON split across escaped chunks."""
    payload = '16:{"cards":[' + ",".join(json.dumps(a) for a in articles) + "]}"
    half = len(payload) // 2
    return Page("".join(f"<script>self.__next_f.push([1,{json.dumps(part)}])</script>"
                        for part in (payload[:half], payload[half:])))


def article(slug, day, **extra):
    return {"_id": slug, "_type": "article", "title": f"Título {slug}", "publishedOn": day,
            "articleType": "research", "slug": {"current": slug}, **extra}


class SourceTestCase(unittest.TestCase):
    def setUp(self):
        rss.report.clear()
        self.addCleanup(rss.report.clear)


class CardsTests(SourceTestCase):
    def cards(self, html, path):
        with patch.object(rss, "_get", return_value=Page(html)):
            return rss._fetch_cards("https://example.org/list", "Sitio", path)

    def test_reads_the_card_around_the_heading_link(self):
        [card] = self.cards("""<div><a href="/blog/uno"><h3>Informe uno</h3></a>
            <p>Cyber &amp; Autonomous Systems</p><p>Dec 8, 2026</p>
            <p>Una descripción con más de cuarenta caracteres.</p>
            <a href="/blog/uno">Read post</a></div>""", "/blog/")
        self.assertEqual((card["title"], card["source_url"]), ("Informe uno", "https://example.org/blog/uno"))
        self.assertEqual(card["published_date"][:10], "2026-12-08")
        self.assertEqual(card["summary"], "Una descripción con más de cuarenta caracteres.")


class GoogleNewsTests(SourceTestCase):
    def test_sorts_and_drops_the_publisher(self):
        feed = "<rss><channel>" + "".join(
            f"<item><title>{t} - Tony Blair Institute</title><link>https://news.google.com/{t[0]}</link>"
            f"<pubDate>{d}</pubDate><description>{t}</description></item>"
            for t, d in (("Uno - parte 1", "Thu, 08 Oct 2026 07:00:00 GMT"), ("Dos", "Mon, 14 Dec 2026 08:00:00 GMT"))
        ) + "</channel></rss>"
        with patch.object(rss, "_get", return_value=Page(feed)):
            got = rss._fetch_articles({"site_name": "TBI", "rss_url": "https://news.google.com/rss",
                                       "feed_type": "google_news"})
        self.assertEqual([(a["title"], a["summary"]) for a in got], [("Dos", ""), ("Uno - parte 1", "")])


class AnthropicTests(SourceTestCase):
    def fetch(self, pages):
        def get(url):
            page = pages.get(url.rsplit("/", 1)[1])
            if page is None:
                raise RuntimeError("404 Not Found")
            return page
        with patch.object(rss, "_get", side_effect=get):
            return rss._fetch_articles({"site_name": "Anthropic", "rss_url": "https://www.anthropic.com/",
                                        "feed_type": "anthropic"})

    def test_joins_the_pages_newest_first_and_keeps_the_full_version(self):
        full = article("uno", "2026-12-20", summary="Resumen", cardTeams=[{"title": "Economics"}])
        empty = next_page()
        got = self.fetch({
            "news": next_page(article("uno", "2026-12-20"), article("dos", "2026-12-22", articleType="news")),
            "research": next_page(full, article("uno", "2026-12-20"), {"_id": "x", "_type": "event", "title": "Acto"}),
            "institute": next_page({**article("tres", "2026-12-21"), "slug": None, "linkedUrl": "/institute/tres"}),
            "engineering": empty})
        self.assertEqual([a["source_url"] for a in got], [
            "https://www.anthropic.com/news/dos", "https://www.anthropic.com/institute/tres",
            "https://www.anthropic.com/research/uno"])
        self.assertEqual((got[2]["summary"], got[2]["kind"]), ("Resumen", "Economics"))
        self.assertEqual(rss.report, {"Anthropic": "3 items"})

    def test_a_missing_page_is_reported_and_the_rest_still_arrive(self):
        got = self.fetch({"news": next_page(article("uno", "2026-12-20"))})
        self.assertEqual(len(got), 1)
        self.assertEqual(rss.report["Anthropic /research"], "error: 404 Not Found")


class SpainReportTests(SourceTestCase):
    def test_each_newspaper_leaves_a_trace(self):
        with patch.object(spain.httpx, "get", return_value=Page(ReportTests.FEED)):
            self.assertEqual(len(spain._fetch_feed("El Mundo", "https://e/rss")), 2)
        with patch.object(spain.httpx, "get", side_effect=RuntimeError("403 Forbidden")):
            self.assertEqual(spain._fetch_feed("The Guardian", "https://g/rss"), [])
        self.assertEqual(rss.report, {"El Mundo": "2 items", "The Guardian": "error: 403 Forbidden"})


def feed(*items):
    """An RSS feed from (id, age in days or None) pairs, newest first."""
    now = datetime.now(timezone.utc)
    return Page("<rss><channel>" + "".join(
        f"<item><title>Post {guid}</title><link>https://a.blog/p/{guid}</link><guid>{guid}</guid>"
        + (f"<pubDate>{(now - timedelta(days=age)).strftime('%a, %d %b %Y %H:%M:%S GMT')}</pubDate>" if age is not None else "")
        + "</item>" for guid, age in items) + "</channel></rss>")


class NewItemsTests(SourceTestCase):
    def new(self, page, last):
        with patch.object(rss, "_get", return_value=page):
            items, top = rss._fetch_one("https://a.blog/feed", "Autor", last)
        return [a["id"] for a in items], top

    def test_everything_above_the_last_post_seen_whatever_its_date(self):
        self.assertEqual(self.new(feed(("c", 1), ("b", 20), ("a", 30)), "a"), (["c", "b"], "c"))
        self.assertEqual(self.new(feed(("c", 1), ("b", 20)), "c"), ([], "c"))

    def test_a_source_just_added_brings_its_last_week_and_not_its_archive(self):
        self.assertEqual(self.new(feed(("d", 1), ("c", 6), ("b", 8), ("a", 300)), None), (["d", "c"], "d"))
        self.assertEqual(self.new(feed(("b", 40), ("a", 300)), None), ([], "b"))
        self.assertEqual(self.new(feed(("b", None), ("a", None)), None), (["b", "a"], "b"))

    def test_a_deleted_post_does_not_bring_the_archive_back(self):
        self.assertEqual(self.new(feed(("c", 1), ("b", 20), ("a", 30)), "borrado"), (["c"], "c"))


class SubscriptionTests(SourceTestCase):
    LISTED = [{"site_name": "Noahpinion", "rss_url": "https://www.noahpinion.blog/feed", "tag": "main"},
              {"site_name": "Lab", "rss_url": "https://lab.substack.com/feed", "tag": "ia"},
              {"site_name": "Diario", "rss_url": "https://diario.es/rss", "tag": "main"}]

    def setUp(self):
        super().setUp()
        self.saved = {"feeds.json": self.LISTED}
        for patcher in (patch.object(rss.storage, "read_json", side_effect=self.saved.get),
                        patch.object(rss.storage, "write_json", side_effect=self.saved.__setitem__)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def profile(self, *publications):
        page = Page("")
        page.json = lambda: {"subscriptions": [{"publication": p} for p in publications]}
        return patch.object(substack.httpx, "get", return_value=page)

    def names(self, tag="main"):
        return [f["site_name"] for f in rss._feeds(tag)]

    def test_main_adds_the_substacks_he_follows_once_each(self):
        with self.profile({"name": "Noahpinion", "subdomain": "noahpinion", "custom_domain": "www.noahpinion.blog"},
                          {"name": "Lab Notes", "subdomain": "lab", "custom_domain": "lab.org"},
                          {"name": " Slow Boring ", "subdomain": "slowboring", "custom_domain": "www.slowboring.com"},
                          {"name": "Fetén", "subdomain": "feten", "custom_domain": None}, None):
            feeds = rss._feeds("main")
        self.assertEqual([(f["site_name"], f["rss_url"]) for f in feeds[2:]],
                         [("Slow Boring", "https://www.slowboring.com/feed"),
                          ("Fetén", "https://feten.substack.com/feed")])
        self.assertEqual([f["site_name"] for f in feeds[:2]], ["Noahpinion", "Diario"])
        self.assertEqual(rss.report, {"Substack": "4 subscriptions"})

    def test_without_the_profile_the_last_list_is_used(self):
        with self.profile({"name": "Fetén", "subdomain": "feten"}):
            self.names()
        with patch.object(substack.httpx, "get", side_effect=RuntimeError("403 Forbidden")):
            self.assertEqual(self.names(), ["Noahpinion", "Diario", "Fetén"])
        self.assertEqual(rss.report["Substack"], "error: 403 Forbidden")
        with self.profile():  # a profile that comes empty is a failure too, not eighty farewells
            self.assertEqual(self.names(), ["Noahpinion", "Diario", "Fetén"])

    def test_the_other_tabs_do_not_ask_substack(self):
        with patch.object(substack.httpx, "get", side_effect=AssertionError("not needed")):
            self.assertEqual(self.names("ia"), ["Lab"])
        self.assertEqual(rss.report, {})


class ReportTests(SourceTestCase):
    FEED = """<rss><channel>
        <item><title>Informe</title><link>https://openai.com/index/informe</link><category>Research</category></item>
        <item><title>Cliente</title><link>https://openai.com/business/customer-stories/x</link></item>
        </channel></rss>"""

    def test_excluded_urls_are_dropped_and_the_category_is_kept(self):
        with patch.object(rss, "_get", return_value=Page(self.FEED)):
            [item] = rss._fetch_articles({"site_name": "OpenAI", "rss_url": "https://openai.com/rss",
                                          "exclude": ["/business/"]})
        self.assertEqual((item["title"], item["kind"]), ("Informe", "Research"))
        self.assertEqual(rss.report, {"OpenAI": "1 items"})

    def test_a_source_that_fails_or_comes_empty_leaves_a_trace(self):
        with patch.object(rss, "_get", side_effect=RuntimeError("403 Forbidden\nmore")):
            self.assertEqual(rss._fetch_one("https://a/rss", "Autor", "last"), ([], "last"))
            self.assertEqual(rss._fetch_articles({"site_name": "Centro", "rss_url": "https://b"}), [])
        with patch.object(rss, "_get", return_value=Page("<html>Verifica que\neres humano</html>")):
            self.assertEqual(rss._fetch_articles({"site_name": "Vacío", "rss_url": "https://c"}), [])
            self.assertEqual(rss._fetch_one("https://d/rss", "Muro", None), ([], ""))
        self.assertEqual(rss.report, {"Autor": "error: 403 Forbidden", "Centro": "error: 403 Forbidden",
                                      "Vacío": "error: empty feed",
                                      "Muro": "error: empty feed, 37 characters: <html>Verifica que eres humano</html>"})

    def test_the_nightly_can_run_one_step_and_stores_the_report(self):
        written = {}
        with patch.dict(server.os.environ, {"CRON_SECRET": ""}), \
             patch.object(ia, "curate_ia", side_effect=lambda: rss.failed("METR", "timeout")), \
             patch.object(server.storage, "write_json", side_effect=lambda n, o: written.update({n: o})):
            result = server.app.test_client().get("/api/nightly/curate?only=ia").json
        self.assertEqual([s["step"] for s in result["steps"]], ["ia"])
        self.assertEqual(written["sources.json"]["sources"], {"METR": "error: timeout"})


class IaWindowTests(unittest.TestCase):
    def test_keeps_the_last_30_days(self):
        def item(days):
            day = datetime.now(timezone.utc) - timedelta(days=days)
            return {"title": f"Hace {days}", "source_url": f"https://x.org/{days}", "site_name": "Anthropic",
                    "kind": "", "summary": "", "published_date": day.isoformat()}
        with patch.object(ia, "fetch_latest_by_tag", return_value=[item(1), item(29), item(31)]), \
             patch.object(ia.read_store, "load", return_value={}), patch.object(ia.storage, "write_json"):
            self.assertEqual([a["title"] for a in ia.curate_ia()["articles"]], ["Hace 1", "Hace 29"])


class IaPageTests(unittest.TestCase):
    def test_sources_keep_the_order_of_the_file_and_read_items_disappear(self):
        def item(source, n, kind=""):
            return {"title": f"{source} {n}", "url": f"https://x.org/{source}/{n}", "source": source,
                    "kind": kind, "summary": "Resumen", "date": "", "app_url": ""}
        stored = {"ia.json": {"generated_at": "2026-12-26T02:00:00+00:00", "articles": [
            item("OpenAI", 1, "Research"), item("OpenAI", 2), item("Anthropic", 1), item("METR", 1)]}}
        with patch.object(server.storage, "read_json", side_effect=lambda n: stored.get(n)), \
             patch.object(server.read_store, "load", return_value={"https://x.org/METR/1": "date"}):
            page = BeautifulSoup(server.app.test_client().get("/ia").data, "html.parser")
        self.assertEqual([h.get_text() for h in page.select(".section-title")], ["OpenAI", "Anthropic"])
        self.assertEqual(page.select_one(".card-source").get_text(), "Research")
        self.assertEqual(page.select_one(".card-note").get_text(), "Resumen")
        self.assertEqual(page.select_one("#unreadCount").get_text(), "3")
        self.assertEqual(page.select_one(".page-nav .active").get_text(), "IA")


if __name__ == "__main__":
    unittest.main()
