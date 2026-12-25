"""Encode a server-generated payment URI locally using Ubuntu's libqrencode4."""
import ctypes as c
from struct import pack
from threading import Lock
from zlib import crc32, compress


class _QR(c.Structure):
    _fields_ = [("version", c.c_int), ("width", c.c_int), ("data", c.POINTER(c.c_ubyte))]


_lib = c.CDLL("libqrencode.so.4")
_lib.QRcode_encodeString8bit.argtypes = [c.c_char_p, c.c_int, c.c_int]
_lib.QRcode_encodeString8bit.restype = c.POINTER(_QR)
_lib.QRcode_free.argtypes = [c.POINTER(_QR)]
_lib.QRcode_free.restype = None
_lock = Lock()


def _chunk(tag, data):
    return pack(">I", len(data)) + tag + data + pack(">I", crc32(tag+data))


def png(uri):
    if not uri.startswith("upi://pay?") or len(uri) > 768 or "\0" in uri:
        raise ValueError("Expected an order UPI URI")
    with _lock:
        code = _lib.QRcode_encodeString8bit(uri.encode("ascii"), 0, 1)  # automatic version, ECC M
        if not code:
            raise ValueError("Unable to encode payment")
        try:
            width = code.contents.width
            modules = c.string_at(code.contents.data, width * width)
        finally:
            _lib.QRcode_free(code)
    scale = 7
    side = (width+8)*scale
    margin = b"\xff" * (4*scale)
    padding = (b"\0" + b"\xff"*side) * (4*scale)
    pixels = (b"\xff"*scale, b"\x00"*scale)
    rows = []
    for i in range(0, len(modules), width):
        line = b"".join(pixels[m & 1] for m in modules[i:i+width])
        rows.append((b"\0" + margin + line + margin)*scale)
    header = pack(">IIBBBBB", side, side, 8, 0, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR",header)
            + _chunk(b"IDAT",compress(padding+b"".join(rows)+padding)) + _chunk(b"IEND",b""))
