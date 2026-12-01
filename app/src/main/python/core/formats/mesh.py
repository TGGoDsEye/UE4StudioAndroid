#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ue4mesh.py - UE4 (BGMI style) SkeletalMesh parser + OBJ/GLB exporter   (needs ue4tex.py next to it)

SKELETALMESH LAYOUT (decoded from SK_Mortar, 3 LODs, 7 bones, rigid skinning)
-----------------------------------------------------------------------------
tagged props (Skeleton, LODInfo, bHasVertexColors ...) -> None
i32 hasObjectGuid | u8 u8 StripDataFlags
FBoxSphereBounds : origin f32x3, boxExtent f32x3, radius f32
Materials        : i32 count, each { i32 matRef(import idx), FName slotName,
                                     UVChannelInfo { i32 init, i32 overrideDensities, f32 density[4] } }
RefSkeleton      : i32 n, n x { FName name, i32 parent }          (parent -1 = root)
                   i32 n, n x FTransform { quat xyzw f32x4, translation f32x3, scale f32x3 }   (40 B, local pose)
                   i32 n, n x { FName, i32 }                       (name -> index map)
i32 LODCount, then per LOD:
   u8 u8 StripDataFlags
   i32 sectionCount, each section (fixed 90 B + 2*boneMap):
        u8 u8 strip | u16 materialIndex | u32 baseIndex | u32 numTriangles | 20 B (flags, padding 0xCD..)
        i32 nBoneMap + u16[] (local->mesh bone) | i32 numVertices | i32 maxBoneInfluences
        12 B zero | i16 clothAssetIdx | 16 B guid | i32 -1
   u8 indexSize(2|4) | i32 elemSize | i32 count | indices[]      (global vertex indices, CW faces)
   i32 n + u16[] ActiveBoneIndices | u32 size | u32 numVertices | i32 n + u16[] RequiredBones
   i32 n + i32[] MeshToImportVertexMap | i32 maxImportVertex | i32 numTexCoords
   VertexBuffer : u8 u8 strip | i32 numUV | i32 fullPrecisionUV | f32x3 extension | f32x3 origin
                  | i32 elemSize | i32 count | elems { packed tangentX 4B, packed tangentZ 4B, pos f32x3, uv (half|float)x2 xN }
   SkinWeights  : u8 u8 strip | i32 extraInfluences | i32 numVertices | i32 elemSize(8|16) | i32 count
                  | elems { u8 bone[4(8)], u8 weight[4(8)] }   (bone = index into the section's BoneMap)
   ColorBuffer  : u8 u8 strip | i32 stride | i32 numVertices | i32 elemSize | i32 count | RGBA8[]   (if bHasVertexColors)
"""
import os, sys, struct, json, math, argparse

from core import package as PK

R = PK.R

class Obj: pass

# ----------------------------------------------------------------- binary helpers
def read_arr(r, fmt, size):
    n = r.i32()
    if n < 0 or n > 50_000_000: raise ValueError("bad array count %d @%d" % (n, r.o))
    d = r.raw(n * size)
    return list(struct.unpack("<%d%s" % (n, fmt), d))

def bulk(r):
    es = r.i32(); n = r.i32()
    if es < 0 or n < 0 or es * n > len(r.b): raise ValueError("bad bulk header es=%d n=%d @%d" % (es, n, r.o))
    return es, n, r.raw(es * n)

def unpack_normal(b4):
    return tuple(x / 127.5 - 1.0 for x in b4)

# ----------------------------------------------------------------- parse
def parse_section(r):
    s = Obj()
    s.strip = (r.u8(), r.u8())
    s.material = r.u16(); s.base_index = r.u32(); s.num_tris = r.u32()
    s.unk20 = r.raw(20)
    nb = r.i32()
    if not (0 <= nb <= 1024): raise ValueError("bad bonemap count %d" % nb)
    s.bonemap = list(struct.unpack("<%dH" % nb, r.raw(nb * 2)))
    s.num_verts = r.i32(); s.max_infl = r.i32()
    r.raw(12); r.raw(2); r.raw(16)
    s.cloth_lod = r.i32()
    return s

def parse_lod(r, props, idx):
    L = Obj(); L.start = r.o
    L.strip = (r.u8(), r.u8())
    ns = r.i32()
    if not (0 < ns < 256): raise ValueError("bad section count %d" % ns)
    L.sections = [parse_section(r) for _ in range(ns)]
    isz = r.u8(); es = r.i32(); cnt = r.i32()
    if isz not in (2, 4) or es != isz: raise ValueError("bad index container isz=%d es=%d" % (isz, es))
    L.indices = list(struct.unpack("<%d%s" % (cnt, "H" if isz == 2 else "I"), r.raw(cnt * isz)))
    L.active_bones = read_arr(r, "H", 2)
    L.size = r.u32(); L.num_verts = r.u32()
    L.required_bones = read_arr(r, "H", 2)
    L.import_map = read_arr(r, "i", 4)
    L.max_import = r.i32(); L.num_uv = r.i32()
    # vertex buffer
    r.raw(2)
    nuv = r.i32(); full = r.i32()
    L.ext = [r.f32() for _ in range(3)]; L.origin = [r.f32() for _ in range(3)]
    es, n, data = bulk(r)
    uvsz = 8 if full else 4
    if es != 20 + nuv * uvsz: raise ValueError("unexpected vertex stride %d (uv=%d full=%d)" % (es, nuv, full))
    if n != L.num_verts: raise ValueError("vertex count mismatch %d vs %d" % (n, L.num_verts))
    L.full_uv = bool(full); L.n_uv = nuv; L.vstride = es; L.vdata = data
    # skin weights
    r.raw(2)
    L.extra_infl = r.i32(); nv = r.i32()
    es, n, data = bulk(r)
    if n != L.num_verts or es not in (8, 16): raise ValueError("unexpected skin stride %d" % es)
    L.skin_stride = es; L.skin = data
    # vertex colours
    L.colors = None
    if props.get("bHasVertexColors"):
        r.raw(2); stride = r.i32(); nv = r.i32()
        if nv > 0:
            es, n, data = bulk(r)
            if es == 4 and n == L.num_verts: L.colors = data
    return L

def parse_skeletal_mesh(pk, exp):
    r = R(pk.buf, exp.offset)
    m = Obj(); m.name = exp.name
    m.props = PK.read_props(pk, r, exp.offset + exp.size)
    if r.i32(): r.raw(16)
    m.strip = (r.u8(), r.u8())
    m.bounds = [r.f32() for _ in range(7)]
    m.materials = []
    for _ in range(r.i32()):
        ref = r.i32(); slot = pk.fname(r); r.i32(); r.i32(); dens = [r.f32() for _ in range(4)]
        nm = pk.imports[-ref - 1][3] if ref < 0 and -ref - 1 < len(pk.imports) else str(ref)
        m.materials.append(dict(ref=nm, slot=slot))
    nb = r.i32(); m.bones = []
    for _ in range(nb): n = pk.fname(r); p = r.i32(); m.bones.append([n, p])
    npz = r.i32()
    if npz != nb: raise ValueError("pose count %d != bones %d" % (npz, nb))
    m.pose = []
    for _ in range(npz):
        q = [r.f32() for _ in range(4)]; t = [r.f32() for _ in range(3)]; s = [r.f32() for _ in range(3)]
        m.pose.append((q, t, s))
    for _ in range(r.i32()): pk.fname(r); r.i32()          # name -> index map (redundant)
    nl = r.i32()
    if not (0 < nl < 16): raise ValueError("bad LOD count %d" % nl)
    m.lods = []
    for i in range(nl):
        m.lods.append(parse_lod(r, m.props, i))
    m.end = r.o; m.export_end = exp.offset + exp.size
    return m

def lod_vertices(L):
    """-> positions[], normals[], uvs[], skin[(bones[4|8], weights[4|8])]"""
    P, N, UV = [], [], []
    st = L.vstride; d = L.vdata
    uvfmt = "<2f" if L.full_uv else "<2e"
    for i in range(L.num_verts):
        o = i * st
        nx, ny, nz, nw = unpack_normal(d[o + 4:o + 8])
        P.append(struct.unpack_from("<3f", d, o + 8)); N.append((nx, ny, nz))
        UV.append([struct.unpack_from(uvfmt, d, o + 20 + k * (8 if L.full_uv else 4)) for k in range(L.n_uv)])
    return P, N, UV

def lod_skin(L, m):
    """per vertex list of (global_bone, weight) using section bone maps"""
    vsec = [None] * L.num_verts
    for si, s in enumerate(L.sections):
        seg = L.indices[s.base_index:s.base_index + s.num_tris * 3]
        for v in seg:
            if vsec[v] is None: vsec[v] = si
    k = L.skin_stride // 2; out = []
    for i in range(L.num_verts):
        o = i * L.skin_stride
        bones = L.skin[o:o + k]; ws = L.skin[o + k:o + 2 * k]
        s = L.sections[vsec[i] if vsec[i] is not None else 0]
        inf = []
        for b, w in zip(bones, ws):
            if w: inf.append((s.bonemap[b] if b < len(s.bonemap) else 0, w / 255.0))
        out.append(inf or [(0, 1.0)])
    return out, vsec

# ----------------------------------------------------------------- math (4x4 row-major lists)
def mat_mul(a, b): return [[sum(a[i][k] * b[k][j] for k in range(4)) for j in range(4)] for i in range(4)]
def mat_ident(): return [[1.0 if i == j else 0.0 for j in range(4)] for i in range(4)]
def quat_to_mat(q):
    x, y, z, w = q; n = math.sqrt(x*x + y*y + z*z + w*w) or 1.0; x, y, z, w = x/n, y/n, z/n, w/n
    return [[1-2*(y*y+z*z), 2*(x*y-z*w), 2*(x*z+y*w)], [2*(x*y+z*w), 1-2*(x*x+z*z), 2*(y*z-x*w)], [2*(x*z-y*w), 2*(y*z+x*w), 1-2*(x*x+y*y)]]
def mat_to_quat(m):
    t = m[0][0] + m[1][1] + m[2][2]
    if t > 0:
        s = math.sqrt(t + 1) * 2; w = s / 4; x = (m[2][1] - m[1][2]) / s; y = (m[0][2] - m[2][0]) / s; z = (m[1][0] - m[0][1]) / s
    elif m[0][0] > m[1][1] and m[0][0] > m[2][2]:
        s = math.sqrt(1 + m[0][0] - m[1][1] - m[2][2]) * 2; w = (m[2][1] - m[1][2]) / s; x = s / 4; y = (m[0][1] + m[1][0]) / s; z = (m[0][2] + m[2][0]) / s
    elif m[1][1] > m[2][2]:
        s = math.sqrt(1 + m[1][1] - m[0][0] - m[2][2]) * 2; w = (m[0][2] - m[2][0]) / s; x = (m[0][1] + m[1][0]) / s; y = s / 4; z = (m[1][2] + m[2][1]) / s
    else:
        s = math.sqrt(1 + m[2][2] - m[0][0] - m[1][1]) * 2; w = (m[1][0] - m[0][1]) / s; x = (m[0][2] + m[2][0]) / s; y = (m[1][2] + m[2][1]) / s; z = s / 4
    return [x, y, z, w]
def mat_inv_rigid(m):
    """inverse of [R|t] with uniform/no scale"""
    R_ = [[m[j][i] for j in range(3)] for i in range(3)]
    t = [-(R_[i][0] * m[0][3] + R_[i][1] * m[1][3] + R_[i][2] * m[2][3]) for i in range(3)]
    return [[R_[0][0], R_[0][1], R_[0][2], t[0]], [R_[1][0], R_[1][1], R_[1][2], t[1]], [R_[2][0], R_[2][1], R_[2][2], t[2]], [0, 0, 0, 1]]

# UE (X fwd, Y right, Z up, cm, left-handed) -> glTF (X right, Y up, Z toward viewer, m, right-handed)
SC = 0.01
def to_gl(p): return (p[0] * SC, p[2] * SC, p[1] * SC)
def to_gl_dir(p): return (p[0], p[2], p[1])
def to_gl_quat(q):
    r = quat_to_mat(q)
    # conjugate by swap(Y,Z)
    sw = [0, 2, 1]
    g = [[r[sw[i]][sw[j]] for j in range(3)] for i in range(3)]
    return mat_to_quat(g)

# ----------------------------------------------------------------- export
def write_obj(m, lod, path):
    L = m.lods[lod]; P, N, UV = lod_vertices(L)
    with open(path, "w") as f:
        f.write("# %s LOD%d\n" % (m.name, lod))
        for p in P: f.write("v %.5f %.5f %.5f\n" % (p[0] * SC, p[2] * SC, p[1] * SC))
        for u in UV: f.write("vt %.6f %.6f\n" % (u[0][0], 1 - u[0][1]) if u else "vt 0 0\n")
        for n in N: f.write("vn %.5f %.5f %.5f\n" % (n[0], n[2], n[1]))
        for si, s in enumerate(L.sections):
            mat = m.materials[s.material]["slot"] if s.material < len(m.materials) else "mat%d" % s.material
            f.write("o %s_sec%d\nusemtl %s\n" % (m.name, si, mat))
            for t in range(s.num_tris):
                a, b, c = [L.indices[s.base_index + t * 3 + k] + 1 for k in range(3)]
                f.write("f %d/%d/%d %d/%d/%d %d/%d/%d\n" % (a, a, a, b, b, b, c, c, c))

def write_glb(m, lod, path, with_skin=True):
    L = m.lods[lod]; P, N, UV = lod_vertices(L); skin, vsec = lod_skin(L, m)
    bin_ = bytearray(); views = []; accs = []
    def add_view(data, target=None):
        while len(bin_) % 4: bin_.append(0)
        views.append(dict(buffer=0, byteOffset=len(bin_), byteLength=len(data), **({"target": target} if target else {})))
        bin_.extend(data); return len(views) - 1
    def add_acc(view, ctype, count, typ, mn=None, mx=None, norm=False):
        a = dict(bufferView=view, componentType=ctype, count=count, type=typ)
        if mn is not None: a["min"] = mn; a["max"] = mx
        if norm: a["normalized"] = True
        accs.append(a); return len(accs) - 1
    gp = [to_gl(p) for p in P]; gn = [to_gl_dir(n) for n in N]
    mn = [min(p[k] for p in gp) for k in range(3)]; mx = [max(p[k] for p in gp) for k in range(3)]
    a_pos = add_acc(add_view(struct.pack("<%df" % (len(gp) * 3), *[c for p in gp for c in p]), 34962), 5126, len(gp), "VEC3", mn, mx)
    a_nor = add_acc(add_view(struct.pack("<%df" % (len(gn) * 3), *[c for p in gn for c in p]), 34962), 5126, len(gn), "VEC3")
    attrs = {"POSITION": a_pos, "NORMAL": a_nor}
    if L.n_uv:
        uv = [(u[0][0], u[0][1]) for u in UV]
        attrs["TEXCOORD_0"] = add_acc(add_view(struct.pack("<%df" % (len(uv) * 2), *[c for p in uv for c in p]), 34962), 5126, len(uv), "VEC2")
    if L.colors is not None:
        attrs["COLOR_0"] = add_acc(add_view(bytes(L.colors), 34962), 5121, L.num_verts, "VEC4", norm=True)
    if with_skin:
        J = bytearray(); W = bytearray()
        for inf in skin:
            inf = sorted(inf, key=lambda x: -x[1])[:4]; tot = sum(w for _, w in inf) or 1
            ws = [int(round(w / tot * 255)) for _, w in inf]
            ws[0] += 255 - sum(ws)
            inf = inf + [(0, 0)] * (4 - len(inf)); ws = ws + [0] * (4 - len(ws))
            J += struct.pack("<4H", *[b for b, _ in inf]); W += struct.pack("<4B", *ws)
        attrs["JOINTS_0"] = add_acc(add_view(bytes(J), 34962), 5123, L.num_verts, "VEC4")
        attrs["WEIGHTS_0"] = add_acc(add_view(bytes(W), 34962), 5121, L.num_verts, "VEC4", norm=True)
    materials = []; prims = []
    for si, s in enumerate(L.sections):
        seg = L.indices[s.base_index:s.base_index + s.num_tris * 3]
        iv = add_view(struct.pack("<%dI" % len(seg), *seg), 34963)
        mi = s.material
        while len(materials) <= mi: materials.append(dict(name=(m.materials[len(materials)]["slot"] if len(materials) < len(m.materials) else "mat%d" % len(materials)), pbrMetallicRoughness=dict(metallicFactor=0.0, roughnessFactor=0.8)))
        prims.append(dict(attributes=attrs, indices=add_acc(iv, 5125, len(seg), "SCALAR"), material=mi, mode=4))
    nodes = []; joints = []
    if with_skin:
        # bone nodes
        G = []
        for i, (name, par) in enumerate(m.bones):
            q, t, s = m.pose[i]
            nodes.append(dict(name=name, translation=list(to_gl(t)), rotation=to_gl_quat(q), scale=[s[0], s[2], s[1]]))
            rm = quat_to_mat(q); loc = [[rm[0][0], rm[0][1], rm[0][2], t[0]], [rm[1][0], rm[1][1], rm[1][2], t[1]], [rm[2][0], rm[2][1], rm[2][2], t[2]], [0, 0, 0, 1]]
            G.append(loc if par < 0 else mat_mul(G[par], loc))
        for i, (name, par) in enumerate(m.bones):
            if par >= 0: nodes[par].setdefault("children", []).append(i)
        ibm = bytearray()
        for g in G:
            gg = [[g[0][0], g[0][1], g[0][2], g[0][3] * SC], [g[1][0], g[1][1], g[1][2], g[1][3] * SC], [g[2][0], g[2][1], g[2][2], g[2][3] * SC], [0, 0, 0, 1]]
            sw = [0, 2, 1]
            gl = [[gg[sw[i]][sw[j]] for j in range(3)] + [gg[sw[i]][3]] for i in range(3)] + [[0, 0, 0, 1]]
            inv = mat_inv_rigid(gl)
            ibm += struct.pack("<16f", *[inv[r_][c] for c in range(4) for r_ in range(4)])   # column-major
        a_ibm = add_acc(add_view(bytes(ibm)), 5126, len(G), "MAT4")
        roots = [i for i, b in enumerate(m.bones) if b[1] < 0]
        mesh_node = len(nodes); nodes.append(dict(name=m.name, mesh=0, skin=0))
        scene = roots + [mesh_node]
        skins = [dict(joints=list(range(len(m.bones))), inverseBindMatrices=a_ibm, skeleton=roots[0] if roots else 0)]
    else:
        nodes.append(dict(name=m.name, mesh=0)); scene = [0]; skins = None
    gltf = dict(asset=dict(version="2.0", generator="ue4mesh.py"), scene=0, scenes=[dict(nodes=scene)], nodes=nodes,
                meshes=[dict(name=m.name, primitives=prims)], materials=materials, accessors=accs, bufferViews=views, buffers=[dict(byteLength=len(bin_))])
    if skins: gltf["skins"] = skins
    js = json.dumps(gltf, separators=(",", ":")).encode()
    while len(js) % 4: js += b" "
    while len(bin_) % 4: bin_.append(0)
    with open(path, "wb") as f:
        f.write(struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(js) + 8 + len(bin_)))
        f.write(struct.pack("<I4s", len(js), b"JSON")); f.write(js)
        f.write(struct.pack("<I4s", len(bin_), b"BIN\x00")); f.write(bytes(bin_))

# ----------------------------------------------------------------- CLI
def describe(pk, m):
    L = []
    L.append("SkeletalMesh %s  bounds origin=%s extent=%s r=%.1f" % (m.name, [round(x, 1) for x in m.bounds[:3]], [round(x, 1) for x in m.bounds[3:6]], m.bounds[6]))
    L.append("props: " + json.dumps({k: (v if not isinstance(v, str) or len(v) < 60 else v[:60]) for k, v in m.props.items()}))
    L.append("materials: %s" % m.materials)
    L.append("bones (%d): %s" % (len(m.bones), ", ".join("%s<-%s" % (b[0], m.bones[b[1]][0] if b[1] >= 0 else "-") for b in m.bones[:40])) + (" ..." if len(m.bones) > 40 else ""))
    for i, l in enumerate(m.lods):
        L.append("LOD%d: sections=%d verts=%d tris=%d uv=%d(%s) skinStride=%d colors=%s boneMap=%s" % (
            i, len(l.sections), l.num_verts, len(l.indices) // 3, l.n_uv, "f32" if l.full_uv else "f16", l.skin_stride, l.colors is not None, [s.bonemap for s in l.sections][:3]))
    L.append("parse end=%d export end=%d  %s" % (m.end, m.export_end, "OK (exact)" if m.end == m.export_end else "diff=%d (tail data not parsed)" % (m.export_end - m.end)))
    return "\n".join(L)

def main():
    ap = argparse.ArgumentParser(description="UE4 SkeletalMesh -> GLB/OBJ. No arguments = AUTO mode (settings.json)")
    ap.add_argument("path", nargs="?", help="SkeletalMesh .uasset. Omit it for AUTO mode"); ap.add_argument("-o", "--out", default=None)
    ap.add_argument("--lod", type=int, default=None); ap.add_argument("--info", action="store_true")
    ap.add_argument("--obj", action="store_true"); ap.add_argument("--no-skin", action="store_true")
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
                    if not f.endswith(".uasset"): continue
                    try: pk = PK.Package(os.path.join(r, f))
                    except Exception: continue
                    if any(e.cls == "SkeletalMesh" for e in pk.exports): jobs.append(os.path.join(r, f))
        out = a.out or ue4cfg.out_dir(cfg, "skeletal_meshes")
    rc = 0
    for p in jobs:
        try:
            pk = PK.Package(os.path.splitext(p)[0] + ".uasset")
            exp = next((e for e in pk.exports if e.cls == "SkeletalMesh"), None)
            if not exp: print("no SkeletalMesh export in", p); rc = 1; continue
            m = parse_skeletal_mesh(pk, exp)
            if a.info or a.path: print(describe(pk, m))
            if a.info: continue
            os.makedirs(out, exist_ok=True); lod = min(lod_cfg, len(m.lods) - 1)
            fp = os.path.join(out, "%s_LOD%d.%s" % (m.name, lod, "obj" if a.obj else "glb"))
            (write_obj if a.obj else (lambda mm, ll, pp: write_glb(mm, ll, pp, not a.no_skin)))(m, lod, fp)
            print("[OK] %-34s bones=%3d LOD%d verts=%d -> %s" % (m.name, len(m.bones), lod, m.lods[lod].num_verts, fp))
        except Exception as ex: print("[FAIL]", p, ex); rc = 2
    return rc

if __name__ == "__main__":
    sys.exit(main())
