#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ue4props.py - generic UE4 tagged-property reader (cooked, FileVersionUE4 == 0 packages, UE4.2x layout seen in the samples).
dump_export(pk, exp) -> dict(props=..., native_start=offset, native_size=bytes left after the tagged properties, issues=[...])
Every tag is size-checked: the cursor is re-synced to tag_start+size and any mismatch is reported in `issues` (that is the byte accounting).
"""
import os, sys, json, struct

from core import package as PK

NATIVE = {  # structs serialised natively (no tags): name -> reader
    "Vector": lambda r: [round(r.f32(), 5) for _ in range(3)], "Vector2D": lambda r: [round(r.f32(), 5) for _ in range(2)],
    "Vector4": lambda r: [round(r.f32(), 5) for _ in range(4)], "Rotator": lambda r: [round(r.f32(), 5) for _ in range(3)],
    "Quat": lambda r: [round(r.f32(), 6) for _ in range(4)], "LinearColor": lambda r: [round(r.f32(), 5) for _ in range(4)],
    "Color": lambda r: list(r.raw(4)), "IntPoint": lambda r: [r.i32(), r.i32()], "Guid": lambda r: r.raw(16).hex(),
    "DateTime": lambda r: r.i64(), "Timespan": lambda r: r.i64(), "FrameNumber": lambda r: r.i32(),
    "Box": lambda r: dict(min=[round(r.f32(), 4) for _ in range(3)], max=[round(r.f32(), 4) for _ in range(3)], valid=r.u8()),
    "Box2D": lambda r: [round(r.f32(), 4) for _ in range(4)] + [r.u8()],
    "Transform": lambda r: dict(rot=[round(r.f32(), 6) for _ in range(4)], pos=[round(r.f32(), 4) for _ in range(3)], scale=[round(r.f32(), 4) for _ in range(3)]),
    "Matrix": lambda r: [round(r.f32(), 5) for _ in range(16)],
}

def ref(pk, i):
    if i < 0 and -i - 1 < len(pk.imports):
        im = pk.imports[-i - 1]; return "%s:%s" % (im[1], im[3])
    if i > 0 and i - 1 < len(pk.exports): return "export:%s" % pk.exports[i - 1].name
    return None

def ftext(pk, r):
    flags = r.u32(); h = struct.unpack("<b", r.raw(1))[0]
    if h == 0: return dict(ns=r.fstr(), key=r.fstr(), text=r.fstr())
    if h == -1:
        if r.i32(): return r.fstr()          # bHasCultureInvariantString
        return ""
    raise ValueError("FText history %d" % h)

def value(pk, r, typ, tag, size, issues, depth=0):
    if typ == "IntProperty": return r.i32()
    if typ == "UInt32Property": return r.u32()
    if typ == "Int64Property": return r.i64()
    if typ == "UInt64Property": return struct.unpack("<Q", r.raw(8))[0]
    if typ == "Int16Property": return struct.unpack("<h", r.raw(2))[0]
    if typ == "UInt16Property": return r.u16()
    if typ == "Int8Property": return struct.unpack("<b", r.raw(1))[0]
    if typ == "FloatProperty": return round(r.f32(), 6)
    if typ == "DoubleProperty": return r.f64()
    if typ == "BoolProperty": return bool(tag.get("bool"))
    if typ == "NameProperty": return pk.fname(r)
    if typ == "StrProperty": return r.fstr()
    if typ == "TextProperty": return ftext(pk, r)
    if typ in ("ObjectProperty", "ClassProperty", "InterfaceProperty", "WeakObjectProperty", "LazyObjectProperty"):
        v = r.i32(); return ref(pk, v) if typ != "LazyObjectProperty" else v
    if typ in ("SoftObjectProperty", "SoftClassProperty"): return dict(path=pk.fname(r), sub=r.fstr())
    if typ == "EnumProperty": return pk.fname(r)
    if typ == "ByteProperty": return pk.fname(r) if (tag.get("enum", "None") != "None" and size == 8) else r.u8()
    if typ == "DelegateProperty": return dict(obj=r.i32(), fn=pk.fname(r))
    if typ == "StructProperty": return struct_value(pk, r, tag["struct"], size, issues, depth)
    if typ == "ArrayProperty": return array_value(pk, r, tag, size, issues, depth)
    if typ == "SetProperty":
        r.i32(); n = r.i32(); it = tag["inner"]; return [elem(pk, r, it, tag, issues, depth) for _ in range(n)]
    if typ == "MapProperty":
        r.i32(); n = r.i32(); out = []
        for _ in range(n):
            k = elem(pk, r, tag["k"], tag, issues, depth, key=True); v = elem(pk, r, tag["v"], tag, issues, depth); out.append([k, v])
        return out
    raise ValueError("unknown property type " + typ)

def elem(pk, r, typ, tag, issues, depth, key=False):
    if typ == "StructProperty": return struct_value(pk, r, "?", 0, issues, depth, nested_only=True)   # map/set structs are always tagged bodies
    return value(pk, r, typ, {"enum": "None"}, 0, issues, depth)

def struct_value(pk, r, name, size, issues, depth, nested_only=False):
    if not nested_only and name in NATIVE: return NATIVE[name](r)
    if depth > 12: raise ValueError("struct depth")
    d, _ = read_tags(pk, r, r.o + (size if size else len(r.b)), issues, depth + 1)
    return d

def array_value(pk, r, tag, size, issues, depth):
    n = r.i32(); it = tag["inner"]
    if n < 0 or n > 5_000_000: raise ValueError("array count %d" % n)
    if it == "StructProperty":
        nm = pk.fname(r); t = pk.fname(r); sz = r.i32(); r.i32(); sname = pk.fname(r); r.raw(16)
        if r.u8(): r.raw(16)    # inner FPropertyTag: struct name + struct guid + has-property-guid byte
        out = []
        for _ in range(n):
            if sname in NATIVE: out.append(NATIVE[sname](r))
            else: d, _ = read_tags(pk, r, len(r.b), issues, depth + 1); out.append(d)
        return out
    if it == "ByteProperty": return list(r.raw(n)) if n <= 64 else dict(bytes=n, head=r.raw(n)[:32].hex())
    return [value(pk, r, it, {"enum": "None"}, 0, issues, depth) for _ in range(n)]

def read_tags(pk, r, limit, issues, depth=0):
    props = {}
    while r.o < limit:
        name = pk.fname(r)
        if name == "None": break
        typ = pk.fname(r); size = r.i32(); aidx = r.i32(); tag = {}
        if typ == "StructProperty": tag["struct"] = pk.fname(r); r.raw(16)
        elif typ == "BoolProperty": tag["bool"] = r.u8()
        elif typ in ("ByteProperty", "EnumProperty"): tag["enum"] = pk.fname(r)
        elif typ in ("ArrayProperty", "SetProperty"): tag["inner"] = pk.fname(r)
        elif typ == "MapProperty": tag["k"] = pk.fname(r); tag["v"] = pk.fname(r)
        if r.u8(): r.raw(16)
        start = r.o; key = name if aidx == 0 else "%s[%d]" % (name, aidx)
        try:
            v = value(pk, r, typ, tag, size, issues, depth)
            used = r.o - start
            if typ != "BoolProperty" and used != size:
                issues.append("%s(%s) consumed %d of %d" % (name, typ, used, size)); r.o = start + size
        except Exception as e:
            issues.append("%s(%s): %s" % (name, typ, e)); r.o = start + size; v = dict(_unparsed=typ, _size=size)
        props[key] = v
    return props, r.o

def dump_export(pk, e):
    issues = []; r = PK.R(pk.buf, e.offset); end = e.offset + e.size
    props, pos = read_tags(pk, r, end, issues)
    return dict(name=e.name, cls=e.cls, props=props, native_start=pos, native_size=end - pos, issues=issues)

def dump_package(path):
    pk = PK.Package(path)
    return dict(file=os.path.basename(path), imports=[list(i) for i in pk.imports], exports=[dump_export(pk, e) for e in pk.exports])

def main():
    print(json.dumps(dump_package(sys.argv[1]), indent=1, default=str)[:int(sys.argv[2]) if len(sys.argv) > 2 else 6000])


if __name__ == "__main__":
    main()
