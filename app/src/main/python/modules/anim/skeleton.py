# -*- coding: utf-8 -*-
"""modules/anim/skeleton.py - skeleton info (bones, world points, sockets). Pehle webviewer.py ke andar tha."""
from core import package as PK
from core.formats import anim as AN
from core.formats import mesh as M
from core.formats import props as PR


def qmul(a, b):
    x1, y1, z1, w1 = a; x2, y2, z2, w2 = b
    return (w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2, w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2, w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2, w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2)


def qrot(q, v):
    x, y, z, w = q; t = (2 * (y * v[2] - z * v[1]), 2 * (z * v[0] - x * v[2]), 2 * (x * v[1] - y * v[0]))
    return (v[0] + w * t[0] + (y * t[2] - z * t[1]), v[1] + w * t[1] + (z * t[0] - x * t[2]), v[2] + w * t[2] + (x * t[1] - y * t[0]))


def skeleton_info(uasset_path):
    """Skeleton package ki poori info: bones (name, parent, retarget mode), GL-space world points, sockets, slot groups."""
    pk = PK.Package(uasset_path)
    sk = next((e for e in pk.exports if e.cls == "Skeleton"), None)
    if sk is None:
        raise ValueError("is package me Skeleton export nahi hai")
    d = PR.dump_export(pk, sk)
    bones, pose = AN.parse_skeleton(pk, sk)
    modes = [str(b.get("TranslationRetargetingMode", "")).split("::")[-1] for b in d["props"].get("BoneTree", [])]
    W = []
    for i, (nm, par) in enumerate(bones):
        qq, t, _ = pose[i]
        if 0 <= par < i:
            pp, pq = W[par]
            W.append((tuple(x + y for x, y in zip(pp, qrot(pq, t))), qmul(pq, qq)))
        else:
            W.append((tuple(t), tuple(qq)))
    socks = []
    for e in pk.exports:
        if e.cls == "SkeletalMeshSocket":
            s = PR.dump_export(pk, e)["props"]
            socks.append(dict(name=s.get("SocketName"), bone=s.get("BoneName"), loc=s.get("RelativeLocation"), rot=s.get("RelativeRotation"), scale=s.get("RelativeScale")))
    return dict(name=sk.name, bones=[[n, p, modes[i] if i < len(modes) else ""] for i, (n, p) in enumerate(bones)],
                points=[[round(c, 4) for c in M.to_gl(w[0])] for w in W], sockets=socks, slot_groups=d["props"].get("SlotGroups", []),
                issues=d["issues"])
