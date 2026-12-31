"""Reads the values in an Excel workbook (.xlsx), which is a zip of XML files. Formulas give the answer last saved."""
from __future__ import annotations

import io
import re
import zipfile
import zlib
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

from .model import FileError, check_size, read_xml, xml_parts

_BLANK = 2_000_000  # cells a workbook can have however few are filled in
_DATES = {*range(14, 23), *range(27, 37), *range(45, 48), *range(50, 59)}  # the built-in formats that show a date or time


def read(path, formulas: bool = False, errors: dict | None = None) -> dict[str, list[list]]:
    """Every worksheet by name, as rows of text, numbers, dates, True or False, and None. Trailing blanks are left out.

    With formulas, a cell with one gives the formula itself, such as =A1+1. errors is filled with how many cells in each column of each
    sheet have an error, such as #REF!, instead of an answer.
    """
    path = Path(path)
    try:
        data = path.read_bytes()
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            check_size(path, sum(i.file_size for i in z.infolist()), len(data))
            return _Workbook(path, z, formulas, errors).sheets()
    except (zipfile.BadZipFile, zlib.error, KeyError, RuntimeError, NotImplementedError, EOFError, ValueError, TypeError, IndexError, AttributeError, OverflowError) as e:
        if isinstance(e, FileError):
            raise
        raise FileError(f"{path.name} is damaged, or it isn't an Excel workbook (.xlsx).") from None


class _Workbook:
    def __init__(self, path, z, formulas, errors=None):
        self.path, self.z, self.formulas, self.cells, self.filled = path, z, formulas, 0, 0
        self.errors = {} if errors is None else errors

    def xml(self, name, top):
        return read_xml(self.path, self.z.read(name), top, "an Excel workbook (.xlsx)")

    def sheets(self):
        names = {n.lower(): n for n in self.z.namelist()}
        main = "xl/workbook.xml"
        if main not in names:
            raise FileError(f"{self.path.name} isn't an Excel workbook (.xlsx).")
        book = self.xml(names[main], "workbook")
        targets = {r.get("Id"): r.get("Target") for r in self.xml(names["xl/_rels/workbook.xml.rels"], "Relationships")}
        shared = names.get("xl/sharedstrings.xml")
        self.strings = [_joined(s) for s in self.xml(shared, "sst").iterfind("si")] if shared else []
        properties = book.find("workbookPr")
        self.start = datetime(1904, 1, 1) if properties is not None and properties.get("date1904") in ("1", "true") else datetime(1899, 12, 30)
        styles = names.get("xl/styles.xml")
        self.dates = self._date_styles(self.xml(styles, "styleSheet")) if styles else set()
        out, used = {}, set()
        for s in book.iterfind("sheets/sheet"):
            target = targets[s.get("id")]
            target = target.lstrip("/") if target.startswith("/") else "xl/" + target
            if "worksheets" in target:
                if target.lower() in used:
                    raise ValueError
                used.add(target.lower())
                self.wrong = self.errors.setdefault(s.get("name"), Counter())
                out[s.get("name")] = self._rows(xml_parts(self.path, self.z.read(names[target.lower()]), "worksheet", "sheetData", "row", "an Excel workbook (.xlsx)"))
        return out

    def _date_styles(self, root):
        own = {int(f.get("numFmtId")): f.get("formatCode") for f in root.iterfind("numFmts/numFmt")}
        shows_date = lambda n: bool(re.search("[dmyhs]", re.sub(r'"[^"]*"|\\.|\[(?!h+\]|m+\]|s+\])[^\]]*\]|general', "", own[n].lower()))) if n in own else n in _DATES  # noqa: E731
        return {i for i, x in enumerate(root.iterfind("cellXfs/xf")) if shows_date(int(x.get("numFmtId") or 0))}

    def _rows(self, found):
        rows, same = [], {}
        for r in found:
            number = int(r.get("r") or len(rows) + 1)
            if number > 1_048_576:
                raise ValueError
            while len(rows) < number:
                rows.append([])
            row, at = rows[number - 1], -1
            for c in r.iterfind("c"):
                at = _column(c.get("r")) if c.get("r") else at + 1
                value = self._value(c)
                if c.get("t") == "e":
                    self.wrong[at] += 1
                if value is not None:
                    self.filled += 1
                    self.count(at + 1 - len(row))
                    row.extend([None] * (at + 1 - len(row)))
                    row[at] = same.setdefault(value, value) if type(value) is str and len(value) < 50 else value  # the same few answers come up again and again
        while rows and not rows[-1]:
            rows.pop()
        self.count(max(map(len, rows), default=0) * len(rows))  # as they'll all be made the same length
        return rows

    def count(self, more):
        """A cell far to the right makes all those before it, and in time those in every other row, so a small file could fill the memory."""
        self.cells += max(more, 0)
        if self.cells > max(_BLANK, 40 * self.filled):
            raise FileError(f"{self.path.name} is nearly all blank cells, too many to read. Look for a stray value far to the right or a long way down, and delete it.")

    def _value(self, c):
        kind, v = c.get("t", "n"), c.findtext("v")
        if self.formulas and c.findtext("f"):
            return "=" + _plain(c.findtext("f"))
        if kind == "inlineStr":
            return _joined(c.find("is")) or None
        if v is None or v == "" or kind == "e":
            return None
        if kind == "s":
            return self.strings[int(v)] or None
        if kind == "b":
            return v == "1"
        if kind == "str":
            return _plain(v)
        if kind == "d":
            return datetime.fromisoformat(v)
        n = float(v)
        if int(c.get("s") or 0) in self.dates:
            ms = round((n % 1) * 86_400_000)
            if 0 <= n < 1:
                return (self.start + timedelta(milliseconds=ms % 86_400_000)).time()
            # Excel believes there was a 29 February 1900, so its first 60 days are one out
            return self.start + timedelta(days=n // 1 + (self.start.year == 1899 and n < 60), milliseconds=ms)
        return int(n) if n.is_integer() and "e" not in v.lower() and "." not in v else n


def _plain(s: str) -> str:
    """Characters XML can't hold are written as _x000D_ and so on."""
    return re.sub(r"_x([0-9A-Fa-f]{4})_", lambda m: chr(int(m[1], 16)), s)


def _joined(e) -> str:
    """Text can be in runs, one for each style. Phonetic guides (rPh) aren't part of it."""
    return _plain("".join(t.text or "" for part in ([e] + e.findall("r")) for t in part.findall("t")))


def _column(cell: str) -> int:
    n = 0
    for ch in re.match("[A-Za-z]+", cell)[0].upper():
        n = n * 26 + ord(ch) - 64
    if n > 16384:
        raise ValueError
    return n - 1
