# -*- coding: utf-8 -*-
"""
core/pak/keys.py - unpack ke seeds/salts ka store.

Lib ke andar koi key hardcode nahi. Default keys `keys_default.json` me hain (lib ke saath ship hoti hain).
UI ek alag user file (`keys.json`, app-data folder me) banata/badalta hai, lib usko default ke upar merge karta hai.
Naya game update aaye -> UI se add karo, lib update nahi karni.

Fields
  secret_2 / secret_4 / secret_18 : single secret strings (method 2 / 4 / 18)
  secret_list                      : method >= 31 ke liye list; index = (method - 31) % len(list)   [naya aaye to END me add]
  method_secret_override           : {"47": "full secret"} - kisi ek method ke liye seedha secret
  layer_keys                       : {layer_id: key} method-17 ke liye; 32 hex = seedha SM4 key, 20 char = SHA1 se key banti hai
  fallback_17                      : hex(16 bytes), jab layer id ka format match na kare
"""
import copy, json, os, re

_HEX = re.compile(r"^[0-9a-f]+$")
_DEFAULT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "keys_default.json")


class KeyError_(ValueError):
    """Galat key format (UI ko dikhane ke liye)."""


def _clean_layer_key(raw):
    key = str(raw).strip().lower()
    if len(key) not in (20, 32) or not _HEX.match(key):
        raise KeyError_("layer key 20 ya 32 hex characters ki honi chahiye")
    return key


class KeyStore:
    def __init__(self, data=None):
        self._d = copy.deepcopy(data) if data else self._load_default()

    # ---------- load / save ----------
    @staticmethod
    def _load_default():
        with open(_DEFAULT, "r", encoding="utf-8") as fh:
            return json.load(fh)

    @classmethod
    def load(cls, user_file=None):
        """default + (agar hai to) user file merge. User file kharab ho to default hi chalta hai, `warning` me reason."""
        ks = cls()
        ks.warning = None
        ks.user_file = user_file
        if user_file and os.path.exists(user_file):
            try:
                with open(user_file, "r", encoding="utf-8") as fh:
                    ks._merge(json.load(fh))
            except Exception as exc:                      # kharab file se app crash na ho
                ks.warning = "keys file padhi nahi ja saki (%s: %s); default keys use ho rahi hain" % (type(exc).__name__, exc)
        return ks

    def _merge(self, user):
        if not isinstance(user, dict):
            raise KeyError_("keys file ka top-level JSON object hona chahiye")
        for name in ("secret_2", "secret_4", "secret_18"):
            if isinstance(user.get(name), str) and user[name]:
                self._d[name] = user[name]
        for extra in user.get("secret_list", []) or []:           # user ki list default ke END me judti hai
            if isinstance(extra, str) and extra and extra not in self._d["secret_list"]:
                self._d["secret_list"].append(extra)
        for m, s in (user.get("method_secret_override") or {}).items():
            self._d["method_secret_override"][str(int(m))] = str(s)
        for layer, key in (user.get("layer_keys") or {}).items():
            try:
                self._d["layer_keys"][str(int(layer))] = _clean_layer_key(key)
            except (ValueError, KeyError_):
                continue                                         # ek kharab entry baaki ko na roke
        if isinstance(user.get("fallback_17"), str) and len(user["fallback_17"]) == 32:
            self._d["fallback_17"] = user["fallback_17"].lower()

    def save_user(self, user_file=None):
        """Sirf wo entries jo default me nahi hain (ya badli hain) user file me likhta hai."""
        path = user_file or getattr(self, "user_file", None)
        if not path:
            raise KeyError_("user file ka path nahi diya")
        base = KeyStore._load_default()
        out = {"format": 1}
        for name in ("secret_2", "secret_4", "secret_18", "fallback_17"):
            if self._d[name] != base[name]:
                out[name] = self._d[name]
        out["secret_list"] = [s for s in self._d["secret_list"] if s not in base["secret_list"]]
        out["method_secret_override"] = {m: s for m, s in self._d["method_secret_override"].items()
                                         if base["method_secret_override"].get(m) != s}
        out["layer_keys"] = {l: k for l, k in self._d["layer_keys"].items() if base["layer_keys"].get(l) != k}
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(out, fh, indent=1, ensure_ascii=False)
        os.replace(tmp, path)

    # ---------- UI operations: add / show all / delete ----------
    def add_secret(self, secret):
        secret = str(secret).strip()
        if not secret:
            raise KeyError_("secret khaali hai")
        if secret in self._d["secret_list"]:
            return False
        self._d["secret_list"].append(secret)
        return True

    def default_secret_count(self):
        return len(self._load_default()["secret_list"])

    def delete_secret(self, index):
        """Sirf user ne jo add kiya wo hat sakta hai (default hatane se baaki ka index khisak jata hai)."""
        if not 0 <= index < len(self._d["secret_list"]):
            raise KeyError_("index list ke bahar hai")
        if index < self.default_secret_count():
            raise KeyError_("default secret hata nahi sakte (sirf nayi add ki hui hat sakti hai)")
        del self._d["secret_list"][index]

    def add_layer_key(self, layer, key):
        self._d["layer_keys"][str(int(layer))] = _clean_layer_key(key)

    def delete_layer_key(self, layer):
        """Default layer key hat nahi sakti: override ki ho to wapas default ho jati hai. 'reset' / 'deleted' / 'absent'."""
        k = str(int(layer))
        base = self._load_default()["layer_keys"]
        if k in base:
            changed = self._d["layer_keys"].get(k) != base[k]
            self._d["layer_keys"][k] = base[k]
            return "reset" if changed else "default"
        return "deleted" if self._d["layer_keys"].pop(k, None) is not None else "absent"

    def show_all(self):
        """UI list ke liye."""
        return {"secret_list": list(self._d["secret_list"]),
                "layer_keys": {int(k): v for k, v in sorted(self._d["layer_keys"].items(), key=lambda kv: int(kv[0]))},
                "singles": {n: self._d[n] for n in ("secret_2", "secret_4", "secret_18")},
                "method_secret_override": dict(self._d["method_secret_override"])}

    # ---------- crypto ke liye lookups ----------
    @property
    def secret_2(self): return self._d["secret_2"]
    @property
    def secret_4(self): return self._d["secret_4"]
    @property
    def secret_18(self): return self._d["secret_18"]
    @property
    def secret_list(self): return self._d["secret_list"]
    @property
    def fallback_17(self): return bytes.fromhex(self._d["fallback_17"])

    def method_override(self, method):
        return self._d["method_secret_override"].get(str(int(method)))

    def layer_key(self, layer):
        return self._d["layer_keys"].get(str(int(layer)))

    def has_layer(self, layer):
        return str(int(layer)) in self._d["layer_keys"]
