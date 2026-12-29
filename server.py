"""Minimal Flask server for the readerme microsite.

No route calls a model: the AI steps (España radar + briefing, and the spoken
summary of each tab) run on the Mac mini with `claude -p`, see spain_ai.py and
audio_ai.py. The pages only read what the mini left in Redis.
"""

import hashlib
import os
import pathlib
import traceback
from datetime import datetime, timezone
from functools import cache
from itertools import groupby
from zoneinfo import ZoneInfo

import hmac
import io
import re

from flask import Flask, render_template, request, jsonify, send_file, abort, redirect, make_response, Response

import markets
import read_store
import revista
import rss
import storage
import portadas

app = Flask(__name__)


@cache
def _print_of(name: str) -> str:
    return hashlib.sha1((pathlib.Path(app.static_folder) / name).read_bytes()).hexdigest()[:8]


@app.template_global("static")
def static_url(name: str) -> str:
    """/static/<name> with the print of its content, so a browser can keep it for
    good. Vercel dates every file alike, and Flask tells a new version by date
    and size: without the print, an edit of the same size went unnoticed."""
    return f"/static/{name}?v={_print_of(name)}"


@app.after_request
def keep_static_files(response):
    fixed = request.args.get("v") or request.path.startswith("/static/letras/")
    if request.path.startswith("/static/") and fixed and response.status_code in (200, 206, 304):
        response.headers["Cache-Control"] = "public, max-age=31536000, s-maxage=31536000, immutable"
    return response


def _es_number(value: float) -> str:
    text = f"{value:.1f}".rstrip("0").rstrip(".")
    return text.replace(".", ",")


@app.template_filter("pct")
def pct(value) -> str:
    """87.5 -> «87,5%»; under 1 % is shown as «<1%»."""
    if not isinstance(value, (int, float)):
        return ""
    if 0 < value < 1:
        return "<1%"
    return _es_number(value) + "%"


@app.template_filter("pp")
def pp(value) -> str:
    """Weekly change in points: +3.5 -> «+3,5»; tiny or missing -> «=» / «»."""
    if not isinstance(value, (int, float)):
        return ""
    if abs(value) < 0.5:
        return "="
    return ("+" if value > 0 else "−") + _es_number(abs(value))


MADRID = ZoneInfo("Europe/Madrid")
DAYS = "lunes martes miércoles jueves viernes sábado domingo".split()
MONTHS = "ene feb mar abr may jun jul ago sep oct nov dic".split()


def _madrid(iso) -> datetime | None:
    try:
        at = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return None
    return (at if at.tzinfo else at.replace(tzinfo=timezone.utc)).astimezone(MADRID)


@app.template_filter("dia")
def day_label(iso, now: datetime | None = None) -> str:
    """The Madrid day of a date: «hoy», «ayer», «domingo, 27 dic»; «» without one."""
    at = _madrid(iso)
    if not at:
        return ""
    ago = ((now or datetime.now(timezone.utc)).astimezone(MADRID).date() - at.date()).days
    return {0: "hoy", 1: "ayer"}.get(ago) or f"{DAYS[at.weekday()]}, {at.day} {MONTHS[at.month - 1]}"


def _updated(iso) -> str:
    """«hoy a las 3:08», «el domingo, 27 dic, a las 3:08»."""
    at, day = _madrid(iso), day_label(iso)
    if not at:
        return ""
    return f"{day if day in ('hoy', 'ayer') else f'el {day},'} a las {at.hour}:{at:%M}"


ENGLISH_DATE = re.compile(r"(January|February|March|April|May|June|July|August|September|October|November|December) "
                          r"(\d{1,2})(?:, (\d{4}))?")
ENGLISH_MONTHS = ENGLISH_DATE.pattern[1:].split(")")[0].split("|")


@app.template_filter("opcion")
def outcome_label(text) -> str:
    """Polymarket's dates, shorter: «December 31, 2026» -> «31 dic 2026». A yes/no market has no label."""
    m = ENGLISH_DATE.fullmatch(text or "")
    if not m:
        return text or "Sí"
    return " ".join(x for x in (m[2], MONTHS[ENGLISH_MONTHS.index(m[1])], m[3]) if x)


@app.template_filter("sparks")
def sparks(event: dict, width: int = 200, height: int = 40) -> list[tuple[int, str]]:
    """The last month of a market as SVG paths, one per outcome. An outcome with
    only a few days of history is left out: it would be a stray stroke at the end."""
    series = [(i, dict(zip(o.get("dates") or [], o.get("prices") or []))) for i, o in enumerate(event["outcomes"])]
    series = [(i, s) for i, s in series if len(s) >= 5]
    if not series:
        return []
    days = sorted({d for _, s in series for d in s})
    peak = max(v for _, s in series for v in s.values())
    top = next(t for t in (10, 20, 40, 60, 100) if peak <= t * 0.95 or t == 100)
    x = {d: k * width / (len(days) - 1) for k, d in enumerate(days)}
    return [(i, "M" + "L".join(f"{x[d]:.1f} {1 + (height - 2) * (1 - s[d] / top):.1f}" for d in sorted(s)))
            for i, s in reversed(series)]  # the most likely one, last: on top


AUDIO_LABEL = {"espana": "España", "main": "Main", "thinktanks": "Thinktanks", "papers": "Papers"}


def audio_for(section: str, now: datetime | None = None) -> dict | None:
    """Today's spoken summary of a tab (Madrid date), or None."""
    entry = (storage.read_json("audio.json") or {}).get(section) or {}
    try:
        at = datetime.fromisoformat(entry.get("at", ""))
    except ValueError:
        return None
    now = now or datetime.now(timezone.utc)
    if not entry.get("name") or at.astimezone(MADRID).date() != now.astimezone(MADRID).date():
        return None
    return {"src": f"/audio/{entry['name']}", "text": entry.get("text", ""),
            "at": at.astimezone(MADRID).strftime("%H:%M"), "label": AUDIO_LABEL.get(section, section)}


@app.route("/audio/<path:name>")
def audio_file(name: str):
    """A tab's mp3 from storage. Range requests work (Safari needs them to play
    and seek); the name carries its timestamp, so it never changes."""
    if not name.startswith("audio/") or ".." in name or not name.endswith(".mp3"):
        abort(404)
    data = storage.read_bytes(name)
    if data is None:
        abort(404)
    response = send_file(io.BytesIO(data), mimetype="audio/mpeg", conditional=True,
                         download_name=name.rsplit("/", 1)[-1])
    response.headers["Cache-Control"] = "public, max-age=31536000, s-maxage=31536000, immutable"
    return response


@app.route("/")
def front_pages():
    return render_template("portadas.html", newspapers=portadas.NEWSPAPERS)


@app.route("/api/portadas/<paper_id>")
def api_front_page(paper_id: str):
    result = portadas.fetch_one(paper_id)
    if result is None:
        return jsonify({"ok": False, "error": "unknown newspaper"}), 404
    response = jsonify(result)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.route("/main")
def index():
    data = storage.read_json("main.json")
    if not data:
        return render_template("index.html", days=[], markets=[], total=0)

    # Newest first, as they come, under a heading per day.
    articles = read_store.filter_unread(data.get("articles", []))
    days = [(label or "sin fecha", list(group))
            for label, group in groupby(articles, key=lambda a: day_label(a.get("published_date")))]
    return render_template(
        "index.html",
        days=days,
        markets=markets.load("markets_main.json"),
        updated=_updated(data.get("generated_at")),
        total=len(articles),
        has_items=bool(data.get("articles")),
        audio=audio_for("main"),
    )


@app.route("/espana")
def espana():
    spain_data = storage.read_json("spain.json") or {}

    # The briefing only counts if it was written for today's candidates.
    fresh_ai = spain_data.get("radar_source") == "claude" and \
        spain_data.get("ai_for") == spain_data.get("generated_at")
    briefing = spain_data.get("briefing", "") if fresh_ai else ""

    return render_template(
        "espana.html",
        intl=spain_data.get("intl", []),
        spanish=spain_data.get("spanish", []),
        radar_source="claude" if fresh_ai else "rss",
        briefing=[p.strip() for p in briefing.split("\n\n") if p.strip()],
        markets=markets.load("markets.json"),
        updated=_updated(spain_data.get("generated_at")),
        audio=audio_for("espana"),
    )


@app.route("/thinktanks")
def thinktanks():
    tt_data = storage.read_json("thinktanks.json") or {}

    # Group by subtag, in this order; inside, the articles of a source go together.
    SUBTAG_LABEL = {"classic": "Classic", "spain": "España", "abundance": "Abundance"}
    unread = read_store.filter_unread(tt_data.get("articles", []))
    sections = []
    for sub, label in SUBTAG_LABEL.items():
        by_source: dict[str, list] = {}
        for a in unread:
            if (a.get("subtag") or "classic") == sub:
                by_source.setdefault(a.get("source", "Other"), []).append(a)
        if by_source:
            sections.append({"key": sub, "label": label, "articles": sum(by_source.values(), [])})

    return render_template(
        "thinktanks.html",
        sections=sections,
        total=sum(len(s["articles"]) for s in sections),
        updated=_updated(tt_data.get("generated_at")),
        has_items=bool(tt_data.get("articles")),
        audio=audio_for("thinktanks"),
    )


@app.route("/papers")
def papers():
    data = storage.read_json("papers.json")
    if not data:
        return render_template("papers.html", by_source={}, total=0)

    # Group by source, preserving insertion order from feeds.json.
    unread = read_store.filter_unread(data.get("articles", []))
    by_source: dict[str, list] = {}
    for a in unread:
        # NBER writes the authors in the title: «Title -- by Ann Lee, Bob Ray».
        title, _, authors = a.get("title", "").partition(" -- by ")
        by_source.setdefault(a.get("source", "Other"), []).append(
            {**a, "title": title, "author": a.get("author") or authors})

    return render_template("papers.html", by_source=by_source, total=len(unread),
                           updated=_updated(data.get("generated_at")), has_items=bool(data.get("articles")),
                           audio=audio_for("papers"))


@app.route("/ia")
def ia():
    data = storage.read_json("ia.json") or {}

    # Group by source, in the order of feeds.json.
    unread = read_store.filter_unread(data.get("articles", []))
    by_source: dict[str, list] = {}
    for a in unread:
        by_source.setdefault(a["source"], []).append(a)

    return render_template("ia.html", by_source=by_source, total=len(unread),
                           updated=_updated(data.get("generated_at")),
                           has_items=bool(data.get("articles")))


# Whole articles by other people: out of the search engines, and nothing that
# comes inside one can run or load anything from elsewhere.
MAGAZINE_HEADERS = {
    "X-Robots-Tag": "noindex",
    "Content-Security-Policy": "default-src 'none'; img-src 'self'; manifest-src 'self'; "
                               "font-src 'self' https://fonts.gstatic.com; "
                               "style-src 'self' https://fonts.googleapis.com",
}


@app.route("/revista")
@app.route("/revista/<page_id>")
def magazine(page_id: str = "sumario"):
    """The current issue: cover and contents, or one of its pages."""
    issue = revista.load()
    pages = {p["id"]: p for p in issue.get("pages", [])}
    page = pages.get(page_id)
    if not page and page_id != "sumario":
        return redirect("/revista")  # a page of an earlier issue
    contents = pages.pop("sumario", {}).get("html", "")
    pages.pop("guarda", None)  # the endpaper says what the cover says
    order = list(pages.values())
    at = order.index(page) if page in order else len(order)
    response = make_response(render_template(
        "revista.html", issue=issue, page=page, following=order[at + 1] if at + 1 < len(order) else None,
        loose=[p for p in order if f'"/revista/{p["id"]}"' not in contents]))
    response.headers.update(MAGAZINE_HEADERS)
    return response


@app.route("/revista/img/<name>")
def magazine_image(name: str):
    """An image of the issue. It is named after its content, so it never changes."""
    data = storage.read_bytes(revista.FOLDER + name) if re.fullmatch(r"[0-9a-f]{16}\.(jpg|png)", name) else None
    if data is None:
        abort(404)
    response = Response(data, mimetype="image/png" if name.endswith("png") else "image/jpeg")
    response.headers.update(MAGAZINE_HEADERS)
    response.headers["Cache-Control"] = "public, max-age=31536000, s-maxage=31536000, immutable"
    return response


@app.route("/api/read", methods=["POST"])
def api_read_mark():
    """Mark an item as read so it disappears from feeds permanently."""
    data = request.get_json(silent=True)
    url = data.get("url") if isinstance(data, dict) else None
    if not isinstance(url, str) or not url.strip():
        return jsonify({"ok": False, "error": "missing url"}), 400
    try:
        read_store.mark(url.strip())
    except Exception:
        app.logger.warning("Read ledger unavailable while marking an article")
        return jsonify({"ok": False, "error": "read ledger unavailable"}), 503
    return jsonify({"ok": True})


@app.route("/api/read/clear", methods=["POST"])
def api_read_clear():
    """Wipe the read ledger."""
    try:
        read_store.clear()
    except Exception:
        app.logger.warning("Read ledger unavailable while clearing")
        return jsonify({"ok": False, "error": "read ledger unavailable"}), 503
    return jsonify({"ok": True})


def _cron_authorized() -> bool:
    """Vercel Cron sends `Authorization: Bearer <CRON_SECRET>`. If no secret
    is configured we allow it (dev convenience)."""
    expected = os.environ.get("CRON_SECRET")
    if not expected:
        return True
    return request.headers.get("Authorization", "") == f"Bearer {expected}"


STORE_NAME = re.compile(r"^((audio|revista)/)?[a-z0-9_.-]+\.(json|mp3|jpg|png)$")


@app.route("/api/store/<path:name>", methods=["GET", "PUT", "DELETE"])
def api_store(name: str):
    """Read, write or delete a stored file for the Mac mini, which has
    CRON_SECRET but not the Redis credentials. Always needs the secret."""
    expected = os.environ.get("CRON_SECRET", "")
    given = request.headers.get("Authorization", "")
    if not expected or not hmac.compare_digest(given, f"Bearer {expected}"):
        return jsonify({"ok": False, "error": "unauthorized"}), 401
    if not STORE_NAME.match(name) or ".." in name:
        abort(404)
    if request.method == "PUT":
        storage.write_bytes(name, request.get_data())
        return jsonify({"ok": True})
    if request.method == "DELETE":
        storage.delete(name)
        return jsonify({"ok": True})
    data = storage.read_bytes(name)
    if data is None:
        abort(404)
    response = Response(data, mimetype="application/octet-stream")
    response.headers["Cache-Control"] = "no-store"
    return response


def _run_steps(steps: list[tuple[str, callable]]) -> dict:
    """Execute steps sequentially, logging timing + errors. Returns the response payload."""
    started = datetime.now(timezone.utc).isoformat()
    log: list[dict] = []
    for name, fn in steps:
        t0 = datetime.now(timezone.utc)
        try:
            fn()
            log.append({"step": name, "ok": True,
                        "secs": (datetime.now(timezone.utc) - t0).total_seconds()})
        except Exception as e:
            log.append({"step": name, "ok": False, "error": str(e),
                        "trace": traceback.format_exc().splitlines()[-5:],
                        "secs": (datetime.now(timezone.utc) - t0).total_seconds()})
    return {
        "ok": all(s["ok"] for s in log),
        "started": started,
        "finished": datetime.now(timezone.utc).isoformat(),
        "steps": log,
    }


@app.route("/api/nightly", methods=["GET", "POST"])
@app.route("/api/nightly/curate", methods=["GET", "POST"])
def api_nightly_curate():
    """Nightly cycle: fetch + store everything. No model is called here; the
    España radar and briefing are added later by spain_ai.py on the mini.

    `?only=ia,papers` runs just those steps. sources.json keeps what each source
    gave in the last run, errors included."""
    if not _cron_authorized():
        return jsonify({"ok": False, "error": "unauthorized"}), 401

    from curator import curate
    from markets import fetch_markets, fetch_markets_main
    from spain import curate_spain
    from thinktanks import curate_thinktanks
    from papers import curate_papers
    from ia import curate_ia

    steps = [
        ("main_curate", curate),
        ("markets_main", fetch_markets_main),
        ("spain", curate_spain),
        ("thinktanks", curate_thinktanks),
        ("papers", curate_papers),
        ("ia", curate_ia),
        ("markets_spain", fetch_markets),
    ]
    only = request.args.get("only")
    if only:
        steps = [s for s in steps if s[0] in only.split(",")]

    rss.report.clear()
    result = _run_steps(steps)
    storage.write_json("sources.json", {"at": result["finished"], "sources": rss.report})
    return jsonify(result)
