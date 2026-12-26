"""IA tab: what the AI labs, and the groups that measure and evaluate them, publish.

One section per source in the order of feeds.json, newest first, with everything
from the last 30 days: OpenAI and Anthropic post enough to push a report out of a
fixed-length list in a week.
"""

from datetime import datetime, timedelta, timezone

from rss import fetch_latest_by_tag
import read_store
import storage

WINDOW_DAYS = 30
MAX_PER_FEED = 80


def curate_ia() -> dict:
    print("Fetching AI labs and evaluators…")
    since = (datetime.now(timezone.utc) - timedelta(days=WINDOW_DAYS)).isoformat()
    articles = read_store.filter_unread([{
        "title": a["title"],
        "url": a["source_url"],
        "source": a["site_name"],
        "kind": a["kind"],
        "summary": a["summary"],
        "date": a["published_date"],
        "app_url": a.get("app_url", ""),
    } for a in fetch_latest_by_tag("ia", max_per_feed=MAX_PER_FEED) if a["published_date"] >= since])
    result = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "articles": articles,
    }
    storage.write_json("ia.json", result)
    print(f"  Total: {len(articles)} publications")
    return result


if __name__ == "__main__":
    for a in curate_ia()["articles"]:
        print(f"  [{a['source']}] {a['date'][:10]} {a['title'][:80]}")
