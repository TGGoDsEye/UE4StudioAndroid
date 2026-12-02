# -*- coding: utf-8 -*-
"""
core/types.py - har module aur api ka common result/error format.

Result.to_dict():
    {"ok": true,  "data": {...}, "warnings": []}
    {"ok": false, "error": {"code": "...", "message": "...", "hint": "...", "detail": {...}}}

Error codes (UI inpe switch kar sakta hai):
    bad_input  not_found  forbidden  unknown_module  unknown_action
    missing_dependency (detail.name)   missing_key (detail.layer)   needs_oodle   unsupported
    failed (domain error, message dikhao)   internal (bug)   busy   exists (upload: file pehle se hai)
"""
import dataclasses
import math
from dataclasses import dataclass, field
from pathlib import PurePath
from typing import Any

CODES = ("bad_input", "not_found", "forbidden", "unknown_module", "unknown_action", "missing_dependency", "missing_key",
         "needs_oodle", "unsupported", "failed", "internal", "busy", "exists")


class ApiError(Exception):
    """Handler ye raise karke saaf error code de sakta hai."""

    def __init__(self, code, message, hint=None, **detail):
        super().__init__(message)
        self.code, self.message, self.hint, self.detail = code, str(message), hint, detail

    def to_error(self):
        return {"code": self.code, "message": self.message, "hint": self.hint, "detail": self.detail}


@dataclass
class Result:
    ok: bool
    data: Any = None
    error: dict = None
    warnings: list = field(default_factory=list)
    ms: float = None          # registry bharta hai (kitne millisecond lage)

    def to_dict(self):
        d = {"ok": True, "data": self.data} if self.ok else {"ok": False, "error": self.error}
        d["warnings"] = list(self.warnings)
        if self.ms is not None:
            d["ms"] = self.ms
        return d


def ok(data=None, warnings=None):
    return Result(True, data=data, warnings=list(warnings or []))


def fail(code, message, hint=None, **detail):
    return Result(False, error={"code": code, "message": str(message), "hint": hint, "detail": detail})


def jsonable(o, _depth=0):
    """Kuch bhi -> JSON-safe. bytes seedha nahi bhejte (file result use karo)."""
    if _depth > 40:
        return "<too deep>"
    if o is None or isinstance(o, (bool, int, str)):
        return o
    if isinstance(o, float):
        return o if math.isfinite(o) else None
    if isinstance(o, (bytes, bytearray, memoryview)):
        return "<bytes:%d>" % len(o)
    if isinstance(o, PurePath):
        return str(o)
    if isinstance(o, dict):
        return {str(k): jsonable(v, _depth + 1) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [jsonable(v, _depth + 1) for v in o]
    if isinstance(o, (set, frozenset)):
        try:
            return [jsonable(v, _depth + 1) for v in sorted(o)]
        except TypeError:
            return [jsonable(v, _depth + 1) for v in o]
    if dataclasses.is_dataclass(o) and not isinstance(o, type):
        return {f.name: jsonable(getattr(o, f.name), _depth + 1) for f in dataclasses.fields(o)}
    if hasattr(o, "as_dict"):
        return jsonable(o.as_dict(), _depth + 1)
    return str(o)
