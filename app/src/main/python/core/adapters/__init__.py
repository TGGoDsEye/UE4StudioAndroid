# -*- coding: utf-8 -*-
"""
core/adapters - bahari libraries (Pillow, texture2ddecoder, wem2ogg, crn_dump) ka ek hi darwaza.

  * import zarurat pe hota hai (lazy) - lib na ho to bhi baaki app chalti hai
  * core kabhi `pip install` nahi chalata (Android me ye nahi chalta). Na mile to `MissingDependency` aata hai
    jisme `name` aur `hint` hai, UI usse "ye feature available nahi" dikha sakta hai
  * `status()` UI ke health/settings screen ke liye: har lib ok hai ya nahi, version, aur kya karna hai
"""
import importlib
import importlib.metadata
import os

# naam -> (import name, pip name, feature, hint)
_LIBS = {
    "pillow": ("PIL", "pillow", "image save/convert (PNG, glTF texture merge)",
               "pip install pillow   (Termux: pkg install python-pillow)"),
    "texture2ddecoder": ("texture2ddecoder", "texture2ddecoder", "texture decode (ETC2/ASTC/BCn)",
                         "pip install texture2ddecoder"),
    "wem2ogg": ("wem2ogg", "wem2ogg", "audio .wem -> .ogg",
                "pip install wem2ogg   (Rust chahiye; Termux: pkg install rust binutils)"),
}
_CACHE = {}


class MissingDependency(RuntimeError):
    """Optional library nahi mili. `name` aur `hint` UI ko dikhane ke liye."""

    def __init__(self, name, hint, feature=""):
        super().__init__("%s nahi mila (%s)  ->  %s" % (name, feature or "optional feature", hint))
        self.name, self.hint, self.feature = name, hint, feature


def _load(key):
    mod = _CACHE.get(key)
    if mod is not None:
        return mod
    import_name, _pip, feature, hint = _LIBS[key]
    try:
        mod = importlib.import_module(import_name)
    except ImportError as exc:
        raise MissingDependency(key, hint, feature) from exc
    _CACHE[key] = mod
    return mod


def pillow_image():
    """`PIL.Image` module."""
    _load("pillow")
    return importlib.import_module("PIL.Image")


def texture_decoder():
    """`texture2ddecoder` module (decode_etc2, decode_bc7, ...)."""
    return _load("texture2ddecoder")


def wem2ogg_module():
    """`wem2ogg` module (wem_to_ogg)."""
    return _load("wem2ogg")


def wem_to_ogg(data):
    return bytes(wem2ogg_module().wem_to_ogg(bytes(data)))


def find_crn_tool(path=None, project_dir=None):
    """crunch texture ke liye `crn_dump` executable. Compile yahan nahi hota; sirf dhundhta hai. (path|None)"""
    from .. import tools
    return tools.find("crn_dump", path)


def find_acl_tool(path=None):
    """animation decode ke liye `acl_dump` executable (ACL library ka helper). Sirf dhundhta hai."""
    from .. import tools
    return tools.find("acl_dump", path)


def _version(key):
    import_name, pip_name, _f, _h = _LIBS[key]
    try:
        return importlib.metadata.version(pip_name)
    except Exception:
        try:
            return str(getattr(importlib.import_module(import_name), "__version__", "") or "") or None
        except Exception:
            return None


def status(crn_tool_path=None, project_dir=None, acl_tool_path=None):
    """{name: {ok, version, feature, hint}} - UI ke liye."""
    out = {}
    for key, (import_name, _pip, feature, hint) in _LIBS.items():
        try:
            _load(key)
            out[key] = {"ok": True, "version": _version(key), "feature": feature, "hint": None}
        except MissingDependency:
            out[key] = {"ok": False, "version": None, "feature": feature, "hint": hint}
    exe = find_crn_tool(crn_tool_path, project_dir)
    out["crn_dump"] = {"ok": bool(exe), "version": None, "feature": "crunch (.crn) texture decode",
                       "hint": None if exe else "crn_dump binary chahiye (Termux: pkg install clang; Android app: NDK se build)"}
    acl = find_acl_tool(acl_tool_path)
    out["acl_dump"] = {"ok": bool(acl), "version": None, "feature": "animation decode (ACL)",
                       "hint": None if acl else "acl_dump binary chahiye (Termux: pkg install clang git, phir ue4cfg.acl_tool build karta hai; Android app: NDK se build)"}
    return out
