# -*- coding: utf-8 -*-
"""modules/audio - Wwise .wem / .bnk: info, ogg preview, export."""
import hashlib
import os
import re

from core import adapters
from core.base import Module, action
from core.types import ApiError

from .wem import bnk_wems, wem_info

_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _read(ctx, path):
    fp = ctx.local_file(path)
    with open(fp, "rb") as fh:
        return fp, fh.read()


def _wem(path, data, n):
    """(wem bytes, label). .bnk me n (wem id) chahiye."""
    if path.lower().endswith(".bnk"):
        items = bnk_wems(data)
        if not items:
            raise ApiError("unsupported", "is bnk me wem data nahi hai")
        w = next((x for x in items if str(x[0]) == str(n)), None) if n not in (None, "") else (items[0] if len(items) == 1 else None)
        if w is None:
            raise ApiError("bad_input", "n (wem id) do. Available: %s" % ", ".join(str(x[0]) for x in items[:20]))
        return data[w[1]:w[1] + w[2]], str(w[0])
    return data, "wem"


class AudioModule(Module):
    name = "audio"
    version = "1.0"
    description = "wem/bnk info, ogg"

    @action("info", params={"path": {"type": "str", "required": True}}, doc=".bnk/.wem ke andar ki audio files (codec, rate, duration)")
    def info(self, ctx, path):
        _fp, b = _read(ctx, path)
        items = []
        if path.lower().endswith(".bnk"):
            for w, o, s in bnk_wems(b):
                try:
                    items.append(dict(n=w, size=s, **wem_info(b[o:o + s])))
                except Exception:
                    items.append(dict(n=w, size=s, codec=b[o:o + 4].decode("latin1")))
        else:
            items.append(dict(n="", size=len(b), **wem_info(b)))
        try:
            adapters.wem2ogg_module()
            decoder = True
        except adapters.MissingDependency:
            decoder = False
        return {"path": path, "kind": "bnk" if path.lower().endswith(".bnk") else "wem", "items": items, "decoder": decoder}

    @action("ogg", params={"path": {"type": "str", "required": True}, "n": {"type": "str"}},
            doc="ek wem ko ogg me badal ke do (binary file result)")
    def ogg(self, ctx, path, n=None):
        fp, b = _read(ctx, path)
        st = os.stat(fp)
        key = hashlib.sha1(("%s|%d|%d|%s" % (path.lower(), st.st_mtime_ns, st.st_size, n)).encode()).hexdigest()[:20]
        out = os.path.join(ctx.paths.cache, "audio", key + ".ogg")
        if not os.path.exists(out):
            wem, _label = _wem(path, b, n)
            data = adapters.wem_to_ogg(wem)
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with open(out + ".part", "wb") as fh:
                fh.write(data)
            os.replace(out + ".part", out)
        return {"file": out, "content_type": "audio/ogg"}

    @action("export", params={"path": {"type": "str", "required": True}, "n": {"type": "str"}}, doc="OUTPUT folder me .ogg save")
    def export(self, ctx, path, n=None):
        fp, b = _read(ctx, path)
        wem, label = _wem(path, b, n)
        data = adapters.wem_to_ogg(wem)
        out_dir = os.path.join(ctx.paths.output, "audio")
        os.makedirs(out_dir, exist_ok=True)
        base = _BAD.sub("_", os.path.splitext(os.path.basename(path))[0])
        out = os.path.join(out_dir, "%s_%s.ogg" % (base, label))
        with open(out, "wb") as fh:
            fh.write(data)
        return {"saved": out, "bytes": len(data)}


MODULE = AudioModule()
