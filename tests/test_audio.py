import unittest
import unittest.mock
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import httpx
from bs4 import BeautifulSoup

import audio_ai
import server

NOW = datetime(2026, 12, 10, 8, 0, tzinfo=timezone.utc)


def main_item(i, hours_ago):
    return {"title": f"Post {i}", "source_url": f"https://ex.com/{i}", "summary": "x",
            "published_date": (NOW - timedelta(hours=hours_ago)).isoformat(),
            "_added_at": NOW.isoformat()}


class NewItemsTests(unittest.TestCase):
    def test_skips_covered_and_stale_items_newest_first(self):
        data = {"articles": [main_item(1, 60), main_item(2, 5), main_item(3, 2), main_item(4, 1)]}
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
        chosen, skipped = audio_ai.plan_budget(scripts, self.SUB, {"period": "1", "credits": 0})
        self.assertEqual(chosen, list(audio_ai.SECTIONS))
        self.assertEqual(skipped, [])

    def test_reserve_protects_the_rest_of_the_plan(self):
        sub = {**self.SUB, "used": 59_000}  # 41 000 left, floor 40 000
        scripts = {"espana": "a" * 1000, "main": "a" * 2000}
        chosen, skipped = audio_ai.plan_budget(scripts, sub, {"period": "1", "credits": 0})
        self.assertEqual((chosen, skipped), (["espana"], ["main"]))

    def test_monthly_cap_and_new_period(self):
        scripts = {"espana": "a" * 1000}
        with patch.object(audio_ai, "CAP", 1000):
            self.assertEqual(audio_ai.plan_budget(scripts, self.SUB, {"period": "1", "credits": 900})[0], [])
            self.assertEqual(audio_ai.plan_budget(scripts, self.SUB, {"period": "0", "credits": 900})[0], ["espana"])


    def test_without_plan_only_the_monthly_cap_counts(self):
        scripts = {"espana": "a" * 1000, "main": "a" * 1000}
        with patch.object(audio_ai, "CAP", 800):
            chosen, skipped = audio_ai.plan_budget(scripts, None, {"period": "2026-12", "credits": 0}, NOW)
        self.assertEqual((chosen, skipped), (["espana"], ["main"]))


class SpanishVoiceTests(unittest.TestCase):
    def pick(self, *answers):
        """spanish_voice() when ElevenLabs gives these answers, one per voice asked."""
        responses = [httpx.Response(code, json={"labels": {"accent": accent}}) for code, accent in answers]
        with patch.object(audio_ai.httpx, "get", side_effect=responses) as get:
            return audio_ai.spanish_voice("key"), get.call_count

    def test_first_choice_when_it_is_still_from_spain(self):
        self.assertEqual(self.pick((200, "peninsular")), (audio_ai.VOICES[0], 1))

    def test_a_voice_swapped_for_a_foreign_one_or_gone_is_skipped(self):
        self.assertEqual(self.pick((200, "en-british"), (400, None), (200, "peninsular")), (audio_ai.VOICES[2], 3))

    def test_never_reads_with_a_foreign_voice(self):
        with self.assertRaises(RuntimeError):
            self.pick(*[(200, "en-british")] * len(audio_ai.VOICES))

    def test_a_key_that_cannot_read_voices_uses_the_first(self):
        self.assertEqual(self.pick((401, None)), (audio_ai.VOICES[0], 1))


class PageTests(unittest.TestCase):
    def entry(self, at):
        return {"papers": {"name": "audio/papers-x.mp3",
                           "text": "Uno.\n\nDos.", "at": at.isoformat()}}

    def test_audio_only_shows_on_its_madrid_day(self):
        with patch.object(server.storage, "read_json", return_value=self.entry(NOW)):
            self.assertEqual(server.audio_for("papers", NOW)["src"], "/audio/audio/papers-x.mp3")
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
        self.assertEqual(soup.select_one("audio.audio-player")["src"], "/audio/audio/papers-x.mp3")
        self.assertEqual([p.text for p in soup.select(".audio-text p")], ["Uno.", "Dos."])

    def test_dev_route_rejects_other_paths(self):
        self.assertEqual(server.app.test_client().get("/audio/../data/feeds.json").status_code, 404)


if __name__ == "__main__":
    unittest.main()


class RedisStorageTests(unittest.TestCase):
    def setUp(self):
        self.db = {}

        def fake_post(url, headers, json, timeout):
            cmd, key, *rest = json
            result = {"GET": lambda: self.db.get(key), "SET": lambda: self.db.update({key: rest[0]}) or "OK",
                      "DEL": lambda: int(self.db.pop(key, None) is not None),
                      "EXISTS": lambda: int(key in self.db)}[cmd]()
            resp = unittest.mock.Mock()
            resp.json.return_value = {"result": result}
            return resp

        env = {"KV_REST_API_URL": "https://kv.test", "KV_REST_API_TOKEN": "t"}
        self.patches = [patch.dict("os.environ", env), patch.object(server.storage.httpx, "post", fake_post)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def test_json_and_bytes_roundtrip_and_delete(self):
        s = server.storage
        s.write_json("x.json", {"a": "ñ"})
        s.write_bytes("audio/a.mp3", b"\x00\xffID3")
        self.assertEqual(s.read_json("x.json"), {"a": "ñ"})
        self.assertEqual(s.read_bytes("audio/a.mp3"), b"\x00\xffID3")
        self.assertTrue(s.exists("audio/a.mp3"))
        s.delete("audio/a.mp3")
        self.assertIsNone(s.read_bytes("audio/a.mp3"))

    def test_config_files_fall_back_to_disk(self):
        self.assertIsNotNone(server.storage.read_json("feeds.json"))

    def test_audio_route_serves_ranges(self):
        server.storage.write_bytes("audio/main-1.mp3", bytes(range(100)))
        client = server.app.test_client()
        full = client.get("/audio/audio/main-1.mp3")
        self.assertEqual((full.status_code, full.mimetype, len(full.data)), (200, "audio/mpeg", 100))
        part = client.get("/audio/audio/main-1.mp3", headers={"Range": "bytes=10-19"})
        self.assertEqual((part.status_code, part.data), (206, bytes(range(10, 20))))
        self.assertEqual(client.get("/audio/audio/nope.mp3").status_code, 404)


class StoreEndpointTests(unittest.TestCase):
    def test_needs_the_secret_and_a_plain_name(self):
        client = server.app.test_client()
        with patch.dict("os.environ", {"CRON_SECRET": "s3"}), \
             patch.object(server.storage, "write_bytes") as write, \
             patch.object(server.storage, "read_bytes", return_value=b"{}"):
            self.assertEqual(client.put("/api/store/spain.json", data=b"x").status_code, 401)
            self.assertEqual(client.put("/api/store/spain.json", data=b"x",
                                        headers={"Authorization": "Bearer nope"}).status_code, 401)
            ok = {"Authorization": "Bearer s3"}
            self.assertEqual(client.put("/api/store/spain.json", data=b"x", headers=ok).status_code, 200)
            write.assert_called_once_with("spain.json", b"x")
            self.assertEqual(client.get("/api/store/audio/main-1.mp3", headers=ok).data, b"{}")
            self.assertEqual(client.get("/api/store/feeds.py", headers=ok).status_code, 404)
        with patch.dict("os.environ", {"CRON_SECRET": ""}):
            self.assertEqual(client.get("/api/store/spain.json").status_code, 401)
