# -*- coding: utf-8 -*-
"""modules/audio/wem.py - Wwise .wem / .bnk parsing (pure functions). Pehle webviewer.py ke andar tha."""
import struct


def wem_info(b):
    if b[:4] != b"RIFF": raise ValueError("audio format %r supported nahi (wem/RIFF nahi hai)" % bytes(b[:4]))
    i, fmt, dl = 12, None, 0
    while i + 8 <= len(b):
        tag, n = b[i:i + 4], struct.unpack_from("<I", b, i + 4)[0]
        if tag == b"fmt ": fmt = struct.unpack_from("<HHII", b, i + 8)
        if tag == b"data": dl = n; break
        i += 8 + n + (n & 1)
    if not fmt: raise ValueError("fmt chunk nahi mila")
    return dict(codec=hex(fmt[0]), ch=fmt[1], rate=fmt[2], dur=round(dl / fmt[3], 2) if fmt[3] else None, pcm=fmt[0] == 1)


def bnk_wems(b):
    i, didx, data = 0, [], None
    while i + 8 <= len(b):
        tag, n = b[i:i + 4], struct.unpack_from("<I", b, i + 4)[0]; body = i + 8
        if tag == b"DIDX": didx = [struct.unpack_from("<III", b, body + k * 12) for k in range(n // 12)]
        elif tag == b"DATA": data = body
        i = body + n
    return [(w, data + o, s) for w, o, s in didx] if data is not None else []
