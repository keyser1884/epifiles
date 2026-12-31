"""Boils a table down to one fingerprint, so the answers from Microsoft's driver fit in a small file."""
import hashlib
import struct
import uuid
from decimal import Decimal


def plain(v):
    if isinstance(v, uuid.UUID):
        return str(v).upper()
    if isinstance(v, str) and len(v) == 38 and v[0] == "{" and v[-1] == "}":
        return v[1:-1].upper()
    if isinstance(v, (bytes, bytearray)):
        return bytes(v).hex()
    if isinstance(v, Decimal):
        return str(v.normalize() + 0)
    if isinstance(v, bool):
        return int(v)
    return v


def as_the_driver_does(db, table, rows):
    """Microsoft's driver gives numbers kept in four bytes as 33.59400177 instead of the 33.594 that was typed."""
    short = [c.name for c in db.columns(table) if c.type == 6]
    widen = lambda v: v if v is None else struct.unpack("<f", struct.pack("<f", v))[0]  # noqa: E731
    return [{k: widen(v) if k in short else v for k, v in r.items()} for r in rows]


def digest(rows):
    """The order of rows doesn't matter, since the driver doesn't promise one."""
    lines = sorted(repr([(k, plain(r[k])) for k in sorted(r)]) for r in rows)
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()[:20]
