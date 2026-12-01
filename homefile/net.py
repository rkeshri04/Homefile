"""HTTP client with retries and a small on-disk cache. Public hazard data changes slowly."""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

import httpx

UA = "homefile/0.1 (property risk report)"
_client = httpx.Client(timeout=60, headers={"User-Agent": UA}, follow_redirects=True)


class SourceError(RuntimeError):
    pass


def _cache_dir() -> Path:
    if "HOMEFILE_CACHE" in os.environ:
        return Path(os.environ["HOMEFILE_CACHE"])
    if os.getenv("VERCEL"):
        return Path("/tmp/homefile-cache")
    return Path(__file__).resolve().parent.parent / "data" / "cache"


def get_json(url: str, params: dict[str, Any] | None = None, *, post: dict | None = None,
             cache: bool = True, retries: int = 3, ttl_days: float = 30) -> Any:
    key = hashlib.sha256(json.dumps([url, params, post], sort_keys=True).encode()).hexdigest()[:32]
    path = _cache_dir() / f"{key}.json"
    if cache and path.exists() and time.time() - path.stat().st_mtime < ttl_days * 86400:
        return json.loads(path.read_text())
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            r = _client.post(url, json=post) if post is not None else _client.get(url, params=params)
            if r.status_code in (429, 500, 502, 503, 504):
                raise httpx.HTTPStatusError(f"HTTP {r.status_code}", request=r.request, response=r)
            r.raise_for_status()
            data = r.json()
            if isinstance(data, dict) and isinstance(data.get("error"), dict):  # ArcGIS reports errors in a 200
                raise SourceError(f"{data['error'].get('message')} {data['error'].get('details') or ''}")
            if cache:
                CACHE_DIR.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(data))
            return data
        except SourceError:
            raise
        except (httpx.HTTPError, ValueError) as e:
            last = e
            if isinstance(e, httpx.HTTPStatusError) and e.response.status_code < 500 and e.response.status_code != 429:
                break
            time.sleep(1.2 * (attempt + 1))
    raise SourceError(f"{url.split('?')[0]}: {last}")


def now_iso() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
