# -*- coding: utf-8 -*-
"""
Naya module banane ka template.

  1. Is folder ko copy karo: modules/_template -> modules/<tumhara_naam>   (underscore wale folder load nahi hote)
  2. `name` ko folder ke naam jaisa karo (lowercase, a-z 0-9 _)
  3. @action wale functions likho. Registry khud dhundh legi - koi aur file edit nahi karni.

Niyam: dusre module ko import nahi karna (ctx.call/ctx.require use karo), UI/api import nahi karna,
input/output JSON jaise dict. Asset ke naam se kaam karo (`ctx.local_package(asset)`), local path UI se mat lo.
Binary result: {"file": <CACHE/OUTPUT ke andar ka path>, "content_type": "image/png"}.
"""
from core.base import Module, action
from core.types import ApiError


class SampleModule(Module):
    name = "sample"                  # <- folder ke naam se match hona zaroori
    version = "1.0"
    description = "template: echo aur asset info"

    @action("echo", params={"text": {"type": "str", "required": True}, "times": {"type": "int", "default": 1, "min": 1, "max": 5}},
            doc="text ko times baar lautata hai")
    def echo(self, ctx, text, times=1):
        return {"text": text * times}

    @action("package_info", params={"asset": {"type": "str", "required": True}}, doc="asset unpack karke exports ki list")
    def package_info(self, ctx, asset):
        from core import package as PK
        loc = ctx.local_package(asset)                           # PAK index se sirf zaroori files unpack; errors saaf codes me
        pk = PK.Package(loc["uasset"])
        if not pk.exports:
            raise ApiError("unsupported", "is package me exports nahi hain")
        return {"pkg": loc["pkg"], "exports": [{"name": e.name, "cls": e.cls} for e in pk.exports]}


MODULE = SampleModule()
