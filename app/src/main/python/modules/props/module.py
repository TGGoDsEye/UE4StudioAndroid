# -*- coding: utf-8 -*-
"""modules/props - package ke export properties (tagged properties dump)."""
from core.formats import props as PR

from core.base import Module, action


class PropsModule(Module):
    name = "props"
    version = "1.0"
    description = "uasset properties dump"

    @action("dump", params={"asset": {"type": "str", "required": True}}, doc="package ke imports + saare exports ke properties")
    def dump(self, ctx, asset):
        loc = ctx.local_package(asset)
        out = PR.dump_package(loc["uasset"])
        out["pkg"], out["pak"] = loc["pkg"], loc["pak"]
        return out


MODULE = PropsModule()
