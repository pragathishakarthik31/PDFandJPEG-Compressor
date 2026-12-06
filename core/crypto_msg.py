"""Crypto Message: turns a password into a harmless-looking pseudo-word that
can only be decoded with an agreed keyword (shared over a different channel).

keyword -> PBKDF2 key -> HMAC-SHA256 keystream (XOR) + 2-byte integrity tag
-> 6-bit groups -> consonant+vowel syllables.
"""
import hashlib
import hmac
import os

CONS = "bdfghklmnprstvwz"  # 16
VOW = "aeio"              # 4  -> 64 syllables = 6 bits each
MIN_BLOCK = 16
MAX_PW = 80
_SALT = b"CryptoMessage/v1"


def _keys(keyword):
    kw = " ".join((keyword or "").strip().casefold().split())
    if len(kw) < 3:
        raise ValueError("Common keyword must be at least 3 characters")
    k = hashlib.pbkdf2_hmac("sha256", kw.encode("utf-8"), _SALT, 200_000, 64)
    return k[:32], k[32:]


def _stream(key, nonce, n):
    out, ctr = b"", 0
    while len(out) < n:
        out += hmac.new(key, nonce + ctr.to_bytes(4, "big"), hashlib.sha256).digest()
        ctr += 1
    return out[:n]


def _to_syllables(blob):
    bits = "".join(f"{b:08b}" for b in blob)
    bits += "0" * (-len(bits) % 6)
    return [CONS[int(bits[i:i + 6], 2) >> 2] + VOW[int(bits[i:i + 6], 2) & 3]
            for i in range(0, len(bits), 6)]


def _from_syllables(text):
    s = "".join(ch for ch in text.lower() if ch.isalpha())
    if len(s) % 2:
        raise ValueError("That is not a valid cryptic word")
    bits = ""
    for i in range(0, len(s), 2):
        c, v = s[i], s[i + 1]
        if c not in CONS or v not in VOW:
            raise ValueError("That is not a valid cryptic word")
        bits += f"{(CONS.index(c) << 2) | VOW.index(v):06b}"
    return bytes(int(bits[i:i + 8], 2) for i in range(0, len(bits) - len(bits) % 8, 8))


def encode(password, keyword):
    pw = (password or "").encode("utf-8")
    if not pw:
        raise ValueError("Enter a password to hide")
    if len(pw) > MAX_PW:
        raise ValueError(f"Password too long (max {MAX_PW} bytes)")
    ek, mk = _keys(keyword)
    size = max(MIN_BLOCK, 1 + len(pw))
    size += -size % 4
    plain = bytes([len(pw)]) + pw
    plain += os.urandom(size - len(plain))
    nonce = os.urandom(2)
    ct = bytes(a ^ b for a, b in zip(plain, _stream(ek, nonce, size)))
    tag = hmac.new(mk, nonce + ct, hashlib.sha256).digest()[:2]
    syl = _to_syllables(nonce + ct + tag)
    words = ["".join(syl[i:i + 4]).capitalize() for i in range(0, len(syl), 4)]
    return " ".join(words)


def decode(cryptic, keyword):
    blob = _from_syllables(cryptic)
    if len(blob) < 2 + MIN_BLOCK + 2:
        raise ValueError("That cryptic word is too short")
    nonce, ct, tag = blob[:2], blob[2:-2], blob[-2:]
    ek, mk = _keys(keyword)
    if not hmac.compare_digest(hmac.new(mk, nonce + ct, hashlib.sha256).digest()[:2], tag):
        raise ValueError("Wrong common keyword, or the cryptic word was altered/mistyped")
    plain = bytes(a ^ b for a, b in zip(ct, _stream(ek, nonce, len(ct))))
    n = plain[0]
    if n + 1 > len(plain):
        raise ValueError("Wrong common keyword, or the cryptic word was altered/mistyped")
    return plain[1:1 + n].decode("utf-8")
