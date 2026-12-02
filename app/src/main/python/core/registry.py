# -*- coding: utf-8 -*-
"""
core/registry.py - modules ko `modules/` folder se khud load karta hai aur `module.action` calls chalata hai.

Naya module = `modules/<naam>/` folder (+ `MODULE = ...`). Purani file edit nahi karni.
Ek module kharab ho (import error, duplicate naam) to baaki chalte hain; wajah `registry.errors` me.
Call kabhi exception nahi uchhalta: hamesha Result.
"""
import collections
import importlib
import pkgutil
import time
import traceback

from . import adapters
from .base import NAME_RE, Context, Module, validate_params
from .pak import MissingLayerKey, OodleUnavailable
from .pak.keys import KeyError_
from .types import ApiError, Result, fail, ok


class Registry:
    def __init__(self):
        self._mods = {}
        self.errors = {}                                   # module naam -> load error
        self.recent_errors = collections.deque(maxlen=50)  # call ke dauran unexpected errors (type, message, trace)

    # ------------------------------------------------------------ loading
    def register(self, module):
        if not isinstance(module, Module):
            raise TypeError("Module subclass ka object chahiye")
        if module.name in self._mods:
            raise ValueError("module naam pehle se hai: %s" % module.name)
        self._mods[module.name] = module
        return module

    def discover(self, package="modules"):
        """package ke har subpackage se `MODULE` load karo. Loaded naam ki list lautata hai."""
        loaded = []
        pkg = importlib.import_module(package)
        for info in sorted(pkgutil.iter_modules(pkg.__path__), key=lambda i: i.name):
            name = info.name
            if name.startswith("_"):
                continue
            try:
                mod = importlib.import_module("%s.%s" % (package, name))
                obj = getattr(mod, "MODULE", None)
                if obj is None:
                    raise AttributeError("`MODULE` nahi mila (modules/%s/__init__.py me MODULE = ...)" % name)
                if obj.name != name:
                    raise ValueError("module naam %r folder ke naam %r se match karna chahiye" % (obj.name, name))
                self.register(obj)
                loaded.append(name)
            except Exception as exc:                       # ek kharab module baaki ko na roke
                self.errors[name] = "%s: %s" % (type(exc).__name__, exc)
        return loaded

    def modules(self):
        return dict(self._mods)

    def describe(self):
        return {"modules": {n: m.describe() for n, m in sorted(self._mods.items())}, "errors": dict(self.errors)}

    # ------------------------------------------------------------ calling
    def call(self, path, params=None, core=None, progress=None, depth=0):
        mod_name, dot, act = str(path).partition(".")
        if not dot or not NAME_RE.match(mod_name) or not NAME_RE.match(act):
            return fail("bad_input", "path 'module.action' format me do: %r" % (path,))
        mod = self._mods.get(mod_name)
        if mod is None:
            hint = "load error: " + self.errors[mod_name] if mod_name in self.errors else None
            return fail("unknown_module", "module nahi hai: %s" % mod_name, hint)
        entry = mod.actions().get(act)
        if entry is None:
            return fail("unknown_action", "%s.%s nahi hai" % (mod_name, act), "available: " + ", ".join(sorted(mod.actions())))
        fn, meta = entry
        if depth >= Context.MAX_DEPTH:
            return fail("failed", "module calls bahut gehre ho gaye (%s)" % path)
        clean, errors = validate_params(meta["params"], params)
        if errors:
            return fail("bad_input", "; ".join(errors), None, params=sorted(meta["params"]))
        ctx = Context(core, self, progress, depth + 1)
        t0 = time.perf_counter()
        try:
            out = fn(ctx, **clean)
            res = out if isinstance(out, Result) else ok(out)
        except ApiError as exc:
            res = Result(False, error=exc.to_error())
        except Exception as exc:
            res = self._map(exc, path)
        res.warnings = list(res.warnings)
        res.ms = round((time.perf_counter() - t0) * 1000, 1)
        return res

    def _map(self, exc, path):
        if isinstance(exc, adapters.MissingDependency):
            return fail("missing_dependency", str(exc), exc.hint, name=exc.name, feature=exc.feature)
        if isinstance(exc, MissingLayerKey):
            return fail("missing_key", str(exc), "Developer option me layer %s ki key add karo" % exc.layer_id, layer=exc.layer_id)
        if isinstance(exc, OodleUnavailable):
            return fail("needs_oodle", str(exc), "Settings me libUE4.so ka path do")
        if isinstance(exc, KeyError_):
            return fail("bad_input", str(exc))
        if isinstance(exc, FileNotFoundError):
            return fail("not_found", str(exc))
        if isinstance(exc, (ValueError, RuntimeError, OSError, EOFError, KeyError, IndexError, StopIteration)) or type(exc).__module__ in ("zlib", "struct"):
            return fail("failed", "%s" % (exc.args[0] if exc.args else type(exc).__name__), type=type(exc).__name__)
        self.recent_errors.append({"path": path, "type": type(exc).__name__, "message": str(exc)[:300],
                                   "trace": traceback.format_exc(limit=6)})
        return fail("internal", "%s: %s" % (type(exc).__name__, exc), "ye bug hai - app ke logs me trace hai", type=type(exc).__name__)
