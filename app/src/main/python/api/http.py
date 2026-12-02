# -*- coding: utf-8 -*-
"""
api/http.py - local HTTP shell (WebView/Chrome UI ke liye).  Logic yahan nahi, sirf `Api` ko jodta hai.

    GET/POST /api/<module>.<action>      params: query string ya POST JSON body -> JSON  (ya binary file result)
    GET      /api/_describe              modules + actions + params
    POST     /api/_upload/<kind>         PAK import (kind=pak -> PAK folder) / video save (kind=video -> OUTPUT/videos)
    POST     /api/_start/<module.action> lamba kaam background me -> {"job": id};   GET /api/_job?id=<id> -> progress/result
    GET      /...                        ui_dir ki static files ({{API_TOKEN}} html me bhar diya jata hai)

Suraksha (local server hai, phir bhi):
  * sirf 127.0.0.1 par bind; Host header check (DNS-rebinding); Origin header ho to wahi hona chahiye
  * har /api request me token (header X-Token ya ?t=) - random, har run naya
  * binary file sirf CACHE/OUTPUT ke andar se (realpath check, symlink/.. se bahar nahi)
  * POST body 1 MB tak
"""
import hmac
import json
import mimetypes
import os
import re
import shutil
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from core.types import fail, jsonable

MAX_BODY = 1_000_000
STATUS = {"bad_input": 400, "forbidden": 403, "not_found": 404, "unknown_module": 404, "unknown_action": 404,
          "exists": 409, "busy": 429, "internal": 500}
GIB = 1 << 30
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._ \-]{0,119}$")
# kind -> (folder kahan, allowed extensions, max bytes)
UPLOADS = {"pak": (lambda paths: paths.pak, (".pak",), 8 * GIB),
           "video": (lambda paths: os.path.join(paths.output, "videos"), (".webm", ".mp4"), 1 * GIB)}


def _inside(path, root):
    try:
        real, root = os.path.realpath(path), os.path.realpath(root)
        return os.path.commonpath([real, root]) == root
    except ValueError:
        return False


class ApiServer:
    def __init__(self, api, host="127.0.0.1", port=0, ui_dir=None):
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError("sirf loopback address allowed hai")
        self.api, self.host, self.ui_dir = api, host, ui_dir
        self._port, self._srv, self._thread = port, None, None

    @property
    def port(self):
        return self._srv.server_address[1] if self._srv else self._port

    @property
    def url(self):
        return "http://127.0.0.1:%d" % self.port

    def start(self):
        app = self
        handler = type("Handler", (_Handler,), {"app": app})
        self._srv = ThreadingHTTPServer((self.host, self._port), handler)
        self._srv.daemon_threads = True
        self._thread = threading.Thread(target=self._srv.serve_forever, name="ue4http", daemon=True)
        self._thread.start()
        return self.url

    def stop(self):
        if self._srv:
            self._srv.shutdown()
            self._srv.server_close()
            self._srv = None

    @property
    def allowed_hosts(self):
        p = self.port
        return {"127.0.0.1:%d" % p, "localhost:%d" % p}

    @property
    def allowed_origins(self):
        p = self.port
        return {"http://127.0.0.1:%d" % p, "http://localhost:%d" % p}

    @property
    def file_roots(self):
        return [self.api.core.paths.cache, self.api.core.paths.output]


class _Handler(BaseHTTPRequestHandler):
    app = None
    server_version = "UE4Api/1"
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    # ---------------------------------------------------------------- helpers
    def _send(self, status, body, ctype, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status, obj):
        self._send(status, json.dumps(jsonable(obj), ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _res(self, res):
        d = res.to_dict() if hasattr(res, "to_dict") else res
        status = 200 if d.get("ok") else STATUS.get((d.get("error") or {}).get("code"), 422)
        self._json(status, d)

    def _authorized(self, qs):
        app = self.app
        if self.headers.get("Host", "").lower() not in app.allowed_hosts:
            return False
        origin = self.headers.get("Origin")
        if origin and origin not in app.allowed_origins:
            return False
        tok = self.headers.get("X-Token") or (qs.get("t") or [""])[-1]
        return hmac.compare_digest(tok.encode("utf-8"), app.api.token.encode("utf-8"))

    # ---------------------------------------------------------------- file (Range support: <audio>/<video> ke liye)
    def _send_file(self, data):
        path = data["file"]
        if not any(_inside(path, r) for r in self.app.file_roots):
            return self._res(fail("forbidden", "file allowed folders ke bahar hai"))
        try:
            size = os.path.getsize(path)
        except OSError:
            return self._res(fail("not_found", "file nahi mili"))
        start, end, status = 0, size - 1, 200
        rng = self.headers.get("Range", "")
        if rng.startswith("bytes=") and "," not in rng:
            a, _, b = rng[6:].partition("-")
            try:
                if a == "":
                    start = max(0, size - int(b))
                else:
                    start = int(a)
                    end = min(int(b), size - 1) if b else size - 1
                if start > end or start >= size:
                    raise ValueError
                status = 206
            except ValueError:
                self.send_response(416)
                self.send_header("Content-Range", "bytes */%d" % size)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", data["content_type"])
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "private, max-age=3600")
        if status == 206:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(path, "rb") as fh:
            fh.seek(start)
            left = length
            while left > 0:
                chunk = fh.read(min(65536, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)

    # ---------------------------------------------------------------- routes
    def _handle(self):
        url = urllib.parse.urlsplit(self.path)
        qs = urllib.parse.parse_qs(url.query, keep_blank_values=True)
        if url.path.startswith("/api/"):
            return self._api(url.path[5:], qs)
        if self.command in ("GET", "HEAD") and self.app.ui_dir:
            return self._static(url.path)
        self._json(404, fail("not_found", "route nahi hai").to_dict())

    def _api(self, name, qs):
        api = self.app.api
        if not self._authorized(qs):
            return self._res(fail("forbidden", "token/host galat"))
        params = {k: v[-1] for k, v in qs.items() if k != "t"}
        if name.startswith("_upload/"):
            return self._upload(name[8:], params)
        if self.command == "POST":
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = -1
            if n < 0 or n > MAX_BODY:
                return self._res(fail("bad_input", "body bahut badi hai (max %d bytes)" % MAX_BODY))
            if n:
                try:
                    body = json.loads(self.rfile.read(n).decode("utf-8"))
                    if not isinstance(body, dict):
                        raise ValueError
                except ValueError:
                    return self._res(fail("bad_input", "POST body JSON object honi chahiye"))
                params.update(body)
        elif self.command not in ("GET", "HEAD"):
            return self._json(405, fail("bad_input", "sirf GET/POST").to_dict())
        if name == "_describe":
            return self._json(200, {"ok": True, "data": api.describe(), "warnings": []})
        if name == "_job":
            job = api.jobs.get(params.get("id", ""))
            return self._json(200, {"ok": True, "data": job, "warnings": []}) if job else self._res(fail("not_found", "job nahi mila"))
        if name.startswith("_start/"):
            if self.command != "POST":
                return self._res(fail("bad_input", "job start POST se karo"))
            return self._json(200, {"ok": True, "data": {"job": api.jobs.start(name[7:], params)}, "warnings": []})
        res = api.run(name, params)
        if res.ok and isinstance(res.data, dict) and "file" in res.data and "content_type" in res.data:
            return self._send_file(res.data)
        self._res(res)

    def _upload(self, kind, params):
        if self.command != "POST":
            return self._res(fail("bad_input", "upload POST se karo"))
        spec = UPLOADS.get(kind)
        if spec is None:
            return self._res(fail("not_found", "upload kind nahi hai: %s (pak/video)" % kind))
        folder_of, exts, cap = spec
        name = params.get("name", "")
        if not NAME_RE.match(name) or name.startswith(".") or ".." in name or not name.lower().endswith(exts):
            return self._res(fail("bad_input", "file ka naam galat (sirf A-Z a-z 0-9 . _ - space; extension: %s)" % ", ".join(exts)))
        try:
            n = int(self.headers.get("Content-Length", ""))
        except ValueError:
            return self._res(fail("bad_input", "Content-Length zaroori hai"))
        if n <= 0 or n > cap:
            return self._res(fail("bad_input", "file size 1 se %d bytes ke beech honi chahiye" % cap))
        folder = folder_of(self.app.api.core.paths)
        os.makedirs(folder, exist_ok=True)
        dst = os.path.join(folder, name)
        if not _inside(dst, folder):
            return self._res(fail("forbidden", "path allowed folder ke bahar"))
        if os.path.exists(dst) and params.get("overwrite") not in ("1", "true"):
            return self._res(fail("exists", "%s pehle se hai (overwrite=1 se badlo)" % name))
        if shutil.disk_usage(folder).free < n + 64 * 1024 * 1024:
            return self._res(fail("failed", "disk me jagah kam hai"))
        tmp = dst + ".part"
        got = 0
        try:
            with open(tmp, "wb") as fh:
                while got < n:
                    chunk = self.rfile.read(min(1 << 20, n - got))
                    if not chunk:
                        break
                    fh.write(chunk)
                    got += len(chunk)
            if got != n:
                raise ConnectionError("upload adhoora")
            os.replace(tmp, dst)
        except Exception:
            try:
                os.remove(tmp)
            except OSError:
                pass
            self.close_connection = True
            return
        self._json(200, {"ok": True, "data": {"saved": dst, "bytes": got, "kind": kind, "name": name}, "warnings": []})

    def _static(self, path):
        root = self.app.ui_dir
        rel = urllib.parse.unquote(path).lstrip("/") or "index.html"
        fp = os.path.join(root, rel)
        if not _inside(fp, root) or not os.path.isfile(fp):
            return self._json(404, fail("not_found", "file nahi mili").to_dict())
        with open(fp, "rb") as fh:
            body = fh.read()
        ctype = mimetypes.guess_type(fp)[0] or "application/octet-stream"
        if fp.lower().endswith((".html", ".htm")):
            body = body.replace(b"{{API_TOKEN}}", self.app.api.token.encode("ascii"))
            ctype = "text/html; charset=utf-8"
        self._send(200, body, ctype)

    do_GET = do_POST = do_HEAD = do_PUT = do_DELETE = do_PATCH = lambda self: self._safe()

    def _safe(self):
        try:
            self._handle()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:                                  # server kabhi na gire
            try:
                self._json(500, fail("internal", "%s: %s" % (type(exc).__name__, exc)).to_dict())
            except Exception:
                pass
