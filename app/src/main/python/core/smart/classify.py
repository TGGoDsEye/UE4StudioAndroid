# -*- coding: utf-8 -*-
"""
core/smart/classify.py - asset-class index: har package ki main class aur (mesh/anim ke liye) skeleton.

Sirf .uasset (header) padhi jati hai - export table aur imports me class aur skeleton ka reference hota hai, .uexp (bada data) nahi.
Isliye "texture/mesh/anim ki list" aur "is skeleton ki saari animations" bina sab kuch unpack kiye mil jata hai.
Kaam background job hai: index me jo pending hai wahi hota hai, beech me rok sakte ho (seconds budget), dobara chalao to aage se.
"""
import posixpath
import time

from core import package as PK

CATEGORY = {"SkeletalMesh": "Models", "StaticMesh": "Models", "Texture2D": "Textures", "PaperSprite": "Textures",
            "AnimSequence": "Animations", "AnimMontage": "Animations", "AnimBlueprint": "Animations", "Skeleton": "Skeletons",
            "Material": "Materials", "MaterialInstanceConstant": "Materials", "MaterialParameterCollection": "Materials",
            "PhysicsAsset": "Physics", "SoundWave": "Audio", "SoundCue": "Audio", "DataTable": "Data", "CurveFloat": "Data",
            "BlueprintGeneratedClass": "Blueprints", "WidgetBlueprintGeneratedClass": "UI", "World": "Maps", "ParticleSystem": "Effects"}
SKEL_CLASSES = ("SkeletalMesh", "AnimSequence")


def classify_header(uasset_bytes, vpath):
    """{cls, classes, category, skel_name, skel_pkg, err}. Kabhi exception nahi uchhalta."""
    out = {"cls": None, "classes": [], "category": "Unknown", "skel_name": None, "skel_pkg": None, "err": None}
    try:
        pk = PK.Package.from_bytes(uasset_bytes)
        base = posixpath.splitext(posixpath.basename(vpath))[0].lower()
        tops = [e for e in pk.exports if e.outer_idx == 0] or list(pk.exports)
        if not tops:
            out["err"] = "no exports"
            return out
        main = next((e for e in tops if e.name.lower() == base), tops[0])
        out["cls"] = main.cls
        out["classes"] = sorted({e.cls for e in pk.exports})
        out["category"] = CATEGORY.get(main.cls, "Other")
        if main.cls in SKEL_CLASSES:
            for cp, cn, outer, on in pk.imports:                      # (class package, class name, outer, object name)
                if cn == "Skeleton":
                    out["skel_name"] = on
                    out["skel_pkg"] = (pk.imports[-outer - 1][3].lower() if outer < 0 and -outer - 1 < len(pk.imports) else None)
                    break
    except Exception as exc:
        out["err"] = "%s: %s" % (type(exc).__name__, exc)
    return out


def classify_hit(index, resolver, hit):
    """Ek hit (uasset/umap) abhi classify karke index me bhi daal do. -> classify_header jaisa dict"""
    try:
        info = classify_header(resolver.read(hit), hit.path)
    except Exception as exc:
        info = {"cls": None, "classes": [], "category": "Unknown", "skel_name": None, "skel_pkg": None, "err": "%s: %s" % (type(exc).__name__, exc)}
    index.class_put([(hit.id, hit.pkg, info["cls"], info["category"], ",".join(info["classes"]), info["skel_name"], info["skel_pkg"], info["err"])])
    return info


class Classifier:
    def __init__(self, index, resolver):
        self.index, self.resolver = index, resolver

    def run(self, seconds=None, limit=None, progress=None, batch=200):
        """Pending packages classify karo. -> {done, failed, remaining, seconds}"""
        t0 = time.time()
        done = failed = 0
        total = self.index.class_pending_count()
        while True:
            ids = self.index.class_pending_ids(batch if limit is None else min(batch, limit - done - failed))
            if not ids:
                break
            rows = []
            for fid in ids:
                hit = self.index.hit_by_id(fid)
                if hit is None:
                    continue
                try:
                    info = classify_header(self.resolver.read(hit), hit.path)
                except Exception as exc:                             # unpack fail (missing key, oodle ...) bhi record
                    info = {"cls": None, "classes": [], "category": "Unknown", "skel_name": None, "skel_pkg": None,
                            "err": "%s: %s" % (type(exc).__name__, exc)}
                rows.append((fid, hit.pkg, info["cls"], info["category"], ",".join(info["classes"]), info["skel_name"], info["skel_pkg"], info["err"]))
                failed += 1 if info["err"] else 0
                done += 0 if info["err"] else 1
                if seconds is not None and time.time() - t0 >= seconds:
                    break
            self.index.class_put(rows)
            if progress:
                progress(done + failed, total, "classifying")
            if (seconds is not None and time.time() - t0 >= seconds) or (limit is not None and done + failed >= limit):
                break
        return {"done": done, "failed": failed, "remaining": self.index.class_pending_count(), "seconds": round(time.time() - t0, 2)}
