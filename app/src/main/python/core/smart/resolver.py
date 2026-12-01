# -*- coding: utf-8 -*-
"""
core/smart/resolver.py - smart unpack.

Viewer ek asset kholta hai -> `resolve(asset)`:
  1. asset ke package ki saari files (uasset/uexp/ubulk/uptnl) index se dhundh ke sirf wahi unpack karta hai
  2. uasset ke imports padh ke dependency packages (skeleton, mesh, texture...) nikalta hai
  3. har dependency ko saare PAK ke index me dhundhta hai aur jo mile sirf wahi unpack karta hai
  4. jo nahi mile unki `missing` list deta hai (viewer baaki dikha deta hai)

Unpack hui files `cache_dir` me virtual path ke hisaab se rakhi jati hain; dobara maangne par cache se milti hain.
Saare results plain dict/list/str hain (JSON ready) taaki UI/api seedha use kare.
"""
import os
import re
import threading
from collections import OrderedDict
from pathlib import Path

from ..pak import MissingLayerKey, OodleUnavailable, PakHandle
from .names import PKG_EXTS, normalize_pkg, pkg_name

_OK = ("ok", "cached", "overlay")
_INVALID = re.compile(r'[<>:"|?*\x00-\x1f]')


def safe_rel(path):
    parts = []
    for part in str(path).replace("\\", "/").split("/"):
        if part in ("", ".", ".."):
            continue
        part = _INVALID.sub("_", part).strip().rstrip(". ")
        parts.append(part or "_")
    return os.path.join(*parts) if parts else "_"


class _NameIndex:
    """legacy `idx.get(name)` jaisa: asset ka naam -> local .uasset path. PAK index me naam se dhundh ke zarurat pe unpack karta hai."""

    def __init__(self, resolver):
        self._r = resolver

    def get(self, name, default=None):
        for h in self._r.index.find_by_name(name):
            res = self._r.ensure_package(h.pkg) if h.pkg else None
            if res and res["found"]:
                f = Resolver._asset_file(res)
                if f:
                    return f
        return default


class Resolver:
    def __init__(self, index, engine, cache_dir, max_open_paks=6, overlay_dirs=()):
        self.index = index
        self.engine = engine
        self.cache_dir = Path(cache_dir)
        self.overlay_dirs = [Path(d) for d in overlay_dirs]      # pehle se unpack ki hui files: PAK index me na mile to yahan se
        self._overlay = None
        self._olock = threading.Lock()
        self._handles = OrderedDict()
        self._hlock = threading.Lock()
        self._max_open = max(1, int(max_open_paks))

    # ------------------------------------------------------------ pak handles (LRU)
    def _handle(self, hit):
        with self._hlock:
            h = self._handles.pop(hit.pak_path, None)
            if h is None:
                h = PakHandle(hit.pak_path, self.index.pak_zdict(hit.pak_id))
            self._handles[hit.pak_path] = h
            while len(self._handles) > self._max_open:
                _, old = self._handles.popitem(last=False)
                old.close()
            return h

    def close(self):
        with self._hlock:
            for h in self._handles.values():
                h.close()
            self._handles.clear()

    # ------------------------------------------------------------ overlay (loose, already-unpacked files)
    def rescan_overlay(self):
        with self._olock:
            self._overlay = None

    def _overlay_map(self):
        with self._olock:
            if self._overlay is None:
                by_pkg, by_path = {}, {}
                for root in self.overlay_dirs:
                    for dp, _dirs, names in os.walk(root):
                        for n in sorted(names):
                            full = os.path.join(dp, n)
                            lp = os.path.relpath(full, root).replace(os.sep, "/").lower()
                            by_path.setdefault(lp, (os.path.relpath(full, root).replace(os.sep, "/"), full))
                            pk = pkg_name(lp)
                            if pk:
                                by_pkg.setdefault(pk, {}).setdefault(os.path.splitext(lp)[1], (os.path.relpath(full, root).replace(os.sep, "/"), full))
                self._overlay = (by_pkg, by_path)
            return self._overlay

    def _overlay_result(self, vpath, full):
        return {"path": vpath, "pak": "UNPACKED", "file": full, "status": "overlay"}

    # ------------------------------------------------------------ single file
    def read(self, hit):
        """Bytes seedha memory me (disk pe likhe bina)."""
        return self.engine.read(self._handle(hit), hit.entry)

    def extract(self, hit, overwrite=False):
        out = self.cache_dir / safe_rel(hit.path)
        res = {"path": hit.path, "pak": hit.pak_name, "file": str(out), "status": "ok"}
        e = hit.entry
        lp = hit.path.lower()
        try:
            if not overwrite and out.exists() and out.stat().st_size == e.usize:
                if self.index.cache_get(lp) == (hit.pak_name, e.offset, e.usize):
                    res["status"] = "cached"
                    return res
            data = self.read(hit)
            out.parent.mkdir(parents=True, exist_ok=True)
            tmp = out.with_name(out.name + ".part")
            with open(tmp, "wb") as fh:
                fh.write(data)
            os.replace(tmp, out)
            self.index.cache_put(lp, hit.pak_name, e.offset, e.usize)
        except MissingLayerKey as exc:
            res.update(status="missing_key", layer=exc.layer_id, file=None, error=str(exc))
        except OodleUnavailable as exc:
            res.update(status="needs_oodle", file=None, error=str(exc))
        except Exception as exc:                                    # ek file ki galti baaki ko na roke
            res.update(status="error", file=None, error="%s: %s" % (type(exc).__name__, exc))
        return res

    def extract_path(self, vpath, overwrite=False):
        hits = self.index.find(vpath)
        if not hits:
            ov = self._overlay_map()[1].get(str(vpath).replace("\\", "/").lstrip("/").lower()) if self.overlay_dirs else None
            if ov:
                return self._overlay_result(*ov)
            return {"path": vpath, "status": "not_found", "file": None}
        return self.extract(hits[0], overwrite)

    # ------------------------------------------------------------ package (uasset + uexp + ubulk ...)
    def ensure_package(self, pkg_or_path):
        key = normalize_pkg(pkg_or_path)
        if key is None:                                              # package nahi, normal file
            r = self.extract_path(str(pkg_or_path))
            return {"pkg": None, "found": r["status"] != "not_found", "pak": r.get("pak"), "mixed": False,
                    "files": [r], "ok": r["status"] in _OK}
        hits, mixed = self.index.find_package_files(key)
        if not hits:
            ov = self._overlay_map()[0].get(key) if self.overlay_dirs else None
            if ov:
                order = {e: i for i, e in enumerate(PKG_EXTS)}
                files = [self._overlay_result(*ov[e]) for e in sorted(ov, key=lambda e: order.get(e, 99))]
                return {"pkg": key, "found": True, "pak": "UNPACKED", "mixed": False, "files": files, "ok": True}
            return {"pkg": key, "found": False, "pak": None, "mixed": False, "files": [], "ok": False}
        files = [self.extract(h) for h in hits]
        return {"pkg": key, "found": True, "pak": hits[0].pak_name, "mixed": mixed, "files": files,
                "ok": all(f["status"] in _OK for f in files)}

    @staticmethod
    def _asset_file(node):
        for f in node["files"]:
            if f.get("file") and f["path"].lower().endswith((".uasset", ".umap")):
                return f["file"]
        return None

    @staticmethod
    def dependencies(asset_file):
        """uasset ke imports se dependency package names (lowercase). (set, error|None)"""
        from core import package as PK          # late import: sirf resolver ko chahiye
        try:
            pk = PK.Package(asset_file)
        except Exception as exc:
            return set(), "%s: %s" % (type(exc).__name__, exc)
        deps = set()
        for _cp, cls, _outer, name in pk.imports:
            if cls == "Package" and name and not name.startswith("/Script/"):
                deps.add(name.lower())
        return deps, None

    def has_package(self, pkg_or_path):
        """Package PAK index ya loose files me hai? (unpack kiye bina)"""
        key = normalize_pkg(pkg_or_path)
        if not key:
            return False
        if self.index.find_package_files(key)[0]:
            return True
        return bool(self.overlay_dirs and key in self._overlay_map()[0])

    def format_env(self, anchor_path=None):
        """core.formats.model ke `locate(pkg, name, roots, idx)` ke liye (roots, idx).
        roots: anchor file ke `Content` ka parent (cache me unpack hui files) + cache + loose dirs. idx: naam se lazy lookup."""
        roots = []
        if anchor_path:
            parts = os.path.normpath(str(anchor_path)).split(os.sep)
            for i in range(len(parts) - 1, 0, -1):
                if parts[i].lower() == "content":
                    roots.append(os.sep.join(parts[:i]) or os.sep)
                    break
        roots.append(str(self.cache_dir))
        roots += [str(d) for d in self.overlay_dirs]
        return roots, _NameIndex(self)

    # ------------------------------------------------------------ smart unpack
    def resolve(self, asset, depth=1, max_packages=300):
        root = self.ensure_package(asset)
        report = {"asset": root["pkg"] or str(asset), "found": root["found"], "root": root, "deps": [],
                  "missing": [], "problems": [], "parse_error": None, "ok": False}
        if not root["found"]:
            return report
        visited = {root["pkg"]}
        frontier = [root]
        for _level in range(max(0, depth)):
            nxt = []
            for node in frontier:
                af = self._asset_file(node)
                if not af:
                    continue
                deps, err = self.dependencies(af)
                if err:
                    report["parse_error"] = err if node is root else report["parse_error"]
                    report["problems"].append({"pkg": node["pkg"], "status": "parse_error", "error": err})
                    continue
                for d in sorted(deps - visited):
                    if len(visited) >= max_packages:
                        break
                    visited.add(d)
                    res = self.ensure_package(d)
                    if not res["found"]:
                        report["missing"].append(d)
                        continue
                    report["deps"].append(res)
                    nxt.append(res)
            frontier = nxt
        for node in [root] + report["deps"]:
            for f in node["files"]:
                if f["status"] not in _OK:
                    report["problems"].append({"pkg": node["pkg"], "path": f["path"], "status": f["status"],
                                               "layer": f.get("layer"), "error": f.get("error")})
        report["ok"] = not report["problems"]
        return report
