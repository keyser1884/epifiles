"""Boils a table down to one fingerprint, so the answers from Microsoft's driver fit in a small file."""
import hashlib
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


def digest(rows):
    """The order of rows doesn't matter, since the driver doesn't promise one."""
    lines = sorted(repr([(k, plain(r[k])) for k in sorted(r)]) for r in rows)
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()[:20]
