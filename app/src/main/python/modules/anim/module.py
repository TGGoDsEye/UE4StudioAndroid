# -*- coding: utf-8 -*-
"""modules/anim - Skeleton info, AnimSequence info, anim JSON, animated GLB (ACL decode `acl_dump` helper se)."""
import hashlib
import os
import re
import shutil
import threading

from core import adapters
from core import package as PK
from core.base import Module, action
from core.formats import anim as AN
from core.formats import mesh as M
from core.formats import model as MD
from core.types import ApiError, Result

from .skeleton import skeleton_info

_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_LOCK = threading.Lock()


def _tool(ctx):
    tool = adapters.find_acl_tool(ctx.settings.get("native.acl_dump"))
    if not tool:
        st = adapters.status(acl_tool_path=ctx.settings.get("native.acl_dump"))["acl_dump"]
        raise adapters.MissingDependency("acl_dump", st["hint"], st["feature"])
    return tool


def _anim_export(pk, asset):
    e = next((x for x in pk.exports if x.cls == "AnimSequence"), None)
    if e is None:
        raise ApiError("unsupported", "is package me AnimSequence nahi hai", asset=asset, classes=sorted({x.cls for x in pk.exports}))
    return e


class AnimModule(Module):
    name = "anim"
    version = "1.0"
    description = "skeleton, animation info/json/glb"

    @action("skeleton", params={"asset": {"type": "str", "required": True}}, doc="Skeleton asset: bones, world points, sockets, slot groups")
    def skeleton(self, ctx, asset):
        loc = ctx.local_package(asset)
        d = skeleton_info(loc["uasset"])
        d.update(asset=loc["pkg"], pak=loc["pak"])
        return d

    @action("for_skeleton", params={"skeleton": {"type": "str", "required": True}, "limit": {"type": "int", "default": 200, "min": 1, "max": 500}},
            doc="is skeleton (package path ya naam) ki saari animations aur meshes. Classification (pak.classify) ho chuki honi chahiye")
    def for_skeleton(self, ctx, skeleton, limit=200):
        anims = ctx.require("pak.browse", cls="AnimSequence", skeleton=skeleton, limit=limit)
        meshes = ctx.require("pak.browse", cls="SkeletalMesh", skeleton=skeleton, limit=limit)
        return {"skeleton": skeleton, "animations": anims["items"], "animations_total": anims["total"],
                "meshes": meshes["items"], "meshes_total": meshes["total"], "unclassified": anims["unclassified"]}

    @action("info", params={"asset": {"type": "str", "required": True}}, doc="AnimSequence: frames, length, skeleton (aur wo PAK me hai ya nahi)")
    def info(self, ctx, asset):
        loc = ctx.local_package(asset)
        pk = PK.Package(loc["uasset"])
        e = _anim_export(pk, asset)
        p = PK.read_props(pk, PK.R(pk.buf, e.offset), e.offset + e.size)
        sname, spkg = AN.skeleton_ref(pk, ("AnimSequence",))
        return dict(asset=loc["pkg"], pak=loc["pak"], name=e.name, skeleton=sname, skeleton_asset=spkg,
                    skeleton_available=bool(spkg and ctx.resolver.has_package(spkg)), frames=p.get("NumFrames"), length=p.get("SequenceLength"))

    @action("json", params={"asset": {"type": "str", "required": True}}, slow=True, doc="saare tracks JSON (quat xyzw, UE space) - binary file result")
    def json(self, ctx, asset):
        loc = ctx.local_package(asset)
        tool = _tool(ctx)
        key = hashlib.sha1(("%s|%d|%d" % (loc["pkg"], os.stat(loc["uasset"]).st_mtime_ns, os.stat(loc["uasset"]).st_size)).encode()).hexdigest()[:16]
        out_dir = os.path.join(ctx.paths.cache, "animjson", key)
        pk = PK.Package(loc["uasset"])
        fp = os.path.join(out_dir, _anim_export(pk, asset).name + ".anim.json")
        if not os.path.exists(fp):
            with _LOCK:
                if not AN.process(loc["uasset"], tool, out_dir, False):
                    raise ApiError("failed", "animation decode nahi hua")
        return {"file": fp, "content_type": "application/json"}

    @action("glb", params={"asset": {"type": "str", "required": True}, "mesh": {"type": "str", "required": True},
                           "lod": {"type": "int", "default": 0, "min": 0, "max": 10}},
            slow=True, doc="SkeletalMesh + animation = animated GLB (binary file result). Skeleton asset PAK me hona chahiye")
    def glb(self, ctx, asset, mesh, lod=0):
        tool = _tool(ctx)
        aloc = ctx.local_package(asset)
        apk = PK.Package(aloc["uasset"])
        _anim_export(apk, asset)
        sname, spkg = AN.skeleton_ref(apk, ("AnimSequence",))
        if not spkg or not ctx.resolver.has_package(spkg):
            raise ApiError("not_found", "Skeleton asset %s PAK index me nahi mila - bina uske bones galat map hote hain" % (sname or "?"),
                           "Jis PAK me ye skeleton hai use PAK folder me daalo (ya UNPACKED folder me)", skeleton=sname, skeleton_asset=spkg)
        sloc = ctx.local_package(spkg)
        mloc = ctx.local_package(mesh)
        warns = []
        rep = ctx.resolver.resolve(mesh, depth=2)
        warns += ["%s: %s" % (p["status"], p.get("path") or p.get("pkg")) for p in rep["problems"] if p["status"] != "parse_error"]
        mpk = PK.Package(mloc["uasset"])
        me = next((e for e in mpk.exports if e.cls == "SkeletalMesh"), None)
        if me is None:
            raise ApiError("unsupported", "mesh SkeletalMesh nahi hai", mesh=mesh)
        msname, _ = AN.skeleton_ref(mpk, ("SkeletalMesh",))
        if msname and sname and msname.lower() != sname.lower():
            warns.append("mesh ka skeleton (%s) animation ke skeleton (%s) se alag hai" % (msname, sname))
        roots, idx = ctx.resolver.format_env(mloc["uasset"])
        sig = [(f["file"], os.stat(f["file"]).st_mtime_ns, os.stat(f["file"]).st_size)
               for node in [rep["root"]] + rep["deps"] + [aloc, sloc] for f in node["files"] if f.get("file")]
        key = hashlib.sha1(repr((aloc["pkg"], mloc["pkg"], lod, sorted(sig))).encode()).hexdigest()[:16]
        out_dir = os.path.join(ctx.paths.cache, "anim")
        fp = os.path.join(out_dir, "%s__%s_%s.glb" % (_BAD.sub("_", me.name), _BAD.sub("_", os.path.basename(aloc["uasset"])[:-7]), key))
        stats = {}
        if not os.path.exists(fp):
            tmp = fp + ".part"
            os.makedirs(out_dir, exist_ok=True)
            with _LOCK:
                stats = AN.write_animated_glb(mloc["uasset"], aloc["uasset"], sloc["uasset"], tool, tmp, lod) or {}
                MD.inject_materials(tmp, MD.material_defs(mpk, MD.skeletal_slots(mpk, M.parse_skeletal_mesh(mpk, me)), roots, idx, lambda s: None))
                os.replace(tmp, fp)
        return Result(True, data=dict(stats if isinstance(stats, dict) else {}, skeleton=sname, file=fp, content_type="model/gltf-binary"), warnings=warns)

    @action("export", params={"asset": {"type": "str", "required": True}, "mesh": {"type": "str", "required": True},
                              "lod": {"type": "int", "default": 0, "min": 0, "max": 10}}, slow=True, doc="animated GLB OUTPUT/animations me save")
    def export(self, ctx, asset, mesh, lod=0):
        res = self.glb(ctx, asset, mesh, lod)
        d = res.data
        out_dir = os.path.join(ctx.paths.output, "animations")
        os.makedirs(out_dir, exist_ok=True)
        dst = os.path.join(out_dir, os.path.basename(d["file"]).rsplit("_", 1)[0] + ".glb")
        shutil.copyfile(d["file"], dst)
        return Result(True, data={k: v for k, v in d.items() if k not in ("file", "content_type")} | {"saved": dst}, warnings=res.warnings)


MODULE = AnimModule()
