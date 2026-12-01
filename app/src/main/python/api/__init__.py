# -*- coding: utf-8 -*-
"""
api - UI aur core ke beech ek hi darwaza.  UI sirf yahan call karta hai, modules ko seedha kabhi nahi.

    api = Api(core)                                   # core = services.context.build_core(...)
    api.call("pak.search", {"q": "emote", "limit": 20})   # -> {"ok": true, "data": {...}, "warnings": [], "ms": 3.1}
    api.call("texture.png", {"asset": "/Game/..."})        # -> {"ok": true, "data": {"file": ..., "content_type": "image/png"}}
    jid = api.jobs.start("pak.sync", {})                   # lamba kaam; api.jobs.get(jid) se progress

`call` kabhi exception nahi uchhalta. Output hamesha JSON-safe. Binary result = data me "file" + "content_type"
(http.py use seedha bytes ki tarah serve karta hai, sirf CACHE/OUTPUT ke andar ki files).
"""
import secrets

from core.registry import Registry
from core.types import jsonable

from .jobs import JobManager


class Api:
    def __init__(self, core, package="modules"):
        self.core = core
        self.registry = Registry()
        self.registry.discover(package)
        self.token = secrets.token_urlsafe(24)        # http server ye maangta hai (dusre apps/websites ko rokne ke liye)
        self.jobs = JobManager(self)

    def run(self, path, params=None, progress=None):
        return self.registry.call(path, params, self.core, progress)

    def call(self, path, params=None):
        return jsonable(self.run(path, params).to_dict())

    def describe(self):
        return jsonable(self.registry.describe())

    def close(self):
        self.jobs.close()
        self.core.close()
