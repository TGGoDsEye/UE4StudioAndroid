#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ue4tex.py - UE4 (BGMI / PUBG Mobile style) Texture2D exporter + analyzer
Termux:  pkg install python python-pillow ; pip install texture2ddecoder

FILE LAYOUT (verified on ShadowTrackerExtra sample, UE4.18-style cooked, split uasset+uexp)
-------------------------------------------------------------------------------------------
Combined buffer = .uasset + .uexp   (all offsets inside the package are absolute in this buffer)

.uasset  (package summary)
  u32  tag 0x9E2A83C1 | i32 legacy(-7) | i32 ue3 | i32 ue4(=0 unversioned) | i32 licensee
  i32  customVersionCount (+20 bytes each) | i32 TotalHeaderSize | FString folder | u32 pkgFlags
  i32  NameCount,NameOffset | i32 GatherCount,Offset | i32 ExportCount,Offset
  i32  ImportCount,Offset | i32 DependsOffset | ... | i64 BulkDataStartOffset
  NameTable : [FString + u16 hash + u16 hash]  (names are sorted, so name-index != declaration order)
  Import    : 28 bytes  (ClassPkg FName, ClassName FName, Outer i32, ObjName FName)
  Export    : 104 bytes (Class,Super,Template,Outer i32, Name FName, Flags, i64 SerialSize, i64 SerialOffset ...)

.uexp  (Texture2D export body, UE4.18 layout)
  tagged properties : FName name, FName type, i32 size, i32 arrIdx, [type extra], u8 hasGuid, value
                      ... terminated by FName "None"
  i32 hasObjectGuid (+16)
  FStripDataFlags (2 bytes)   <- UTexture
  FStripDataFlags (2 bytes)   <- UTexture2D
  i32 bCooked
  repeat: FName PixelFormat (None = end) ; i32 SkipOffset (abs pos of next FName)
          i32 SizeX, i32 SizeY, i32 NumSlices, FString PixelFormat, i32 FirstMip, i32 NumMips
          per mip: i32 bCooked | BulkData{u32 flags,i32 count,i32 sizeOnDisk,i64 offset,[inline bytes]} | i32 W | i32 H
  FName None | u32 tag (footer)

Pixel formats seen: PF_ETC2_RGB / PF_ETC2_RGBA (+ ASTC / DXT / BC / PVRTC / raw supported)
"""
import os, sys, struct, json, math, argparse, time, zlib

# Package reader ab core/package.py me hai (same code). Yahan re-export hai taaki purana `T.Package` / `T.R` chalta rahe.

from core.package import PKG_TAG, R, Export, Package, read_props   # noqa: F401
from core import adapters as AD

# ---------------------------------------------------------------- pixel formats
# name -> (block w, block h, bytes/block, decoder kind)
FORMATS = {
    "PF_DXT1": (4, 4, 8, "bc1"), "PF_DXT3": (4, 4, 16, "bc2"), "PF_DXT5": (4, 4, 16, "bc3"),
    "PF_BC4": (4, 4, 8, "bc4"), "PF_BC5": (4, 4, 16, "bc5"), "PF_BC6H": (4, 4, 16, "bc6"), "PF_BC7": (4, 4, 16, "bc7"),
    "PF_ETC1": (4, 4, 8, "etc1"), "PF_ETC2_RGB": (4, 4, 8, "etc2"), "PF_ETC2_RGBA": (4, 4, 16, "etc2a8"),
    "PF_ETC2_R11": (4, 4, 8, "eacr"), "PF_ETC2_RG11": (4, 4, 16, "eacrg"),
    "PF_PVRTC2": (8, 4, 8, "pvr2"), "PF_PVRTC4": (4, 4, 8, "pvr4"),
    "PF_ATC_RGB": (4, 4, 8, "atc4"), "PF_ATC_RGBA_E": (4, 4, 16, "atc8"), "PF_ATC_RGBA_I": (4, 4, 16, "atc8"),
    "PF_B8G8R8A8": (1, 1, 4, "bgra"), "PF_R8G8B8A8": (1, 1, 4, "rgba"), "PF_A8R8G8B8": (1, 1, 4, "argb"),
    "PF_G8": (1, 1, 1, "g8"), "PF_A8": (1, 1, 1, "a8"), "PF_G16": (1, 1, 2, "g16"),
    "PF_FloatRGBA": (1, 1, 8, "rgba16f"), "PF_R16F": (1, 1, 2, "r16f"),
}
for _n in (4, 5, 6, 8, 10, 12):
    FORMATS["PF_ASTC_%dx%d" % (_n, _n)] = (_n, _n, 16, "astc")

def mip_bytes(fmt, w, h):
    bw, bh, bpb, kind = FORMATS[fmt]
    if kind in ("pvr2", "pvr4"):
        bw_, bh_ = (8, 4) if kind == "pvr2" else (4, 4)
        return max(2, -(-w // bw_)) * max(2, -(-h // bh_)) * 8
    return -(-w // bw) * -(-h // bh) * bpb

# ---------------------------------------------------------------- texture parse
class Mip:
    pass

class Tex:
    pass

def _try_layout(pk, r0, end, skip64, sizez):
    """parse the platform-data block starting at the first pixel-format FName."""
    r = R(pk.buf, r0)
    plats = []
    while r.o < end:
        pf_key = pk.fname(r)
        if pf_key == "None": return plats, r.o
        skip = r.i64() if skip64 else r.i32()
        sx, sy, slices = r.i32(), r.i32(), r.i32()
        fmt = r.fstr(); first = r.i32(); nm = r.i32()
        if not (0 < sx < 65536 and 0 < sy < 65536 and 0 < nm < 32 and fmt.startswith("PF_")):
            raise ValueError("implausible platform data")
        mips = []
        for _ in range(nm):
            m = Mip(); m.cooked = r.i32()
            m.flags = r.u32(); m.count = r.i32(); m.disk = r.i32(); m.off = r.i64()
            m.data = None; m.where = "inline"
            if m.flags & 0x20:                         # BULKDATA_Unused
                m.where = "unused"
            elif m.flags & 0x100:                      # separate .ubulk
                m.where = "ubulk"
            elif m.flags & 0x800:                      # optional payload .uptnl
                m.where = "uptnl"
            elif m.flags & 0x1:                        # payload at end of package
                m.where = "end"
            else:
                m.inline_off = r.o
                m.data = r.raw(m.disk)
            m.w, m.h = r.i32(), r.i32()
            if sizez: r.i32()
            if not (0 < m.w < 65536 and 0 < m.h < 65536): raise ValueError("implausible mip dims")
            mips.append(m)
        plats.append(dict(key=pf_key, skip=skip, sx=sx, sy=sy, slices=slices, fmt=fmt, first=first, mips=mips))
        if plats[-1]["skip"] and plats[-1]["skip"] != r.o and skip > 0 and skip < len(pk.buf):
            raise ValueError("skip offset mismatch")
    raise ValueError("no terminator")

def parse_texture(pk, exp):
    r = R(pk.buf, exp.offset); end = exp.offset + exp.size
    t = Tex(); t.name = exp.name
    t.props = read_props(pk, r, end)
    t.props_end = r.o
    if r.i32():                                        # object guid
        r.raw(16)
    t.strip = (r.u8(), r.u8(), r.u8(), r.u8())
    t.cooked = r.i32()
    if not t.cooked: raise ValueError("texture is not cooked (editor source data)")
    p0 = r.o
    last = None; errs = []
    for skip64, sizez in ((False, False), (True, False), (False, True), (True, True)):
        try:
            plats, endpos = _try_layout(pk, p0, len(pk.buf), skip64, sizez)
            t.layout = dict(skip64=skip64, sizez=sizez)
            t.plats = plats; t.body_end = endpos
            break
        except Exception as e:
            errs.append(str(e))
    else:
        raise ValueError("platform data layout not recognised: %s" % "; ".join(errs[:2]))
    # pick the first platform data block (cooked packages have exactly one)
    pd = t.plats[0]
    t.fmt = pd["fmt"]; t.sx = pd["sx"]; t.sy = pd["sy"]; t.slices = pd["slices"]
    t.first_mip = pd["first"]; t.mips = pd["mips"]
    # resolve external bulk data
    for m in t.mips:
        if m.data is not None: continue
        m.data = _external_bulk(pk, m)
    return t

def _external_bulk(pk, m):
    """Offsets of non-inline bulk data are stored relative to the summary's BulkDataStartOffset
    (verified on a real .ubulk texture: mip0 off=-1326, bulkStart=1326 -> ubulk pos 0)."""
    n = m.disk
    fix = pk.bulk_start or 0
    cands = [m.off] if (m.flags & 0x10000) else [m.off + fix, m.off]       # BULKDATA_NoOffsetFixUp = 0x10000
    if m.where == "unused": return None
    if m.where in ("ubulk", "uptnl"):
        path = pk.ubulk if m.where == "ubulk" else pk.uptnl
        if not os.path.exists(path): m.err = "missing %s (copy it next to the .uasset)" % os.path.basename(path); return None
        size = os.path.getsize(path)
        for c in cands:
            if 0 <= c and c + n <= size:
                with open(path, "rb") as f: f.seek(c); return f.read(n)
        m.err = "%s too small / bad offset (off=%d need=%d have=%d)" % (os.path.basename(path), m.off, n, size); return None
    if m.where == "end":
        for c in cands:
            if 0 <= c and c + n <= len(pk.buf): return pk.buf[c:c + n]
        m.err = "payload offset outside package"; return None
    return None

# ---------------------------------------------------------------- decode
def crn_tool():
    import shutil, subprocess
    from core import tools
    here = tools.ROOT; exe = tools.find("crn_dump") or os.path.join(here, "crn_dump")      # dev: root me compile ho jata hai
    if os.path.isfile(exe): return exe
    src = os.path.join(here, "crn", "crn_dump.cpp"); cxx = shutil.which("clang++") or shutil.which("g++") or shutil.which("c++")
    if not (cxx and os.path.exists(src)): raise ValueError("crunch decode ke liye compiler chahiye (Termux: pkg install clang)")
    r = subprocess.run([cxx, "-std=c++11", "-O2", "-w", "-I", os.path.join(here, "crn"), src, "-o", exe], capture_output=True, text=True)
    if r.returncode: raise ValueError("crn_dump compile fail: " + r.stderr[-200:])
    return exe

def unpack_crunch(data):
    """UE crunched mip (CRN, 75-byte header = standard + 1 extra byte after height) -> (raw ETC blocks of level 0, crn format id)"""
    import subprocess, tempfile
    d = bytes(data)
    if d[:2] != b"Hx": raise ValueError("crunch header (Hx) nahi mila")
    if struct.unpack(">H", d[2:4])[0] == 75: d = d[:16] + d[17:75] + b"\x00" + d[75:]
    with tempfile.TemporaryDirectory() as td:
        fi, fo = os.path.join(td, "i.crn"), os.path.join(td, "o.raw")
        with open(fi, "wb") as fh: fh.write(d)
        r = subprocess.run([crn_tool(), fi, fo], capture_output=True, text=True)
        if r.returncode: raise ValueError("crunch unpack fail (%d) %s" % (r.returncode, r.stderr.strip()[:80]))
        with open(fo, "rb") as fh: raw = fh.read()
        return raw, int(r.stdout.split()[0])

def decode_mip(fmt, data, w, h):
    """returns PIL RGBA image"""
    Image = AD.pillow_image()
    if fmt.endswith("_crunched"):
        raw, cf = unpack_crunch(data); kind = {10: "etc1", 11: "etc2", 12: "etc2a8"}.get(cf)
        if not kind: raise ValueError("crunch format %d supported nahi" % cf)
        need = -(-w // 4) * -(-h // 4) * (16 if kind == "etc2a8" else 8); raw = raw[:need].ljust(need, b"\0")
        D0 = AD.texture_decoder()
        return Image.frombuffer("RGBA", (w, h), {"etc1": D0.decode_etc1, "etc2": D0.decode_etc2, "etc2a8": D0.decode_etc2a8}[kind](raw, w, h), "raw", "BGRA", 0, 1)
    if fmt not in FORMATS: raise ValueError("unsupported pixel format " + fmt)
    kind = FORMATS[fmt][3]
    need = mip_bytes(fmt, w, h)
    if len(data) < need: data = data + b"\x00" * (need - len(data))
    elif len(data) > need: data = data[:need]
    D = None
    if kind not in ("bgra", "rgba", "argb", "g8", "a8", "g16", "rgba16f", "r16f"):
        D = AD.texture_decoder()
    def bgra(buf): return Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1)
    if kind == "bc1": return bgra(D.decode_bc1(data, w, h))
    if kind == "bc3": return bgra(D.decode_bc3(data, w, h))
    if kind == "bc2": return bgra(_dxt3(D, data, w, h))
    if kind == "bc4": return bgra(D.decode_bc4(data, w, h))
    if kind == "bc5": return bgra(D.decode_bc5(data, w, h))
    if kind == "bc6": return bgra(D.decode_bc6(data, w, h))
    if kind == "bc7": return bgra(D.decode_bc7(data, w, h))
    if kind == "etc1": return bgra(D.decode_etc1(data, w, h))
    if kind == "etc2": return bgra(D.decode_etc2(data, w, h))
    if kind == "etc2a8": return bgra(D.decode_etc2a8(data, w, h))
    if kind in ("eacr", "eacrg"):                       # 1 / 2 channel EAC: keep as grey (R) or R+G
        im = bgra(D.decode_eacr(data, w, h) if kind == "eacr" else D.decode_eacrg(data, w, h)); r, g = im.getchannel("R"), im.getchannel("G")
        return Image.merge("RGBA", (r, r, r, Image.new("L", (w, h), 255))) if kind == "eacr" else Image.merge("RGBA", (r, g, Image.new("L", (w, h), 0), Image.new("L", (w, h), 255)))
    if kind == "astc":
        bw, bh = FORMATS[fmt][0], FORMATS[fmt][1]
        return bgra(D.decode_astc(data, w, h, bw, bh))
    if kind == "pvr2": return bgra(D.decode_pvrtc(data, w, h, True))
    if kind == "pvr4": return bgra(D.decode_pvrtc(data, w, h, False))
    if kind == "atc4": return bgra(D.decode_atc_rgb4(data, w, h))
    if kind == "atc8": return bgra(D.decode_atc_rgba8(data, w, h))
    if kind == "bgra": return Image.frombuffer("RGBA", (w, h), data, "raw", "BGRA", 0, 1)
    if kind == "rgba": return Image.frombuffer("RGBA", (w, h), data, "raw", "RGBA", 0, 1)
    if kind == "argb": return Image.frombuffer("RGBA", (w, h), data, "raw", "ARGB", 0, 1)
    if kind == "g8": return Image.frombuffer("L", (w, h), data, "raw", "L", 0, 1).convert("RGBA")
    if kind == "a8":
        a = Image.frombuffer("L", (w, h), data, "raw", "L", 0, 1)
        im = Image.new("RGBA", (w, h), (255, 255, 255, 255)); im.putalpha(a); return im
    if kind == "g16":
        v = struct.unpack("<%dH" % (w * h), data); b = bytes(x >> 8 for x in v)
        return Image.frombuffer("L", (w, h), b, "raw", "L", 0, 1).convert("RGBA")
    if kind in ("rgba16f", "r16f"):
        ch = 4 if kind == "rgba16f" else 1
        v = struct.unpack("<%de" % (w * h * ch), data)
        c8 = lambda x: 0 if x != x else max(0, min(255, int(max(-1e6, min(1e6, x)) * 255 + .5)))
        px = bytearray()
        for i in range(0, len(v), ch):
            if ch == 4: px += bytes(c8(x) for x in v[i:i + 4])
            else:
                g = c8(v[i]); px += bytes((g, g, g, 255))
        return Image.frombuffer("RGBA", (w, h), bytes(px), "raw", "RGBA", 0, 1)
    raise ValueError("no decoder for " + kind)

def _dxt3(D, data, w, h):
    nb = (-(-w // 4)) * (-(-h // 4))
    col = bytearray()
    for i in range(nb): col += data[i * 16 + 8:i * 16 + 16]
    out = bytearray(D.decode_bc1(bytes(col), w, h))
    bx = -(-w // 4)
    for i in range(nb):
        bxi, byi = i % bx, i // bx
        a = data[i * 16:i * 16 + 8]
        for py in range(4):
            for px in range(4):
                x, y = bxi * 4 + px, byi * 4 + py
                if x >= w or y >= h: continue
                n = (a[py * 2 + px // 2] >> (4 * (px & 1))) & 15
                out[(y * w + x) * 4 + 3] = n * 17
    return bytes(out)

def fix_normal(im):
    """UE mobile normal maps keep XY in RG; rebuild Z into B (optional)."""
    px = im.load(); w, h = im.size
    for y in range(h):
        for x in range(w):
            r, g = px[x, y][0], px[x, y][1]
            nx, ny = r / 127.5 - 1, g / 127.5 - 1
            nz = math.sqrt(max(0.0, 1 - nx * nx - ny * ny))
            px[x, y] = (r, g, int((nz * .5 + .5) * 255 + .5), 255)
    return im

# ---------------------------------------------------------------- CLI helpers
def find_assets(path):
    if os.path.isfile(path):
        b = os.path.splitext(path)[0]
        return [b + (".uasset" if os.path.exists(b + ".uasset") else ".umap")], os.path.dirname(os.path.abspath(path))
    out = []
    for r, _, fs in os.walk(path):
        for f in sorted(fs):
            if f.lower().endswith((".uasset", ".umap")): out.append(os.path.join(r, f))
    return sorted(out), os.path.abspath(path)

def describe(pk, t=None):
    L = []
    L.append("package : %s" % pk.base)
    L.append("  magic ok | legacy=%d ue4ver=%d header=%d uasset=%dB uexp=%s names=%d(hash=%s) imports=%d exports=%d" % (
        pk.legacy, pk.ue4ver, pk.total_header, pk.uasset_size, pk.has_uexp, len(pk.names), pk.name_hash, len(pk.imports), len(pk.exports)))
    L.append("  pkgFlags=0x%08x bulkStart=%s exportEntry=%dB" % (pk.pkg_flags, pk.bulk_start, getattr(pk, "export_entry_size", 0)))
    for i, e in enumerate(pk.exports):
        L.append("  export[%d] %-12s %-40s off=%d size=%d" % (i, e.cls, e.name, e.offset, e.size))
    if t:
        L.append("  props   : %s" % json.dumps(t.props, ensure_ascii=False))
        L.append("  strip=%s cooked=%d layout=%s body_end=%d (export end=%d)" % (t.strip, t.cooked, t.layout, t.body_end, pk.exports[0].offset + pk.exports[0].size))
        L.append("  format  : %s  %dx%d  slices=%d  firstMip=%d  mips=%d" % (t.fmt, t.sx, t.sy, t.slices, t.first_mip, len(t.mips)))
        for i, m in enumerate(t.mips):
            ok = (m.data is not None and len(m.data) == mip_bytes(t.fmt, m.w, m.h)) if t.fmt in FORMATS else False
            L.append("   mip%d %dx%d flags=0x%x where=%s disk=%d expected=%s %s" % (
                i, m.w, m.h, m.flags, m.where, m.disk, mip_bytes(t.fmt, m.w, m.h) if t.fmt in FORMATS else "?", "OK" if ok else "CHECK"))
    return "\n".join(L)

def main():
    ap = argparse.ArgumentParser(description="UE4 Texture2D exporter (ETC2/ASTC/DXT/BC/PVRTC/raw). No arguments = AUTO mode (settings.json)")
    ap.add_argument("path", nargs="?", help=".uasset/.uexp file or a folder (recursive). Omit it for AUTO mode")
    ap.add_argument("-o", "--out", default="tex_out", help="output folder (default tex_out)")
    ap.add_argument("--mip", type=int, default=0, help="mip index to export (default 0 = largest)")
    ap.add_argument("--all-mips", action="store_true", help="export every mip as name_mipN.png")
    ap.add_argument("--info", action="store_true", help="only print deep analysis, no export")
    ap.add_argument("--scan", action="store_true", help="list asset classes only (find meshes/skeletons/materials)")
    ap.add_argument("--normal-z", action="store_true", help="rebuild Z channel for normal maps")
    ap.add_argument("--flat", action="store_true", help="no sub folders in output")
    ap.add_argument("--fmt", default="png", choices=["png", "tga", "webp", "bmp"], help="output image format")
    a = ap.parse_args()
    if a.path: return run(a)
    # ---- AUTO mode: folders, output and options come from settings.json
    import ue4cfg
    cfg = ue4cfg.load(); ue4cfg.ensure_deps(cfg)
    roots = ue4cfg.input_roots(cfg, ue4cfg.out_dir(cfg))
    if not roots: print("no folder with .uasset files found. Put the unpacked folder (or its zip) next to this script / in Downloads, or set input_roots in settings.json"); return 1
    rc = 0
    for rt in roots:
        print("== %s" % rt)
        a.path = rt; a.out = os.path.join(ue4cfg.out_dir(cfg, "textures"), os.path.basename(rt.rstrip("/\\")))
        a.mip = cfg["mip"]; a.all_mips = cfg["all_mips"]; a.fmt = cfg["image_format"]; rc |= run(a)
    return rc

def run(a):
    files, root = find_assets(a.path)
    if not files: print("no .uasset found"); return 1
    single = os.path.isfile(a.path)
    stats = dict(ok=0, fail=0, skip=0); classes = {}; report = []
    t0 = time.time()
    for f in files:
        rel = os.path.relpath(f, root) if not single else os.path.basename(f)
        try:
            pk = Package(f)
        except Exception as e:
            stats["fail"] += 1; print("[FAIL] %s : %s" % (rel, e)); report.append(dict(file=rel, error=str(e))); continue
        cls = pk.exports[0].cls if pk.exports else "?"
        main_exp = next((e for e in pk.exports if e.cls == "Texture2D"), None)
        for e in pk.exports: classes[e.cls] = classes.get(e.cls, 0) + 1
        if a.scan:
            top = [e for e in pk.exports if e.outer_idx == 0] or pk.exports
            print("%-28s %s" % (",".join(dict.fromkeys(e.cls for e in top)), rel)); continue
        if not main_exp:
            stats["skip"] += 1; continue
        try:
            t = parse_texture(pk, main_exp)
            if a.info: print(describe(pk, t)); print()
            if a.info: stats["ok"] += 1; continue
            idxs = range(len(t.mips)) if a.all_mips else [min(a.mip, len(t.mips) - 1)]
            outs = []
            for i in idxs:
                m = t.mips[i]
                if m.data is None: raise ValueError(getattr(m, "err", "no pixel data"))
                im = decode_mip(t.fmt, m.data, m.w, m.h)
                if a.normal_z: im = fix_normal(im)
                sub = os.path.splitext(rel)[0]
                if a.flat: sub = os.path.basename(sub)
                p = os.path.join(a.out, sub + ("_mip%d" % i if a.all_mips else "") + "." + a.fmt)
                os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
                im.save(p); outs.append(p)
            stats["ok"] += 1
            print("[OK] %-60s %-13s %4dx%-4d mips=%d" % ((rel if len(rel) <= 60 else "..." + rel[-57:]), t.fmt, t.mips[0].w, t.mips[0].h, len(t.mips)))
            report.append(dict(file=rel, name=t.name, format=t.fmt, size=[t.sx, t.sy], mips=[[m.w, m.h, m.where, m.disk] for m in t.mips], props=t.props, out=outs))
        except Exception as e:
            stats["fail"] += 1; print("[FAIL] %s : %s" % (rel, e)); report.append(dict(file=rel, error=str(e)))
    if a.scan or a.info:
        if a.scan: print("\nclass histogram:", json.dumps(classes, indent=1))
        return 0
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "_report.json"), "w") as fh: json.dump(report, fh, indent=1, ensure_ascii=False)
    print("\ndone in %.1fs  ok=%d fail=%d skipped(non-texture)=%d  -> %s" % (time.time() - t0, stats["ok"], stats["fail"], stats["skip"], os.path.abspath(a.out)))
    return 0 if not stats["fail"] else 2

if __name__ == "__main__":
    sys.exit(main())
