# -*- coding: utf-8 -*-
"""services/paths.py - app ke folders.

  base/PAK        user ke .pak files (input)
  base/OUTPUT     user ne jo save/export kiya
  base/UNPACKED   pehle se unpack ki hui files (optional; PAK index me na mile to yahan se, .../Content/... layout)
  data/INDEX      pakindex.sqlite3 aur keys.json
  data/CACHE      viewer ke liye unpack hui files (delete karna safe)
  data/settings.json

`data` default me `base` hi hai. Android pe `data` ko app-private folder do, `base` ko UE4_Viewer.
"""
import os
import shutil


class AppPaths:
    def __init__(self, base, data_dir=None, pak_dir=None):
        self.base = os.path.abspath(os.fspath(base))
        self.data = os.path.abspath(os.fspath(data_dir)) if data_dir else self.base
        # Android: pak_dir = Downloads folder seedha (koi "PAK" subfolder nahi
        # banta usme) - user apne .pak files jahan bhi daale, wahi scan hota
        # hai. Desktop/Termux pe pehle jaisa hi base/PAK rehta hai.
        self._pak_override = os.path.abspath(os.fspath(pak_dir)) if pak_dir else None

    @property
    def pak(self): return self._pak_override or os.path.join(self.base, "PAK")
    @property
    def output(self): return os.path.join(self.base, "OUTPUT")
    @property
    def loose(self): return os.path.join(self.base, "UNPACKED")      # pehle se unpack ki hui files (PAK index ke baad fallback)
    @property
    def index_dir(self): return os.path.join(self.data, "INDEX")
    @property
    def cache(self): return os.path.join(self.data, "CACHE")
    @property
    def index_db(self): return os.path.join(self.index_dir, "pakindex.sqlite3")
    @property
    def keys_file(self): return os.path.join(self.index_dir, "keys.json")
    @property
    def settings_file(self): return os.path.join(self.data, "settings.json")

    def ensure(self):
        for d in (self.pak, self.output, self.loose, self.index_dir, self.cache):
            os.makedirs(d, exist_ok=True)
        return self

    def cache_size(self):
        total = 0
        for root, _dirs, files in os.walk(self.cache):
            for f in files:
                try:
                    total += os.path.getsize(os.path.join(root, f))
                except OSError:
                    pass
        return total

    def clear_cache(self):
        shutil.rmtree(self.cache, ignore_errors=True)
        os.makedirs(self.cache, exist_ok=True)
