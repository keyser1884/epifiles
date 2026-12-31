"""R's files. Reading them uses pyreadr: pip install epifiles[r]. Writing .rds needs nothing else.

One form is saved as a data frame, and more than one as a list of them. Coded answers become factors.
"""
from __future__ import annotations

import gzip
import math
import struct
from datetime import date, datetime, timezone
from pathlib import Path

from .model import Choice, Field, FileError, Project
from .saving import as_text, columns, exact, named, without_numbering
from .stats import _plain
from .tables import headings, make_form


def read(path) -> Project:
    path = Path(path)
    try:
        import pyreadr
    except ImportError:
        raise FileError("R's files need another library. Install it with: pip install \"epifiles[r]\"") from None
    try:
        found = pyreadr.read_r(str(path))
    except (pyreadr.custom_errors.LibrdataError, pyreadr.custom_errors.PyreadrError, UnicodeDecodeError, ValueError) as e:
        raise FileError(f"{path.name} couldn't be read. It may be damaged, or hold something other than data frames: {e}") from None
    if not found:
        raise FileError(f"{path.name} has no data frames that this library can read. If it's a list of them, save each one from R as a file of its own.")
    project = Project(path)
    project.format = "R"
    for name, frame in found.items():
        fields, made = [], []
        for title, own in zip(headings([str(c) for c in frame.columns]), range(frame.shape[1])):
            column = frame.iloc[:, own]
            details = {}
            if str(column.dtype) == "category":
                details["choices"] = [Choice(str(c), str(c)) for c in column.cat.categories]
            values = [_value(v) for v in column.astype(object)]
            kinds = {type(v) for v in values if v is not None}
            kind = "option" if details else "number" if kinds and kinds <= {int, float} else {date: "date", datetime: "datetime", bool: "yes/no"}.get(next(iter(kinds)), "text") if len(kinds) == 1 else "text"
            fields.append(Field(title, "", kind, page=1, details=details))
            made.append(values)
        project.forms.append(make_form(str(name) if name else path.stem, fields, [list(r) for r in zip(*made)]))
    return project


def _value(v):
    import pandas as pd

    if v is None or v is pd.NaT or v is pd.NA:
        return None
    if hasattr(v, "to_pydatetime"):
        v = v.to_pydatetime()
        return v.replace(tzinfo=None) if v.tzinfo else v
    return _plain(v.item() if hasattr(v, "item") else v)


class _Writer:
    """R's serialize format, version 2, in its big-endian form."""

    def __init__(self):
        self.out = bytearray(b"X\n" + struct.pack(">iii", 2, 0x00040300, 0x00020300))

    def int(self, *n):
        self.out += struct.pack(f">{len(n)}i", *n)

    def chars(self, s):
        if s is None:
            self.int(9, -1)
        else:
            raw = s.replace("\0", "").encode("utf-8", "replace")
            self.int(9 | 0x40000 if raw.isascii() else 9 | 0x8000, len(raw))
            self.out += raw

    def strings(self, values, attributes=None):
        self.start(16, len(values), attributes)
        for v in values:
            self.chars(v)
        self.end(attributes)

    def integers(self, values, attributes=None, code=13):
        self.start(code, len(values), attributes)
        self.int(*(-(2**31) if v is None else int(v) for v in values))
        self.end(attributes)

    def doubles(self, values, attributes=None):
        self.start(14, len(values), attributes)
        for v in values:
            self.out += b"\x7f\xf0\0\0\0\0\x07\xa2" if v is None else struct.pack(">d", v)
        self.end(attributes)

    def start(self, code, size, attributes):
        self.int(code | (0x200 if attributes else 0) | (0x100 if attributes and "class" in attributes else 0), size)

    def end(self, attributes):
        if attributes:
            for name, write in attributes.items():
                self.int(0x402, 1)  # a pair, whose tag is a symbol
                self.chars(name)
                write()
            self.int(254)

    def names(self, *values):
        return lambda: self.strings(values)

    def frame(self, names, cols, size):
        attributes = {"names": self.names(*names), "class": self.names("data.frame"), "row.names": lambda: self.integers([None, -size])}
        self.start(19, len(cols), attributes)
        for c in cols:
            self.column(c)
        self.end(attributes)

    def column(self, c):
        label = {"label": self.names(c.field.prompt)} if c.field.prompt else {}
        if c.choices and c.kind in ("number", "text"):
            values, labels, seen = {}, [], {}
            for x in c.choices:
                if x.value not in values:
                    said = x.label or as_text(x.value)
                    text = said if said not in seen else f"{said} ({x.value})"
                    while text in seen:
                        text += "_"
                    seen[text] = True
                    labels.append(text)
                    values[x.value] = len(labels)
            for v in c.values:
                if v is not None and v not in values:
                    text = str(v)
                    while text in seen:
                        text += "_"
                    seen[text] = True
                    labels.append(text)
                    values[v] = len(labels)
            return self.integers([values.get(v) for v in c.values], {**label, "levels": self.names(*labels), "class": self.names("factor")})
        if c.kind == "yes/no":
            return self.integers(c.values, label, code=10)
        if c.kind == "number":
            if all(v is None or isinstance(v, int) and abs(v) < 2**31 for v in c.values):
                return self.integers(c.values, label)
            return self.doubles(c.values, label)
        if c.kind == "date":
            return self.doubles([None if v is None else (v - date(1970, 1, 1)).days for v in c.values], {**label, "class": self.names("Date")})
        if c.kind == "datetime":
            seconds = [None if v is None else v.replace(tzinfo=timezone.utc).timestamp() for v in c.values]
            return self.doubles(seconds, {**label, "class": self.names("POSIXct", "POSIXt"), "tzone": self.names("UTC")})
        return self.strings([None if v is None else str(v) for v in c.values], label)


def write(project, path, form=None, deleted=False):
    notes, w = [], _Writer()
    tables = project.tables_to_save(deleted)
    if form is not None:
        tables = [named(project, form, tables)]
    if len(tables) > 1:
        notes.append("R reads this as a list with a data frame for each form. This library can't open a list again, so save one form at a time if that matters.")
        attributes = {"names": w.names(*(t.name for t in tables))}
        w.start(19, len(tables), attributes)
    for t in tables:
        t = without_numbering(t, project)
        cols = exact(columns(t, notes), t, notes, "R")
        coded = [c.name for c in cols if c.choices and c.kind in ("number", "text") and any(x.label and x.label != as_text(x.value) for x in c.choices)]
        if coded:
            notes.append(f"R keeps what codes mean, not the codes, for these in {t.name}: {', '.join(coded)}.")
        for c in cols:
            if c.kind == "time":
                notes.append(f"{c.name} in {t.name} is written as text, because R has no type for a time of day.")
            if c.choices and any(x.missing for x in c.choices):
                notes.append(f"{c.name} in {t.name} has codes for missing answers. They are ordinary levels in R.")
            c.values = [None if isinstance(v, float) and math.isnan(v) else v for v in c.values]
        w.frame([c.name for c in cols], cols, len(t.records(True)))
    if len(tables) > 1:
        w.end(attributes)
    Path(path).write_bytes(gzip.compress(bytes(w.out), mtime=0))
    return notes
