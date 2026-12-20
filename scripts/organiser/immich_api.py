"""Minimal Immich v4 API client (standard library only).

Reads: server version, assets by path prefix (with EXIF), thumbnails.
Writes (only from `review apply`, after you approve): ratings and tags.
The key comes from the environment variable named in [immich].api_key_env
(default IMMICH_API_KEY) or from [immich].api_key. It is never written
anywhere by this tool and never put into review pages.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request


class ImmichError(RuntimeError):
    pass


class Client:
    def __init__(self, cfg: dict):
        im = cfg.get("immich", {})
        self.url = (im.get("url") or os.environ.get("IMMICH_BASE_URL") or "http://localhost:2283").rstrip("/")
        self.key = os.environ.get(im.get("api_key_env") or "IMMICH_API_KEY") or im.get("api_key")
        self.web = (im.get("web_url") or self.url).rstrip("/")
        if not self.key:
            raise ImmichError("No Immich API key. Set IMMICH_API_KEY (or [immich].api_key_env / api_key in the config).")

    def _req(self, method: str, path: str, body=None, raw: bool = False, timeout: int = 60):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(f"{self.url}/api{path}", data=data, method=method,
                                     headers={"x-api-key": self.key, "Accept": "application/json",
                                              **({"Content-Type": "application/json"} if data else {})})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                payload = r.read()
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:300]
            hint = " (does the API key have this permission?)" if e.code in (401, 403) else ""
            raise ImmichError(f"Immich {method} {path}: HTTP {e.code}{hint} {detail}") from None
        except urllib.error.URLError as e:
            raise ImmichError(f"Can't reach Immich at {self.url}: {e.reason}") from None
        if raw:
            return payload
        return json.loads(payload) if payload else None

    def version(self) -> str:
        v = self._req("GET", "/server/version")
        return f"{v['major']}.{v['minor']}.{v['patch']}"

    def assets_under(self, prefix: str, progress=None) -> list[dict]:
        """All assets whose originalPath starts with prefix, EXIF included."""
        out, cursor = [], None
        while True:
            body = {"withExif": True, "size": 1000,
                    "filter": {"originalPath": {"startsWith": prefix}}}
            if cursor:
                body["cursor"] = cursor
            res = self._req("POST", "/search/metadata", body)["assets"]
            out.extend(res.get("items", []))
            cursor = res.get("nextCursor")
            if progress:
                progress(len(out), None)   # Immich gives no grand total, only page counts
            if not cursor:
                return out

    def thumbnail(self, asset_id: str, size: str = "thumbnail") -> bytes:
        return self._req("GET", f"/assets/{asset_id}/thumbnail?size={size}", raw=True)

    def set_rating(self, ids: list[str], rating: int) -> None:
        for i in range(0, len(ids), 500):
            self._req("PATCH", "/assets", {"ids": ids[i:i + 500], "rating": rating})

    def tag(self, name: str, ids: list[str]) -> int:
        tags = self._req("PUT", "/tags", {"tags": [name]})
        # A hierarchical name like "cull/keep" upserts the parent too; "value" is the full path.
        match = [t for t in tags if t.get("value") == name] or [t for t in tags if t.get("name") == name.split("/")[-1]]
        if not match:
            raise ImmichError(f"Immich didn't return the tag {name}")
        tag_id = match[0]["id"]
        n = 0
        for i in range(0, len(ids), 500):
            r = self._req("PUT", "/tags/assets", {"tagIds": [tag_id], "assetIds": ids[i:i + 500]})
            n += int((r or {}).get("count", 0))
        return n

    def photo_url(self, asset_id: str) -> str:
        return f"{self.web}/photos/{asset_id}"
