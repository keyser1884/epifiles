"""Epi Info 7's data packages (.edp7), which are how it sends records from one office to another.

A package is compressed and then encrypted with a password. Inside is either XML with the answers, or in the oldest ones
a whole Access project. The XML has each question's name and type, but not its wording or its list of answers.
"""
from __future__ import annotations

import base64
import hashlib
import re
import zlib
from datetime import datetime, timedelta
from pathlib import Path

from . import aes, epiinfo7
from .access import AccessFile
from .model import Field, FileError, MOST_PAGES, PasswordError, Project, number, read_xml
from .model import Form as BaseForm

# Epi Info uses these unless the sender sets their own. They aren't secret, as every copy has them: the password is what protects a package
_SALT, _START, _ROUNDS = b"42d2e2213dd54786b9Xz5a39yfQeoxnM", b"13FlUx_*)ivvfb82", 4  # the version CDC released
_SOURCE = b"JrudNkxXEzUj3Ij9KhHfzlZyonwVW45b", b":!0wn4f#;FHy>Yi;"  # copies built from the source it published
_MARK = b"[[EPIINFO7_DATAPACKAGE]]"
_NAMES = {"Text": 1, "TextUppercase": 3, "Multiline": 4, "Number": 5, "PhoneNumber": 6, "Date": 7, "Time": 8, "DateTime": 9, "Checkbox": 10, "YesNo": 11, "Option": 12, "Image": 14, "Mirror": 15,
          "Grid": 16, "LegalValues": 17, "Codes": 18, "CommentLegal": 19, "GUID": 25, "List": 27}
_SYSTEM = {"RecStatus", "UniqueKey", "ForeignKey", "GlobalRecordId", "UniqueRowId"}


class PackageForm(BaseForm):
    """A form in a package. FKEY is the GlobalRecordId of the record it belongs to, in a related form."""

    key_columns = ["GlobalRecordId", "FKEY", "RecStatus"]
    id_column, parent_column = "GlobalRecordId", "FKEY"

    def __init__(self, e):
        fields = [_field(i) for i in e.iterfind("FieldMetadata/FieldInfo") if i.get("FieldType") not in _SYSTEM]
        self._grids = {g.get("Name"): g for g in e.iterfind("Data/Grid")}
        known = {f.name for f in fields}
        fields += [Field(name, "", "grid", page=1) for name in self._grids if name not in known]
        pages = max([int(e.get("Pages") or 1), *(f.page for f in fields)])
        if pages > MOST_PAGES:
            raise ValueError
        super().__init__(e.get("Name"), fields, [""] * pages, parent=e.get("ParentForm") or None)
        self._records = e.findall("Data/Record")

    def _read(self, deleted):
        out, odd, seen = [], {}, set()
        for r in self._records:
            key = epiinfo7._key(r.get("Id"))
            if key in seen:
                self.problems.append(f"More than one record has the ID {key}. Only the first was read.")
                continue
            seen.add(key)
            status = number(r.get("RecStatus") or "")
            if status == 0 and not deleted:
                continue
            row = {"GlobalRecordId": key, "FKEY": epiinfo7._key(r.get("Fkey")), "RecStatus": status}
            stored = {a.get("Name"): a.text or "" for a in r.iterfind("Field")}
            for f in self.fields:
                if f.has_answer:
                    row[f.name], understood = _answer(f.type, stored.pop(f.name, ""))
                    if not understood:
                        odd.setdefault(f.name, []).append(key)
            if stored:
                self.problems.append(f"Record {key} has answers to questions the form doesn't have: {', '.join(map(str, stored))}.")
            out.append(row)
        for name, where in odd.items():
            self.problems.append(f"{name} has {len(where)} answers that don't fit its type, left as text. The first is in record {where[0]}.")
        return out

    def grid(self, name):
        """The rows of a grid. FKEY is the GlobalRecordId of the record each one belongs to."""
        f = self[name]
        if f.type != "grid":
            raise ValueError(f"{f.name} isn't a grid.")
        if f.name not in self._grids:
            return []
        columns, out = self._columns_of(f.name), []
        for r in self._grids[f.name].iterfind("GridData/Record"):
            stored = {c.get("Name"): c.text or "" for c in r.iterfind("GridColumn")}
            out.append({"FKEY": epiinfo7._key(r.get("FKEY")), **{c: _answer(kind, stored.get(c, ""))[0] for c, kind in columns}})
        return out

    def _columns_of(self, name):
        found = self._grids[name].iterfind("GridMetadata/GridFieldInfo") if name in self._grids else ()
        return [(c.get("Name"), _kind(c.get("FieldType"))) for c in found if c.get("FieldType") not in _SYSTEM]

    def _grid_kinds(self, name):
        return self._columns_of(self[name].name)

    def _grid_columns(self, name):
        return [c for c, _ in self._columns_of(self[name].name)]


def _kind(name) -> str:
    return epiinfo7.TYPES[_NAMES[name]] if name in _NAMES else f"unknown ({name})"


def _field(e) -> Field:
    return Field(e.get("Name"), "", _kind(e.get("FieldType")), page=int(e.get("Page") or 0) + 1, details=dict(e.attrib))


def _answer(kind: str, s: str):
    if s == "":
        return None, True
    v = s
    try:
        if kind in ("date", "time", "datetime"):  # .NET counts tenths of a microsecond from the year 1
            v = epiinfo7.answer(kind, datetime(1, 1, 1) + timedelta(microseconds=int(s) // 10))
        elif kind == "image":
            v = base64.b64decode(s, validate=True)
        elif kind in ("checkbox", "yes/no"):
            v = {"true": True, "1": True, "false": False, "0": False}.get(s.lower())
        elif kind in ("number", "option"):
            v = number(s)
    except (ValueError, OverflowError):
        v = None
    return (s, False) if v is None else (v, True)


def read(path, password: str | None = None) -> Project:
    path = Path(path)
    if password is None:
        raise PasswordError(f"{path.name} has a password.")
    wrong = f"That isn't the password for {path.name}, or whoever made it changed Epi Info's encryption settings."
    locked = path.read_bytes()
    for salt, start in ((_SALT, _START), _SOURCE):
        try:
            plain = aes.decrypt(locked, hashlib.pbkdf2_hmac("sha1", password.encode(), salt, _ROUNDS, 32), start)
        except ValueError:
            continue
        if plain.startswith((_MARK, b"\x1f\x8b")):
            break
    else:
        raise PasswordError(wrong)
    damaged = FileError(f"{path.name} is damaged, or holds something this library doesn't know.")
    if plain.startswith(_MARK):
        try:
            data = _unzip(base64.b64decode(plain[len(_MARK) :], validate=True)[4:], path)  # after four bytes with its size
            data = data.decode("utf-16-le").encode("utf-8", "replace")
        except ValueError as e:
            raise e if isinstance(e, FileError) else damaged from None
    else:
        data = _unzip(plain, path)
    if data[4:19] in (b"Standard Jet DB", b"Standard ACE DB"):
        return epiinfo7.Project(path, db=AccessFile(path, data=data))
    data = re.sub(rb"&#x(?:[0-8BCEF]|1[0-9A-F]);", b"", data)  # control characters, which XML doesn't allow
    root = read_xml(path, data, "DataPackage", "an Epi Info data package")
    project = Project(path)
    project.format = "Epi Info 7 data package"
    try:
        project.forms = [PackageForm(e) for e in root.iterfind("Form")]
    except (TypeError, ValueError, AttributeError):
        raise damaged from None
    return project


def _unzip(data: bytes, path: Path) -> bytes:
    """Undoes gzip, but does its own check at the end, because Epi Info leaves off the last byte."""
    if data[:4] != b"\x1f\x8b\x08\x00":
        raise FileError(f"{path.name} is damaged.")
    z = zlib.decompressobj(-15)
    try:
        out = z.decompress(data[10:], max(32 << 20, min(50 * len(data), 1 << 30)))
    except zlib.error:
        raise FileError(f"{path.name} is damaged.") from None
    if z.unconsumed_tail:
        raise FileError(f"{path.name} is too big to unzip safely.")
    end = z.unused_data
    if not z.eof or len(end) not in (7, 8) or end[:4] != zlib.crc32(out).to_bytes(4, "little"):
        raise FileError(f"{path.name} is damaged or incomplete.")
    return out
