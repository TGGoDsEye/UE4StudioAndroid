# -*- coding: utf-8 -*-
"""modules/app - app ka control: health, startup, settings, keys (developer option), cache."""
import threading

from core import adapters
from core.base import Module, action
from core.pak.keys import KeyError_, KeyStore
from core.types import ApiError


def _setting_value(ctx, key, value):
    """GET se string aati hai -> schema ke hisaab se type; khaali string = None (jahan None allowed)."""
    spec = ctx.settings.schema().get(key)
    if spec is None:
        raise ApiError("bad_input", "unknown setting: %s" % key, known=sorted(ctx.settings.schema()))
    if isinstance(value, str):
        if spec["type"] == "int":
            value = None if (value.strip() == "" and spec["default"] is None) else value.strip()
            if isinstance(value, str):
                try:
                    value = int(value)
                except ValueError:
                    raise ApiError("bad_input", "%s: poora number chahiye" % key)
        elif spec["type"] == "path" and value.strip() == "":
            value = None
    return value


class AppModule(Module):
    name = "app"
    version = "1.0"
    description = "health, startup, settings, keys, cache"

    def __init__(self):
        super().__init__()
        self._lock = threading.Lock()          # settings/keys file likhne ke liye

    @action("health", doc="app ki sehat: libraries, folders, index, modules, errors (settings screen/splash)")
    def health(self, ctx):
        s = ctx.settings
        return {"paths": {"base": ctx.paths.base, "pak": ctx.paths.pak, "output": ctx.paths.output,
                          "index": ctx.paths.index_db, "cache": ctx.paths.cache},
                "stats": ctx.index.stats(), "classification_pending": ctx.index.class_pending_count(), "cache_bytes": ctx.paths.cache_size(),
                "adapters": adapters.status(s.get("native.crn_dump"), acl_tool_path=s.get("native.acl_dump")), "notes": list(getattr(ctx.core, "notes", [])),
                "warnings": list(s.warnings) + ([ctx.keys.warning] if getattr(ctx.keys, "warning", None) else []),
                "modules": {n: m.version for n, m in sorted(ctx.registry.modules().items())},
                "module_errors": dict(ctx.registry.errors),
                "recent_errors": [{k: e[k] for k in ("path", "type", "message")} for e in ctx.registry.recent_errors]}

    @action("startup", slow=True, doc="PAK folder ka index sync + health report. progress milta hai")
    def startup(self, ctx):
        return ctx.core.startup(progress=ctx.progress)

    # ---------------- settings
    @action("settings_get", doc="saari settings ki values")
    def settings_get(self, ctx):
        return {"values": ctx.settings.as_dict()}

    @action("settings_schema", doc="UI controls banane ke liye: type, choices, min/max, default")
    def settings_schema(self, ctx):
        return {"schema": ctx.settings.schema()}

    @action("settings_set", params={"key": {"type": "str", "required": True}, "value": {"type": "any"}}, doc="ek setting badlo")
    def settings_set(self, ctx, key, value=None):
        value = _setting_value(ctx, key, value)
        try:
            with self._lock:
                ctx.settings.set(key, value)
        except ValueError as exc:                                   # SettingsError
            raise ApiError("bad_input", str(exc))
        return {"key": key, "value": ctx.settings.get(key), "restart_needed": key.startswith("native.")}

    @action("settings_update", params={"values": {"type": "dict", "required": True}}, doc="kai settings ek saath (sab ya kuch nahi)")
    def settings_update(self, ctx, values):
        clean = {k: _setting_value(ctx, k, v) for k, v in values.items()}
        try:
            with self._lock:
                ctx.settings.update(clean)
        except ValueError as exc:
            raise ApiError("bad_input", str(exc))
        return {"values": ctx.settings.as_dict(), "restart_needed": any(k.startswith("native.") for k in clean)}

    @action("settings_reset", params={"key": {"type": "str"}}, doc="ek ya saari settings default pe")
    def settings_reset(self, ctx, key=None):
        if key and key not in ctx.settings.schema():
            raise ApiError("bad_input", "unknown setting: %s" % key)
        with self._lock:
            ctx.settings.reset(key)
        return {"values": ctx.settings.as_dict()}

    # ---------------- keys (developer option)
    def _save_keys(self, ctx):
        with self._lock:
            ctx.keys.save_user()

    @action("keys_show", doc="saare seeds/salts (default + user ke)")
    def keys_show(self, ctx):
        d = ctx.keys.show_all()
        d["default_secret_count"] = ctx.keys.default_secret_count()
        base = KeyStore().show_all()["layer_keys"]
        d["default_layers"] = sorted(base)                                                   # ye layer default me hain (hat nahi sakti)
        d["overridden_layers"] = sorted(k for k, v in d["layer_keys"].items() if k in base and base[k] != v)
        return d

    @action("keys_add_secret", params={"secret": {"type": "str", "required": True}}, doc="naya seed (secret_list ke END me)")
    def keys_add_secret(self, ctx, secret):
        try:
            added = ctx.keys.add_secret(secret)
            self._save_keys(ctx)
        except KeyError_ as exc:
            raise ApiError("bad_input", str(exc))
        return {"added": added, "count": len(ctx.keys.secret_list)}

    @action("keys_delete_secret", params={"index": {"type": "int", "required": True, "min": 0}},
            doc="user ka add kiya seed hatao (default nahi hat sakte)")
    def keys_delete_secret(self, ctx, index):
        try:
            ctx.keys.delete_secret(index)
            self._save_keys(ctx)
        except KeyError_ as exc:
            raise ApiError("bad_input", str(exc))
        return {"count": len(ctx.keys.secret_list)}

    @action("keys_add_layer_key", params={"layer": {"type": "int", "required": True, "min": 0, "max": 0xFFFFFF},
                                          "key": {"type": "str", "required": True}},
            doc="naya salt/layer key (20 ya 32 hex). Default ko override bhi kar sakta hai")
    def keys_add_layer_key(self, ctx, layer, key):
        try:
            ctx.keys.add_layer_key(layer, key)
            self._save_keys(ctx)
        except KeyError_ as exc:
            raise ApiError("bad_input", str(exc))
        return {"layer": layer, "count": len(ctx.keys.show_all()["layer_keys"])}

    @action("keys_delete_layer_key", params={"layer": {"type": "int", "required": True, "min": 0}},
            doc="user ki layer key hatao. Default wali override ki ho to wapas default ho jati hai")
    def keys_delete_layer_key(self, ctx, layer):
        outcome = ctx.keys.delete_layer_key(layer)
        if outcome == "default":
            raise ApiError("bad_input", "ye default layer key hai, hat nahi sakti (naya value dekar override kar sakte ho)")
        self._save_keys(ctx)
        return {"layer": layer, "result": outcome}

    # ---------------- cache
    @action("cache_clear", doc="unpack cache khaali karo (index bachta hai)")
    def cache_clear(self, ctx):
        before = ctx.paths.cache_size()
        ctx.resolver.close()
        ctx.paths.clear_cache()
        ctx.index.cache_clear()
        return {"freed_bytes": before}


MODULE = AppModule()
