#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ue4mat.py - UE4 MaterialInstanceConstant reader (needs ue4tex.py next to it)

MIC export = tagged properties:
  Parent (object ref -> material), PhysMaterial,
  TextureParameterValues : array of struct { ParameterInfo{Name,Association,Index}, ParameterValue(object ref -> Texture2D import), ExpressionGUID }
  ScalarParameterValues  : array of struct { ParameterInfo, ParameterValue float, ExpressionGUID }
  VectorParameterValues  : array of struct { ParameterInfo, ParameterValue LinearColor, ExpressionGUID }
Object refs: negative = import table (name of the Texture2D, its package path = the .uasset to load), positive = export.
A deep tagged-property reader is used: arrays of structs and nested custom structs are parsed recursively.
"""
import os, sys, struct, json, argparse

from core import package as PK
R = PK.R

NATIVE_STRUCTS = {"Guid": 16, "LinearColor": 16, "Color": 4, "Vector": 12, "Vector2D": 8, "IntPoint": 8, "Rotator": 12, "Quat": 16}

def ref_name(pk, idx):
    if idx < 0 and -idx - 1 < len(pk.imports):
        im = pk.imports[-idx - 1]
        outer = pk.imports[-im[2] - 1][3] if im[2] < 0 and -im[2] - 1 < len(pk.imports) else ""
        return dict(name=im[3], cls=im[1], package=outer)
    if idx > 0 and idx - 1 < len(pk.exports): return dict(name=pk.exports[idx - 1].name, cls=pk.exports[idx - 1].cls, package="(this file)")
    return None

def read_value(pk, r, typ, extra, size, depth):
    if typ == "IntProperty": return r.i32()
    if typ == "UInt32Property": return r.u32()
    if typ == "Int64Property": return r.i64()
    if typ == "FloatProperty": return round(r.f32(), 6)
    if typ == "NameProperty": return pk.fname(r)
    if typ == "StrProperty": return r.fstr()
    if typ == "ObjectProperty": return ref_name(pk, r.i32())
    if typ == "ByteProperty": return pk.fname(r) if (extra.get("enum", "None") != "None" and size == 8) else r.u8()
    if typ == "StructProperty": return read_struct(pk, r, extra["struct"], size, depth)
    if typ == "ArrayProperty": return read_array(pk, r, extra["inner"], size, depth)
    return "<%s %dB>" % (typ, size)

def read_struct(pk, r, sname, size, depth):
    start = r.o
    if sname == "LinearColor": return [round(r.f32(), 5) for _ in range(4)]
    if sname == "Guid": return r.raw(16).hex()
    if sname == "Color": return list(r.raw(4))
    if sname in ("Vector", "Rotator"): return [round(r.f32(), 5) for _ in range(3)]
    if sname == "IntPoint": return [r.i32(), r.i32()]
    try:
        v = read_tagged(pk, r, start + size, depth + 1)
        if r.o <= start + size + 0: return v
    except Exception:
        pass
    r.o = start; return "<struct %s %dB>" % (sname, size)

def read_array(pk, r, inner, size, depth):
    start = r.o; n = r.i32(); out = []
    if inner == "StructProperty":
        if n == 0: return out
        pk.fname(r); pk.fname(r); ssz = r.i32(); r.i32(); sname = pk.fname(r); r.raw(16); r.u8()
        for _ in range(n):
            if sname in NATIVE_STRUCTS: out.append(read_struct(pk, r, sname, NATIVE_STRUCTS[sname], depth))
            else: out.append(read_tagged(pk, r, start + size, depth + 1))
        return out
    for _ in range(n):
        out.append(read_value(pk, r, inner, {}, 0, depth))
    return out

def read_tagged(pk, r, limit, depth=0):
    props = {}
    while r.o < limit:
        name = pk.fname(r)
        if name == "None": break
        typ = pk.fname(r); size = r.i32(); aidx = r.i32(); extra = {}
        if typ == "StructProperty": extra["struct"] = pk.fname(r); r.raw(16)
        elif typ == "BoolProperty": extra["bool"] = r.u8()
        elif typ in ("ByteProperty", "EnumProperty"): extra["enum"] = pk.fname(r)
        elif typ in ("ArrayProperty", "SetProperty"): extra["inner"] = pk.fname(r)
        elif typ == "MapProperty": extra["k"] = pk.fname(r); extra["v"] = pk.fname(r)
        if r.u8(): r.raw(16)
        start = r.o
        if typ == "BoolProperty": props[name] = bool(extra["bool"]); continue
        try: v = read_value(pk, r, typ, extra, size, depth)
        except Exception as e: v = "<unparsed %s>" % typ
        r.o = start + size
        props[name if aidx == 0 else "%s[%d]" % (name, aidx)] = v
    return props

def parse_material(pk, exp):
    r = R(pk.buf, exp.offset)
    props = read_tagged(pk, r, exp.offset + exp.size)
    def pname(e): return (e.get("ParameterInfo") or {}).get("Name") or e.get("ParameterName")
    tex = {pname(e): e["ParameterValue"] for e in props.get("TextureParameterValues", []) if isinstance(e, dict)}
    sca = {pname(e): e["ParameterValue"] for e in props.get("ScalarParameterValues", []) if isinstance(e, dict)}
    vec = {pname(e): e["ParameterValue"] for e in props.get("VectorParameterValues", []) if isinstance(e, dict)}
    parent = ref_name(pk, props["Parent"]) if isinstance(props.get("Parent"), int) else None
    return dict(name=exp.name, parent=parent, textures=tex, scalars=sca, vectors=vec, raw_props=[k for k in props])

def main():
    ap = argparse.ArgumentParser(description="MaterialInstanceConstant -> texture/param mapping. No arguments = AUTO mode (settings.json)")
    ap.add_argument("path", nargs="?", help="material .uasset or folder. Omit it for AUTO mode"); ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    import ue4cfg
    cfg = ue4cfg.load(); roots = [a.path] if a.path else ue4cfg.input_roots(cfg, ue4cfg.out_dir(cfg))
    if not roots: print("no folder with .uasset files found (see settings.json -> input_roots)"); return 1
    files = []
    for rt in roots:
        if os.path.isdir(rt):
            for rr, _, fs in os.walk(rt): files += [os.path.join(rr, f) for f in sorted(fs) if f.endswith(".uasset")]
        else: files.append(rt)
    out = []
    for f in files:
        try: pk = PK.Package(f)
        except Exception: continue
        for e in pk.exports:
            if e.cls == "MaterialInstanceConstant":
                m = parse_material(pk, e); m["file"] = f; out.append(m)
                if not a.json:
                    print("%s  parent=%s" % (m["name"], (m["parent"] or {}).get("name")))
                    for k, v in m["textures"].items(): print("   tex  %-28s -> %s" % (k, (v or {}).get("name")))
                    if m["scalars"]: print("   scalars:", {k: v for k, v in list(m["scalars"].items())[:8]})
    if a.json or not a.path:
        d = ue4cfg.out_dir(cfg, "materials") if not a.path else "."; os.makedirs(d, exist_ok=True)
        fp = os.path.join(d, "materials.json")
        with open(fp, "w") as fh: json.dump(out, fh, indent=1, default=str)
        if not a.json: print("materials.json ->", fp)
        else: print(json.dumps(out, indent=1, default=str))
    return 0

if __name__ == "__main__":
    sys.exit(main())
