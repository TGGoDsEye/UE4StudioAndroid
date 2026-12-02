# -*- coding: utf-8 -*-
"""modules/texture - Texture2D info, PNG preview, export (quality = mip level)."""
import hashlib
import os
import re

from core.formats import texture as T

from core import adapters
from core import package as PK
from core.base import Module, action
from core.quality import pick_mip
from core.types import ApiError

_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _is_normal(t, name):
    return "normal" in str(t.props.get("CompressionSettings", "")).lower() or name.lower().endswith(("_n", "_normal", "_nrm", "_nm"))


def _load(ctx, asset):
    loc = ctx.local_package(asset)
    pk = PK.Package(loc["uasset"])
    ex = next((e for e in pk.exports if e.cls == "Texture2D"), None)
    if ex is None:
        raise ApiError("unsupported", "is package me Texture2D nahi hai", classes=sorted({e.cls for e in pk.exports}))
    return loc, ex, T.parse_texture(pk, ex)


def _mips(t):
    return [(m.w, m.h, m.data is not None) for m in t.mips]


def _choose(ctx, t, mip, thumb, quality):
    avail = [i for i, m in enumerate(t.mips) if m.data is not None]
    if not avail:
        raise ApiError("failed", "pixel data nahi mila (bulk file missing?)")
    if thumb:
        return max([j for j in avail if t.mips[j].w >= thumb] or [avail[-1]])
    if mip is not None:
        if mip not in avail:
            raise ApiError("bad_input", "mip %d me data nahi hai (available: %s)" % (mip, avail))
        return mip
    return pick_mip(_mips(t), quality or ctx.settings.get("texture_quality"))


def _render(t, name, i, thumb, normal):
    m = t.mips[i]
    im = T.decode_mip(t.fmt, m.data, m.w, m.h)
    nz = _is_normal(t, name) if normal == "auto" else normal == "yes"
    if nz:
        im = T.fix_normal(im.convert("RGBA"))
    if thumb:
        im.thumbnail((thumb, thumb))
    return im


_PARAMS = {"asset": {"type": "str", "required": True},
           "quality": {"type": "choice", "choices": ["highest", "medium", "low"]},
           "mip": {"type": "int", "min": 0, "max": 20},
           "normal": {"type": "choice", "choices": ["auto", "yes", "no"], "default": "auto"}}


class TextureModule(Module):
    name = "texture"
    version = "1.0"
    description = "texture info, preview, export"

    @action("info", params={"asset": _PARAMS["asset"]}, doc="format, size, mips (data hai ya nahi), quality ke hisaab se mip")
    def info(self, ctx, asset):
        loc, ex, t = _load(ctx, asset)
        mips = _mips(t)
        return {"asset": loc["pkg"], "name": ex.name, "pak": loc["pak"], "format": t.fmt, "w": t.sx, "h": t.sy,
                "auto_normal": _is_normal(t, ex.name), "mips": [list(m) for m in mips],
                "mip_for": {q: pick_mip(mips, q) for q in ("highest", "medium", "low")},
                "props": {k: v for k, v in t.props.items() if not isinstance(v, (list, dict))}}

    @action("png", params=dict(_PARAMS, thumb={"type": "int", "default": 0, "min": 0, "max": 4096}),
            doc="PNG preview (binary file result). quality na do to settings ki texture_quality")
    def png(self, ctx, asset, quality=None, mip=None, normal="auto", thumb=0):
        loc, ex, t = _load(ctx, asset)
        i = _choose(ctx, t, mip, thumb, quality)
        st = os.stat(loc["uasset"])
        key = hashlib.sha1(("%s|%d|%d|%d|%d|%s" % (loc["pkg"], st.st_mtime_ns, st.st_size, i, thumb, normal)).encode()).hexdigest()[:20]
        fp = os.path.join(ctx.paths.cache, "png", key + ".png")
        if not os.path.exists(fp):
            os.makedirs(os.path.dirname(fp), exist_ok=True)
            _render(t, ex.name, i, thumb, normal).save(fp + ".part", format="PNG")
            os.replace(fp + ".part", fp)
        return {"file": fp, "content_type": "image/png", "mip": i, "w": t.mips[i].w, "h": t.mips[i].h}

    @action("export", params=_PARAMS, doc="OUTPUT folder me PNG save (quality = mip level)")
    def export(self, ctx, asset, quality=None, mip=None, normal="auto"):
        loc, ex, t = _load(ctx, asset)
        i = _choose(ctx, t, mip, 0, quality)
        m = t.mips[i]
        out_dir = os.path.join(ctx.paths.output, "textures")
        os.makedirs(out_dir, exist_ok=True)
        fp = os.path.join(out_dir, "%s_%dx%d.png" % (_BAD.sub("_", ex.name), m.w, m.h))
        _render(t, ex.name, i, 0, normal).save(fp, format="PNG")
        return {"saved": fp, "mip": i, "w": m.w, "h": m.h, "format": t.fmt, "quality": quality or ctx.settings.get("texture_quality")}

    @action("decoder_status", doc="texture decode ke liye libraries ready hain?")
    def decoder_status(self, ctx):
        st = adapters.status(ctx.settings.get("native.crn_dump"))
        return {k: st[k] for k in ("pillow", "texture2ddecoder", "crn_dump")}


MODULE = TextureModule()
