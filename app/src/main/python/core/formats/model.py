#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ue4model.py - mesh (Static/Skeletal) + materials + textures -> one textured GLB   (needs ue4tex/ue4mesh/ue4static/ue4mat)

Usage:  python ue4model.py <mesh.uasset> --root <folder(s) with the other extracted assets> [--lod 0] [-o out]
Pipeline: parse mesh -> material slots -> MaterialInstance texture params -> locate Texture2D by package path
          (/Game/x/y -> <root>/Content/x/y.uasset, fallback: search by name) -> decode mip0 (ETC2/ASTC/..)
          -> embed as PNG in the GLB (BaseColor, Normal, RMA repacked into glTF occlusion/metallicRoughness)
Name matching of texture params (UE material graph is not evaluated, only parameter names are used):
   BaseColor|Albedo|Diffuse|*_D  -> baseColorTexture      Normal|NRM|*_N -> normalTexture      RMA|ORM -> repacked
"""
import os, sys, io, json, struct, argparse

from core import package as PK
from core.formats import read_bytes
from . import texture as T, mesh as M, static as S, material as MT
from core import adapters as AD

def build_index(roots):
    idx = {}
    for root in roots:
        for r, _, fs in os.walk(root):
            for f in fs:
                if f.endswith(".uasset"): idx.setdefault(f[:-7].lower(), os.path.join(r, f))
    return idx

def locate(pkg_path, name, roots, idx):
    if pkg_path and pkg_path.startswith("/Game/"):
        rel = pkg_path[len("/Game/"):] + ".uasset"
        for root in roots:
            for base in (os.path.join(root, "Content"), root, os.path.join(root, "ShadowTrackerExtra", "Content")):
                p = os.path.join(base, rel)
                if os.path.exists(p): return p
    return idx.get(name.lower())

def load_texture(path, normal=False):
    pk = PK.Package(path); e = next((x for x in pk.exports if x.cls == "Texture2D"), None)
    if not e: return None
    t = T.parse_texture(pk, e); m = t.mips[0]
    if m.data is None: raise ValueError(getattr(m, "err", "no pixel data"))
    return T.decode_mip(t.fmt, m.data, m.w, m.h), t

def classify(param):
    p = param.lower()
    if p in ("basecolor", "albedo", "diffuse", "base color", "basecolor_a") or p.startswith("basecolor") or p.startswith("albedo"): return "base"
    if "normal" in p or p in ("nrm", "n"): return "normal"
    if p in ("rma", "orm", "rmo", "mrao") or p.startswith("rma"): return "rma"
    return None

def png_bytes(im, mode="RGB"):
    b = io.BytesIO(); im.convert(mode).save(b, "PNG"); return b.getvalue()

def material_defs(pk, slots, roots, idx, log):
    """slots: list of (slot_name, import_ref_name, package_path). returns glTF material specs"""
    defs = []
    for slot, mname, mpkg in slots:
        spec = dict(name=slot or mname or "mat", images={}, info={})
        mp = locate(mpkg, mname, roots, idx) if mname else None
        if not mp: log("  material %s: file not found" % mname); defs.append(spec); continue
        mpk = PK.Package(mp); me = next((e for e in mpk.exports if e.cls in ("MaterialInstanceConstant", "Material")), None)
        if not me or me.cls != "MaterialInstanceConstant": defs.append(spec); continue
        mat = MT.parse_material(mpk, me); spec["info"] = {"material": mname, "textures": {k: (v or {}).get("name") for k, v in mat["textures"].items()}}
        for param, ref in mat["textures"].items():
            kind = classify(param or "")
            if not kind or not ref: continue
            tp = locate(ref.get("package"), ref["name"], roots, idx)
            if not tp: log("  texture %s (%s): file not found" % (ref["name"], param)); continue
            try:
                im, t = load_texture(tp)
                spec["images"][kind] = im; log("  %-10s %-28s %s %dx%d" % (kind, ref["name"], t.fmt, im.size[0], im.size[1]))
            except Exception as ex: log("  texture %s failed: %s" % (ref["name"], ex))
        for k, v in mat["scalars"].items(): pass
        defs.append(spec)
    return defs

def inject_materials(glb_path, defs, fix_normal_z=True):
    d = read_bytes(glb_path)
    jl = struct.unpack_from("<I", d, 12)[0]; g = json.loads(d[20:20 + jl]); bl = struct.unpack_from("<I", d, 20 + jl)[0]
    bin_ = bytearray(d[28 + jl:28 + jl + bl])
    g.setdefault("images", []); g.setdefault("textures", []); g["samplers"] = [dict(magFilter=9729, minFilter=9987, wrapS=10497, wrapT=10497)]
    def add_image(png):
        while len(bin_) % 4: bin_.append(0)
        g["bufferViews"].append(dict(buffer=0, byteOffset=len(bin_), byteLength=len(png))); bin_.extend(png)
        g["images"].append(dict(bufferView=len(g["bufferViews"]) - 1, mimeType="image/png"))
        g["textures"].append(dict(source=len(g["images"]) - 1, sampler=0)); return len(g["textures"]) - 1
    for i, spec in enumerate(defs):
        if i >= len(g["materials"]): break
        mat = g["materials"][i]; mat["name"] = spec["name"]; pbr = mat.setdefault("pbrMetallicRoughness", {})
        im = spec["images"]
        if "base" in im: pbr["baseColorTexture"] = dict(index=add_image(png_bytes(im["base"], "RGB"))); pbr["metallicFactor"] = 0.0
        if "normal" in im:
            n = im["normal"].convert("RGBA")
            if fix_normal_z: n = T.fix_normal(n)
            mat["normalTexture"] = dict(index=add_image(png_bytes(n, "RGB")))
        if "rma" in im:
            r, gch, b, a = im["rma"].convert("RGBA").split()           # R=Roughness G=Metallic B=AO (assumed UE convention)
            orm = AD.pillow_image().merge("RGB", (b, r, gch))                      # glTF: R=AO G=Roughness B=Metallic
            idx = add_image(png_bytes(orm, "RGB"))
            pbr["metallicRoughnessTexture"] = dict(index=idx); pbr["metallicFactor"] = 1.0; pbr["roughnessFactor"] = 1.0
            mat["occlusionTexture"] = dict(index=idx)
        mat["extras"] = spec["info"]
    g["buffers"][0]["byteLength"] = len(bin_)
    js = json.dumps(g, separators=(",", ":")).encode()
    while len(js) % 4: js += b" "
    while len(bin_) % 4: bin_.append(0)
    with open(glb_path, "wb") as f:
        f.write(struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(js) + 8 + len(bin_)))
        f.write(struct.pack("<I4s", len(js), b"JSON")); f.write(js)
        f.write(struct.pack("<I4s", len(bin_), b"BIN\x00")); f.write(bytes(bin_))

def skeletal_slots(mesh_pk, m):
    """[(slot name, material name, material package path)] for a parsed SkeletalMesh"""
    def imp(ref):
        im = mesh_pk.imports[-ref - 1]; outer = mesh_pk.imports[-im[2] - 1][3] if im[2] < 0 and -im[2] - 1 < len(mesh_pk.imports) else None
        return im[3], outer
    slots = []
    for mt in m.materials:
        r = [i for i, im in enumerate(mesh_pk.imports) if im[3] == mt["ref"]]
        nm, pkg = imp(-(r[0] + 1)) if r else (mt["ref"], None); slots.append((mt["slot"], nm, pkg))
    return slots

def convert(mesh_path, roots, idx, outdir, lod=0, skin=True, fix_normal=True, log=print):
    """one mesh (Static or Skeletal) -> textured GLB. returns (path, info) or (None, reason)"""
    mesh_pk = PK.Package(os.path.splitext(mesh_path)[0] + (".uasset" if os.path.exists(os.path.splitext(mesh_path)[0] + ".uasset") else ".umap"))
    os.makedirs(outdir, exist_ok=True)
    sk = next((e for e in mesh_pk.exports if e.cls == "SkeletalMesh"), None)
    st = next((e for e in mesh_pk.exports if e.cls == "StaticMesh"), None)
    def imp(ref):
        if ref < 0 and -ref - 1 < len(mesh_pk.imports):
            im = mesh_pk.imports[-ref - 1]
            outer = mesh_pk.imports[-im[2] - 1][3] if im[2] < 0 and -im[2] - 1 < len(mesh_pk.imports) else None
            return im[3], outer
        return None, None
    if sk:
        m = M.parse_skeletal_mesh(mesh_pk, sk); lod = min(lod, len(m.lods) - 1)
        out = os.path.join(outdir, "%s_LOD%d_textured.glb" % (m.name, lod)); M.write_glb(m, lod, out, skin)
        slots = skeletal_slots(mesh_pk, m); kind = "SkeletalMesh"
    elif st:
        m = S.parse_static_mesh(mesh_pk, st); lod = min(lod, len(m.lods) - 1)
        out = os.path.join(outdir, "%s_LOD%d_textured.glb" % (m.name, lod))
        mats = [(im[3], imp(-(i + 1))[1]) for i, im in enumerate(mesh_pk.imports) if im[1] in ("MaterialInstanceConstant", "Material")]
        S.write_glb(m, lod, out, [n for n, _ in mats]); slots = [(n, n, p) for n, p in mats]; kind = "StaticMesh"
    else: return None, "no mesh export"
    log("%s %s  LOD%d  material slots: %s" % (kind, m.name, lod, [s[1] for s in slots]))
    defs = material_defs(mesh_pk, slots, roots, idx, log)
    inject_materials(out, defs, fix_normal)
    return out, dict(kind=kind, name=m.name, lod=lod, slots=[s[1] for s in slots], textured=[d["name"] for d in defs if d["images"]])

def find_meshes(roots):
    """[(path, export class, name)] of every Static/SkeletalMesh in the folders"""
    out = []
    for rt in roots:
        for r, _, fs in os.walk(rt):
            for f in sorted(fs):
                if not f.endswith((".uasset", ".umap")): continue
                p = os.path.join(r, f)
                try: pk = PK.Package(p)
                except Exception: continue
                for e in pk.exports:
                    if e.cls in ("SkeletalMesh", "StaticMesh") and e.outer_idx == 0: out.append((p, e.cls, e.name))
    return out

def main():
    ap = argparse.ArgumentParser(description="mesh + material + textures -> textured GLB. No arguments = AUTO mode (settings.json)")
    ap.add_argument("mesh", nargs="?", help="mesh .uasset. Omit it for AUTO mode (every mesh in the detected folders)")
    ap.add_argument("--root", nargs="+", default=None, help="folders with materials/textures"); ap.add_argument("--lod", type=int, default=None)
    ap.add_argument("-o", "--out", default=None); ap.add_argument("--no-skin", action="store_true")
    a = ap.parse_args()
    import ue4cfg
    cfg = ue4cfg.load(); ue4cfg.ensure_deps(cfg)
    lod = cfg["lod"] if a.lod is None else a.lod
    if a.mesh:
        roots = [os.path.dirname(os.path.abspath(a.mesh))] + (a.root or ["."]); idx = build_index(a.root or ["."])
        out, info = convert(a.mesh, roots, idx, a.out or "model_out", lod, not a.no_skin, cfg["fix_normal_z"])
        print("written", out) if out else print(info); return 0 if out else 1
    roots = ue4cfg.input_roots(cfg, ue4cfg.out_dir(cfg))
    if not roots: print("no folder with .uasset files found (see settings.json -> input_roots)"); return 1
    idx = build_index(roots); outd = a.out or ue4cfg.out_dir(cfg, "models"); ok = fail = 0
    for p, cls, name in find_meshes(roots):
        try:
            out, info = convert(p, roots, idx, outd, lod, not a.no_skin, cfg["fix_normal_z"], lambda s: None)
            ok += 1; print("[OK] %-34s %-12s textured slots: %s" % (name, cls, info["textured"] or "none (materials/textures not in folders)"))
        except Exception as ex: fail += 1; print("[FAIL] %s: %s" % (name, ex))
    print("done ok=%d fail=%d -> %s" % (ok, fail, outd)); return 0 if not fail else 2

if __name__ == "__main__":
    sys.exit(main())
