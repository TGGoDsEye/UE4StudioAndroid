# -*- coding: utf-8 -*-
"""
services/settings.py - app settings (UI se control).

`SCHEMA` single source of truth hai: UI isse controls banata hai (`Settings.schema()`), validation bhi isi se hoti hai.
File kharab/purani ho to default + `warnings` (app crash nahi). Naya setting aaye to purani file me default mil jata hai.
Keys flat hain, dotted: "animation_export.fps", "native.sm4_lib".
"""
import json
import os
import re

_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")

SCHEMA = {
    "theme":                 {"type": "choice", "default": "dark", "choices": ["dark", "light", "system"]},
    "viewer_background":     {"type": "color", "default": "#1a1a1a"},
    "viewer_sensitivity":    {"type": "choice", "default": "normal", "choices": ["slow", "normal", "fast"]},
    "resolution":            {"type": "choice", "default": "auto", "choices": ["auto", "480p", "720p", "1080p"]},
    "fps":                   {"type": "int", "default": 30, "min": 15, "max": 120},
    "texture_quality":       {"type": "choice", "default": "highest", "choices": ["highest", "medium", "low"]},
    "animation_export.fps":  {"type": "int", "default": 30, "min": 10, "max": 60},
    "animation_export.quality": {"type": "choice", "default": "medium", "choices": ["low", "medium", "high"]},
    "native.sm4_lib":        {"type": "path", "default": None},      # libsm4tencent.so (optional, tez SM4)
    "native.libue4":         {"type": "path", "default": None},      # libUE4.so (Oodle, compression 7)
    "native.oodle_offset":   {"type": "int", "default": None, "min": 0, "max": 2 ** 40},
    "native.crn_dump":       {"type": "path", "default": None},      # crunch texture decoder binary
    "native.acl_dump":       {"type": "path", "default": None},      # animation (ACL) decoder binary
}


class SettingsError(ValueError):
    pass


def validate(key, value):
    spec = SCHEMA.get(key)
    if spec is None:
        raise SettingsError("unknown setting: %s" % key)
    t = spec["type"]
    if value is None:
        if spec["default"] is None:
            return None
        raise SettingsError("%s: khaali nahi ho sakta" % key)
    if t == "choice":
        if value not in spec["choices"]:
            raise SettingsError("%s: %s me se ek chuno" % (key, ", ".join(spec["choices"])))
        return value
    if t == "color":
        if not isinstance(value, str) or not _HEX.match(value):
            raise SettingsError("%s: #RRGGBB format chahiye" % key)
        return value.lower()
    if t == "int":
        if isinstance(value, bool) or not isinstance(value, (int, float)) or int(value) != value:
            raise SettingsError("%s: poora number chahiye" % key)
        v = int(value)
        if not spec["min"] <= v <= spec["max"]:
            raise SettingsError("%s: %d se %d ke beech" % (key, spec["min"], spec["max"]))
        return v
    if t == "path":
        if not isinstance(value, str) or not value.strip():
            raise SettingsError("%s: path chahiye" % key)
        return value.strip()
    raise SettingsError("bad schema for %s" % key)


class Settings:
    def __init__(self, path=None):
        self.path = path
        self.warnings = []
        self._v = {k: s["default"] for k, s in SCHEMA.items()}

    @classmethod
    def load(cls, path):
        st = cls(path)
        if path and os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    raw = json.load(fh)
                if not isinstance(raw, dict):
                    raise SettingsError("top-level JSON object chahiye")
            except Exception as exc:
                st.warnings.append("settings file padhi nahi gayi (%s); default settings use ho rahi hain" % exc)
                return st
            for k, v in raw.items():
                if k not in SCHEMA:
                    continue                                         # purani/unknown setting
                try:
                    st._v[k] = validate(k, v)
                except SettingsError as exc:
                    st.warnings.append("%s; default rakha" % exc)
        return st

    def get(self, key):
        if key not in SCHEMA:
            raise SettingsError("unknown setting: %s" % key)
        return self._v[key]

    def set(self, key, value, save=True):
        self._v[key] = validate(key, value)
        if save:
            self.save()

    def update(self, values, save=True):
        """Sab ya kuch nahi: ek bhi galat ho to kuch nahi badalta."""
        clean = {k: validate(k, v) for k, v in values.items()}
        self._v.update(clean)
        if save:
            self.save()

    def reset(self, key=None, save=True):
        for k in ([key] if key else list(SCHEMA)):
            self._v[k] = SCHEMA[k]["default"]
        if save:
            self.save()

    def as_dict(self):
        return dict(self._v)

    @staticmethod
    def schema():
        return {k: dict(s) for k, s in SCHEMA.items()}

    def save(self):
        if not self.path:
            raise SettingsError("settings ka path nahi diya")
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self._v, fh, indent=1, ensure_ascii=False)
        os.replace(tmp, self.path)
