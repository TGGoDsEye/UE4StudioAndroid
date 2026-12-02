# -*- coding: utf-8 -*-
"""
core/pak/backends.py - decrypt/decompress backends.

  PureCrypto    : pure-Python SM4/simple1/simple2 (hamesha chalta hai, slow)
  NativeCrypto  : libsm4tencent.so se tez SM4 (optional, ctypes)           -- yahan test nahi hua (lib nahi thi)
  OodleAndroid  : compression method 7 (Oodle), libUE4.so se (optional)    -- yahan test nahi hua (lib nahi thi)
  ZstdCache     : thread-local zstd decompressors (dictionary ke saath/bina)

Original `toolcustom.py` se liya gaya (vendored). Paths/env vars ab arguments se aate hain, UI/settings se.
"""
import ctypes
import os
import threading
from pathlib import Path

import zstandard as zstd

from . import _tencent as T


class MissingLayerKey(RuntimeError):
    def __init__(self, layer_id):
        self.layer_id = int(layer_id)
        super().__init__(
            "missing method-17 layer key %d (0x%06x): keys file me ye layer key add karo"
            % (self.layer_id, self.layer_id)
        )


class OodleUnavailable(RuntimeError):
    pass


class OodleDecodeError(RuntimeError):
    pass

class NativeCrypto:
    def __init__(self, lib_path):
        self.path = str(lib_path)
        self.lib = ctypes.CDLL(self.path)
        self._has_key_fn = hasattr(self.lib, "sm4_decrypt_ecb_key_inplace")
        if not self._has_key_fn and not (
                hasattr(self.lib, "sm4_init") and
                hasattr(self.lib, "sm4_decrypt_ecb_inplace")):
            raise RuntimeError("%s: SM4 entry points not found" % self.path)
        if self._has_key_fn:
            self.lib.sm4_decrypt_ecb_key_inplace.argtypes = [
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
            self.lib.sm4_decrypt_ecb_key_inplace.restype = None
        else:
            self.lib.sm4_init.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            self.lib.sm4_init.restype = None
            self.lib.sm4_decrypt_ecb_inplace.argtypes = [
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
            self.lib.sm4_decrypt_ecb_inplace.restype = None
        if hasattr(self.lib, "simple2_decrypt_inplace"):
            self.lib.simple2_decrypt_inplace.argtypes = [
                ctypes.c_uint32, ctypes.c_void_p, ctypes.c_size_t]
            self.lib.simple2_decrypt_inplace.restype = None
        if hasattr(self.lib, "simple1_decrypt_inplace"):
            self.lib.simple1_decrypt_inplace.argtypes = [
                ctypes.c_uint8, ctypes.c_void_p, ctypes.c_size_t]
            self.lib.simple1_decrypt_inplace.restype = None

    def sm4(self, key, buf):
        n = (len(buf) // 16) * 16
        if not n:
            return
        arr = (ctypes.c_ubyte * n).from_buffer(buf)
        karr = (ctypes.c_ubyte * 16).from_buffer_copy(key)
        if self._has_key_fn:
            self.lib.sm4_decrypt_ecb_key_inplace(karr, arr, n)
        else:
            ctx = (ctypes.c_uint32 * 32)()
            self.lib.sm4_init(ctx, karr)
            self.lib.sm4_decrypt_ecb_inplace(ctx, arr, n)

    def simple2(self, buf):
        n = (len(buf) // 4) * 4
        if n:
            arr = (ctypes.c_ubyte * n).from_buffer(buf)
            self.lib.simple2_decrypt_inplace(0xD14E5BE5, arr, n)

    def simple1(self, buf):
        n = len(buf)
        if n:
            arr = (ctypes.c_ubyte * n).from_buffer(buf)
            self.lib.simple1_decrypt_inplace(0x79, arr, n)

class PureCrypto:
    def sm4(self, key, buf):
        sm4 = T.SM4(key)
        n = (len(buf) // 16) * 16
        for off in range(0, n, 16):
            buf[off:off + 16] = sm4.decrypt(bytes(buf[off:off + 16]))

    def simple2(self, buf):
        out = T.PakCrypto._decrypt_simple2(bytes(buf))
        buf[:] = out

    def simple1(self, buf):
        out = T.PakCrypto._decrypt_simple1(bytes(buf))
        buf[:] = out

class OodleAndroid:
    DEFAULT_OFFSET = 0x8F73A44

    def __init__(self, libue4, preload_dir, offset=None):
        self.libue4 = str(libue4)
        self.offset = int(self.DEFAULT_OFFSET if offset is None else offset)
        self._preloads = []
        self._warm_lock = threading.Lock()
        self._warmed = False
        mode = getattr(os, "RTLD_NOW", 2) | getattr(os, "RTLD_GLOBAL", 0x100)
        for name in ("libanogs.so", "libstub.so"):
            candidate = Path(preload_dir) / name
            if candidate.exists():
                try:
                    self._preloads.append(ctypes.CDLL(str(candidate), mode=mode))
                except OSError:
                    pass
        try:
            self._lib = ctypes.CDLL(self.libue4, mode=mode)
        except OSError as exc:
            raise OodleUnavailable("could not load %s: %s" % (self.libue4, exc))
        base = self._find_base(self.libue4)
        if not base:
            raise OodleUnavailable(
                "could not find load base of %s in /proc/self/maps" % self.libue4)
        self.base = base
        proto = ctypes.CFUNCTYPE(
            ctypes.c_int,
            ctypes.c_int, ctypes.c_void_p, ctypes.c_int,
            ctypes.c_void_p, ctypes.c_int,
            ctypes.c_int, ctypes.c_int)
        self._fn = proto(base + self.offset)

    @staticmethod
    def _find_base(path):
        real = os.path.realpath(path)
        best = None
        try:
            with open("/proc/self/maps", "r", encoding="utf-8",
                      errors="replace") as handle:
                for line in handle:
                    parts = line.split()
                    if len(parts) < 6:
                        continue
                    mapped = parts[-1]
                    if mapped == real or os.path.basename(mapped) == os.path.basename(real):
                        start_hex, _end_hex = parts[0].split("-")
                        off = int(parts[2], 16)
                        candidate = int(start_hex, 16) - off
                        if best is None or candidate < best:
                            best = candidate
        except OSError:
            return 0
        return best or 0

    def _call(self, data, out_size):
        src = ctypes.create_string_buffer(data, len(data))
        dst = ctypes.create_string_buffer(out_size)
        rc = self._fn(
            7,
            ctypes.cast(dst, ctypes.c_void_p), out_size,
            ctypes.cast(src, ctypes.c_void_p), len(data),
            0, 0xF)
        if rc != 1:
            raise OodleDecodeError("Oodle dispatcher returned %s" % rc)
        return dst.raw[:out_size]

    def decompress(self, data, out_size):
        if out_size <= 0:
            return b""
        if not self._warmed:
            with self._warm_lock:
                if not self._warmed:
                    result = self._call(data, out_size)
                    self._warmed = True
                    return result
        return self._call(data, out_size)

class ZstdCache:
    def __init__(self, dict_obj):
        self.dict_bytes = dict_obj.as_bytes() if dict_obj is not None else None
        self.tls = threading.local()

    def _make(self, use_dict):
        if use_dict and self.dict_bytes:
            d = zstd.ZstdCompressionDict(self.dict_bytes)
            return zstd.ZstdDecompressor(dict_data=d)
        return zstd.ZstdDecompressor()

    def decompress(self, data, expected, use_dict):
        dec = getattr(self.tls, "dec", None)
        mode = getattr(self.tls, "mode", None)
        if dec is None or mode != use_dict:
            dec = self._make(use_dict)
            self.tls.dec = dec
            self.tls.mode = use_dict
        try:
            out = dec.decompress(data)
        except zstd.ZstdError:
            out = dec.decompress(data, max_output_size=max(1, expected))
        if expected and len(out) != expected:
            raise RuntimeError("zstd size mismatch: got %d, expected %d" % (len(out), expected))
        return out



def make_sm4_backend(lib_path=None):
    """(backend, name).  lib_path diya aur load hua -> native, warna pure Python."""
    if lib_path:
        try:
            return NativeCrypto(lib_path), "native %s" % Path(lib_path).name
        except Exception as exc:
            return PureCrypto(), "pure Python (native fail: %s)" % exc
    return PureCrypto(), "pure Python"


def make_oodle_backend(libue4_path=None, preload_dir=None, offset=None):
    """(backend|None, message).  Sirf Android/Linux pe (/proc/self/maps chahiye)."""
    if not libue4_path:
        return None, "libUE4.so path nahi diya"
    if not os.path.exists("/proc/self/maps"):
        return None, "native Oodle sirf Android/Linux pe"
    try:
        oodle = OodleAndroid(libue4_path, preload_dir or os.path.dirname(str(libue4_path)), offset)
        return oodle, "libUE4.so base=0x%x" % oodle.base
    except Exception as exc:
        return None, str(exc)
