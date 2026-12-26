"""RSS engine: fetch tagged feeds from feeds.json, return items new since last run.

State (rss_state.json) is one entry per rss_url with the latest seen item id
(GUID or link, whichever the feed exposes). On each run, everything above that
item is new. If the feed no longer has it, or was never read, its last week is.

Main also reads every Substack that Jorge follows (substack.py).
"""

import hashlib
import json
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Optional
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup

import storage
import substack

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36"
HTTP_HEADERS = {
    "User-Agent": UA,
    "Accept": "application/rss+xml, application/atom+xml, application/xml;q=0.9, text/xml;q=0.9, text/html;q=0.7, */*;q=0.5",
    "Accept-Language": "en-US,en;q=0.9,es;q=0.8",
}


# What each source gave in this run: "12 items" or "error: …". The nightly saves
# it as sources.json, because some sites answer a laptop and refuse Vercel, and
# a source that fails there leaves no other trace.
report: dict[str, str] = {}


def failed(site: str, why) -> None:
    reason = str(why).splitlines()[0] if str(why) else type(why).__name__
    print(f"  [skip] {site}: {reason}")
    report[site] = f"error: {reason}"


# El Confidencial answers a request from Vercel that claims to be Chrome with a
# block page, and serves the feed to one that says it is Readerme (as portadas.py).
OWN_NAME_HOSTS = {"rss.elconfidencial.com"}
OWN_UA = "Mozilla/5.0 (compatible; Readerme/1.0)"


def _get(url: str) -> httpx.Response:
    headers = {"User-Agent": OWN_UA} if urlsplit(url).hostname in OWN_NAME_HOSTS else HTTP_HEADERS
    r = httpx.get(url, headers=headers, timeout=20, follow_redirects=True)
    r.raise_for_status()
    return r


def _load_feeds() -> list[dict]:
    return storage.read_json("feeds.json") or []


SUBSCRIPTIONS = "substack_subs.json"  # the last list his Substack profile gave


def _feeds(tag: str) -> list[dict]:
    """The sources of a tab: its lines in feeds.json and, in Main, the Substacks
    he follows that are not there."""
    feeds = _load_feeds()
    if tag == "main":
        try:
            subs = substack.subscriptions()
            storage.write_json(SUBSCRIPTIONS, subs)
            report["Substack"] = f"{len(subs)} subscriptions"
        except Exception as e:
            failed("Substack", e)
            subs = storage.read_json(SUBSCRIPTIONS) or []
        feeds = feeds + substack.missing(feeds, subs)
    return [f for f in feeds if f.get("tag") == tag]


def _load_state() -> dict:
    return storage.read_json("rss_state.json") or {}


def _save_state(state: dict):
    storage.write_json("rss_state.json", state)


def _stable_id(item_url: str, guid: str) -> str:
    """Stable id per item: prefer GUID, fall back to URL hash."""
    if guid:
        return guid.strip()
    if item_url:
        return hashlib.sha1(item_url.encode()).hexdigest()
    return ""


def _parse_date(raw: str) -> str:
    """Best-effort: convert various RSS/Atom date formats to ISO 8601."""
    if not raw:
        return ""
    raw = raw.strip()
    # RFC 822 (RSS pubDate)
    try:
        dt = parsedate_to_datetime(raw)
        if dt:
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.isoformat()
    except (TypeError, ValueError):
        pass
    # ISO 8601 (Atom updated/published)
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.isoformat()
    except ValueError:
        return ""


def _strip_html(html: str, max_len: int = 400) -> str:
    if not html:
        return ""
    text = BeautifulSoup(html, "html.parser").get_text(separator=" ", strip=True)
    return text[:max_len]


def _parse_feed(xml_text: str, site_name: str, rss_url: str) -> list[dict]:
    """Parse RSS or Atom into a normalized article list (newest first)."""
    soup = BeautifulSoup(xml_text, "xml")

    items = soup.find_all("item")
    is_atom = False
    if not items:
        items = soup.find_all("entry")
        is_atom = True

    articles = []
    for it in items:
        title_el = it.find("title")
        title = title_el.text.strip() if title_el else ""
        if not title:
            continue

        # URL
        if is_atom:
            link_el = it.find("link", rel="alternate") or it.find("link")
            url = (link_el.get("href") if link_el else "") or ""
        else:
            link_el = it.find("link")
            url = link_el.text.strip() if link_el else ""

        # GUID / id
        guid_el = it.find("guid") or it.find("id")
        guid = guid_el.text.strip() if guid_el else ""

        # Date
        date_raw = ""
        for tag in ("pubDate", "published", "updated", "dc:date"):
            el = it.find(tag)
            if el and el.text:
                date_raw = el.text
                break
        published_iso = _parse_date(date_raw)

        # Summary
        summary_html = ""
        for tag in ("description", "summary", "content:encoded", "content"):
            el = it.find(tag)
            if el and el.text:
                summary_html = el.text
                break
        summary = _strip_html(summary_html)

        # Author
        author = ""
        author_el = it.find("author") or it.find("dc:creator")
        if author_el:
            if author_el.find("name"):
                author = author_el.find("name").text.strip()
            else:
                author = author_el.text.strip()

        # Category (OpenAI tells research from product news with it)
        kind_el = it.find("category")
        kind = (kind_el.get("term") or kind_el.text).strip() if kind_el else ""

        articles.append({
            "id": _stable_id(url, guid),
            "title": title,
            "source_url": url,
            "site_name": site_name,
            "summary": summary,
            "author": author,
            "published_date": published_iso,
            "kind": kind,
            "_feed": rss_url,
        })

    # Substack posts on a custom domain never reach the iOS app; route them
    # through open.substack.com, which does. See substack.py for the why.
    if articles and substack.is_substack(soup):
        sample = next((a["source_url"] for a in articles if a.get("source_url")), "")
        pub = substack.resolve_pub(rss_url, soup, sample)
        if pub:
            for a in articles:
                target = substack.app_url(a.get("source_url", ""), pub)
                if target:
                    a["app_url"] = target

    return articles


FIRST_DAYS = 7


def _fetch_one(rss_url: str, site_name: str, last_seen_id: Optional[str]) -> tuple[list[dict], str]:
    """Fetch and parse one feed. Returns (new_items, new_last_seen_id).

    new_items = the articles above last_seen_id. When the feed does not have it
    (a source just added, or a post its author deleted), the last FIRST_DAYS days:
    the rest is archive, and Main would show it as if it were news.
    """
    try:
        text = _get(rss_url).text
        articles = _parse_feed(text, site_name, rss_url)
    except Exception as e:
        failed(site_name, e)
        return [], last_seen_id or ""

    if not articles:  # a block page answers 200 too: keep the start of it
        failed(site_name, f"empty feed, {len(text)} characters: {' '.join(text[:200].split())}")
        return [], last_seen_id or ""
    report[site_name] = f"{len(articles)} items"

    ids = [a["id"] for a in articles]
    if last_seen_id in ids:
        return articles[:ids.index(last_seen_id)], ids[0]
    since = (datetime.now(timezone.utc) - timedelta(days=FIRST_DAYS)).isoformat()
    return [a for a in articles if not a["published_date"] or a["published_date"] >= since], ids[0]


def _fetch_articles(feed: dict) -> list[dict]:
    """Dispatch by feed_type. Default 'rss' parses RSS/Atom; the other types read
    the listing page of sites that don't expose feeds. `exclude` in feeds.json
    drops items whose URL contains any of those strings."""
    url = feed["rss_url"]
    site = feed.get("site_name") or url
    feed_type = feed.get("feed_type", "rss")
    try:
        if feed_type == "cards":
            articles = _fetch_cards(url, site, feed["path"])
        elif feed_type == "google_news":
            articles = _fetch_google_news(url, site)
        elif feed_type == "anthropic":
            articles = _fetch_anthropic(url, site)
        elif feed_type == "scrape_epc":
            articles = _fetch_epc_scrape(url, site)
        else:
            articles = _parse_feed(_get(url).text, site, url)
    except Exception as e:
        failed(site, e)
        return []
    exclude = feed.get("exclude", [])
    articles = [a for a in articles if not any(part in a["source_url"] for part in exclude)]
    if articles:
        report[site] = f"{len(articles)} items"
    else:
        failed(site, "empty feed")
    return articles


def fetch_latest_by_tag(tag: str, max_per_feed: int = 10, sleep_between: float = 0.3) -> list[dict]:
    """Fetch the latest N items from each feed with the given tag, ignoring state.

    Used by sections like Thinktanks where we always want the freshest items
    rather than only deltas-since-last-run. Each item carries the feed's `subtag`
    if defined in feeds.json.
    """
    feeds = _feeds(tag)
    out = []
    for f in feeds:
        subtag = f.get("subtag", "")
        articles = _fetch_articles(f)
        for a in articles[:max_per_feed]:
            a["subtag"] = subtag
            out.append(a)
        time.sleep(sleep_between)
    return out


def _item(url: str, title: str, site_name: str, feed_url: str,
          summary: str = "", date: str = "", kind: str = "") -> dict:
    return {
        "id": hashlib.sha1(url.encode()).hexdigest(),
        "title": title,
        "source_url": url,
        "site_name": site_name,
        "summary": summary,
        "author": "",
        "published_date": date,
        "kind": kind,
        "_feed": feed_url,
    }


_CARD_DATE = re.compile(r"([A-Z][a-z]{2})[a-z]* (\d{1,2}),? (20\d\d)")


def _fetch_cards(page_url: str, site_name: str, path: str) -> list[dict]:
    """Listing page with one card per publication: a link under `path` around the
    heading and, next to it, a tag, the date and a line of summary. For the AI
    Security Institute, which publishes no RSS."""
    soup = BeautifulSoup(_get(page_url).text, "html.parser")
    out = []
    for link in soup.select(f"a[href*='{path}']"):
        heading = link.find(["h2", "h3", "h4"])
        if not heading:
            continue
        lines = [p.get_text(" ", strip=True) for p in link.parent.find_all("p")]
        day = next((m for m in map(_CARD_DATE.fullmatch, lines) if m), None)
        out.append(_item(
            urljoin(page_url, link["href"]), heading.get_text(" ", strip=True), site_name, page_url,
            summary=max(lines, key=len, default="")[:400],
            date=datetime.strptime(" ".join(day.groups()), "%b %d %Y").replace(tzinfo=timezone.utc).isoformat()
            if day else ""))
    return out


def _fetch_google_news(rss_url: str, site_name: str) -> list[dict]:
    """One site through Google News' public RSS, for those that turn servers away
    (the Tony Blair Institute answers 429 to Vercel). It comes unsorted, with the
    publisher after the title and no real summary."""
    articles = _parse_feed(_get(rss_url).text, site_name, rss_url)
    for a in articles:
        a["title"] = a["title"].rsplit(" - ", 1)[0]
        a["summary"] = ""
    return sorted(articles, key=lambda a: a["published_date"], reverse=True)


ANTHROPIC_PAGES = ("news", "research", "institute", "engineering")
_NEXT_PAYLOAD = re.compile(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)')


def _fetch_anthropic(base_url: str, site_name: str) -> list[dict]:
    """Anthropic publishes no RSS. Its listing pages carry their articles as JSON
    (title, date, summary) in the Next.js payload; no single page has them all."""
    decoder = json.JSONDecoder()
    found: dict[str, dict] = {}
    for page in ANTHROPIC_PAGES:
        try:
            html = _get(urljoin(base_url, page)).text
        except Exception as e:
            failed(f"{site_name} /{page}", e)
            continue
        payload = "".join(json.loads(chunk) for chunk in _NEXT_PAYLOAD.findall(html))
        for start in re.finditer(r'\{"_id":', payload):
            try:
                art, _ = decoder.raw_decode(payload, start.start())
            except ValueError:
                continue
            if art.get("_type") != "article" or not art.get("title") or not art.get("publishedOn"):
                continue
            slug = (art.get("slug") or {}).get("current")
            target = art.get("linkedUrl") or (f"/{art.get('articleType')}/{slug}" if slug else "")
            url = urljoin(base_url, target)
            # The same article also appears, without summary, as a related link.
            if not target or (url in found and not art.get("summary")):
                continue
            teams = art.get("cardTeams") or []
            found[url] = _item(url, " ".join(art["title"].split()), site_name, base_url,
                               summary=_strip_html(art.get("summary") or ""),
                               date=_parse_date(art["publishedOn"]),
                               kind=teams[0].get("title", "") if teams else "")
    return sorted(found.values(), key=lambda a: a["published_date"], reverse=True)


def _fetch_epc_scrape(page_url: str, site_name: str, max_items: int = 20) -> list[dict]:
    """European Policy Centre publishes no RSS. Scrape /publications/ HTML."""
    soup = BeautifulSoup(_get(page_url).text, "html.parser")
    seen = set()
    out = []
    for a in soup.select("a[href*='/publication/']"):
        href = urljoin(page_url, a.get("href", ""))
        if href in seen:
            continue
        text = a.get_text(strip=True)
        # Filter labels like 'OP-ED' / 'Read more' / single-word category links
        if not text or len(text) < 20 or text.lower() in ("read more", "publications"):
            continue
        seen.add(href)
        out.append(_item(href, text, site_name, page_url))
        if len(out) >= max_items:
            break
    return out


@dataclass
class RSSBatch:
    articles: list[dict]
    state: dict

    def commit(self) -> None:
        """Acknowledge feed positions only after the articles have been saved."""
        _save_state(self.state)


def fetch_batch_by_tag(tag: str, sleep_between: float = 0.3) -> RSSBatch:
    """Fetch all feeds with the given tag, return new items since last run.

    The returned batch leaves rss_state.json unchanged until commit().
    """
    feeds = _feeds(tag)
    state = _load_state()

    all_new = []
    for f in feeds:
        rss_url = f["rss_url"]
        site = f.get("site_name") or rss_url
        last = state.get(rss_url)
        new_items, new_top = _fetch_one(rss_url, site, last)
        if new_items:
            print(f"  [{site}] {len(new_items)} new")
        if new_top:
            state[rss_url] = new_top
        all_new.extend(new_items)
        time.sleep(sleep_between)

    return RSSBatch(all_new, state)


def fetch_by_tag(tag: str, sleep_between: float = 0.3) -> list[dict]:
    """Fetch and immediately acknowledge a batch (standalone CLI helper).

    Consumers that persist articles should use fetch_batch_by_tag and commit
    the batch after saving, so a failed write cannot lose unread articles.
    """
    batch = fetch_batch_by_tag(tag, sleep_between)
    batch.commit()
    return batch.articles


if __name__ == "__main__":
    items = fetch_by_tag("main")
    print(f"\nTotal new items (main): {len(items)}")
    for a in items[:5]:
        print(f"  [{a['site_name']}] {a['title']}")
