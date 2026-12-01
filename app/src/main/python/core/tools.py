# -*- coding: utf-8 -*-
"""
core/tools.py - bahari native helper programs (crn_dump, acl_dump) dhundhna.

Lookup order: explicit path -> `configure()` se set path (services settings se) -> env (CRN_DUMP / ACL_DUMP)
              -> project root me binary -> PATH.
Yahan compile/download nahi hota (Android me nahi chalta); dev (Termux) me build ke liye ue4cfg.acl_tool / ue4tex.crn_tool.
"""
import os
import shutil

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_CFG = {"crn_dump": None, "acl_dump": None}


def configure(**paths):
    """UI settings se ek baar: configure(crn_dump=..., acl_dump=...). None = hata do."""
    for k, v in paths.items():
        if k not in _CFG:
            raise KeyError("unknown tool: %s" % k)
        _CFG[k] = v or None


def find(name, explicit=None):
    cands = [explicit, _CFG.get(name), os.environ.get(name.upper()), os.path.join(ROOT, name), shutil.which(name)]
    for c in cands:
        if c and os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    return None
