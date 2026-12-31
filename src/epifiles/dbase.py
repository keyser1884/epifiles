"""dBase files (.dbf), which Epi Info, GIS programs and older health systems exchange."""
from __future__ import annotations

import struct
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from .model import Field, FileError, Project, decode, number
from .saving import as_text, columns, digits, finite, one_table, rename, without_numbering
from .tables import headings, make_form

_KINDS = {"C": "text", "N": "number", "F": "number", "D": "date", "L": "yes/no", "M": "multiline", "I": "number", "B": "number", "Y": "number", "T": "datetime", "@": "datetime", "+": "number", "O": "number", "V": "text", "W": "text"}
# The code page byte. Anything else is worked out from the text
_PAGES = {0x01: "cp437", 0x02: "cp850", 0x03: "cp1252", 0x57: "cp1252", 0x64: "cp852", 0x65: "cp866", 0x66: "cp865", 0x6A: "cp737", 0x6B: "cp857", 0x78: "cp950", 0x79: "cp949", 0x7A: "cp936", 0x7B: "cp932", 0x7C: "cp874",
          0x7D: "cp1255", 0x7E: "cp1256", 0xC8: "cp1250", 0xC9: "cp1251", 0xCA: "cp1254", 0xCB: "cp1253", 0xCC: "cp1257"}


def read(path, encoding: str | None = None) -> Project:
    path = Path(path)
    data = path.read_bytes()
    damaged = FileError(f"{path.name} isn't a dBase file, or it's damaged.")
    if len(data) < 33 or data[0] & 7 not in (2, 3, 4, 5, 0) or data[0] not in (2, 3, 4, 5, 0x30, 0x31, 0x32, 0x43, 0x63, 0x83, 0x8B, 0x8C, 0xCB, 0xF5, 0xFB):
        raise damaged
    count, start, size = struct.unpack_from("<IHH", data, 4)
    if data[15]:
        raise FileError(f"{path.name} is encrypted, which isn't supported.")
    if encoding is None:
        encoding = _PAGES.get(data[29])
        said = next((p for p in path.parent.iterdir() if p.stem.lower() == path.stem.lower() and p.suffix.lower() == ".cpg"), None)  # GIS programs put it here
        if said:
            name = said.read_text("ascii", "replace").strip().lower()
            encoding = {"65001": "utf-8"}.get(name, f"cp{name}" if name.isdigit() else name)
            try:
                "".encode(encoding)
            except LookupError:
                encoding = None
    long_names = data[0] == 0x8C or data[0] == 4 and _is_level_7(data, size)  # some programs use 4 for dBase IV
    shape, at = [], 68 if long_names else 32
    while at + 32 <= min(start, len(data)) and data[at] not in (0x0D, 0x0A, 0):
        if long_names:
            shape.append((data[at : at + 32], data[at + 32 : at + 33], data[at + 33], data[at + 34]))
            at += 48
        else:
            shape.append((data[at : at + 11], data[at + 11 : at + 12], data[at + 16], data[at + 17]))
            at += 32
    if not shape or start < 33 or size < 1:
        raise damaged
    fields, places, offset = [], [], 1
    names = headings([decode(n.split(b"\0")[0], encoding) for n, *_ in shape])
    for name, (_, code, width, decimals) in zip(names, shape):
        code = code.decode("latin-1")
        if code == "C":
            width, decimals = width + 256 * decimals, 0  # longer than 255 characters
        if code not in ("0", "G", "P", "Q"):
            if not width:
                raise damaged
            fields.append(Field(name, "", _KINDS.get(code, "text"), page=1, max_length=width if code == "C" else None, details={"code": code, "width": width, "decimals": decimals}))
            places.append((code, offset, width))
        offset += width
    if offset > size:
        raise damaged
    memo = _Memo(path, data[0], encoding)
    rows, odd = [], {}
    for n in range(count):
        row = data[start + n * size : start + (n + 1) * size]
        if len(row) < size:
            break
        if row[:1] == b"*":
            continue
        answers = []
        for f, (code, where, width) in zip(fields, places):
            raw = row[where : where + width]
            blank = long_names and (code == "@" or code in "I+" and not any(raw))  # a real 0 has its first bit set
            if long_names and code in "I+" and len(raw) == 4 and any(raw):  # the first bit is 0 for negative numbers
                raw = struct.pack("<i", struct.unpack(">I", raw)[0] - 2**31)
            v, understood = (None, True) if blank else _answer(code, raw, encoding, memo, f.details["decimals"])
            if not understood:
                odd.setdefault(f.name, []).append(n + 1)
            answers.append(v)
        rows.append(answers)
    form = make_form(path.stem, fields, rows)
    form.notes = [f"{name} has {len(where)} answers that don't fit its type, left as text. The first is in record {where[0]}." for name, where in odd.items()] + memo.notes
    unsure = [f.name for f, (code, _, _) in zip(fields, places) if long_names and code == "O"]
    unread = [f.name for f, (code, _, _) in zip(fields, places) if long_names and code == "@"]
    if unread:
        form.notes.append(f"dBase 7's documentation doesn't say exactly how dates with a time are stored, so these weren't read: {', '.join(unread)}.")
    if unsure:
        form.notes.append(f"dBase 7's documentation doesn't say exactly how these are stored, so check them: {', '.join(unsure)}.")
    whole = max(0, len(data) - start) // size
    if whole < count:
        form.notes.append(f"The file says it has {count} records, but it ends after {whole}.")
    project = Project(path, [form])
    project.format = "dBase"
    return project


def _is_level_7(data: bytes, size: int) -> bool:
    """Whether the longer column descriptions of dBase 7 add up to the length of a record."""
    at, total = 68, 1
    while at + 48 <= len(data) and data[at] not in (0x0D, 0):
        total, at = total + data[at + 33], at + 48
    return at > 68 and total == size


def _answer(code, raw, encoding, memo, decimals):
    if code in "BOIY+T@" and raw == b" " * len(raw):  # FoxPro fills blank ones with spaces
        return None, True
    if code in "BOIY+T@" and not (code == "B" and len(raw) == 10):
        if len(raw) == 4:
            v = struct.unpack("<i", raw)[0]
            return (v or None if code == "+" else v), True
        if code in "T@":
            days, ms = struct.unpack("<II", raw[:8])
            return (datetime(1, 1, 1) + timedelta(days=days - 1721426, milliseconds=ms), True) if days >= 1721426 else (None, True)
        return (struct.unpack("<q", raw)[0] / 10000 if code == "Y" else struct.unpack("<d", raw)[0]), True
    if code in "MW":
        return memo.text(raw), True
    text = decode(raw.rstrip(b"\0"), encoding)
    s = text.strip().strip("\0")
    if code == "C" or code == "V":
        return text.rstrip(" \0") or None, True
    if not s or code in "NF" and set(s) <= {"*"} or code == "D" and s == "00000000" or code == "L" and s == "?":
        return None, True
    v = None
    if code in "NF":
        v = number(s.replace(",", "."))
    elif code == "D":
        try:
            v = datetime.strptime(s, "%Y%m%d").date()
        except ValueError:
            pass
    elif code == "L":
        v = {"T": True, "Y": True, "F": False, "N": False}.get(s.upper())
    return (s, False) if v is None else (v, True)


class _Memo:
    """Long text is in a second file, .dbt or .fpt."""

    def __init__(self, path, version, encoding):
        self.encoding, self.notes = encoding, []
        found = {p.suffix.lower(): p for p in path.parent.iterdir() if p.stem.lower() == path.stem.lower()}
        first, second = (".dbt", ".fpt") if version in (0x83, 0x8B, 0xCB, 0x7B) else (".fpt", ".dbt")
        file = found.get(first) or found.get(second)
        self.data = file.read_bytes() if file else None
        self.kind = "fox" if file and file.suffix.lower() == ".fpt" else "4" if version in (0x8B, 0xCB, 0x63, 0x43, 4, 0x8C) else "3"
        self.block = 512
        if self.data and self.kind != "3":
            self.block = struct.unpack_from(">H" if self.kind == "fox" else "<H", self.data, 6 if self.kind == "fox" else 20)[0] or (1 if self.kind == "fox" else 512)

    def text(self, raw):
        at = struct.unpack("<I", raw)[0] if len(raw) == 4 else number(raw.decode("latin-1")) or 0
        if not at:
            return None
        if self.data is None:
            self.notes = ["Long text is kept in a second file, .dbt or .fpt, which isn't there."]
            return None
        at *= self.block
        if self.kind == "3":
            return decode(self.data[at:].split(b"\x1a")[0], self.encoding) or None
        size = struct.unpack_from(">I" if self.kind == "fox" else "<I", self.data, at + 4)[0]
        body = self.data[at + 8 : at + 8 + size] if self.kind == "fox" else self.data[at + 8 : at + size]
        return decode(body.rstrip(b"\0"), self.encoding) or None


def write(project, path, form=None, deleted=False):
    notes = []
    table = without_numbering(one_table(project, path, form, deleted), project)
    cols = finite(columns(table, notes), table, notes)
    names = rename(cols, 10, notes, "dBase", upper=True)
    if not cols or len(cols) > 255:
        raise FileError(f"{table.name} has {len(cols)} columns, and a dBase file can have from 1 to 255.")
    if any(c.choices for c in cols):
        notes.append("dBase files hold the answers but not what the questions or codes mean.")
    shape, made, memos, used = [], [], [b"\0" * 512], 1
    for c in cols:
        kind, decimals = {"number": "N", "date": "D", "yes/no": "L"}.get(c.kind, "C"), 0
        values = c.values
        if kind == "N":
            whole = all(v is None or isinstance(v, int) or v.is_integer() for v in values)
            texts = [None if v is None else str(int(v)) if whole or isinstance(v, int) else repr(v) for v in values]
            if not whole and any(t and "e" in t for t in texts):
                texts = [None if v is None else digits(v) for v in values]
            decimals = 0 if whole else max(len(t.partition(".")[2]) for t in texts if t)
            decimals = min(decimals, 15)
            cells = [b"" if t is None else (t if whole else f"{Decimal(repr(v)):.{decimals}f}").encode() for t, v in zip(texts, values)]
            width = max([1, *map(len, cells)])
            if width > 20 or any(v is not None and number(x.decode()) != v for v, x in zip(values, cells)):
                notes.append(f"{c.name} has numbers too long or too small for dBase, so it was written as text.")
                kind, decimals, values = "C", 0, [None if v is None else str(v) for v in values]
            else:
                cells = [x.rjust(width) for x in cells]
        if kind == "D":
            cells, width = [b" " * 8 if v is None else b"%04d%02d%02d" % (v.year, v.month, v.day) for v in values], 8
        elif kind == "L":
            cells, width = [b"?" if v is None else b"T" if v else b"F" for v in values], 1
        elif kind == "C":
            cells = [as_text(v).encode("utf-8", "replace") for v in values]
            width = max([1, *map(len, cells)])
            if width > 254 or any(b"\n" in x for x in cells):
                kind, width, places = "M", 10, []
                for x in cells:
                    places.append(b"%10d" % used if x else b" " * 10)
                    if x:
                        x = x.replace(b"\x1a", b" ") + b"\x1a\x1a"
                        memos.append(x + b"\0" * (-len(x) % 512))
                        used += len(memos[-1]) // 512
                cells = places
            else:
                cells = [x.ljust(width) for x in cells]
        shape.append((kind, width, decimals))
        made.append(cells)
    size = 1 + sum(w for _, w, _ in shape)
    if size > 65_500:
        raise FileError(f"{table.name}'s records are too long for a dBase file.")
    today = date.today()
    count = len(cols[0].values)
    out = bytearray(struct.pack("<4BIHH20x", 0x83 if len(memos) > 1 else 3, today.year - 1900, today.month, today.day, count, 33 + 32 * len(cols), size))
    for name, (kind, width, decimals) in zip(names, shape):
        out += struct.pack("<11sc4xBB14x", name.encode(), kind.encode(), width, decimals)
    out += b"\r"
    for i in range(count):
        out += b" " + b"".join(cells[i] for cells in made)
    path = Path(path)
    path.with_suffix(".fpt").unlink(missing_ok=True)  # what the file being replaced had
    path.with_suffix(".dbt").unlink(missing_ok=True)
    path.write_bytes(out + b"\x1a")
    path.with_suffix(".cpg").write_text("UTF-8", "ascii")
    if len(memos) > 1:
        whole = b"".join(memos)
        path.with_suffix(".dbt").write_bytes(struct.pack("<I", len(whole) // 512) + whole[4:])
        notes.append(f"Long text is in {path.with_suffix('.dbt').name}, which has to stay next to {path.name}.")
    return notes
