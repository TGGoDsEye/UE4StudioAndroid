# -*- coding: utf-8 -*-
"""modules/model - SkeletalMesh / StaticMesh: info (materials, bones, LODs) aur textured GLB.

Smart unpack: mesh ke saath uske materials/textures PAK index se sirf zaroori files unpack hoti hain; jo kahin nahi milti wo
`missing` me aati hai aur model phir bhi (bina us texture ke) bana deta hai.
"""
import hashlib
import os
import re
import shutil
import threading

from core import package as PK
from core.base import Module, action
from core.formats import anim as AN
from core.formats import material as MT
from core.formats import mesh as M
from core.formats import model as MD
from core.formats import static as S
from core.types import ApiError, Result

_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_LOCK = threading.Lock()                       # format libraries ek saath ek hi conversion


def _mesh_slots(pk):
    sk = next((e for e in pk.exports if e.cls == "SkeletalMesh"), None)
    st = next((e for e in pk.exports if e.cls == "StaticMesh"), None)
    if sk:
        m = M.parse_skeletal_mesh(pk, sk)
        return "SkeletalMesh", m, MD.skeletal_slots(pk, m)
    if st:
        m = S.parse_static_mesh(pk, st)

        def outer(im):
            return pk.imports[-im[2] - 1][3] if im[2] < 0 and -im[2] - 1 < len(pk.imports) else None
        return "StaticMesh", m, [(im[3], im[3], outer(im)) for im in pk.imports if im[1] in ("MaterialInstanceConstant", "Material")]
    raise ApiError("unsupported", "is package me SkeletalMesh/StaticMesh nahi hai", classes=sorted({e.cls for e in pk.exports}))


def _prepare(ctx, asset, depth):
    """mesh + dependencies cache me unpack. (loc, roots, idx, warnings, report)"""
    loc = ctx.local_package(asset)
    rep = ctx.resolver.resolve(asset, depth=depth)
    roots, idx = ctx.resolver.format_env(loc["uasset"])
    warns = ["%s%s: %s" % (p["status"], " (layer %s)" % p["layer"] if p.get("layer") is not None else "", p.get("path") or p.get("pkg"))
             for p in rep["problems"] if p["status"] != "parse_error"]
    return loc, roots, idx, warns, rep


def _build(ctx, asset, lod, fix_normal, depth):
    loc, roots, idx, warns, rep = _prepare(ctx, asset, depth)
    sig = []
    for node in [rep["root"]] + rep["deps"]:
        for f in node["files"]:
            if f.get("file"):
                st = os.stat(f["file"])
                sig.append((f["file"], st.st_mtime_ns, st.st_size))
    key = hashlib.sha1(repr((loc["pkg"], lod, bool(fix_normal), sorted(sig))).encode()).hexdigest()[:16]
    name = _BAD.sub("_", os.path.splitext(os.path.basename(loc["uasset"]))[0])
    out_dir = os.path.join(ctx.paths.cache, "models")
    fp = os.path.join(out_dir, "%s_L%d_%s.glb" % (name, lod, key))
    info = {"pkg": loc["pkg"], "pak": loc["pak"], "lod": lod, "cached": True}
    if not os.path.exists(fp):
        info["cached"] = False
        tmp = os.path.join(out_dir, "_tmp_" + key)
        with _LOCK:
            try:
                out, cinfo = MD.convert(loc["uasset"], roots, idx, tmp, lod, True, fix_normal, lambda s: None)
                if not out:
                    raise ValueError(cinfo)
                info.update(cinfo)
            except Exception as ex:                        # best available: texture ke bina plain mesh
                warns.append("textured export fail (%s) -> plain mesh" % ex)
                kind, m, slots = _mesh_slots(PK.Package(loc["uasset"]))
                os.makedirs(tmp, exist_ok=True)
                out = os.path.join(tmp, "plain.glb")
                used = min(lod, len(m.lods) - 1)
                M.write_glb(m, used, out, True) if kind == "SkeletalMesh" else S.write_glb(m, used, out, [s[1] for s in slots])
                info.update(kind=kind, name=m.name, lod=used, plain=True, textured=[])
            os.makedirs(out_dir, exist_ok=True)
            os.replace(out, fp)
            shutil.rmtree(tmp, ignore_errors=True)
    return fp, info, warns


_P = {"asset": {"type": "str", "required": True},
      "lod": {"type": "int", "default": 0, "min": 0, "max": 10},
      "fix_normal": {"type": "bool", "default": True},
      "depth": {"type": "int", "default": 2, "min": 1, "max": 4}}


class ModelModule(Module):
    name = "model"
    version = "1.0"
    description = "mesh info aur textured GLB"

    @action("info", params={"asset": _P["asset"], "depth": _P["depth"]}, slow=True,
            doc="kind, skeleton, bones, LODs, materials (textures ke asset names), missing files")
    def info(self, ctx, asset, depth=2):
        loc, roots, idx, warns, _rep = _prepare(ctx, asset, depth)
        pk = PK.Package(loc["uasset"])
        kind, m, slots = _mesh_slots(pk)
        mats, missing = [], []
        for slot, mname, mpkg in slots:
            d = dict(slot=slot, material=mname, textures=[], scalars={}, vectors={})
            mp = MD.locate(mpkg, mname, roots, idx) if mname else None
            if mname and not mp:
                missing.append("material " + mname)
            if mp:
                try:
                    mpk = PK.Package(mp)
                    me = next((e for e in mpk.exports if e.cls == "MaterialInstanceConstant"), None)
                    if me:
                        mt = MT.parse_material(mpk, me)
                        d["scalars"], d["vectors"] = mt["scalars"], mt["vectors"]
                        for param, ref in mt["textures"].items():
                            if ref:
                                found = bool(MD.locate(ref.get("package"), ref["name"], roots, idx))
                                d["textures"].append(dict(param=param, name=ref["name"], asset=ref.get("package"), found=found))
                                if not found:
                                    missing.append("texture " + ref["name"])
                except Exception as ex:
                    d["error"] = str(ex)
            mats.append(d)
        sname, spkg = AN.skeleton_ref(pk, ("SkeletalMesh",)) if kind == "SkeletalMesh" else (None, None)
        data = dict(asset=loc["pkg"], pak=loc["pak"], name=getattr(m, "name", None), kind=kind, skeleton=sname, skeleton_asset=spkg,
                    bones=getattr(m, "bones", []), materials=mats, missing=sorted(set(missing)),
                    lods=[dict(verts=getattr(lod, "num_verts", None), tris=len(lod.indices) // 3) for lod in m.lods])
        return Result(True, data=data, warnings=warns)

    @action("glb", params=_P, slow=True, doc="textured GLB (binary file result). Texture na mile to bina texture ka")
    def glb(self, ctx, asset, lod=0, fix_normal=True, depth=2):
        fp, info, warns = _build(ctx, asset, lod, fix_normal, depth)
        return Result(True, data=dict(info, file=fp, content_type="model/gltf-binary"), warnings=warns)

    @action("export", params=_P, slow=True, doc="OUTPUT folder me .glb save")
    def export(self, ctx, asset, lod=0, fix_normal=True, depth=2):
        fp, info, warns = _build(ctx, asset, lod, fix_normal, depth)
        out_dir = os.path.join(ctx.paths.output, "models")
        os.makedirs(out_dir, exist_ok=True)
        dst = os.path.join(out_dir, "%s_L%d.glb" % (_BAD.sub("_", str(info.get("name") or os.path.basename(fp))), info.get("lod", lod)))
        shutil.copyfile(fp, dst)
        return Result(True, data=dict(info, saved=dst), warnings=warns)


MODULE = ModelModule()
