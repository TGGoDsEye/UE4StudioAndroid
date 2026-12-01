#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ue4anim.py - UE4 AnimSequence (BGMI, ACL-compressed) analyzer + exporter     (needs ue4tex.py next to it)

FORMAT (verified on 9 AnimSequence assets)
-------------------------------------------
tagged props : NumFrames, SequenceLength, Skeleton(import ref), TrackToSkeletonMapTable (array of {BoneTreeIndex}),
               Notifies ... -> None
i32 hasObjectGuid | 16 B guid | u8 u8 StripDataFlags | i32 bCooked
4 x i32 (3,0,0,2 in every sample; meaning not needed)
i32 n + i32[n]  CompressedTrackToSkeletonMapTable      (track -> skeleton bone index, same as the property)
tagged props : RawCurveData.FloatCurves -> None
i32 rawDataSize | i32 numBytes | ACL buffer (numBytes) | i32 0 | package tag
ACL buffer = ACL v1.2.x "compressed_clip"  (clip version 4 -> ACL release v1.2.0/v1.2.1, UniformlySampled)
   u32 size | u32 hash | u32 tag 0xAC10AC10 | u16 version(4) | u8 algo(0) | u8 pad
   u16 numBones | u16 numSegments | u8 rotFmt | u8 transFmt | u8 scaleFmt | u8 rangeReduction x2 | u8 hasScale | u8 defScale
   u32 numSamples | f32 sampleRate | ...  (rest is bit-packed, decode with the official ACL decoder)

Decoding the bit-packed part is done by the official ACL v1.2.1 header-only library (MIT).
Build helper once (works on Linux and Termux):
    git clone https://github.com/nfrechette/acl.git && cd acl && git checkout v1.2.1
    clang++ -std=c++11 -O2 -I includes acl_dump.cpp -o acl_dump        # or g++
Run:  python ue4anim.py anim.uasset --acl-dump ./acl_dump -o out

ANIMATED GLB (mesh + skeleton asset + animation):
    python ue4anim.py anim.uasset --acl-dump ./acl_dump --mesh SK_x.uasset --skeleton X_Skeleton.uasset -o out
  Skeleton asset (class Skeleton): tagged props (BoneTree, SlotGroups), then i32 hasGuid | i32 n + n x {FName, i32 parent}
  | i32 n + n x FTransform(40 B) | name->index map.  Track -> skeleton bone (BoneTreeIndex) -> bone NAME -> mesh bone.
"""
import os, sys, json, struct, subprocess, argparse, tempfile, shutil

from core import package as PK
from core.formats import read_bytes, write_bytes
from . import mesh as M

ACL_TAG = 0xAC10AC10

def read_track_table(pk, exp):
    """BoneTreeIndex per track, read from the tagged property array"""
    r = PK.R(pk.buf, exp.offset); end = exp.offset + exp.size
    while r.o < end:
        name = pk.fname(r)
        if name == "None": break
        typ = pk.fname(r); size = r.i32(); r.i32()
        if typ == "StructProperty": pk.fname(r); r.raw(16)
        elif typ == "BoolProperty": r.u8()
        elif typ in ("ByteProperty", "EnumProperty"): pk.fname(r)
        elif typ in ("ArrayProperty", "SetProperty"): pk.fname(r)
        if r.u8(): r.raw(16)
        start = r.o
        if name == "TrackToSkeletonMapTable" and typ == "ArrayProperty":
            n = r.i32()
            pk.fname(r); pk.fname(r); r.i32(); r.i32(); pk.fname(r); r.raw(16); r.u8()   # struct tag of the elements
            out = []
            for _ in range(n):
                p = PK.read_props(pk, r, end); out.append(p.get("BoneTreeIndex", -1))
            return out
        r.o = start + size
    return []

def find_acl(pk, exp):
    b = pk.buf
    t = b.find(struct.pack("<I", ACL_TAG), exp.offset)
    if t < 0: raise ValueError("no ACL clip found (different compression scheme?)")
    s = t - 8; size = struct.unpack_from("<I", b, s)[0]
    if s + size > len(b): raise ValueError("ACL size field out of range")
    h = dict(offset=s, size=size, version=struct.unpack_from("<H", b, s + 12)[0], algo=b[s + 14],
             num_bones=struct.unpack_from("<H", b, s + 16)[0], num_segments=struct.unpack_from("<H", b, s + 18)[0],
             rot_fmt=b[s + 20], trans_fmt=b[s + 21], scale_fmt=b[s + 22],
             num_samples=struct.unpack_from("<I", b, s + 28)[0], sample_rate=struct.unpack_from("<f", b, s + 32)[0])
    return h, b[s:s + size]

def decode(blob, tool):
    d = tempfile.mkdtemp()
    try:
        a = os.path.join(d, "c.acl"); o = os.path.join(d, "c.bin")
        write_bytes(a, blob)
        r = subprocess.run([tool, a, o], capture_output=True, text=True)
        if r.returncode: raise RuntimeError("acl_dump failed: " + (r.stdout + r.stderr).strip())
        data = read_bytes(o)
    finally:
        shutil.rmtree(d, ignore_errors=True)
    nb, ns = struct.unpack_from("<II", data, 0); rate = struct.unpack_from("<f", data, 8)[0]
    f = struct.unpack_from("<%df" % (nb * ns * 10), data, 12)
    return nb, ns, rate, f

def skeleton_ref(pk, classes=("SkeletalMesh", "AnimSequence")):
    """Mesh/AnimSequence export ki `Skeleton` property se (skeleton ka naam, skeleton package path) - ya (None, None)."""
    e = next((x for x in pk.exports if x.cls in classes), None)
    if e is None:
        return None, None
    v = PK.read_props(pk, PK.R(pk.buf, e.offset), e.offset + e.size).get("Skeleton")
    if not (isinstance(v, int) and v < 0 and -v - 1 < len(pk.imports)):
        return None, None
    im = pk.imports[-v - 1]
    outer = pk.imports[-im[2] - 1][3] if im[2] < 0 and -im[2] - 1 < len(pk.imports) else None
    return im[3], outer


def find_tool(arg):
    from core import tools
    return tools.find("acl_dump", arg)

def process(path, tool, out, info_only):
    pk = PK.Package(os.path.splitext(path)[0] + ".uasset")
    exp = next((e for e in pk.exports if e.cls == "AnimSequence"), None)
    if not exp: return None
    r = PK.R(pk.buf, exp.offset); props = PK.read_props(pk, r, exp.offset + exp.size)
    table = read_track_table(pk, exp)
    h, blob = find_acl(pk, exp)
    skel = pk.imports[-props["Skeleton"] - 1][3] if isinstance(props.get("Skeleton"), int) and props["Skeleton"] < 0 else None
    print("%s: frames=%s length=%.4fs tracks=%d skeleton=%s | ACL v%d %dB bones=%d segs=%d samples=%d rate=%.1f fmt(rot/trans/scale)=%d/%d/%d" % (
        exp.name, props.get("NumFrames"), props.get("SequenceLength", 0), len(table), skel, h["version"], h["size"], h["num_bones"],
        h["num_segments"], h["num_samples"], h["sample_rate"], h["rot_fmt"], h["trans_fmt"], h["scale_fmt"]))
    if info_only: return True
    if not tool: print("  acl_dump not found - see build steps in this file's docstring"); return False
    nb, ns, rate, f = decode(blob, tool)
    tracks = []
    for b in range(nb):
        rot, pos, sc = [], [], []
        for s in range(ns):
            v = f[(s * nb + b) * 10:(s * nb + b) * 10 + 10]
            rot.append([round(x, 6) for x in v[0:4]]); pos.append([round(x, 4) for x in v[4:7]]); sc.append([round(x, 5) for x in v[7:10]])
        tracks.append(dict(track=b, bone=table[b] if b < len(table) else b, rot=rot, pos=pos, scale=sc))
    os.makedirs(out, exist_ok=True)
    fp = os.path.join(out, exp.name + ".anim.json")
    with open(fp, "w") as fh:
        json.dump(dict(name=exp.name, skeleton=skel, frames=ns, sample_rate=rate, length=props.get("SequenceLength"), units="cm, quat xyzw (UE space)", tracks=tracks), fh, separators=(",", ":"))
    print("  ->", fp); return True

def parse_skeleton(pk, exp):
    r = PK.R(pk.buf, exp.offset); PK.read_props(pk, r, exp.offset + exp.size)
    if r.i32(): r.raw(16)
    n = r.i32(); bones = []
    for _ in range(n): nm = pk.fname(r); par = r.i32(); bones.append([nm, par])
    if r.i32() != n: raise ValueError("skeleton pose count mismatch")
    pose = []
    for _ in range(n):
        q = [r.f32() for _ in range(4)]; t = [r.f32() for _ in range(3)]; sc = [r.f32() for _ in range(3)]; pose.append((q, t, sc))
    return bones, pose

def anim_tracks(path, tool):
    """-> dict(frames, rate, tracks=[(skeleton_bone_index, rot[], pos[], scale[])], skeleton_name)"""
    pk = PK.Package(os.path.splitext(path)[0] + ".uasset")
    exp = next(e for e in pk.exports if e.cls == "AnimSequence")
    r = PK.R(pk.buf, exp.offset); props = PK.read_props(pk, r, exp.offset + exp.size)
    table = read_track_table(pk, exp); h, blob = find_acl(pk, exp)
    nb, ns, rate, f = decode(blob, tool); tracks = []
    for b in range(nb):
        rot, pos, sc = [], [], []
        for s_ in range(ns):
            v = f[(s_ * nb + b) * 10:(s_ * nb + b) * 10 + 10]; rot.append(v[0:4]); pos.append(v[4:7]); sc.append(v[7:10])
        tracks.append((table[b] if b < len(table) else b, rot, pos, sc))
    return dict(name=exp.name, frames=ns, rate=rate, tracks=tracks, props=props)

def write_animated_glb(mesh_path, anim_path, skel_path, tool, out, lod=0):
    """skinned mesh + glTF animation. Tracks are matched to mesh bones through the Skeleton asset bone names."""
    import struct as st
    mpk = PK.Package(os.path.splitext(mesh_path)[0] + ".uasset"); me = next(e for e in mpk.exports if e.cls == "SkeletalMesh")
    mesh = M.parse_skeletal_mesh(mpk, me); lod = min(lod, len(mesh.lods) - 1)
    M.write_glb(mesh, lod, out, True)
    fallback = not (skel_path and os.path.exists(os.path.splitext(skel_path)[0] + ".uasset"))
    if fallback: sbones = mesh.bones                     # no Skeleton asset in the folder -> assume skeleton bone order == mesh bone order
    else:
        spk = PK.Package(os.path.splitext(skel_path)[0] + ".uasset"); sk = next(e for e in spk.exports if e.cls == "Skeleton")
        sbones, _ = parse_skeleton(spk, sk)
    A = anim_tracks(anim_path, tool)
    name2mesh = {b[0]: i for i, b in enumerate(mesh.bones)}
    d = read_bytes(out); jl = st.unpack_from("<I", d, 12)[0]; g = json.loads(d[20:20 + jl]); bl = st.unpack_from("<I", d, 20 + jl)[0]
    bin_ = bytearray(d[28 + jl:28 + jl + bl])
    def add(data, ct, cnt, typ, mn=None, mx=None):
        while len(bin_) % 4: bin_.append(0)
        g["bufferViews"].append(dict(buffer=0, byteOffset=len(bin_), byteLength=len(data))); bin_.extend(data)
        a = dict(bufferView=len(g["bufferViews"]) - 1, componentType=ct, count=cnt, type=typ)
        if mn is not None: a["min"] = mn; a["max"] = mx
        g["accessors"].append(a); return len(g["accessors"]) - 1
    ns = A["frames"]; times = [i / A["rate"] for i in range(ns)]
    t_acc = add(st.pack("<%df" % ns, *times), 5126, ns, "SCALAR", [times[0]], [times[-1]])
    samplers, channels, skipped = [], [], []
    for sidx, rot, pos, sc in A["tracks"]:
        if sidx >= len(sbones) or sbones[sidx][0] not in name2mesh: skipped.append(sbones[sidx][0] if sidx < len(sbones) else sidx); continue
        node = name2mesh[sbones[sidx][0]]
        tr = [M.to_gl(p) for p in pos]; ro = [M.to_gl_quat(q) for q in rot]; scl = [(x[0], x[2], x[1]) for x in sc]
        for path, vals, typ, n in (("translation", tr, "VEC3", 3), ("rotation", ro, "VEC4", 4), ("scale", scl, "VEC3", 3)):
            a = add(st.pack("<%df" % (ns * n), *[c for v in vals for c in v]), 5126, ns, typ)
            samplers.append(dict(input=t_acc, output=a, interpolation="LINEAR")); channels.append(dict(sampler=len(samplers) - 1, target=dict(node=node, path=path)))
    g["animations"] = [dict(name=A["name"], samplers=samplers, channels=channels)]
    g["buffers"][0]["byteLength"] = len(bin_)
    js = json.dumps(g, separators=(",", ":")).encode()
    while len(js) % 4: js += b" "
    while len(bin_) % 4: bin_.append(0)
    with open(out, "wb") as f:
        f.write(st.pack("<4sII", b"glTF", 2, 12 + 8 + len(js) + 8 + len(bin_))); f.write(st.pack("<I4s", len(js), b"JSON")); f.write(js)
        f.write(st.pack("<I4s", len(bin_), b"BIN\x00")); f.write(bytes(bin_))
    return dict(mesh=mesh.name, anim=A["name"], frames=ns, rate=A["rate"], channels=len(channels), skipped=skipped, mesh_bones=len(mesh.bones), skeleton_bones=len(sbones), skeleton_fallback=fallback)

def export_all(roots, tool, out_dir, lod=0, animated_glb=True, textured=True, log=print):
    """every AnimSequence -> .anim.json ; plus animated GLB for each (skeleton asset + SkeletalMesh) pair found in the folders"""
    files = []
    for rt in roots:
        for r, _, fs in os.walk(rt): files += [os.path.join(r, f) for f in sorted(fs) if f.endswith(".uasset")]
    anims, meshes, skels = [], [], {}
    for f in files:
        try: pk = PK.Package(f)
        except Exception: continue
        for e in pk.exports:
            if e.outer_idx != 0: continue
            if e.cls == "AnimSequence": anims.append((f, e, pk))
            elif e.cls == "SkeletalMesh": meshes.append((f, e))
            elif e.cls == "Skeleton": skels[e.name.lower()] = f
    st = dict(anims=len(anims), json_ok=0, glb_ok=0, glb_skipped=[])
    idx = None
    for f, e, pk in anims:
        try:
            if process(f, tool, os.path.join(out_dir, "anims"), False): st["json_ok"] += 1
        except Exception as ex: log("[anim FAIL] %s: %s" % (e.name, ex)); continue
        if not animated_glb: continue
        r = PK.R(pk.buf, e.offset); props = PK.read_props(pk, r, e.offset + e.size); s_ = props.get("Skeleton")
        if not (isinstance(s_, int) and s_ < 0): continue
        sname = pk.imports[-s_ - 1][3]; sp = skels.get(sname.lower())
        if not sp: st["glb_skipped"].append("%s (skeleton asset %s not in folders)" % (e.name, sname)); continue
        matched = False
        for mf, me in meshes:
            mpk = PK.Package(mf); rr = PK.R(mpk.buf, me.offset); mp = PK.read_props(mpk, rr, me.offset + me.size); ms = mp.get("Skeleton")
            if not (isinstance(ms, int) and ms < 0 and mpk.imports[-ms - 1][3].lower() == sname.lower()): continue
            matched = True
            try:
                os.makedirs(os.path.join(out_dir, "animated"), exist_ok=True)
                fp = os.path.join(out_dir, "animated", "%s__%s.glb" % (me.name, e.name))
                res = write_animated_glb(mf, f, sp, tool, fp, lod)
                if textured:
                    from . import model as MD
                    idx = idx or MD.build_index(roots); sk_obj = M.parse_skeletal_mesh(mpk, me)
                    MD.inject_materials(fp, MD.material_defs(mpk, MD.skeletal_slots(mpk, sk_obj), roots, idx, lambda s: None))
                st["glb_ok"] += 1; log("[animated GLB] %s + %s: %d frames, %d channels" % (me.name, e.name, res["frames"], res["channels"]))
            except Exception as ex: log("[animated GLB FAIL] %s + %s: %s" % (me.name, e.name, ex))
        if not matched: st["glb_skipped"].append("%s (no SkeletalMesh using %s in folders)" % (e.name, sname))
    return st

def main():
    ap = argparse.ArgumentParser(description="UE4 AnimSequence (ACL) -> JSON / animated GLB. No arguments = AUTO mode (settings.json)")
    ap.add_argument("path", nargs="?", help="anim .uasset or folder. Omit it for AUTO mode"); ap.add_argument("-o", "--out", default=None)
    ap.add_argument("--acl-dump", help="path of the compiled acl_dump helper (auto-built when omitted)"); ap.add_argument("--info", action="store_true")
    ap.add_argument("--mesh", help="SkeletalMesh .uasset -> write an animated GLB"); ap.add_argument("--skeleton", help="Skeleton asset used by the animation")
    a = ap.parse_args()
    import ue4cfg
    cfg = ue4cfg.load(); tool = find_tool(a.acl_dump) or (None if a.info else ue4cfg.acl_tool(cfg))
    if a.mesh:
        if not (tool and a.skeleton): print("--mesh needs --skeleton and acl_dump"); return 1
        out = a.out or "anim_out"; os.makedirs(out, exist_ok=True)
        print(write_animated_glb(a.mesh, a.path, a.skeleton, tool, os.path.join(out, os.path.splitext(os.path.basename(a.path))[0] + "_animated.glb"))); return 0
    if not a.path:
        if not tool and not a.info: print("animation helper (acl_dump) not available -> see ue4cfg.py / README (needs git + clang++)"); return 1
        roots = ue4cfg.input_roots(cfg, ue4cfg.out_dir(cfg))
        if not roots: print("no folder with .uasset files found (see settings.json -> input_roots)"); return 1
        if a.info:
            for rt in roots:
                for r, _, fs in os.walk(rt):
                    for f in sorted(fs):
                        if f.endswith(".uasset"):
                            try: process(os.path.join(r, f), None, ".", True)
                            except Exception: pass
            return 0
        out = a.out or ue4cfg.out_dir(cfg)
        st = export_all(roots, tool, out, cfg["lod"], cfg["export"]["animated_glb"], True)
        print("animations: %d found, json ok=%d, animated GLB ok=%d" % (st["anims"], st["json_ok"], st["glb_ok"]))
        for x in st["glb_skipped"]: print("  skipped GLB:", x)
        return 0
    # explicit file / folder (old behaviour)
    files = []
    if os.path.isdir(a.path):
        for r, _, fs in os.walk(a.path): files += [os.path.join(r, f) for f in sorted(fs) if f.endswith(".uasset")]
    else: files = [a.path]
    ok = fail = 0
    for f in files:
        try:
            res = process(f, tool, a.out or "anim_out", a.info)
            if res is True: ok += 1
            elif res is False: fail += 1
        except Exception as e:
            if os.path.isdir(a.path) and "not a UE4 package" in str(e): continue
            print("[FAIL]", f, e); fail += 1
    print("done ok=%d fail=%d" % (ok, fail)); return 0 if not fail else 2

if __name__ == "__main__":
    sys.exit(main())
