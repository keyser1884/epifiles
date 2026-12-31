"""AES in cipher block chaining mode, as FIPS 197 describes it. Python doesn't come with one."""
from __future__ import annotations

import struct


def _double(b):
    return (b << 1 ^ (0x11B if b & 0x80 else 0)) & 0xFF


def _tables():
    box, p, q = [0] * 256, 1, 1
    while True:  # p goes through every value except 0, and q is always its inverse
        p ^= _double(p)
        for shift in (1, 2, 4):
            q ^= q << shift & 0xFF
        q ^= 0x09 if q & 0x80 else 0
        x = q
        for turn in range(1, 5):
            x ^= (q << turn | q >> 8 - turn) & 0xFF
        box[p] = x ^ 0x63
        if p == 1:
            break
    box[0] = 0x63
    back = [0] * 256
    for i, b in enumerate(box):
        back[b] = i
    mix = []
    for b in back:
        b2 = _double(b)
        b4 = _double(b2)
        b8 = _double(b4)
        mix.append((b8 ^ b4 ^ b2) << 24 | (b8 ^ b) << 16 | (b8 ^ b4 ^ b) << 8 | b8 ^ b2 ^ b)
    turned = [[m >> 8 * n | m << 32 - 8 * n & 0xFFFFFFFF for m in mix] for n in range(4)]
    return box, back, turned


_BOX, _BACK, _MIX = _tables()


def _forward():
    mix = [_double(b) << 24 | b << 16 | b << 8 | (_double(b) ^ b) for b in _BOX]
    return [[m >> 8 * n | m << 32 - 8 * n & 0xFFFFFFFF for m in mix] for n in range(4)]


def _expand(key: bytes) -> list[int]:
    size, words, r = len(key) // 4, list(struct.unpack(f">{len(key) // 4}I", key)), 1
    rounds = size + 6
    substitute = lambda w: _BOX[w >> 24] << 24 | _BOX[w >> 16 & 255] << 16 | _BOX[w >> 8 & 255] << 8 | _BOX[w & 255]  # noqa: E731
    for i in range(size, 4 * (rounds + 1)):
        w = words[-1]
        if i % size == 0:
            w = substitute((w << 8 | w >> 24) & 0xFFFFFFFF) ^ r << 24
            r = _double(r)
        elif size > 6 and i % size == 4:
            w = substitute(w)
        words.append(words[i - size] ^ w)
    return words


def _round_keys(key: bytes) -> list[int]:
    words, (m0, m1, m2, m3) = _expand(key), _MIX
    rounds = len(words) // 4 - 1
    for i in range(4, 4 * rounds):
        w = words[i]
        words[i] = m0[_BOX[w >> 24]] ^ m1[_BOX[w >> 16 & 255]] ^ m2[_BOX[w >> 8 & 255]] ^ m3[_BOX[w & 255]]
    return [w for n in range(rounds, -1, -1) for w in words[4 * n : 4 * n + 4]]


def decrypt(data: bytes, key: bytes, start: bytes) -> bytes:
    """The data without its padding. Raises ValueError if the padding is wrong, which usually means that the key is."""
    if not data or len(data) % 16:
        raise ValueError("The data isn't a whole number of blocks.")
    k, b = _round_keys(key), _BACK
    m0, m1, m2, m3 = _MIX
    k0, k1, k2, k3 = k[:4]
    middle, (e0, e1, e2, e3) = [tuple(k[i : i + 4]) for i in range(4, len(k) - 4, 4)], k[-4:]
    p0, p1, p2, p3 = struct.unpack(">4I", start)
    out = []
    for c0, c1, c2, c3 in struct.iter_unpack(">4I", data):
        s0, s1, s2, s3 = c0 ^ k0, c1 ^ k1, c2 ^ k2, c3 ^ k3
        for r0, r1, r2, r3 in middle:
            s0, s1, s2, s3 = (
                m0[s0 >> 24] ^ m1[s3 >> 16 & 255] ^ m2[s2 >> 8 & 255] ^ m3[s1 & 255] ^ r0,
                m0[s1 >> 24] ^ m1[s0 >> 16 & 255] ^ m2[s3 >> 8 & 255] ^ m3[s2 & 255] ^ r1,
                m0[s2 >> 24] ^ m1[s1 >> 16 & 255] ^ m2[s0 >> 8 & 255] ^ m3[s3 & 255] ^ r2,
                m0[s3 >> 24] ^ m1[s2 >> 16 & 255] ^ m2[s1 >> 8 & 255] ^ m3[s0 & 255] ^ r3,
            )
        out += (
            (b[s0 >> 24] << 24 | b[s3 >> 16 & 255] << 16 | b[s2 >> 8 & 255] << 8 | b[s1 & 255]) ^ e0 ^ p0,
            (b[s1 >> 24] << 24 | b[s0 >> 16 & 255] << 16 | b[s3 >> 8 & 255] << 8 | b[s2 & 255]) ^ e1 ^ p1,
            (b[s2 >> 24] << 24 | b[s1 >> 16 & 255] << 16 | b[s0 >> 8 & 255] << 8 | b[s3 & 255]) ^ e2 ^ p2,
            (b[s3 >> 24] << 24 | b[s2 >> 16 & 255] << 16 | b[s1 >> 8 & 255] << 8 | b[s0 & 255]) ^ e3 ^ p3,
        )
        p0, p1, p2, p3 = c0, c1, c2, c3
    plain = struct.pack(f">{len(out)}I", *out)
    size = plain[-1]
    if not 1 <= size <= 16 or plain[-size:] != bytes([size]) * size:
        raise ValueError("The padding is wrong.")
    return plain[:-size]


def encrypt(data: bytes, key: bytes, start: bytes) -> bytes:
    size = 16 - len(data) % 16
    k, b, (m0, m1, m2, m3) = _expand(key), _BOX, _forward()
    k0, k1, k2, k3 = k[:4]
    middle, (e0, e1, e2, e3) = [tuple(k[i : i + 4]) for i in range(4, len(k) - 4, 4)], k[-4:]
    p0, p1, p2, p3 = struct.unpack(">4I", start)
    out = []
    for d0, d1, d2, d3 in struct.iter_unpack(">4I", data + bytes([size]) * size):
        s0, s1, s2, s3 = d0 ^ p0 ^ k0, d1 ^ p1 ^ k1, d2 ^ p2 ^ k2, d3 ^ p3 ^ k3
        for r0, r1, r2, r3 in middle:
            s0, s1, s2, s3 = (
                m0[s0 >> 24] ^ m1[s1 >> 16 & 255] ^ m2[s2 >> 8 & 255] ^ m3[s3 & 255] ^ r0,
                m0[s1 >> 24] ^ m1[s2 >> 16 & 255] ^ m2[s3 >> 8 & 255] ^ m3[s0 & 255] ^ r1,
                m0[s2 >> 24] ^ m1[s3 >> 16 & 255] ^ m2[s0 >> 8 & 255] ^ m3[s1 & 255] ^ r2,
                m0[s3 >> 24] ^ m1[s0 >> 16 & 255] ^ m2[s1 >> 8 & 255] ^ m3[s2 & 255] ^ r3,
            )
        p0 = (b[s0 >> 24] << 24 | b[s1 >> 16 & 255] << 16 | b[s2 >> 8 & 255] << 8 | b[s3 & 255]) ^ e0
        p1 = (b[s1 >> 24] << 24 | b[s2 >> 16 & 255] << 16 | b[s3 >> 8 & 255] << 8 | b[s0 & 255]) ^ e1
        p2 = (b[s2 >> 24] << 24 | b[s3 >> 16 & 255] << 16 | b[s0 >> 8 & 255] << 8 | b[s1 & 255]) ^ e2
        p3 = (b[s3 >> 24] << 24 | b[s0 >> 16 & 255] << 16 | b[s1 >> 8 & 255] << 8 | b[s2 & 255]) ^ e3
        out += (p0, p1, p2, p3)
    return struct.pack(f">{len(out)}I", *out)
