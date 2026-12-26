"""IA tab: what the AI labs, and the groups that measure and evaluate them, publish.

One section per source in the order of feeds.json, newest first. No scoring.
"""

from datetime import datetime, timezone

from rss import fetch_latest_by_tag
import read_store
import storage

MAX_PER_FEED = 15


def curate_ia() -> dict:
    print("Fetching AI labs and evaluators…")
    articles = read_store.filter_unread([{
        "title": a["title"],
        "url": a["source_url"],
        "source": a["site_name"],
        "kind": a["kind"],
        "summary": a["summary"],
        "date": a["published_date"],
        "app_url": a.get("app_url", ""),
    } for a in fetch_latest_by_tag("ia", max_per_feed=MAX_PER_FEED)])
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
