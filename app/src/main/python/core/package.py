# -*- coding: utf-8 -*-
"""
core/package.py - UE4 cooked-package reader (stable core, UI/modules kabhi isko tod ne wali cheez import nahi karte).

  R           : little-endian binary reader (u8/u16/i32/u32/i64/f32/f64/raw/fstr)
  Export      : plain record for one export-table entry
  Package     : .uasset/.umap header + .uexp reader (names, imports, exports, fname())
  read_props  : tagged-property reader

Pehle ye ue4tex.py ke andar tha. Ab sab modules yahin se lete hain:  from core import package as PK
(ue4tex.py abhi bhi inhe re-export karta hai, taaki purana code na tute.)
"""
import os, struct

PKG_TAG = 0x9E2A83C1

# ---------------------------------------------------------------- reader
class R:
    __slots__ = ("b", "o")
    def __init__(s, b, o=0): s.b = b; s.o = o
    def _u(s, f, n):
        if s.o + n > len(s.b): raise EOFError("read past end @%d" % s.o)
        v = struct.unpack_from(f, s.b, s.o)[0]; s.o += n; return v
    def u8(s):  return s._u("<B", 1)
    def u16(s): return s._u("<H", 2)
    def i32(s): return s._u("<i", 4)
    def u32(s): return s._u("<I", 4)
    def i64(s): return s._u("<q", 8)
    def f32(s): return s._u("<f", 4)
    def f64(s): return s._u("<d", 8)
    def raw(s, n):
        if n < 0 or s.o + n > len(s.b): raise EOFError("raw past end @%d n=%d" % (s.o, n))
        v = s.b[s.o:s.o + n]; s.o += n; return v
    def fstr(s):
        n = s.i32()
        if n == 0: return ""
        if abs(n) > 4096: raise ValueError("bad FString len %d" % n)
        if n > 0: return s.raw(n)[:-1].decode("utf-8", "replace")
        return s.raw(-n * 2)[:-2].decode("utf-16le", "replace")

# ---------------------------------------------------------------- package
class Export:
    pass

class Package:
    def __init__(self, path):
        base, ext = os.path.splitext(path)
        self.base = base
        hdr = base + ".uasset" if os.path.exists(base + ".uasset") else base + ".umap"      # maps use .umap
        with open(hdr, "rb") as _fh:
            ua = _fh.read()
        ue = b""
        if os.path.exists(base + ".uexp"):
            with open(base + ".uexp", "rb") as _fh:
                ue = _fh.read()
        self._load(ua, ue)

    def _load(self, ua, ue):
        self.uasset_size = len(ua)
        self.has_uexp = bool(ue)
        self.buf = ua + ue
        self.ubulk = self.base + ".ubulk"
        self.uptnl = self.base + ".uptnl"
        self._summary()
        self._names(); self._imports(); self._exports()

    @classmethod
    def from_bytes(cls, uasset, uexp=b"", base=""):
        """File ke bina, memory se. Sirf .uasset (header) do to names/imports/exports milte hain (properties nahi)."""
        self = cls.__new__(cls)
        self.base = base
        self._load(bytes(uasset), bytes(uexp))
        return self

    def _summary(self):
        r = R(self.buf)
        if r.u32() != PKG_TAG: raise ValueError("not a UE4 package (bad magic)")
        self.legacy = r.i32()
        if self.legacy != -4: r.i32()                 # legacy ue3 version
        self.ue4ver = r.i32()
        self.licensee = r.i32() if self.legacy <= -8 or True else 0
        cvc = r.i32()
        if cvc < 0 or cvc > 512: raise ValueError("bad custom version count")
        r.raw(cvc * 20)
        self.total_header = r.i32()
        self.folder = r.fstr()
        self.pkg_flags = r.u32()
        self.name_count, self.name_off = r.i32(), r.i32()
        self.gather_count, self.gather_off = r.i32(), r.i32()
        self.export_count, self.export_off = r.i32(), r.i32()
        self.import_count, self.import_off = r.i32(), r.i32()
        self.depends_off = r.i32()
        self.bulk_start = None
        # optional tail: bulkDataStartOffset (4.18 layout). Only trusted if sane.
        try:
            r.raw(16)                                  # strAssetRef c/o, searchable, thumbnail
            r.raw(16)                                  # package guid
            gen = r.i32(); r.raw(gen * 8)              # generations
            r.raw(14); r.raw(14)                       # saved-by / compatible engine version (no branch)
            r.raw(8)                                   # compression flags + chunk count
            r.raw(4)                                   # package source
            r.raw(4)                                   # additional packages count
            r.raw(4)                                   # asset registry offset
            bs = r.i64()
            if 0 < bs <= len(self.buf): self.bulk_start = bs
        except Exception:
            pass

    def _names(self):
        for hashed in (True, False):
            try:
                r = R(self.buf, self.name_off); out = []
                for _ in range(self.name_count):
                    out.append(r.fstr())
                    if hashed: r.raw(4)
                if r.o <= self.import_off or self.import_off == 0:
                    self.names = out; self.name_hash = hashed; return
            except Exception:
                continue
        raise ValueError("cannot parse name table")

    def fname(self, r):
        i, n = r.i32(), r.i32()
        s = self.names[i] if 0 <= i < len(self.names) else "<bad:%d>" % i
        return s if n == 0 else "%s_%d" % (s, n - 1)

    def _imports(self):
        r = R(self.buf, self.import_off); self.imports = []
        for _ in range(self.import_count):
            cp = self.fname(r); cn = self.fname(r); outer = r.i32(); on = self.fname(r)
            self.imports.append((cp, cn, outer, on))

    def _exports(self):
        self.exports = []
        if self.export_count <= 0: return
        esz = (self.depends_off - self.export_off) // self.export_count if self.depends_off > self.export_off else 104
        if esz < 68: esz = 104
        self.export_entry_size = esz
        for i in range(self.export_count):
            r = R(self.buf, self.export_off + i * esz)
            e = Export()
            e.cls_idx, e.super_idx, e.tmpl_idx, e.outer_idx = r.i32(), r.i32(), r.i32(), r.i32()
            e.name = self.fname(r); e.flags = r.u32()
            e.size = r.i64(); e.offset = r.i64()
            e.cls = self.class_name(e.cls_idx)
            self.exports.append(e)

    def class_name(self, idx):
        if idx < 0 and -idx - 1 < len(self.imports): return self.imports[-idx - 1][3]
        if idx > 0 and idx - 1 < len(self.exports): return self.exports[idx - 1].name
        return "Class"

# ---------------------------------------------------------------- properties
def read_props(pk, r, limit):
    props = {}
    while r.o < limit:
        name = pk.fname(r)
        if name == "None": break
        typ = pk.fname(r); size = r.i32(); aidx = r.i32()
        extra = {}
        if typ == "StructProperty": extra["struct"] = pk.fname(r); r.raw(16)
        elif typ == "BoolProperty": extra["bool"] = r.u8()
        elif typ in ("ByteProperty", "EnumProperty"): extra["enum"] = pk.fname(r)
        elif typ in ("ArrayProperty", "SetProperty"): extra["inner"] = pk.fname(r)
        elif typ == "MapProperty": extra["k"] = pk.fname(r); extra["v"] = pk.fname(r)
        if r.u8(): r.raw(16)                          # property guid
        start = r.o
        val = None
        try:
            if typ == "BoolProperty": val = bool(extra["bool"]); size = 0
            elif typ == "IntProperty": val = r.i32()
            elif typ == "UInt32Property": val = r.u32()
            elif typ == "Int64Property": val = r.i64()
            elif typ == "FloatProperty": val = round(r.f32(), 6)
            elif typ == "DoubleProperty": val = r.f64()
            elif typ == "NameProperty": val = pk.fname(r)
            elif typ == "StrProperty": val = r.fstr()
            elif typ == "ObjectProperty": val = r.i32()
            elif typ == "ByteProperty":
                val = pk.fname(r) if (extra.get("enum", "None") != "None" and size == 8) else r.u8()
            elif typ == "EnumProperty": val = pk.fname(r)
            elif typ == "StructProperty":
                s = extra["struct"]
                if s == "IntPoint": val = [r.i32(), r.i32()]
                elif s == "Guid": val = r.raw(16).hex()
                elif s in ("Vector", "LinearColor") and size >= 12: val = [round(r.f32(), 5) for _ in range(size // 4)]
                else: val = "<struct %s %dB>" % (s, size)
            else: val = "<%s %dB>" % (typ, size)
        except Exception:
            val = "<unparsed>"
        r.o = start + size
        key = name if aidx == 0 else "%s[%d]" % (name, aidx)
        props[key] = val
    return props
