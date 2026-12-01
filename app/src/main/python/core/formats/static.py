#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ue4static.py - UE4 (BGMI style) StaticMesh parser + OBJ/GLB exporter   (needs ue4tex.py + ue4mesh.py next to it)

STATICMESH LAYOUT (decoded from SceneItem_int_2676, 3 LODs)
------------------------------------------------------------
tagged props (StaticMaterials, LightMapResolution, ExtendedBounds ...) -> None
i32 hasObjectGuid | u8 u8 StripDataFlags | i32 bCooked | i32 BodySetup ref | i32 NavCollision ref | 16 B LightingGuid
i32 socketCount (+refs) | i32 LODCount, per LOD:
   u8 u8 StripDataFlags (class flag 1 = adjacency stripped)
   i32 sectionCount, each { i32 materialIndex, i32 firstIndex, i32 numTriangles, i32 minVertex, i32 maxVertex, i32 enableCollision, i32 castShadow }
   f32 maxDeformation
   PositionVB : i32 stride(12) | i32 numVerts | bulk{i32 elemSize, i32 count, f32x3[]}
   VertexBuffer: u8 u8 strip | i32 numUV | i32 stride | i32 numVerts | i32 fullPrecUV | i32 highPrecTangent
                 | bulk{ elemSize, count, elems { tangentX 4B, tangentZ 4B (packed; 8B+8B if highPrec), uv half2 (or float2) x numUV } }
   ColorVB    : u8 u8 strip | i32 stride | i32 numVerts | [bulk RGBA8 if numVerts>0]
   IndexBuffer: i32 is32bit | i32 elemSize(1) | i32 bytes | u16/u32 indices[]   (triangle list)
   then 5 more index buffers in the same layout (reversed, depth-only, reversed-depth-only, wireframe, adjacency - empty here)
"""
import os, sys, struct, json, math, argparse

from core import package as PK
from . import mesh as M
R = PK.R

class Obj: pass

def parse_index_buffer(r):
    is32 = r.i32(); es = r.i32(); nbytes = r.i32()
    if nbytes == 0: return []                                  # empty buffers keep es=0 or 1
    if es != 1 or nbytes < 0 or nbytes % (4 if is32 else 2): raise ValueError("bad index buffer es=%d bytes=%d" % (es, nbytes))
    d = r.raw(nbytes); n = nbytes // (4 if is32 else 2)
    return list(struct.unpack("<%d%s" % (n, "I" if is32 else "H"), d)) if n else []

def parse_lod(r):
    L = Obj(); L.strip = (r.u8(), r.u8())
    ns = r.i32()
    if not (0 <= ns < 256): raise ValueError("bad section count %d" % ns)
    L.sections = []
    for _ in range(ns):
        s = Obj(); s.material, s.first_index, s.num_tris, s.min_v, s.max_v, s.collision, s.shadow = [r.i32() for _ in range(7)]
        L.sections.append(s)
    r.f32()                                                    # MaxDeformation
    stride = r.i32(); nv = r.i32(); es, n, data = M.bulk(r)
    if stride != 12 or es != 12 or n != nv: raise ValueError("bad position buffer")
    L.num_verts = nv; L.pos = data
    r.raw(2); nuv = r.i32(); vst = r.i32(); nv2 = r.i32(); full = r.i32(); high = r.i32()
    es, n, data = M.bulk(r)
    exp = (16 if high else 8) + nuv * (8 if full else 4)
    if nv2 != nv or es != exp or n != nv: raise ValueError("unexpected vertex stride %d (expected %d)" % (es, exp))
    L.n_uv = nuv; L.full_uv = bool(full); L.high_tan = bool(high); L.vstride = es; L.vdata = data
    r.raw(2); cst = r.i32(); cn = r.i32(); L.colors = None
    if cn > 0:
        es, n, data = M.bulk(r)
        if es == 4 and n == nv: L.colors = data
    L.indices = parse_index_buffer(r)
    for _ in range(5): parse_index_buffer(r)                   # reversed, depth-only, rev-depth-only, wireframe, adjacency (usually empty)
    return L

def parse_static_mesh(pk, exp):
    r = R(pk.buf, exp.offset)
    m = Obj(); m.name = exp.name
    m.props = PK.read_props(pk, r, exp.offset + exp.size)
    if r.i32(): r.raw(16)
    m.strip = (r.u8(), r.u8()); m.cooked = r.i32()
    m.body_setup = r.i32(); m.nav = r.i32(); m.lighting_guid = r.raw(16).hex()
    for _ in range(r.i32()): r.i32()                           # sockets
    nl = r.i32()
    if not (0 < nl < 16): raise ValueError("bad LOD count %d" % nl)
    m.lods = [parse_lod(r) for _ in range(nl)]
    m.end = r.o; m.export_end = exp.offset + exp.size
    m.materials = []
    sm = m.props.get("StaticMaterials")
    return m

def lod_vertices(L):
    P = [struct.unpack_from("<3f", L.pos, i * 12) for i in range(L.num_verts)]
    N, UV = [], []
    tb = 16 if L.high_tan else 8; fmt = "<2f" if L.full_uv else "<2e"
    for i in range(L.num_verts):
        o = i * L.vstride
        if L.high_tan:
            z = struct.unpack_from("<4h", L.vdata, o + 8); N.append(tuple(x / 32767.0 for x in z[:3]))
        else:
            N.append(M.unpack_normal(L.vdata[o + 4:o + 8])[:3])
        UV.append([struct.unpack_from(fmt, L.vdata, o + tb + k * (8 if L.full_uv else 4)) for k in range(L.n_uv)])
    return P, N, UV

def material_names(pk):
    return [i[3] for i in pk.imports if i[1] in ("MaterialInstanceConstant", "Material")]

def write_glb(m, lod, path, mat_names=None):
    L = m.lods[lod]; P, N, UV = lod_vertices(L)
    bin_ = bytearray(); views = []; accs = []
    def view(data, target=None):
        while len(bin_) % 4: bin_.append(0)
        views.append(dict(buffer=0, byteOffset=len(bin_), byteLength=len(data), **({"target": target} if target else {})))
        bin_.extend(data); return len(views) - 1
    def acc(v, ct, cnt, typ, mn=None, mx=None, norm=False):
        a = dict(bufferView=v, componentType=ct, count=cnt, type=typ)
        if mn is not None: a["min"] = mn; a["max"] = mx
        if norm: a["normalized"] = True
        accs.append(a); return len(accs) - 1
    gp = [M.to_gl(p) for p in P]; gn = [M.to_gl_dir(n) for n in N]
    mn = [min(p[k] for p in gp) for k in range(3)]; mx = [max(p[k] for p in gp) for k in range(3)]
    attrs = {"POSITION": acc(view(struct.pack("<%df" % (len(gp) * 3), *[c for p in gp for c in p]), 34962), 5126, len(gp), "VEC3", mn, mx),
             "NORMAL": acc(view(struct.pack("<%df" % (len(gn) * 3), *[c for p in gn for c in p]), 34962), 5126, len(gn), "VEC3")}
    if L.n_uv:
        uv = [(u[0][0], u[0][1]) for u in UV]
        attrs["TEXCOORD_0"] = acc(view(struct.pack("<%df" % (len(uv) * 2), *[c for p in uv for c in p]), 34962), 5126, len(uv), "VEC2")
    if L.colors is not None: attrs["COLOR_0"] = acc(view(bytes(L.colors), 34962), 5121, L.num_verts, "VEC4", norm=True)
    prims = []; materials = []
    for s in L.sections:
        seg = L.indices[s.first_index:s.first_index + s.num_tris * 3]
        while len(materials) <= s.material:
            k = len(materials); materials.append(dict(name=(mat_names[k] if mat_names and k < len(mat_names) else "mat%d" % k), pbrMetallicRoughness=dict(metallicFactor=0.0, roughnessFactor=0.8)))
        prims.append(dict(attributes=attrs, indices=acc(view(struct.pack("<%dI" % len(seg), *seg), 34963), 5125, len(seg), "SCALAR"), material=s.material, mode=4))
    gltf = dict(asset=dict(version="2.0", generator="ue4static.py"), scene=0, scenes=[dict(nodes=[0])], nodes=[dict(name=m.name, mesh=0)],
                meshes=[dict(name=m.name, primitives=prims)], materials=materials, accessors=accs, bufferViews=views, buffers=[dict(byteLength=len(bin_))])
    js = json.dumps(gltf, separators=(",", ":")).encode()
    while len(js) % 4: js += b" "
    while len(bin_) % 4: bin_.append(0)
    with open(path, "wb") as f:
        f.write(struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(js) + 8 + len(bin_)))
        f.write(struct.pack("<I4s", len(js), b"JSON")); f.write(js)
        f.write(struct.pack("<I4s", len(bin_), b"BIN\x00")); f.write(bytes(bin_))

def describe(m):
    L = ["StaticMesh %s  props=%s" % (m.name, {k: (v if not isinstance(v, str) or len(v) < 40 else v[:40]) for k, v in m.props.items()})]
    for i, l in enumerate(m.lods):
        L.append("LOD%d: sections=%d verts=%d tris=%d uv=%d(%s) tangent=%s colors=%s" % (i, len(l.sections), l.num_verts, len(l.indices) // 3, l.n_uv, "f32" if l.full_uv else "f16", "16B" if l.high_tan else "8B", l.colors is not None))
    L.append("parse end=%d export end=%d  diff=%d" % (m.end, m.export_end, m.export_end - m.end))
    return "\n".join(L)

def main():
    ap = argparse.ArgumentParser(description="UE4 StaticMesh -> GLB. No arguments = AUTO mode (settings.json)")
    ap.add_argument("path", nargs="?", help="StaticMesh .uasset. Omit it for AUTO mode"); ap.add_argument("-o", "--out", default=None)
    ap.add_argument("--lod", type=int, default=None); ap.add_argument("--info", action="store_true")
    a = ap.parse_args()
    import ue4cfg
    cfg = ue4cfg.load(); lod_cfg = cfg["lod"] if a.lod is None else a.lod
    if a.path: jobs = [a.path]; out = a.out or "mesh_out"
    else:
        roots = ue4cfg.input_roots(cfg, ue4cfg.out_dir(cfg))
        if not roots: print("no folder with .uasset files found (see settings.json -> input_roots)"); return 1
        jobs = []
        for rt in roots:
            for r, _, fs in os.walk(rt):
                for f in sorted(fs):
                    if not f.endswith((".uasset", ".umap")): continue
                    try: pk = PK.Package(os.path.join(r, f))
                    except Exception: continue
                    if any(e.cls == "StaticMesh" and e.outer_idx == 0 for e in pk.exports): jobs.append(os.path.join(r, f))
        out = a.out or ue4cfg.out_dir(cfg, "static_meshes")
    rc = 0
    for p in jobs:
        try:
            pk = PK.Package(p); exp = next((e for e in pk.exports if e.cls == "StaticMesh"), None)
            if not exp: print("no StaticMesh export in", p); rc = 1; continue
            m = parse_static_mesh(pk, exp)
            if a.info or a.path: print(describe(m))
            if a.info: continue
            os.makedirs(out, exist_ok=True); lod = min(lod_cfg, len(m.lods) - 1)
            fp = os.path.join(out, "%s_LOD%d.glb" % (m.name, lod)); write_glb(m, lod, fp, material_names(pk))
            print("[OK] %-34s LOD%d verts=%d tris=%d -> %s" % (m.name, lod, m.lods[lod].num_verts, len(m.lods[lod].indices) // 3, fp))
        except Exception as ex: print("[FAIL]", p, ex); rc = 2
    return rc

if __name__ == "__main__":
    sys.exit(main())
