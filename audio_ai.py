"""Spoken summaries for Main, España, Thinktanks and Papers, made on the Mac mini.

Runs from launchd right after spain_ai.py (ops/com.jorge.readerme-ia.plist).
For each tab with something new since its last audio, `claude -p` (the Claude
subscription, not the paid API) writes a short spoken script in Spanish, and
ElevenLabs reads it. The mp3 and audio.json go to Redis (Upstash); the page shows
a player only when the audio is from today.

Spending guard, checked against the ElevenLabs plan on every run:
  - readerme spends at most READERME_AUDIO_CAP credits per billing period
    (default 30 000; the ledger lives in Redis, audio_ledger.json, and counts
    ElevenLabs' own character-cost header);
  - it never takes the account below READERME_AUDIO_RESERVE (default 40 %) of
    the plan's credits, so the explainers keep their share. This needs the
    key's `user_read` permission; without it the period is the calendar
    month and only the cap applies;
  - Flash v2.5 costs half a credit per character.
A tab that does not fit is skipped and logged; nothing else changes.

    .venv/bin/python audio_ai.py            # normal run
    .venv/bin/python audio_ai.py --dry-run  # scripts + cost estimate, no audio
    .venv/bin/python audio_ai.py --force    # redo tabs already voiced
    .venv/bin/python audio_ai.py --force --only main papers

Needs CRON_SECRET in .env.local and the ElevenLabs key in
ELEVENLABS_API_KEY or the Keychain (service «elevenlabs-api-key»).
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import httpx
from dotenv import load_dotenv

import storage

ROOT = pathlib.Path(__file__).resolve().parent

CLAUDE = os.environ.get("CLAUDE_BIN", str(pathlib.Path.home() / ".local/bin/claude"))
MODEL = os.environ.get("READERME_MODEL", "claude-sonnet-5-5")

ELEVEN_API = "https://api.elevenlabs.io"
TTS_MODEL = os.environ.get("READERME_TTS_MODEL", "eleven_flash_v2_5")
CREDITS_PER_CHAR = {"eleven_flash_v2_5": 0.5, "eleven_turbo_v2_5": 0.5}.get(TTS_MODEL, 1.0)
CAP = int(os.environ.get("READERME_AUDIO_CAP", "30000"))
RESERVE = float(os.environ.get("READERME_AUDIO_RESERVE", "0.4"))
# Voices from Spain, in order of preference, each with the speed that gives it a
# news pace. The accent comes from the voice: `language_code` only sets the
# language, and a foreign voice says «c/z» like «s». Chosen on 26-dic-2026 among
# 86 peninsular female voices of the ElevenLabs library: low, steady, and a clear
# gap between «c/z» and «s». Inés is the lowest (133 Hz).
VOICES = (
    ("b8hczxpWV1VCBo2sB5jd", 1.1),   # Inés
    ("BXtvkfRgOYGPQKVRgufE", 0.95),  # Maite Jiménez
    ("GB7fZx4ubHWxbBE05abF", 1.1),   # Marina
)

# Order = priority when the budget only covers some tabs.
SECTIONS = ("espana", "main", "thinktanks", "papers")
MAX_ITEMS = {"main": 40, "thinktanks": 20, "papers": 20}
FRESH_DAYS = 7
MAX_SCRIPT_CHARS = 1600

SCHEMA = {
    "type": "object",
    "properties": {s: {"type": "string"} for s in SECTIONS},
    "required": list(SECTIONS),
    "additionalProperties": False,
}


# ---------- what is new in each tab ----------

def _when(value: str | None) -> datetime | None:
    if not value:
        return None
    for parse in (datetime.fromisoformat, parsedate_to_datetime):
        try:
            dt = parse(value)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except (ValueError, TypeError):
            continue
    return None


def _url(item: dict) -> str:
    return item.get("source_url") or item.get("url") or item.get("link") or ""


def new_items(section: str, data: dict, covered: set[str], now: datetime) -> list[dict]:
    """Items not voiced before and published within the tab's window (undated ones count).

    Main goes by publication date, newest first, over two days: after a lost
    feed state the nightly re-adds whole feeds with today's _added_at."""
    items = data.get("articles") or []
    window = timedelta(days=2 if section == "main" else FRESH_DAYS)
    epoch = datetime.min.replace(tzinfo=timezone.utc)
    if section == "main":
        items = sorted(items, key=lambda a: _when(a.get("published_date")) or epoch, reverse=True)
    out = []
    for item in items:
        url = _url(item)
        if not url or url in covered:
            continue
        when = _when(item.get("published_date") or item.get("date") or item.get("_added_at"))
        if when and now - when > window:
            continue
        out.append(item)
        if len(out) == MAX_ITEMS[section]:
            break
    return out


def _item_line(item: dict) -> str:
    who = ", ".join(x for x in (item.get("author"), item.get("site_name") or item.get("source")) if x)
    summary = " ".join((item.get("summary") or "").split())[:300]
    return f"- «{item.get('title', '').strip()}» ({who}). {summary}"


def build_prompt(material: dict[str, str]) -> str:
    blocks = "\n\n".join(f"=== {s.upper()} ===\n{material.get(s) or '(nada nuevo: devuelve cadena vacía)'}"
                         for s in SECTIONS)
    return f"""Escribe guiones para escuchar, uno por sección de un lector personal de noticias. Los leerá una voz sintética en español a un único oyente, Jorge, economista y analista político. Responde con el JSON pedido: una cadena por sección; cadena vacía si la sección dice que no hay nada nuevo.

Reglas para cada guion:
- Entre 120 y 180 palabras, unos 60-75 segundos. Nunca más de 1.400 caracteres.
- Prosa hablada en castellano, párrafos cortos, sin títulos, viñetas, emojis, comillas tipográficas raras ni marcas de formato.
- Empieza directamente por lo más relevante. Sin saludo, sin «en este resumen», sin anunciar lo que viene ni cerrar con despedidas.
- Agrupa por tema lo que va junto y deja fuera lo menor. No hace falta mencionar todo.
- Cada frase con sujeto. Nada de verbos figurados ni tríadas retóricas. Cuenta qué dice cada pieza, no lo valores.
- Cita al autor y luego el medio: «Noah Smith, en Noahpinion, sostiene que…». Traduce al castellano los títulos y las ideas en inglés.
- Escribe las cifras como se dicen: «treinta y uno coma dos por ciento», «dos mil veintiséis». Los números romanos también van en letra, porque la voz los lee como letras sueltas: «Felipe Sexto», «León Catorce», «siglo veintiuno».
- España: convierte el briefing en guion hablado y quédate con las cifras de mercados que más digan.
- Main: lo publicado en el último día en newsletters y blogs.
- Thinktanks y Papers: qué pregunta cada trabajo y qué encuentra, si el resumen lo dice.

{blocks}
"""


def ask_claude(prompt: str) -> dict:
    cmd = [CLAUDE, "-p", "--model", MODEL, "--output-format", "json",
           "--json-schema", json.dumps(SCHEMA), "--tools", "", "--strict-mcp-config",
           "--no-session-persistence"]
    # Never the paid API: an ANTHROPIC_API_KEY (e.g. from `vercel env pull`) would
    # take precedence over the subscription login.
    env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
    run = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=900, cwd=ROOT, env=env)
    if run.returncode:
        raise RuntimeError(f"claude -p failed ({run.returncode}): {run.stderr[-500:] or run.stdout[-500:]}")
    reply = json.loads(run.stdout)
    if reply.get("is_error") or not isinstance(reply.get("structured_output"), dict):
        raise RuntimeError(f"claude -p returned no structured output: {str(reply.get('result'))[:500]}")
    return reply["structured_output"]


def clean_script(text: str) -> str:
    text = (text or "").replace("\\n", "\n").replace("*", "").strip()
    return text[:MAX_SCRIPT_CHARS]


# ---------- ElevenLabs ----------

def eleven_key() -> str:
    key = os.environ.get("ELEVENLABS_API_KEY", "").strip()
    if not key:
        run = subprocess.run(["security", "find-generic-password", "-s", "elevenlabs-api-key", "-w"],
                             capture_output=True, text=True, timeout=10)
        key = run.stdout.strip()
    if not key:
        raise RuntimeError("no ElevenLabs key (ELEVENLABS_API_KEY or Keychain «elevenlabs-api-key»)")
    return key


def eleven(method: str, path: str, key: str, **kw) -> httpx.Response:
    r = httpx.request(method, ELEVEN_API + path, headers={"xi-api-key": key}, timeout=120, **kw)
    if r.status_code >= 400:
        raise RuntimeError(f"ElevenLabs {path} → {r.status_code}: {r.text[:300]}")
    return r


def subscription(key: str) -> dict | None:
    """The plan's usage, or None when the key lacks the `user_read` permission
    (then only the monthly cap applies)."""
    r = httpx.get(ELEVEN_API + "/v1/user/subscription", headers={"xi-api-key": key}, timeout=60)
    if r.status_code in (401, 403) and "missing_permissions" in r.text:
        return None
    if r.status_code >= 400:
        raise RuntimeError(f"ElevenLabs /v1/user/subscription → {r.status_code}: {r.text[:300]}")
    d = r.json()
    return {"tier": d.get("tier"), "used": int(d.get("character_count") or 0),
            "limit": int(d.get("character_limit") or 0),
            "reset": int(d.get("next_character_count_reset_unix") or 0)}


def spanish_voice(key: str) -> tuple[str, float]:
    """The first of VOICES that is still a voice from Spain. When ElevenLabs
    retires a voice its id goes on working with another one behind it: Charlotte
    became an English «Helen» without notice."""
    for voice, speed in VOICES:
        r = httpx.get(f"{ELEVEN_API}/v1/voices/{voice}", headers={"xi-api-key": key}, timeout=60)
        if r.status_code in (401, 403):  # the key cannot read voices: trust the list
            return voice, speed
        if r.status_code == 200 and (r.json().get("labels") or {}).get("accent") == "peninsular":
            return voice, speed
        print(f"Voice {voice} is not available as a voice from Spain ({r.status_code})", file=sys.stderr)
    raise RuntimeError("no voice from Spain left in VOICES: choose another in the ElevenLabs library")


def tts(text: str, voice: str, speed: float, key: str) -> tuple[bytes, float]:
    """The mp3 and what it cost, from ElevenLabs' character-cost header when sent."""
    body = {"text": text, "model_id": TTS_MODEL, "language_code": "es",
            "voice_settings": {"stability": 0.65, "similarity_boost": 0.75, "speed": speed}}
    r = eleven("POST", f"/v1/text-to-speech/{voice}", key,
               params={"output_format": "mp3_22050_32"}, json=body)
    if not r.content:
        raise RuntimeError("ElevenLabs returned no audio")
    try:
        cost = float(r.headers["character-cost"])
    except (KeyError, ValueError):
        cost = len(text) * CREDITS_PER_CHAR
    return r.content, cost


def period(sub: dict | None, now: datetime) -> str:
    """Billing period the ledger counts in: the plan's reset, or the calendar month."""
    return str(sub["reset"]) if sub else f"{now:%Y-%m}"


def plan_budget(scripts: dict[str, str], sub: dict | None, ledger: dict,
                now: datetime | None = None) -> tuple[list[str], list[str]]:
    """Which tabs fit under the cap and, if the plan is visible, the reserve."""
    now = now or datetime.now(timezone.utc)
    spent = ledger.get("credits", 0) if ledger.get("period") == period(sub, now) else 0
    remaining = (sub["limit"] - sub["used"]) if sub else float("inf")
    floor = sub["limit"] * RESERVE if sub else 0
    chosen, skipped = [], []
    for s in SECTIONS:
        if not scripts.get(s):
            continue
        cost = len(scripts[s]) * CREDITS_PER_CHAR
        if spent + cost <= CAP and remaining - cost >= floor:
            chosen.append(s)
            spent += cost
            remaining -= cost
        else:
            skipped.append(s)
    return chosen, skipped


# ---------- run ----------

def gather(audio: dict, force: bool, now: datetime,
           only: set[str] | None = None) -> tuple[dict[str, str], dict[str, list[str]], dict[str, str]]:
    """Material for the prompt, the urls it covers and the source stamp per tab."""
    material, urls, stamps = {}, {}, {}
    spain = storage.read_json("spain.json") or {}
    fresh_briefing = spain.get("radar_source") == "claude" and spain.get("ai_for") == spain.get("generated_at")
    if fresh_briefing and spain.get("briefing"):
        stamps["espana"] = spain.get("ai_at", "")
        if force or audio.get("espana", {}).get("for") != stamps["espana"]:
            material["espana"] = spain["briefing"]
            urls["espana"] = []
    for s, name in (("main", "main.json"), ("thinktanks", "thinktanks.json"), ("papers", "papers.json")):
        data = storage.read_json(name) or {}
        stamps[s] = data.get("generated_at", "")
        if not force and audio.get(s, {}).get("for") == stamps[s]:
            continue
        covered = set() if force else set(audio.get(s, {}).get("covered") or [])
        items = new_items(s, data, covered, now)
        if items:
            material[s] = "\n".join(_item_line(i) for i in items)
            urls[s] = [_url(i) for i in items]
    if only:
        material = {s: m for s, m in material.items() if s in only}
    return material, urls, stamps


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--force", action="store_true", help="redo tabs already voiced for today's data")
    parser.add_argument("--dry-run", action="store_true", help="write the scripts and estimate, no audio")
    parser.add_argument("--only", nargs="+", choices=SECTIONS, help="limit the run to these tabs")
    args = parser.parse_args()

    load_dotenv(ROOT / ".env.local")
    if not storage.remote_enabled():
        print("CRON_SECRET missing: run `vercel env pull --environment=production .env.local`",
              file=sys.stderr)
        return 2

    now = datetime.now(timezone.utc)
    audio = storage.read_json("audio.json") or {}
    material, urls, stamps = gather(audio, args.force, now, set(args.only or []))
    if not material:
        print(f"{datetime.now():%Y-%m-%d %H:%M} — audio: nothing new")
        return 0

    print(f"{datetime.now():%Y-%m-%d %H:%M} — audio: scripts for {', '.join(material)} with {MODEL}…")
    answer = ask_claude(build_prompt(material))
    scripts = {s: clean_script(answer.get(s, "")) for s in material}
    scripts = {s: t for s, t in scripts.items() if t}

    if args.dry_run:
        for s, t in scripts.items():
            print(f"\n--- {s}: {len(t)} caracteres ≈ {len(t) * CREDITS_PER_CHAR:.0f} créditos\n{t}")
        total = sum(len(t) for t in scripts.values()) * CREDITS_PER_CHAR
        print(f"\nTotal ≈ {total:.0f} créditos ({TTS_MODEL}); tope mensual {CAP}")
        return 0

    key = eleven_key()
    sub = subscription(key)
    ledger = storage.read_json("audio_ledger.json") or {}
    if ledger.get("period") != period(sub, now):
        ledger = {"period": period(sub, now), "credits": 0}
    chosen, skipped = plan_budget(scripts, sub, ledger, now)
    plan = (f"Plan {sub['tier']}: {sub['used']}/{sub['limit']} créditos usados" if sub
            else "Plan no visible (la clave no tiene user_read): solo cuenta el tope")
    print(f"{plan}; readerme lleva {ledger['credits']:.0f}/{CAP} este periodo")
    if skipped:
        print(f"Sin audio por presupuesto: {', '.join(skipped)}", file=sys.stderr)
    if not chosen:
        return 0

    voice, speed = spanish_voice(key)
    old_names = []
    for s in chosen:
        name = f"audio/{s}-{now:%Y%m%d-%H%M}.mp3"
        mp3, cost = tts(scripts[s], voice, speed, key)
        storage.write_bytes(name, mp3, content_type="audio/mpeg")
        if audio.get(s, {}).get("name"):
            old_names.append(audio[s]["name"])
        covered = (urls.get(s, []) + list(audio.get(s, {}).get("covered") or []))[:500]
        audio[s] = {"name": name, "text": scripts[s],
                    "at": now.isoformat(), "for": stamps.get(s, ""), "covered": covered,
                    "chars": len(scripts[s]), "voice": voice, "model": TTS_MODEL}
        ledger["credits"] += cost
        storage.write_json("audio.json", audio)
        storage.write_json("audio_ledger.json", ledger)
        print(f"  {s}: {len(scripts[s])} caracteres, {cost:.0f} créditos")

    for name in old_names:
        try:
            storage.delete(name)
        except Exception as exc:  # an old mp3 left behind is harmless
            print(f"could not delete {name}: {exc}", file=sys.stderr)

    after = subscription(key) if sub else None
    if after:
        print(f"Plan tras la pasada: {after['used']}/{after['limit']} (+{after['used'] - sub['used']})")
    return 0


def notify(message: str) -> None:
    subprocess.run(["/usr/bin/osascript", "-e", "on run argv", "-e",
                    "display notification (item 1 of argv) with title \"readerme\"", "-e", "end run",
                    message[:200]], capture_output=True)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"{datetime.now():%Y-%m-%d %H:%M} — audio failed: {exc}", file=sys.stderr)
        notify(f"Resúmenes de audio sin hacer: {exc}")
        sys.exit(1)
