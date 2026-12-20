"""A tiny stand-in for the Immich v4 API, for testing the Immich backend.

  python tests/fake_immich.py <photo folder> <immich path prefix> [port]

Serves the endpoints photo-organiser uses, with assets made from the files in
the folder. Request bodies are checked against the v4 field names, so a typo
in the client shows up as HTTP 400. Writes (ratings, tags) are recorded and
can be read back from GET /_state.
"""
from __future__ import annotations

import base64
import hashlib
import json
import sys
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path

from PIL import Image

KEY = "test-key"
SEARCH_FIELDS = {"withExif", "size", "filter", "cursor", "page", "withDeleted", "withPeople", "withStacked", "order"}
FILTER_FIELDS = {"originalPath", "albumIds", "takenAt", "type", "visibility"}
BULK_FIELDS = {"ids", "rating", "isFavorite", "description", "visibility", "duplicateId", "latitude", "longitude",
               "dateTimeOriginal", "dateTimeRelative", "timeZone"}


def build_assets(folder: Path, prefix: str):
    assets = []
    exts = {".jpg", ".jpeg", ".png", ".heic", ".mp4", ".mov", ".cr2"}
    for f in sorted(folder.rglob("*")):
        if not f.is_file() or f.suffix.lower() not in exts or any(p.startswith("_") for p in f.relative_to(folder).parts):
            continue
        data = f.read_bytes()
        assets.append({
            "id": str(uuid.uuid5(uuid.NAMESPACE_URL, str(f))),
            "originalPath": f"{prefix}/{f.relative_to(folder).as_posix()}",
            "originalFileName": f.name,
            "type": "VIDEO" if f.suffix.lower() in {".mp4", ".mov"} else "IMAGE",
            "checksum": base64.b64encode(hashlib.sha1(data).digest()).decode(),
            "duplicateId": None, "isFavorite": False, "stack": None,
            "exifInfo": {"rating": None},
            "_file": str(f),
        })
    # Mark the WhatsApp resized copy and its original as an Immich duplicate group.
    wa = [a for a in assets if "WA0002" in a["originalFileName"]]
    orig = [a for a in assets if a["originalFileName"] == "20260311_101500.jpg"]
    if wa and orig:
        gid = str(uuid.uuid4())
        wa[0]["duplicateId"] = orig[0]["duplicateId"] = gid
    return assets


class H(BaseHTTPRequestHandler):
    assets: list = []
    state = {"ratings": {}, "tags": {}, "tag_assets": {}}

    def log_message(self, *a):
        pass

    def _send(self, code, obj=None, raw=None, ctype="application/json"):
        body = raw if raw is not None else (json.dumps(obj).encode() if obj is not None else b"")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _auth(self):
        if self.headers.get("x-api-key") != KEY:
            self._send(401, {"message": "Invalid API key"})
            return False
        return True

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self):
        if self.path == "/_state":
            return self._send(200, self.state)
        if not self._auth():
            return
        if self.path == "/api/server/version":
            return self._send(200, {"major": 4, "minor": 0, "patch": 0, "prerelease": None, "featureLevel": 1})
        if self.path.startswith("/api/assets/") and "/thumbnail" in self.path:
            aid = self.path.split("/")[3]
            a = next((x for x in self.assets if x["id"] == aid), None)
            if not a:
                return self._send(404, {"message": "not found"})
            try:
                img = Image.open(a["_file"]).convert("RGB")
            except Exception:
                img = Image.new("RGB", (250, 188), (90, 90, 90))
            size = 1440 if "size=preview" in self.path else 250
            img.thumbnail((size, size))
            buf = BytesIO()
            img.save(buf, "JPEG")
            return self._send(200, raw=buf.getvalue(), ctype="image/jpeg")
        self._send(404, {"message": "no route"})

    def do_POST(self):
        if not self._auth():
            return
        if self.path == "/api/search/metadata":
            b = self._body()
            bad = set(b) - SEARCH_FIELDS or set(b.get("filter", {})) - FILTER_FIELDS
            if bad:
                return self._send(400, {"message": f"unknown fields {sorted(bad)}"})
            prefix = b["filter"]["originalPath"]["startsWith"]
            hits = [a for a in self.assets if a["originalPath"].startswith(prefix)]
            start = int(b.get("cursor") or 0)
            size = min(int(b.get("size") or 250), 30)   # small pages, to exercise the cursor
            page = [{k: v for k, v in a.items() if not k.startswith("_")} for a in hits[start:start + size]]
            nxt = str(start + size) if start + size < len(hits) else None
            return self._send(200, {"assets": {"items": page, "count": len(page), "nextCursor": nxt, "nextPage": None}})
        self._send(404, {"message": "no route"})

    def do_PATCH(self):
        if not self._auth():
            return
        if self.path == "/api/assets":
            b = self._body()
            if set(b) - BULK_FIELDS:
                return self._send(400, {"message": f"unknown fields {sorted(set(b) - BULK_FIELDS)}"})
            r = b.get("rating")
            if r is not None and not (r == -1 or 1 <= r <= 5):
                return self._send(400, {"message": "rating must be 1-5 or -1"})
            for i in b["ids"]:
                self.state["ratings"][i] = r
            return self._send(204)
        self._send(404, {"message": "no route"})

    def do_PUT(self):
        if not self._auth():
            return
        b = self._body()
        if self.path == "/api/tags":
            out = []
            for name in b["tags"]:
                parts = name.split("/")
                for k in range(1, len(parts) + 1):
                    value = "/".join(parts[:k])
                    tid = self.state["tags"].setdefault(value, str(uuid.uuid5(uuid.NAMESPACE_URL, value)))
                    out.append({"id": tid, "name": parts[k - 1], "value": value})
            return self._send(200, out)
        if self.path == "/api/tags/assets":
            if set(b) != {"tagIds", "assetIds"}:
                return self._send(400, {"message": "expects tagIds and assetIds"})
            for t in b["tagIds"]:
                self.state["tag_assets"].setdefault(t, []).extend(b["assetIds"])
            return self._send(200, {"count": len(b["assetIds"]) * len(b["tagIds"])})
        self._send(404, {"message": "no route"})


def main():
    folder, prefix = Path(sys.argv[1]), sys.argv[2].rstrip("/")
    port = int(sys.argv[3]) if len(sys.argv) > 3 else 2299
    H.assets = build_assets(folder, prefix)
    print(f"fake Immich on :{port} with {len(H.assets)} assets", flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()


if __name__ == "__main__":
    main()
