# -*- coding: utf-8 -*-
"""
core/base.py - module ka contract.

    class Texture(Module):
        name = "texture"; version = "1.0"
        @action("info", params={"asset": {"type": "str", "required": True}}, doc="texture ki info")
        def info(self, ctx, asset):
            ...
            return {"w": 1024}            # dict/list/None -> ok(data);  ya Result;  ya ApiError raise karo

Niyam:
  * module dusre module ko import nahi karta. Zarurat ho to `ctx.call("pak.resolve", asset=...)`
  * module UI ya api ko import nahi karta; settings/paths `ctx` se
  * input/output sirf JSON jaise dict (binary ke liye file result: {"file": path, "content_type": "..."})
"""
import inspect
import json
import re

from .types import ApiError, Result

NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_TRUE, _FALSE = {"1", "true", "yes", "on"}, {"0", "false", "no", "off"}


def action(name=None, params=None, doc="", slow=False):
    def deco(fn):
        fn._action = {"name": name or fn.__name__, "params": params or {}, "doc": doc, "slow": bool(slow)}
        return fn
    return deco


class Module:
    name = ""
    version = "0.0"
    description = ""

    def __init__(self):
        if not NAME_RE.match(self.name or ""):
            raise ValueError("module name lowercase letters/digits/_ hona chahiye: %r" % (self.name,))
        self._actions = {}
        for _n, fn in inspect.getmembers(self, predicate=inspect.ismethod):
            meta = getattr(fn, "_action", None)
            if meta is None:
                continue
            if not NAME_RE.match(meta["name"]):
                raise ValueError("%s: bad action name %r" % (self.name, meta["name"]))
            if meta["name"] in self._actions:
                raise ValueError("%s: duplicate action %r" % (self.name, meta["name"]))
            self._actions[meta["name"]] = (fn, meta)

    def actions(self):
        return self._actions

    def describe(self):
        return {"name": self.name, "version": self.version, "description": self.description,
                "actions": {n: {"doc": m["doc"], "params": m["params"], "slow": m["slow"]}
                            for n, (_f, m) in sorted(self._actions.items())}}


# ---------------------------------------------------------------- param validation
def _coerce(spec, v):
    t = spec.get("type", "any")
    if t == "any":
        return v
    if t == "str":
        if isinstance(v, str):
            return v
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return str(v)
        raise ValueError("text chahiye")
    if t in ("int", "float"):
        if isinstance(v, bool):
            raise ValueError("number chahiye")
        if isinstance(v, str):
            try:
                v = int(v.strip()) if t == "int" else float(v.strip())
            except ValueError:
                raise ValueError("%s number chahiye" % ("poora" if t == "int" else ""))
        if not isinstance(v, (int, float)):
            raise ValueError("number chahiye")
        if t == "int":
            if int(v) != v:
                raise ValueError("poora number chahiye")
            v = int(v)
        if "min" in spec and v < spec["min"]:
            raise ValueError("%s se kam nahi ho sakta" % spec["min"])
        if "max" in spec and v > spec["max"]:
            raise ValueError("%s se zyada nahi ho sakta" % spec["max"])
        return v
    if t == "bool":
        if isinstance(v, bool):
            return v
        if isinstance(v, str) and v.strip().lower() in _TRUE | _FALSE:
            return v.strip().lower() in _TRUE
        raise ValueError("true/false chahiye")
    if t == "choice":
        if v not in spec["choices"]:
            raise ValueError("inme se ek: %s" % ", ".join(map(str, spec["choices"])))
        return v
    if t in ("list", "dict"):
        want = list if t == "list" else dict
        if isinstance(v, str):
            s = v.strip()
            if t == "list" and not s.startswith("["):
                return [x for x in (p.strip() for p in s.split(",")) if x]
            try:
                v = json.loads(s)
            except ValueError:
                raise ValueError("valid JSON chahiye")
        if not isinstance(v, want):
            raise ValueError("%s chahiye" % t)
        return v
    raise ValueError("schema me unknown type %r" % t)


def validate_params(schema, raw):
    """(clean, errors). '_' se shuru hone wale params (cache-buster) ignore. Khaali string non-str type ke liye = diya hi nahi."""
    clean, errors = {}, []
    raw = {k: v for k, v in (raw or {}).items() if not str(k).startswith("_")}
    for k in raw:
        if k not in schema:
            errors.append("unknown parameter %r" % k)
    for k, spec in schema.items():
        present = k in raw and raw[k] is not None and not (raw[k] == "" and spec.get("type", "any") not in ("str", "any"))
        if present:
            try:
                clean[k] = _coerce(spec, raw[k])
                if spec.get("type") == "str" and spec.get("required") and clean[k] == "":
                    raise ValueError("khaali nahi ho sakta")
            except ValueError as exc:
                errors.append("%s: %s" % (k, exc))
        elif spec.get("required"):
            errors.append("%s: zaroori hai" % k)
        elif "default" in spec:
            clean[k] = spec["default"]
    return clean, errors


# ---------------------------------------------------------------- context
_OK = ("ok", "cached", "overlay")


class Context:
    """Har request ke liye. Module isse core objects, progress aur dusre modules tak pahunchta hai."""

    MAX_DEPTH = 8

    def __init__(self, core, registry, progress=None, depth=0):
        self.core, self.registry, self._progress, self.depth = core, registry, progress, depth

    paths = property(lambda self: self.core.paths)
    settings = property(lambda self: self.core.settings)
    keys = property(lambda self: self.core.keys)
    index = property(lambda self: self.core.index)
    resolver = property(lambda self: self.core.resolver)

    def progress(self, done, total, label=""):
        if self._progress:
            self._progress(done, total, label)

    def call(self, path, **params):
        return self.registry.call(path, params, self.core, self._progress, self.depth)

    def require(self, path, **params):
        """call() + fail ho to wahi error raise (code ke saath)."""
        res = self.call(path, **params)
        if not res.ok:
            e = res.error
            raise ApiError(e["code"], e["message"], e.get("hint"), **(e.get("detail") or {}))
        return res.data

    # ---- asset -> local file (cache me unpack, errors saaf codes ke saath)
    @staticmethod
    def _raise_for(r):
        st = r.get("status")
        if st in _OK:
            return
        if st == "not_found":
            raise ApiError("not_found", "PAK index me nahi mila: %s" % r.get("path"))
        if st == "missing_key":
            raise ApiError("missing_key", r.get("error") or "layer key chahiye", "Developer option me layer %s ki key add karo" % r.get("layer"),
                           layer=r.get("layer"), path=r.get("path"))
        if st == "needs_oodle":
            raise ApiError("needs_oodle", r.get("error") or "Oodle chahiye", "Settings me libUE4.so ka path do", path=r.get("path"))
        raise ApiError("failed", "unpack fail: %s" % (r.get("error") or st), path=r.get("path"))

    def local_package(self, asset):
        """Package (uasset+uexp+ubulk) cache me unpack karke {"uasset": local path, "pkg": ..., "pak": ..., "files": [...]}."""
        r = self.resolver.ensure_package(asset)
        if not r["found"]:
            raise ApiError("not_found", "PAK index me package nahi mila: %s" % asset)
        for f in r["files"]:
            self._raise_for(f)
        main = next((f["file"] for f in r["files"] if f["path"].lower().endswith((".uasset", ".umap"))), None)
        if main is None:
            raise ApiError("unsupported", "ye package nahi hai (uasset/umap nahi mila): %s" % asset)
        return {"uasset": main, "pkg": r["pkg"], "pak": r["pak"], "files": r["files"]}

    def local_file(self, vpath):
        """Ek plain file (jaise .bnk/.wem) cache me unpack -> local path."""
        r = self.resolver.extract_path(vpath)
        self._raise_for(r)
        return r["file"]


__all__ = ["Module", "Context", "action", "validate_params", "ApiError", "Result"]
