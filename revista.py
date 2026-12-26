#!/usr/bin/env python3
"""Revista tab: the current issue of «Viernes», his weekly magazine for the Kindle.

    .venv/bin/python revista.py ~/repos/viernes/numeros/2026-12-26/"Viernes 01.epub"

The Mac mini makes the issue every Friday (private repo `viernes`) and, once it is
on its way to the Kindle, runs this script, which leaves the same EPUB in Redis:
the text of all its pages in revista.json and each image under revista/, named
after its content. A new issue replaces the previous one.

The articles belong to their authors: none of this goes into this repo, which is
public, and the pages ask search engines not to index them.
"""

import hashlib
import json
import posixpath
import re
import struct
import sys
import zipfile

from bs4 import BeautifulSoup

import storage

NAME = "revista.json"
FOLDER = "revista/"


def _size(data: bytes) -> tuple[int, int]:
    """(width, height) of a PNG or a JPEG, so that the page can keep the image's
    place while it loads and the text does not jump."""
    if data.startswith(b"\x89PNG"):
        return struct.unpack(">II", data[16:24])
    at = 2
    while at < len(data) - 9:
        marker, length = data[at + 1], struct.unpack(">H", data[at + 2:at + 4])[0]
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            height, width = struct.unpack(">HH", data[at + 5:at + 9])
            return width, height
        at += 2 + length
    raise ValueError("neither PNG nor JPEG")


def read_epub(path: str) -> tuple[dict, dict[str, bytes]]:
    """(issue, images): the issue as the tab shows it, and its images by the name
    they are stored under."""
    with zipfile.ZipFile(path) as z:
        files = {name: z.read(name) for name in z.namelist()}
    container = BeautifulSoup(files["META-INF/container.xml"], "xml")
    opf = container.find("rootfile")["full-path"]
    package, root = BeautifulSoup(files[opf], "xml"), posixpath.dirname(opf)
    items = {i["id"]: posixpath.join(root, i["href"]) for i in package.find_all("item")}

    images: dict[str, bytes] = {}

    def image(name: str) -> dict:
        data = files[name]
        stored = hashlib.sha256(data).hexdigest()[:16] + posixpath.splitext(name)[1].lower()
        images[FOLDER + stored] = data
        width, height = _size(data)
        return {"src": f"/revista/img/{stored}", "width": width, "height": height}

    pages = []
    for ref in package.find_all("itemref"):
        name = items[ref["idref"]]
        soup = BeautifulSoup(files[name], "html.parser")
        for n, img in enumerate(soup.body.find_all("img")):
            img.attrs.update(image(posixpath.normpath(posixpath.join(posixpath.dirname(name), img["src"]))))
            if n:
                img["loading"] = "lazy"
        for a in soup.body.find_all("a", href=True):
            page = re.fullmatch(r"([\w-]+)\.xhtml(#[\w-]+)?", a["href"])
            if page:
                a["href"] = f"/revista/{page[1]}{page[2] or ''}"
        for tag in soup.body.find_all(True):
            for attr in ("xml:lang", "epub:type"):
                del tag[attr]
        pages.append({"id": posixpath.splitext(posixpath.basename(name))[0],
                      "title": soup.title.get_text(strip=True), "lang": soup.html.get("lang", "es"),
                      "class": " ".join(soup.body.get("class", [])),
                      "html": soup.body.decode_contents().strip()})

    cover = package.find("meta", attrs={"name": "cover"})
    issue = {"title": package.find("title").get_text(strip=True), "date": package.find("date").get_text(strip=True),
             "cover": image(items[cover["content"]]), "pages": pages}
    return {**issue, "images": sorted(images)}, images


def publish(path: str) -> dict:
    """Images first and the text last: until revista.json changes, the tab keeps
    showing the previous issue whole, also if this fails halfway."""
    issue, images = read_epub(path)
    before = (storage.read_json(NAME) or {}).get("images", [])
    for name, data in images.items():
        if name not in before:
            storage.write_bytes(name, data)
    storage.write_json(NAME, issue)
    for name in set(before) - set(images):
        storage.delete(name)
    return issue


def load() -> dict:
    return storage.read_json(NAME) or {}


if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv(storage.DATA_DIR.parent / ".env.local")
    if not storage.remote_enabled():
        sys.exit("Falta CRON_SECRET en .env.local: sin él no puedo escribir en readerme.")
    done = publish(sys.argv[1])
    print(json.dumps({"numero": done["title"], "paginas": len(done["pages"]), "imagenes": len(done["images"])}, ensure_ascii=False))
