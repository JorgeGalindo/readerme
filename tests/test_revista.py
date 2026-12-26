import io
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import revista
import server
import storage

PNG = b"\x89PNG\r\n\x1a\n" + struct.pack(">I4sII", 13, b"IHDR", 640, 480) + b"\x08\x02\x00\x00\x00"
JPEG = b"\xff\xd8\xff\xe0\x00\x04ab\xff\xc0\x00\x11\x08" + struct.pack(">HH", 1600, 1200) + b"\x03" + b"\x00" * 12

PAGES = {
    "guarda": ("es", "plancha", '<h1 class="lamina"><img src="../img/portada.jpg" alt="Viernes"/></h1>'),
    "sumario": ("es", "sumario", '<h1>Sumario</h1><p class="entrada"><a href="a01.xhtml">Uno</a></p>'
                                 '<p class="entrada"><a href="a02.xhtml">Dos</a></p>'),
    "nota": ("es", "texto propio", "<h1>Esta semana</h1>"),
    "a01": ("en", "texto", '<h1 class="lamina"><img src="../img/portada.jpg" alt="Uno"/></h1><p>Caf\u00e9 &amp; t\u00e9<a id="x"/>'
                           '<sup><a class="nota" epub:type="noteref" href="#a01-n1" id="a01-r1">1</a></sup></p>'
                           '<figure><img src="../img/grafico.png" alt=""/></figure><p><a href="https://a.blog/p/1">Fuente</a></p>'),
    "a02": ("es", "texto", '<p xml:lang="es" lang="es">Dos, y <a href="a01.xhtml#a01-n1">una nota</a></p>'),
    "creditos": ("es", "texto propio", "<h1>Este n\u00famero</h1>"),
}


def epub(number=1, pages=PAGES, image=PNG):
    items = "".join(f'<item id="t-{p}" href="texto/{p}.xhtml" media-type="application/xhtml+xml"/>' for p in pages)
    book = io.BytesIO()
    with zipfile.ZipFile(book, "w") as z:
        z.writestr("META-INF/container.xml", '<container><rootfiles><rootfile full-path="OEBPS/libro.opf"/></rootfiles></container>')
        z.writestr("OEBPS/libro.opf", f"""<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf"
            xmlns:dc="http://purl.org/dc/elements/1.1/"><metadata><dc:title>Viernes {number} · 26 de diciembre de 2026</dc:title>
            <dc:date>2026-12-26</dc:date><meta name="cover" content="cover"/></metadata><manifest>{items}
            <item id="cover" href="img/portada.jpg"/><item id="g" href="img/grafico.png"/></manifest>
            <spine>{"".join(f'<itemref idref="t-{p}"/>' for p in pages)}</spine></package>""")
        z.writestr("OEBPS/img/portada.jpg", JPEG)
        z.writestr("OEBPS/img/grafico.png", image)
        for name, (lang, css, body) in pages.items():
            z.writestr(f"OEBPS/texto/{name}.xhtml", f'<?xml version="1.0"?><!DOCTYPE html><html xmlns="http://www.w3.org/1999/xhtml" '
                       f'xml:lang="{lang}" lang="{lang}"><head><title>T {name}</title></head><body class="{css}">{body}</body></html>')
    return book


class MagazineTests(unittest.TestCase):
    def setUp(self):
        # All fixtures stay inside this repository, including temporary files.
        directory = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name)
        for patcher in (patch.object(storage, "DATA_DIR", self.data), patch.object(storage, "remote_enabled", return_value=False),
                        patch.object(storage, "_kv_enabled", return_value=False), patch.object(storage, "_site_secret", return_value=None)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client = server.app.test_client()

    def stored(self):
        return sorted(p.name for p in (self.data / "revista").glob("*"))

    def text(self, path):
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["X-Robots-Tag"], "noindex")
        self.assertIn("default-src 'none'", response.headers["Content-Security-Policy"])
        return response.get_data(as_text=True)

    def test_the_epub_becomes_web_pages(self):
        issue, images = revista.read_epub(epub())
        first = next(p for p in issue["pages"] if p["id"] == "a01")
        jpg, png = sorted(images, key=lambda n: n.endswith("png"))
        self.assertEqual((first["lang"], first["class"], first["title"]), ("en", "texto", "T a01"))
        self.assertIn(f'src="/{jpg.replace("revista/", "revista/img/")}" width="1200"', first["html"].replace('alt="Uno" ', ""))
        self.assertIn('height="480" loading="lazy"', first["html"])
        self.assertIn('Café &amp; té<a id="x"></a>', first["html"])  # an XHTML <a/> would stay open in HTML
        self.assertIn('href="#a01-n1"', first["html"])
        self.assertIn('href="https://a.blog/p/1"', first["html"])
        self.assertNotIn("epub:type", first["html"])
        self.assertIn('<a href="/revista/a01#a01-n1">', issue["pages"][4]["html"])
        self.assertEqual((issue["date"], issue["cover"]["height"]), ("2026-12-26", 1600))
        self.assertEqual(issue["images"], sorted([jpg, png]))

    def test_a_new_issue_replaces_the_previous_one_and_its_images(self):
        revista.publish(epub(1))
        first = self.stored()
        revista.publish(epub(2, image=PNG + b"otro"))
        self.assertEqual(len(first), 2)
        self.assertEqual(len(self.stored()), 2)
        self.assertEqual(len(set(first) & set(self.stored())), 1)  # the cover is the same picture
        self.assertTrue(revista.load()["title"].startswith("Viernes 2"))

    def test_if_the_upload_breaks_the_tab_keeps_the_previous_issue(self):
        revista.publish(epub(1))
        with patch.object(storage, "write_bytes", side_effect=OSError("offline")), self.assertRaises(OSError):
            revista.publish(epub(2, image=PNG + b"otro"))
        self.assertIn("Viernes 1", self.text("/revista"))
        self.assertEqual(len(self.stored()), 2)

    def test_the_tab_shows_cover_and_contents_and_links_every_page(self):
        revista.publish(epub())
        html = self.text("/revista")
        self.assertIn("portada-revista", html)
        for page in ("nota", "a01", "a02", "creditos"):
            self.assertEqual(html.count(f'"/revista/{page}"'), 1, page)
        self.assertNotIn('"/revista/guarda"', html)
        self.assertNotIn("<script", html)  # home.js would take a swipe back to Portadas

    def test_each_article_leads_to_the_next(self):
        revista.publish(epub())
        self.assertIn('class="siguiente" href="/revista/a02"', self.text("/revista/a01"))
        self.assertIn('<article class="texto" lang="en">', self.text("/revista/a01"))
        last = self.text("/revista/creditos")
        self.assertNotIn("siguiente", last)
        self.assertIn('<a href="/revista">Sumario</a>', last)
        gone = self.client.get("/revista/a99")
        self.assertEqual((gone.status_code, gone.location), (302, "/revista"))

    def test_images_are_served_for_ever_and_nothing_else_is(self):
        revista.publish(epub())
        for name in self.stored():
            image = self.client.get(f"/revista/img/{name}")
            self.assertEqual(image.status_code, 200)
            self.assertIn(image.mimetype, ("image/png", "image/jpeg"))
            self.assertIn("immutable", image.headers["Cache-Control"])
        for name in ("0" * 16 + ".png", "revista.json", "..%2Frevista.json", "x.png"):
            self.assertEqual(self.client.get(f"/revista/img/{name}").status_code, 404)

    def test_without_an_issue_the_tab_says_so(self):
        self.assertIn("Todavía no hay ningún número", self.text("/revista"))

    def test_it_is_the_last_tab(self):
        nav = self.text("/revista").split('<nav class="page-nav">')[1].split("</nav>")[0]
        self.assertTrue(nav.strip().endswith('<a href="/revista" class="active" aria-current="page">Revista</a>'))

    def test_the_mini_can_store_its_images(self):
        with patch.dict(server.os.environ, {"CRON_SECRET": "s"}):
            headers = {"Authorization": "Bearer s"}
            self.assertEqual(self.client.put("/api/store/revista/0a.jpg", data=b"x", headers=headers).status_code, 200)
            self.assertEqual(self.client.delete("/api/store/revista/0a.jpg", headers=headers).status_code, 200)
            self.assertEqual(self.client.put("/api/store/revista/0a.html", data=b"x", headers=headers).status_code, 404)
            self.assertEqual(self.client.put("/api/store/otra/0a.jpg", data=b"x", headers=headers).status_code, 404)


if __name__ == "__main__":
    unittest.main()
