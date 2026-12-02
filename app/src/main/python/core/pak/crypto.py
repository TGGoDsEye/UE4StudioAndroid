# -*- coding: utf-8 -*-
"""
core/pak/crypto.py - per-file key banana + block decrypt.

Algorithm `toolcustom.py` jaisa hi hai; farak: secrets `KeyStore` se aate hain (hardcoded nahi).
`key_name` = file ka naam (extension ke saath, jaise "Foo.uasset"). Key ka hissa = naam ka stem, lowercase.
"""
from pathlib import PurePath

from Crypto.Hash import SHA1

from . import _tencent as T
from .backends import MissingLayerKey


def derive_sm4_key(keys, key_name, method, key_id=0xFFFFFFFF):
    part1 = PurePath(key_name).stem.lower()
    key_len = T.SM4.key_length()
    override = keys.method_override(method)
    if override is not None:
        secret = override
    elif method == T.EM_SM4_2:
        secret = keys.secret_2
    elif method == T.EM_SM4_4:
        secret = keys.secret_4
    elif method == T.EM_UNKNOWN_17:
        try:
            kid = int(key_id) & 0xFFFFFFFF
        except Exception:
            kid = 0
        if (kid & 0xFF000000) == 0x01000000:
            sec = keys.layer_key(kid & 0x00FFFFFF)
            if sec is not None:
                if len(sec) == 32:
                    return bytes.fromhex(sec)
                return SHA1.new(sec.encode("ascii")).digest()[:key_len]
        return keys.fallback_17
    elif method == T.EM_UNKNOWN_18:
        secret = keys.secret_18
    else:
        lst = keys.secret_list
        secret = "%s%d" % (lst[(method - T.EM_SM4_NEW_BASE) % len(lst)], method)
    return SHA1.new((part1 + secret).encode()).digest()[:key_len]


def decrypt_buf(keys, backend, buf, em, key_id, key_name):
    """buf (bytearray) ko jagah pe decrypt karta hai."""
    if em == T.EM_UNKNOWN_17:
        layer = int(key_id) & 0xFFFFFF
        if not keys.has_layer(layer):
            raise MissingLayerKey(layer)
    if em == T.EM_SIMPLE1:
        backend.simple1(buf)
    elif em == T.EM_SIMPLE2:
        backend.simple2(buf)
    elif T.PakCrypto._is_sm4_method(em):
        backend.sm4(derive_sm4_key(keys, key_name, em, key_id), buf)
    else:
        raise RuntimeError("unsupported encryption method %s" % em)
