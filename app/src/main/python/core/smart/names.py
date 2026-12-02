# -*- coding: utf-8 -*-
"""UE4 path <-> package name rules (pure functions, koi dependency nahi)."""
import posixpath

PKG_EXTS = (".uasset", ".umap", ".uexp", ".ubulk", ".uptnl")


def split_ext(lpath):
    """(base, ext) - base me sirf package companion extensions hatti hain."""
    base, ext = posixpath.splitext(lpath)
    return (base, ext) if ext in PKG_EXTS else (lpath, "")


def pkg_name(lpath):
    """'shadowtrackerextra/content/a/b.uasset' -> '/game/a/b'.  Package file na ho to None.  lpath lowercase honi chahiye."""
    base, ext = split_ext(lpath)
    if not ext:
        return None
    parts = base.split("/")
    try:
        ci = len(parts) - 1 - parts[::-1].index("content")        # aakhri 'content' folder
    except ValueError:
        return None
    rest = "/".join(parts[ci + 1:])
    if not rest:
        return None
    if ci >= 2 and parts[ci - 2] == "plugins":                      # <Project>/Plugins/<Name>/Content/...
        return "/%s/%s" % (parts[ci - 1], rest)
    if parts[0] == "engine" and ci == 1:
        return "/engine/" + rest
    return "/game/" + rest


def normalize_pkg(name):
    """User/Package ka diya naam ('/Game/X/Y', '/Game/X/Y.Y', 'X/Y.uasset') -> '/game/x/y' ya None."""
    n = str(name).replace("\\", "/").strip().lower()
    if n.startswith("/"):
        return n.split(".")[0] if "." in n.rsplit("/", 1)[-1] else n
    return pkg_name(n)
