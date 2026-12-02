# -*- coding: utf-8 -*-
"""
core/pak/engine.py - PAK padhna.

  scan_pak(path)   -> PakScan : footer + index parse (poori file memory me nahi aati; sirf footer aur index padhte hain)
  PakHandle(path)  : mmap se data padhna (extract ke waqt)
  Engine(keys)     : ek Entry ko decrypt + decompress karke bytes deta hai

Is file me UI, settings file ya folder paths ka koi zikr nahi. Sab kuch arguments se aata hai.
"""
import mmap
import os
import posixpath
import struct
import zlib
from dataclasses import dataclass, field
from pathlib import PurePosixPath

import zstandard as zstd
from Crypto.Hash import SHA1

from . import _tencent as T
from .backends import (MissingLayerKey, OodleDecodeError, OodleUnavailable, PureCrypto, ZstdCache)  # noqa: F401
from .crypto import decrypt_buf

_FOOTER_MAX = 1024          # footer (version 14 me ~873 bytes) isse chhota hota hai


class PakFormatError(RuntimeError):
    """PAK parse nahi hua (galat/unsupported/corrupt)."""


@dataclass(slots=True)
class Entry:
    path: str            # virtual path (mount point + relative path), '/' separator
    offset: int
    size: int            # PAK me stored size
    usize: int           # uncompressed size
    cm: int              # compression method
    em: int              # encryption method (0 = encrypted nahi)
    key_id: int
    bsize: int           # compression block size
    blocks: tuple        # ((start, end), ...) absolute offsets


@dataclass
class PakScan:
    path: str
    size: int
    version: int
    mount: str
    stem_ok: bool        # PAK ke andar likhe naam ka hash file ke naam se match karta hai? (rename hone par False)
    variant: str         # "strict" ya "tolerant" (repack kiye PAK)
    hash_ok: bool
    entries: list = field(default_factory=list)
    zdict: bytes = None


# ---------------------------------------------------------------- scan
def _mount(text):
    parts = [p for p in PurePosixPath(text.replace("\\", "/")).parts if p != ".."]
    return str(PurePosixPath(*parts)) if parts else "."


def _decrypt_index(raw, info, variant):
    if not info.index_encrypted:
        return bytes(raw)
    if variant == "strict":
        return bytes(T.PakCrypto.decrypt_index(raw, info))
    return bytes(T.PakCrypto.decrypt_index_others(raw, info))


def _check_hash(index_data, info, variant):
    expected = info.index_hash
    if variant == "strict":
        if info.version >= 8 and expected != T.PakCrypto.rsa_extract(info.packed_index_hash, T.RSA_MOD_2):
            raise PakFormatError("index hash (RSA) match nahi hua")
        if expected != SHA1.new(index_data).digest():
            raise PakFormatError("index hash (SHA1) match nahi hua")
        return True
    return expected == SHA1.new(index_data).digest()      # tolerant: sirf batata hai, rokta nahi


def _entry(vpath, e):
    enc = bool(e.encrypted)
    return Entry(path=vpath, offset=int(e.offset), size=int(e.size),
                 usize=int(e.uncompressed_size or e.size or 0), cm=int(e.compression_method or 0),
                 em=int(e.encryption_method or 0) if enc else 0, key_id=int(e.index_new_sep or 0),
                 bsize=int(e.compression_block_size or 0),
                 blocks=tuple((int(b.start), int(b.end)) for b in e.compressed_blocks))


def _parse_index(index_data, version, mount_hint=None):
    if version <= 10:
        raise PakFormatError("PAK version %d support nahi hai (11+ chahiye)" % version)
    r = T.Reader(index_data)
    mount = _mount(r.string())
    files = [T.TencentPakEntry(r, version) for _ in range(r.u4())]
    entries, zdict_entry = [], None
    for _ in range(r.u8()):
        dir_path = PurePosixPath(r.string())
        names = {}
        for _ in range(r.u8()):
            name = r.string()
            names[name] = files[~r.i4()]
        if dir_path.name == "zstddic":
            if len(names) != 1:
                raise PakFormatError("zstddic folder me ek hi entry honi chahiye")
            zdict_entry = next(iter(names.values()))
            continue
        for fname, e in names.items():
            rel = str(PurePosixPath(dir_path) / fname).lstrip("/")
            entries.append(_entry(str(PurePosixPath(mount) / rel), e))
    return mount, entries, zdict_entry


def scan_pak(path):
    """PAK ka index padho. Strict pehle, fail ho to tolerant (repack kiye PAK ke liye)."""
    path = os.fspath(path)
    size = os.path.getsize(path)
    if size < 64:
        raise PakFormatError("file bohot chhoti hai")
    with open(path, "rb") as fh:
        fh.seek(max(0, size - _FOOTER_MAX))
        tail = fh.read()
        try:
            info = T.TencentPakInfo(tail, T.PakCrypto.zuc_keystream())
        except Exception as exc:
            raise PakFormatError("footer parse nahi hua: %s: %s" % (type(exc).__name__, exc))
        if info.index_offset < 0 or info.index_size <= 0 or info.index_offset + info.index_size > size:
            raise PakFormatError("index offset/size file ke bahar hai (corrupt ya galat format)")
        fh.seek(info.index_offset)
        raw = fh.read(info.index_size)
    stem = os.path.splitext(os.path.basename(path))[0]
    stem_ok = info.version < 9 or info.stem_hash == zlib.crc32(stem.encode("utf-32le"))
    problems = []
    for variant in ("strict", "tolerant"):
        try:
            index_data = _decrypt_index(raw, info, variant)
            hash_ok = _check_hash(index_data, info, variant)
            mount, entries, zentry = _parse_index(index_data, info.version)
        except PakFormatError as exc:
            if "support nahi" in str(exc):
                raise
            problems.append("%s: %s" % (variant, exc))
            continue
        except Exception as exc:
            problems.append("%s: %s: %s" % (variant, type(exc).__name__, exc))
            continue
        zdict = None
        if zentry is not None:
            with open(path, "rb") as fh:
                fh.seek(zentry.offset)
                rd = T.Reader(fh.read(zentry.size))
            dsize = rd.u8()
            rd.u4()
            if rd.u4() != dsize:
                raise PakFormatError("zstd dictionary header galat")
            zdict = bytes(rd.s(dsize))
        return PakScan(path=path, size=size, version=info.version, mount=mount, stem_ok=stem_ok, variant=variant,
                       hash_ok=hash_ok, entries=entries, zdict=zdict)
    raise PakFormatError("index nahi khula -> " + " | ".join(problems))


# ---------------------------------------------------------------- read
class PakHandle:
    """Ek khula PAK (mmap). Thread-safe reads."""

    def __init__(self, path, zdict=None):
        self.path = os.fspath(path)
        self._fh = open(self.path, "rb")
        self._mm = mmap.mmap(self._fh.fileno(), 0, access=mmap.ACCESS_READ)
        self._mv = memoryview(self._mm)
        self.zstd = ZstdCache(zstd.ZstdCompressionDict(zdict, dict_type=zstd.DICT_TYPE_AUTO) if zdict else None)

    def read(self, offset, size):
        if offset < 0 or offset + size > len(self._mm):
            raise RuntimeError("read range file ke bahar: %d+%d" % (offset, size))
        return bytes(self._mv[offset:offset + size])

    def close(self):
        try:
            self._mv.release()
            self._mm.close()
            self._fh.close()
        except Exception:
            pass


class Engine:
    """Entry -> bytes.  keys, SM4 backend aur Oodle backend bahar se aate hain."""

    def __init__(self, keys, sm4=None, oodle=None):
        self.keys = keys
        self.sm4 = sm4 or PureCrypto()
        self.oodle = oodle

    def _decrypt_aligned(self, raw, em, key_id, key_name, out_len):
        if not raw:
            return raw
        aligned = T.PakCrypto.align_encrypted_content_size(len(raw), em)
        buf = bytearray(raw)
        if aligned > len(buf):
            buf.extend(b"\x00" * (aligned - len(buf)))
        decrypt_buf(self.keys, self.sm4, buf, em, key_id, key_name)
        return bytes(buf[:out_len])

    def _read_once(self, h, e, key_name):
        usize, encrypted = e.usize, e.em != 0
        if e.cm == T.CM_NONE:
            raw = h.read(e.offset, e.size)
            if encrypted:
                raw = h.read(e.offset, T.PakCrypto.align_encrypted_content_size(e.size, e.em))
                raw = self._decrypt_aligned(raw, e.em, e.key_id, key_name, e.size)
            data = raw[:usize] if usize else raw
            if usize and len(data) != usize:
                raise RuntimeError("file size mismatch: got %d, expected %d" % (len(data), usize))
            return data
        if not e.blocks:
            raise RuntimeError("compressed entry has no blocks")
        order = T.PakCrypto.generate_block_indices(len(e.blocks), e.em)
        cbs = e.bsize or 0x10000
        out, written = [], 0
        for j, bi in enumerate(order):
            start, end = e.blocks[bi]
            clen = end - start
            if clen <= 0:
                raise RuntimeError("empty compressed block %d" % bi)
            src = h.read(start, clen)
            if encrypted:
                src = h.read(start, T.PakCrypto.align_encrypted_content_size(clen, e.em))
                src = self._decrypt_aligned(src, e.em, e.key_id, key_name, clen)
            expected = min(cbs, usize - written) if j + 1 < len(order) else usize - written
            if expected <= 0:
                raise RuntimeError("bad expected size at block %d" % j)
            if e.cm == T.CM_ZLIB:
                part = zlib.decompress(src)
            elif e.cm in (T.CM_ZSTD, T.CM_ZSTD_DICT):
                part = h.zstd.decompress(src, expected, e.cm == T.CM_ZSTD_DICT)
            elif e.cm == 7:
                part = self.oodle.decompress(src, expected)
            else:
                raise RuntimeError("unsupported compression method %s" % e.cm)
            if len(part) != expected:
                raise RuntimeError("block %d size mismatch: got %d, expected %d" % (j, len(part), expected))
            out.append(part)
            written += len(part)
        if usize and written != usize:
            raise RuntimeError("file size mismatch: got %d, expected %d" % (written, usize))
        return b"".join(out)

    def read(self, handle, e):
        """Entry ko decrypt + decompress karke bytes do.

        Key naam se banti hai. Sahi rule: file ke naam ka stem (ek baar). Purana tool stem do baar nikalta tha, isliye
        `Foo_4.6.0.21559.ini` jaise dotted naamo pe galat key banti thi; wo rule fallback me rakha hai."""
        if e.cm == 7 and self.oodle is None:
            raise OodleUnavailable("compression method 7 (Oodle) ke liye libUE4.so chahiye")
        if e.em == T.EM_UNKNOWN_17 and not self.keys.has_layer(e.key_id & 0xFFFFFF):
            raise MissingLayerKey(e.key_id & 0xFFFFFF)
        name = posixpath.basename(e.path)
        names = [name]
        legacy = posixpath.splitext(name)[0]
        if e.em and "." in legacy and T.PakCrypto._is_sm4_method(e.em):
            names.append(legacy)                                   # purana (double-stem) rule
        first = None
        for i, key_name in enumerate(names):
            try:
                return self._read_once(handle, e, key_name)
            except (MissingLayerKey, OodleUnavailable, OodleDecodeError):
                raise
            except (zlib.error, zstd.ZstdError, RuntimeError, struct.error) as exc:
                first = first or exc
        raise first
