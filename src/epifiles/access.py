"""Reads Access databases (Access 97 and later, .mdb and .accdb) without Access or its driver. It never writes.

The layout follows the notes published by the mdbtools project. A file is made of pages, 4096 bytes each, or 2048 in
Access 97. Each table has a definition page that lists its columns and points to a map of the pages holding its rows.
"""
from __future__ import annotations

import codecs
import math
import struct
import uuid
from collections import namedtuple
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

from .model import FileError, NoSuchName, PasswordError, guarded

# Where things are on a page. The second group is in a table's definition, and the third in what it says about a column.
_Layout = namedtuple("_Layout", "page rows  columns indexes owned start index_size  column_size number variable_at flags fixed_at length")
_ACCESS_97 = _Layout(2048, 8, 25, 31, 35, 43, 8, 18, 1, 3, 13, 14, 16)
_ACCESS_2000 = _Layout(4096, 12, 45, 51, 55, 63, 12, 25, 5, 7, 15, 21, 23)
BOOL, BYTE, INT, LONG, MONEY, FLOAT, DOUBLE, DATE, BINARY, TEXT, OLE, MEMO, GUID, NUMERIC, BIGINT = 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 15, 16, 19
_SIMPLE = {BYTE: struct.Struct("<B"), INT: struct.Struct("<h"), LONG: struct.Struct("<i"), FLOAT: struct.Struct("<f"), DOUBLE: struct.Struct("<d"), BIGINT: struct.Struct("<q")}
_READABLE = {*_SIMPLE, BOOL, MONEY, DATE, BINARY, TEXT, OLE, MEMO, GUID, NUMERIC}
_DAY_0 = datetime(1899, 12, 30)


def _shortest(v: float) -> float:
    """33.594 in four bytes is 33.59400177 in eight. This gives the number that was typed, as Access and Epi Info do."""
    stored = struct.pack("<f", v)
    for places in range(6, 9):
        short = float(f"{v:.{places}g}")
        try:
            if struct.pack("<f", short) == stored:
                return short
        except OverflowError:  # rounding up the largest one goes too far
            continue
    return float(f"{v:.9g}")


_u16 = struct.Struct("<H").unpack_from
_u32 = struct.Struct("<I").unpack_from


# Windows keeps a byte that its code page has no character for, rather than calling it an error
codecs.register_error("epifiles.keep", lambda e: (e.object[e.start : e.end].decode("latin-1"), e.end))


def _rc4(key: bytes, data: bytes) -> bytes:
    s, j = list(range(256)), 0
    for i in range(256):
        j = (j + s[i] + key[i % len(key)]) & 255
        s[i], s[j] = s[j], s[i]
    out, i, j = bytearray(data), 0, 0
    for n in range(len(out)):
        i = (i + 1) & 255
        j = (j + s[i]) & 255
        s[i], s[j] = s[j], s[i]
        out[n] ^= s[(s[i] + s[j]) & 255]
    return bytes(out)


def _text(raw: bytes) -> str:
    """Text is UTF-16. If it starts FF FE, runs of characters are stored in one byte each, and a zero byte switches."""
    if raw[:2] != b"\xff\xfe":
        return raw[: len(raw) & ~1].decode("utf-16-le", "replace")
    out, i, short = bytearray(), 2, True
    while i < len(raw):
        if raw[i] == 0:
            short, i = not short, i + 1
        elif short:
            end = raw.find(b"\0", i)
            end = len(raw) if end < 0 else end
            out += raw[i:end].decode("latin-1").encode("utf-16-le")
            i = end
        else:
            out += raw[i : i + 2]
            i += 2
    return out[: len(out) & ~1].decode("utf-16-le", "replace")


def _date(days: float) -> datetime | None:
    """Days since 30 December 1899. Before that, the whole part counts back but the fraction is still the time of day."""
    whole = int(days)
    try:
        return _DAY_0 + timedelta(days=whole, seconds=round(abs(days - whole) * 86400))
    except (OverflowError, ValueError):
        return None


def _readable(c) -> bool:
    # The type given for a calculated column isn't always the type of its answers, so they can't be trusted
    return c.type in _READABLE and not c.calculated


class Column:
    __slots__ = ("name", "type", "number", "variable", "fixed_at", "variable_at", "length", "scale", "calculated")

    def __repr__(self):
        return f"Column({self.name!r}, type={self.type})"


class AccessFile:
    """An open Access database. tables lists the names, and rows(name) gives one dictionary per record."""

    @guarded
    def __init__(self, path, password: str | None = None, data: bytes | None = None):
        """data is the database itself, if it came from inside another file. path is then only used for its name."""
        self.path = Path(path)
        self._data = self.path.read_bytes() if data is None else data
        if self._data[4:19] not in (b"Standard Jet DB", b"Standard ACE DB"):
            raise FileError(f"{self.path.name} isn't an Access database.")
        self._old = self._data[0x14] == 0
        self._at = _ACCESS_97 if self._old else _ACCESS_2000
        self._key = 0
        self._unlock(password)
        self._pages: dict[int, bytes] = {}
        self._definitions: dict[int, tuple[list[Column], int]] = {}
        self._catalog: dict[str, int] = {}
        self.linked: list[str] = []
        for r in self._read(2):
            if r["Type"] == 1 and not r["Flags"] & 0x80000002:
                self._catalog[r["Name"]] = r["Id"] & 0xFFFFFF
            elif r["Type"] in (4, 6):
                self.linked.append(r["Name"])
        self._lower = {n.lower(): n for n in self._catalog}

    def _unlock(self, password):
        header = _rc4(struct.pack("<I", 0x6B39DAC7), self._data[0x18 : 0x18 + 128])
        at = lambda offset, size: header[offset - 0x18 : offset - 0x18 + size]  # noqa: E731
        if self._data[0x14] > 1 and any(self._data[0x299:0x29B]):  # the length of the encryption details
            raise FileError(f"{self.path.name} is encrypted by Access 2007 or later, which isn't supported.")
        self._key = _u32(at(0x3E, 4))[0]
        if self._old:
            self._encoding = f"cp{_u16(at(0x3C, 2))[0]}"
            try:
                codecs.lookup(self._encoding)
            except LookupError:
                self._encoding = "cp1252"
            stored = at(0x42, 20).split(b"\0")[0].decode(self._encoding, "replace")
        else:
            # The password is hidden with the date the file was made
            mask = struct.pack("<I", int(struct.unpack("<d", at(0x72, 8))[0]) & 0xFFFFFFFF)
            stored = bytes(b ^ mask[i % 4] for i, b in enumerate(at(0x42, 40))).decode("utf-16-le", "replace").split("\0")[0]
        if stored and stored != password:
            raise PasswordError(f"{self.path.name} has a password." if password is None else f"That isn't the password for {self.path.name}.")

    @property
    def tables(self) -> list[str]:
        return list(self._catalog)

    def __contains__(self, name: str) -> bool:
        return name.lower() in self._lower

    @guarded
    def columns(self, table: str) -> list[Column]:
        """The columns that rows() returns."""
        return [c for c in self._definition(self._find(table))[0] if _readable(c)]

    @guarded
    def unsupported(self, table: str) -> list[str]:
        """The names of any columns that rows() leaves out: calculated columns, attachments, multiple-value lists and types this library doesn't know."""
        return [c.name for c in self._definition(self._find(table))[0] if not _readable(c)]

    @guarded
    def rows(self, table: str) -> list[dict]:
        return self._read(self._find(table))

    def _find(self, table: str) -> int:
        try:
            return self._catalog[self._lower[table.lower()]]
        except KeyError:
            raise NoSuchName(f"{self.path.name} has no table called {table}.") from None

    def _page(self, n: int) -> bytes:
        size = self._at.page
        if not self._key:
            page = self._data[n * size : (n + 1) * size]
        elif n in self._pages:
            page = self._pages[n]
        else:
            page = self._pages[n] = _rc4(struct.pack("<I", self._key ^ n), self._data[n * size : (n + 1) * size])
        if len(page) < size:
            raise FileError(f"{self.path.name} is damaged or incomplete: page {n} is missing.")
        return page

    def _row(self, page: bytes, n: int) -> tuple[bytes, int]:
        """The bytes of one row, and its flags: 0x8000 is deleted, 0x4000 means it was moved."""
        at = self._at.rows + 2 * n
        start = _u16(page, at + 2)[0]
        end = _u16(page, at)[0] & 0x1FFF if n else self._at.page
        return page[start & 0x1FFF : end], start & 0xC000

    def _follow(self, pointer: int) -> bytes:
        return self._row(self._page(pointer >> 8), pointer & 255)[0]

    def _definition(self, page: int) -> tuple[list[Column], int]:
        if page in self._definitions:
            return self._definitions[page]
        d = self._page(page)
        if d[0] != 2:
            raise FileError(f"{self.path.name} is damaged: a table's definition isn't where it should be.")
        following, seen = _u32(d, 4)[0], {page}
        while following:
            if following in seen:
                raise FileError(f"{self.path.name} is damaged: a table's definition goes round in a circle.")
            seen.add(following)
            more = self._page(following)
            d += more[8:]
            following = _u32(more, 4)[0]
        L = self._at
        count, indexes, owned = _u16(d, L.columns)[0], _u32(d, L.indexes)[0], _u32(d, L.owned)[0]
        at, columns = L.start + L.index_size * indexes, []
        for i in range(count):
            c, b = Column(), at + L.column_size * i
            c.type, c.number, c.variable_at = d[b], _u16(d, b + L.number)[0], _u16(d, b + L.variable_at)[0]
            c.scale, c.variable, c.fixed_at, c.length = d[b + 12], not d[b + L.flags] & 1, _u16(d, b + L.fixed_at)[0], _u16(d, b + L.length)[0]
            c.calculated = not self._old and bool(d[b + 16] & 0xC0)
            columns.append(c)
        at += L.column_size * count
        for c in columns:
            size, at = (d[at], at + 1) if self._old else (_u16(d, at)[0], at + 2)
            c.name = d[at : at + size].decode(self._encoding if self._old else "utf-16-le")
            at += size
        self._definitions[page] = columns, owned
        return columns, owned

    def _owned(self, table: int, pointer: int):
        """The numbers of the pages that hold a table's rows."""
        usage, maps = self._follow(pointer), []
        if usage[0] == 0:
            maps.append((_u32(usage, 1)[0], usage[5:]))
        else:
            for i in range((len(usage) - 1) // 4):
                p = _u32(usage, 1 + 4 * i)[0]
                if p:
                    maps.append((i * (self._at.page - 4) * 8, self._page(p)[4:]))
        for first, bits in maps:
            for i, byte in enumerate(bits):
                if byte:
                    for b in range(8):
                        if byte >> b & 1:
                            yield first + 8 * i + b

    def _read(self, table: int) -> list[dict]:
        try:
            return self._read_rows(table)
        except FileError:
            raise
        except (struct.error, IndexError, ValueError, OverflowError):
            raise FileError(f"{self.path.name} is damaged, and part of it can't be read.") from None

    def _read_rows(self, table: int) -> list[dict]:
        columns, owned = self._definition(table)
        out = []
        for n in self._owned(table, owned):
            page = self._page(n)
            if page[0] != 1 or _u32(page, 4)[0] != table:
                continue
            for i in range(_u16(page, self._at.rows)[0]):
                row, flags = self._row(page, i)
                if flags & 0x8000:
                    continue
                if flags & 0x4000:
                    row = self._follow(_u32(row)[0])
                out.append(self._record(row, columns))
        return out

    def _record(self, row: bytes, columns: list[Column]) -> dict:
        count, first = (row[0], 1) if self._old else (_u16(row)[0], 2)
        nulls = len(row) - (count + 7) // 8
        # Rows with no variable-length columns leave this part out
        variable, ends = 0, ()
        if any(c.variable for c in columns):
            variable, ends = self._variable(row, nulls)
        out = {}
        for c in columns:
            if not _readable(c):
                continue
            present = c.number < count and row[nulls + (c.number >> 3)] >> (c.number & 7) & 1
            if c.type == BOOL:
                out[c.name] = bool(present)
            elif not present:
                out[c.name] = None
            elif c.variable:
                if c.variable_at >= variable:
                    out[c.name] = None
                    continue
                out[c.name] = self._value(c, row[ends[c.variable_at] : ends[c.variable_at + 1]])
            else:
                out[c.name] = self._value(c, row[first + c.fixed_at : first + c.fixed_at + c.length])
        return out

    def _variable(self, row: bytes, nulls: int) -> tuple[int, list[int]]:
        """How many variable-length values a row has, and where each one starts, with the end of the last."""
        if not self._old:
            count = _u16(row, nulls - 2)[0]
            return count, [_u16(row, nulls - 4 - 2 * i)[0] for i in range(count + 1)]
        # Access 97 keeps these in one byte each. In a row over 256 bytes, a list of jumps says which are 256 further on
        count, jumps = row[nulls - 1], (len(row) - 1) // 256
        at = nulls - 2 - jumps
        if (at - count) // 256 < jumps:
            jumps -= 1  # the last one is there but not used
        starts, used = [], 0
        for i in range(count + 1):
            while used < jumps and row[nulls - 2 - used] == i:
                used += 1
            starts.append(row[at - i] + 256 * used)
        return count, starts

    def _decode(self, raw: bytes) -> str:
        return raw.decode(self._encoding, "epifiles.keep") if self._old else _text(raw)

    def _value(self, c: Column, raw: bytes):
        if c.type == TEXT:
            return self._decode(raw)
        if c.type in _SIMPLE:
            v = _SIMPLE[c.type].unpack_from(raw)[0]
            return _shortest(v) if c.type == FLOAT and math.isfinite(v) else v
        if c.type == DATE:
            return _date(struct.unpack_from("<d", raw)[0])
        if c.type == MEMO:
            return self._decode(self._long(raw))
        if c.type == OLE:
            return self._long(raw)
        if c.type == GUID:
            return uuid.UUID(bytes_le=raw[:16])
        if c.type == MONEY:
            return Decimal(struct.unpack_from("<q", raw)[0]).scaleb(-4)
        if c.type == NUMERIC:
            digits = 0
            for part in struct.unpack_from("<4I", raw, 1):
                digits = digits << 32 | part
            return Decimal(-digits if raw[0] else digits).scaleb(-c.scale)
        return raw

    def _long(self, raw: bytes) -> bytes:
        """Long text and pictures are stored in the row, in one other place, or as a chain of pieces."""
        if len(raw) < 12:
            return b""
        size, pointer = _u32(raw)[0], _u32(raw, 4)[0]
        size, kind = size & 0x3FFFFFFF, size >> 30
        if kind & 2:
            return raw[12 : 12 + size]
        if kind & 1:
            return self._follow(pointer)[:size]
        if size > len(self._data):
            raise FileError(f"{self.path.name} is damaged: a long answer is longer than the file.")
        out, seen = bytearray(), set()
        while pointer and len(out) < size:
            piece = self._follow(pointer)
            if len(piece) <= 4 or pointer in seen:
                raise FileError(f"{self.path.name} is damaged: part of a long answer is missing.")
            seen.add(pointer)
            out += piece[4:]
            pointer = _u32(piece)[0]
        return bytes(out[:size])
