# -*- coding: utf-8 -*-
"""
android_entry.py - Kotlin <-> Python pul (Chaquopy ke through call hota hai).

MainActivity.kt isi module ke `start()` ko background thread pe call karta hai,
jo wahi kaam karta hai jo `serve.py` Termux/desktop pe karta hai - bas CLI
(argparse) ke bajaye seedhe function arguments se.

    start(base_dir, data_dir, native_lib_dir, pak_dir)
        -> "http://127.0.0.1:<port>/"   (WebView isi URL ko load kare)

    stop()
        -> server + resolver band karta hai (Activity.onDestroy se call karo)

base_dir      : OUTPUT/, UNPACKED/ yahan banenge (app ka apna external folder)
data_dir      : INDEX/, CACHE/, settings.json yahan (app-private folder)
native_lib_dir: context.applicationInfo.nativeLibraryDir - agar yahan
                libcrn_dump.so / libacl_dump.so mile to settings me auto-register
                ho jaate hain (missing ho to bas wo feature "available nahi" dikhega,
                crash nahi hota - dekho core/adapters/__init__.py).
pak_dir       : PAK scan root - Downloads folder seedha (user yahi apne .pak
                files rakhega). base_dir se alag isliye rakha he taaki user
                ko ek public, pehle se pehchana hua folder milay import ke
                liye - app-private folder me file manager se jaana mushkil he.
"""
import os

from api import Api
from api.http import ApiServer
from services.context import build_core
from core import tools

_STATE = {"core": None, "api": None, "srv": None}

_UI_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui")


def _auto_register_native(native_lib_dir):
    """jniLibs se extract hui native libs ko tools.configure() me daal do,
    agar user ne settings me khud se koi path set nahi kiya already."""
    if not native_lib_dir:
        return
    core = _STATE["core"]
    settings = core.settings
    overrides = {}
    for key, libname in (("crn_dump", "libcrn_dump.so"), ("acl_dump", "libacl_dump.so")):
        if settings.get("native.%s" % key):
            continue  # user ne khud set kiya hua he, usse mat chhuo
        cand = os.path.join(native_lib_dir, libname)
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            overrides[key] = cand
    if overrides:
        tools.configure(**overrides)


def start(base_dir, data_dir=None, native_lib_dir=None, pak_dir=None):
    """Idempotent: pehle se chal raha ho to wahi URL wapas de deta hai."""
    srv = _STATE["srv"]
    if srv is not None:
        return srv.url

    core = build_core(base_dir, data_dir, pak_dir)
    _STATE["core"] = core
    _auto_register_native(native_lib_dir)

    api = Api(core)
    _STATE["api"] = api

    # PAK folder index sync - pehli baar ya naye PAK add hone par thoda time lega.
    # (Kotlin side isse background thread pe call kar raha he, UI thread block nahi hogi.)
    core.startup()

    srv = ApiServer(api, port=0, ui_dir=_UI_DIR if os.path.isdir(_UI_DIR) else None)
    url = srv.start()
    _STATE["srv"] = srv
    return url


def status():
    """Chhota health check - WebView abhi khula ho to wahi running URL de deta hai.
    (Index re-sync yahan nahi hota - wo UI ke "Rescan" button se /api/pak.sync
    call karke hota hai, taaki ye function bar-bar PAK folder na scan kare.)"""
    srv = _STATE["srv"]
    return {"running": srv is not None, "url": srv.url if srv else None}


def stop():
    srv = _STATE["srv"]
    if srv is not None:
        srv.stop()
        _STATE["srv"] = None
    api = _STATE["api"]
    if api is not None:
        api.close()
        _STATE["api"] = None
    _STATE["core"] = None
