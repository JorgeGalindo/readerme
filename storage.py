"""Storage adapter: Upstash Redis in prod, filesystem in dev.

Public API:
    read_json(name) -> dict | list | None
    write_json(name, obj) -> None
    read_bytes(name) -> bytes | None
    write_bytes(name, data, content_type="application/octet-stream") -> None
    exists(name) -> bool
    delete(name) -> None
    remote_enabled() -> bool

Backend selection:
    If KV_REST_API_URL (an https URL) and KV_REST_API_TOKEN are set → Upstash Redis (REST),
    the same database that holds the read ledger (read_store.py). Each file
    is one string key `readerme:file:<name>`, base64 so mp3s fit too.
    Else, if CRON_SECRET is set → the site's own /api/store/<name>, which
    reads and writes that Redis for the caller. This is how the Mac mini works:
    Vercel will not hand out the Redis credentials (they are "sensitive"),
    but `vercel env pull` does bring CRON_SECRET. READERME_URL picks the site.
    Otherwise → local data/ directory next to this file.

Until December 2026 the files lived in Vercel Blob. The Hobby plan suspended
the store on 5 Dec 2026 for exceeding its quota (every cold request listed
the whole store, an "advanced operation"), and the site went blank. Redis
reads are single GETs, well inside Upstash's free tier.

Read fallback: if a name isn't in Redis (config files like feeds.json that
ship with the deploy), we fall through to the local filesystem.
"""

from __future__ import annotations

import base64
import json
import os
import pathlib
from typing import Any

import httpx
from local_files import atomic_write

DATA_DIR = pathlib.Path(__file__).parent / "data"
KEY_PREFIX = "readerme:file:"


# ---------- local filesystem backend ----------

def _local_path(name: str) -> pathlib.Path:
    return DATA_DIR / name


def _local_read_bytes(name: str) -> bytes | None:
    p = _local_path(name)
    if not p.exists():
        return None
    return p.read_bytes()


def _local_write_bytes(name: str, data: bytes) -> None:
    atomic_write(_local_path(name), data)


def _local_exists(name: str) -> bool:
    return _local_path(name).exists()


# ---------- Upstash Redis backend ----------

def _kv_url() -> str | None:
    return os.environ.get("KV_REST_API_URL") or os.environ.get("UPSTASH_REDIS_REST_URL")


def _kv_token() -> str | None:
    return os.environ.get("KV_REST_API_TOKEN") or os.environ.get("UPSTASH_REDIS_REST_TOKEN")


def _kv_enabled() -> bool:
    return bool((_kv_url() or "").startswith("https://") and _kv_token())


def _site_secret() -> str | None:
    return os.environ.get("CRON_SECRET") or None


def _site_url() -> str:
    return os.environ.get("READERME_URL", "https://readerme.vercel.app").rstrip("/")


def remote_enabled() -> bool:
    return _kv_enabled() or bool(_site_secret())


def _site(method: str, name: str, data: bytes | None = None) -> httpx.Response:
    r = httpx.request(method, f"{_site_url()}/api/store/{name}", content=data, timeout=60,
                      headers={"authorization": f"Bearer {_site_secret()}"})
    if r.status_code != 404:
        r.raise_for_status()
    return r


def _kv(command: list) -> Any:
    r = httpx.post(_kv_url(), headers={"authorization": f"Bearer {_kv_token()}"},
                   json=command, timeout=30)
    r.raise_for_status()
    body = r.json()
    if not isinstance(body, dict) or "result" not in body:
        raise RuntimeError(f"Invalid KV response: {str(body)[:200]}")
    return body["result"]


def _key(name: str) -> str:
    return KEY_PREFIX + name


# ---------- public API ----------

def read_bytes(name: str) -> bytes | None:
    """Read raw bytes. Tries Redis first if enabled, then falls back to local."""
    if _kv_enabled():
        value = _kv(["GET", _key(name)])
        if value is not None:
            return base64.b64decode(value)
    elif _site_secret():
        r = _site("GET", name)
        if r.status_code == 200:
            return r.content
    return _local_read_bytes(name)


def write_bytes(name: str, data: bytes, content_type: str = "application/octet-stream") -> None:
    """Write raw bytes. Goes to Redis if enabled, else local. content_type is kept
    for callers; the server sets the type when it serves a file."""
    if _kv_enabled():
        _kv(["SET", _key(name), base64.b64encode(data).decode("ascii")])
    elif _site_secret():
        _site("PUT", name, data)
    else:
        _local_write_bytes(name, data)


def read_json(name: str) -> Any:
    """Read JSON. Returns None if not found."""
    raw = read_bytes(name)
    if raw is None:
        return None
    try:
        return json.loads(raw.decode("utf-8"))
    except Exception:
        return None


def write_json(name: str, obj: Any) -> None:
    """Write JSON (utf-8, indent=2)."""
    data = json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")
    write_bytes(name, data, content_type="application/json")


def exists(name: str) -> bool:
    if _kv_enabled() and _kv(["EXISTS", _key(name)]):
        return True
    if not _kv_enabled() and _site_secret() and _site("GET", name).status_code == 200:
        return True
    return _local_exists(name)


def delete(name: str) -> None:
    """Remove a file. Missing is fine."""
    if _kv_enabled():
        _kv(["DEL", _key(name)])
        return
    if _site_secret():
        _site("DELETE", name)
        return
    _local_path(name).unlink(missing_ok=True)
