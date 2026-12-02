# -*- coding: utf-8 -*-
"""
services/context.py - settings + folders + keys se core ke objects jodna (app start yahin se hota hai).

    core = build_core(base_folder, data_dir)       # objects banata hai, kuch padhta/index nahi karta
    info = core.startup(progress)                  # PAK folder ka index sync + health report (splash screen ke liye)
    core.resolver.resolve("/Game/...")             # viewer
"""
from dataclasses import dataclass, field

from core import adapters, tools
from core.pak import Engine, KeyStore, make_oodle_backend, make_sm4_backend
from core.smart import PakIndex, Resolver

from .paths import AppPaths
from .settings import Settings


@dataclass
class Core:
    paths: AppPaths
    settings: Settings
    keys: KeyStore
    engine: Engine
    index: PakIndex
    resolver: Resolver
    notes: list = field(default_factory=list)

    def startup(self, progress=None):
        report = self.index.sync(self.paths.pak, progress=progress)
        warnings = list(self.settings.warnings)
        if self.keys.warning:
            warnings.append(self.keys.warning)
        return {"sync": report.as_dict(), "paks": self.index.paks(), "stats": self.index.stats(),
                "warnings": warnings, "notes": list(self.notes),
                "adapters": adapters.status(self.settings.get("native.crn_dump"), acl_tool_path=self.settings.get("native.acl_dump"))}

    def close(self):
        self.resolver.close()


def build_core(base, data_dir=None, pak_dir=None):
    paths = AppPaths(base, data_dir, pak_dir).ensure()
    settings = Settings.load(paths.settings_file)
    keys = KeyStore.load(paths.keys_file)
    tools.configure(crn_dump=settings.get("native.crn_dump"), acl_dump=settings.get("native.acl_dump"))
    sm4, sm4_note = make_sm4_backend(settings.get("native.sm4_lib"))
    oodle, oodle_note = make_oodle_backend(settings.get("native.libue4"), None, settings.get("native.oodle_offset"))
    engine = Engine(keys, sm4, oodle)
    index = PakIndex(paths.index_db)
    resolver = Resolver(index, engine, paths.cache, overlay_dirs=[paths.loose])
    return Core(paths, settings, keys, engine, index, resolver, ["SM4: " + sm4_note, "Oodle: " + oodle_note])
