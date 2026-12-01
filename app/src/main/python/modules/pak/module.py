# -*- coding: utf-8 -*-
"""modules/pak - PAK index, smart search aur smart unpack."""
import mimetypes
import os
import shutil
import time

from core.base import Module, action
from core.smart.classify import Classifier, classify_header, classify_hit
from core.smart import pak_browser
from core.types import ApiError

FILE_KINDS = {".bnk": "Audio", ".wem": "Audio", ".ogg": "Audio", ".wav": "Audio", ".ini": "Files", ".txt": "Files", ".json": "Files",
              ".lua": "Files", ".xml": "Files", ".csv": "Files", ".locres": "Files", ".png": "Textures", ".jpg": "Textures"}


def _hit(h, cmap=None):
    c = (cmap or {}).get(h.id)
    d = {"path": h.path, "pak": h.pak_name, "pkg": h.pkg, "ext": h.ext, "size": h.entry.usize,
         "cls": c[0] if c else None, "category": c[1] if c else None}
    if d["category"] is None and not h.pkg:
        d["category"] = FILE_KINDS.get(os.path.splitext(h.path)[1].lower())
    return d


class PakModule(Module):
    name = "pak"
    version = "1.1"
    description = "PAK index, search, archive browse, resolve (smart unpack)"

    @action("paks", doc="index ke PAK files: files, version, priority, error")
    def paks(self, ctx):
        return {"paks": ctx.index.paks(), "stats": ctx.index.stats()}

    @action("contents", params={"pak": {"type": "str", "required": True}, "q": {"type": "str"},
                                 "offset": {"type": "int", "default": 0, "min": 0},
                                 "limit": {"type": "int", "default": 50, "min": 1, "max": 200}},
            doc="PAK ke indexed entries ki paged list; har file ka size aur known asset type")
    def contents(self, ctx, pak, q=None, offset=0, limit=50):
        result = pak_browser.contents(ctx.index, pak, q=q, offset=offset, limit=limit)
        if result is None:
            raise ApiError("not_found", "PAK index me nahi hai: %s" % pak)
        return result

    @action("classify_pak", slow=True, params={"pak": {"type": "str", "required": True},
                                                "seconds": {"type": "int", "default": 60, "min": 1, "max": 3600}},
            doc="sirf is PAK ke unclassified uasset/umap headers ko classify karo; unpacked payload nahi")
    def classify_pak(self, ctx, pak, seconds=60):
        if not any(item["name"] == pak for item in ctx.index.paks()):
            raise ApiError("not_found", "PAK index me nahi hai: %s" % pak)
        started = time.time()
        done = failed = 0
        batch = 100
        while time.time() - started < seconds:
            ids = pak_browser.unclassified_ids(ctx.index, pak, batch)
            if not ids:
                break
            rows = []
            for file_id in ids:
                hit = ctx.index.hit_by_id(file_id)
                if hit is None:
                    continue
                try:
                    info = classify_header(ctx.resolver.read(hit), hit.path)
                except Exception as exc:
                    info = {"cls": None, "classes": [], "category": "Unknown", "skel_name": None,
                            "skel_pkg": None, "err": "%s: %s" % (type(exc).__name__, exc)}
                rows.append((file_id, hit.pkg, info["cls"], info["category"], ",".join(info["classes"]),
                             info["skel_name"], info["skel_pkg"], info["err"]))
                if info["err"]:
                    failed += 1
                else:
                    done += 1
            if rows:
                ctx.index.class_put(rows)
            if ctx.progress:
                ctx.progress(done + failed, done + failed + len(pak_browser.unclassified_ids(ctx.index, pak, 1)), pak)
            if len(ids) < batch:
                break
        remaining = len(pak_browser.unclassified_ids(ctx.index, pak, 1))
        return {"done": done, "failed": failed, "remaining": remaining,
                "seconds": round(time.time() - started, 2)}

    @action("sync", slow=True, params={"force": {"type": "bool", "default": False}}, doc="PAK folder ka index update (naye/badle/hataye)")
    def sync(self, ctx, force=False):
        return ctx.index.sync(ctx.paths.pak, progress=ctx.progress, force=force).as_dict()

    @action("search", params={"q": {"type": "str", "required": True}, "limit": {"type": "int", "default": 100, "min": 1, "max": 1000},
                               "exts": {"type": "list"}, "companions": {"type": "bool", "default": False}},
            doc="naam ka hissa dhundho (space se alag words, sab match). companions=false: .uexp/.ubulk alag item nahi")
    def search(self, ctx, q, limit=100, exts=None, companions=False):
        hits = ctx.index.search(q, limit=limit, exts=[e if e.startswith(".") else "." + e for e in exts] if exts else None, companions=companions)
        cmap = ctx.index.class_for_ids([h.id for h in hits])
        return {"query": q, "count": len(hits), "hits": [_hit(h, cmap) for h in hits]}

    @action("find", params={"path": {"type": "str", "required": True}}, doc="exact path kis kis PAK me hai (best pehle)")
    def find(self, ctx, path):
        hits = ctx.index.find(path)
        if not hits:
            raise ApiError("not_found", "index me nahi mila: %s" % path)
        cmap = ctx.index.class_for_ids([h.id for h in hits])
        return {"hits": [_hit(h, cmap) for h in hits]}

    @action("package", params={"pkg": {"type": "str", "required": True}}, doc="package (/Game/...) ki saari files")
    def package(self, ctx, pkg):
        hits, mixed = ctx.index.find_package_files(pkg)
        if not hits:
            raise ApiError("not_found", "package index me nahi mila: %s" % pkg)
        return {"mixed": mixed, "files": [_hit(h) for h in hits]}

    @action("resolve", slow=True, params={"asset": {"type": "str", "required": True}, "depth": {"type": "int", "default": 1, "min": 0, "max": 4}},
            doc="smart unpack: asset + uski dependencies sirf zaroori files unpack; missing ki list")
    def resolve(self, ctx, asset, depth=1):
        return ctx.resolver.resolve(asset, depth=depth)

    @action("extract", params={"path": {"type": "str", "required": True}}, doc="ek file cache me unpack (viewer ke liye)")
    def extract(self, ctx, path):
        r = ctx.resolver.extract_path(path)
        ctx._raise_for(r)
        return r

    @action("classify", slow=True, params={"seconds": {"type": "int", "default": 60, "min": 1, "max": 86400}, "limit": {"type": "int", "min": 1},
                                           "reset": {"type": "bool", "default": False}},
            doc="asset-class index banao (sirf .uasset header padhta hai). seconds ka budget; dobara chalao to aage se. progress milta hai")
    def classify(self, ctx, seconds=60, limit=None, reset=False):
        if reset:
            ctx.index.class_clear()
        return Classifier(ctx.index, ctx.resolver).run(seconds=seconds, limit=limit, progress=ctx.progress)

    @action("class_of", params={"asset": {"type": "str", "required": True}},
            doc="ek asset ki class abhi nikalo (header padh ke, index me bhi save). Package na ho to file ka kind (Audio/Files)")
    def class_of(self, ctx, asset):
        key = str(asset)
        hits, _mixed = ctx.index.find_package_files(key) if key.startswith("/") or "/content/" in key.lower() else ([], False)
        main = next((h for h in hits if h.ext in (".uasset", ".umap")), None)
        if main is None:
            files = ctx.index.find(key)
            if not files:
                loose = ctx.resolver.ensure_package(key) if (key.startswith("/") and ctx.resolver.has_package(key)) else None
                if loose and loose["found"]:
                    f = ctx.resolver._asset_file(loose)
                    with open(f, "rb") as fh:
                        info = classify_header(fh.read(), f)
                    return {"asset": loose["pkg"], "cls": info["cls"], "category": info["category"], "ext": os.path.splitext(f)[1].lower(), "path": f,
                            "pak": "UNPACKED", "skeleton": info["skel_name"], "skeleton_pkg": info["skel_pkg"], "err": info["err"]}
                raise ApiError("not_found", "index me nahi mila: %s" % asset)
            d = _hit(files[0])
            return {"asset": asset, "cls": None, "category": d["category"] or "Files", "ext": d["ext"] or os.path.splitext(d["path"])[1].lower(),
                    "path": d["path"], "skeleton": None, "skeleton_pkg": None, "err": None}
        got = ctx.index.class_for_ids([main.id]).get(main.id)
        if got is None:
            info = classify_hit(ctx.index, ctx.resolver, main)
            got = (info["cls"], info["category"], info["skel_name"], info["skel_pkg"])
        return {"asset": main.pkg, "cls": got[0], "category": got[1], "ext": main.ext, "path": main.path, "pak": main.pak_name,
                "skeleton": got[2], "skeleton_pkg": got[3], "err": None}

    @action("types", doc="kis class ke kitne package (Texture2D, SkeletalMesh...) + classification kitni hui")
    def types(self, ctx):
        d = ctx.index.class_types()
        d["pending"] = ctx.index.class_pending_count()
        cats = {}
        for item in d["types"]:
            cats[item["category"]] = cats.get(item["category"], 0) + item["count"]
        d["categories"] = cats
        return d

    @action("browse", params={"cls": {"type": "str"}, "category": {"type": "str"}, "q": {"type": "str"}, "skeleton": {"type": "str"},
                              "offset": {"type": "int", "default": 0, "min": 0}, "limit": {"type": "int", "default": 100, "min": 1, "max": 500}},
            doc="type/category/naam/skeleton se packages ki list (paging). Sirf classify ho chuke packages dikhte hain")
    def browse(self, ctx, cls=None, category=None, q=None, skeleton=None, offset=0, limit=100):
        total, items = ctx.index.class_browse(cls=cls, category=category, q=q, skeleton=skeleton, offset=offset, limit=limit)
        return {"total": total, "offset": offset, "items": items, "unclassified": ctx.index.class_pending_count()}

    @action("read", params={"path": {"type": "str", "required": True}}, doc="ek file ke raw bytes (binary file result) - download/preview ke liye")
    def read(self, ctx, path):
        r = ctx.resolver.extract_path(path)
        ctx._raise_for(r)
        fp = r["file"]
        if r.get("status") == "overlay":
            dst = os.path.join(ctx.paths.cache, "loose", os.path.basename(fp))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copyfile(fp, dst)
            fp = dst
        ctype = mimetypes.guess_type(fp)[0] or "application/octet-stream"
        return {"file": fp, "content_type": ctype, "size": os.path.getsize(fp), "name": os.path.basename(fp)}

    @action("set_priority", params={"pak": {"type": "str", "required": True}, "value": {"type": "int"}},
            doc="PAK ki priority haath se (bada = pehle). value na do to automatic")
    def set_priority(self, ctx, pak, value=None):
        if not any(item["name"] == pak for item in ctx.index.paks()):
            raise ApiError("not_found", "PAK index me nahi hai: %s" % pak)
        ctx.index.set_priority(pak, value)
        return {"paks": ctx.index.paks()}


MODULE = PakModule()
