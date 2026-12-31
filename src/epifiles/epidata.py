"""EpiData Manager and EntryClient projects: .epx, which is XML, and .epz, which is the same thing zipped.

There have been several versions. Up to version 2 a record is written as A=1,B=2 and from version 3 as A=1;B="text".
From version 4 the marks used in dates, times and decimals are given on the first element instead of in Settings.
"""
from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from .model import Choice, Field, FileError, Form, Project, clock, day, number

TYPES = {"ftBoolean": "yes/no", "ftInteger": "number", "ftAutoInc": "number", "ftFloat": "number", "ftDMYDate": "date", "ftMDYDate": "date", "ftYMDDate": "date", "ftDMYAuto": "date", "ftMDYAuto": "date",
         "ftYMDAuto": "date", "ftTime": "time", "ftTimeAuto": "time", "ftUpperString": "uppercase", "ftString": "text", "ftMemo": "multiline"}
_STATUS = {"rsNormal": "normal", "rsVerified": "verified", "rsDeleted": "deleted"}
_NEW = re.compile(r'([^=;]+)=(?:"((?:[^"]|"")*)"|([^;]*))(?:;|$)')
MAX_SIZE = 1 << 30


class EpxForm(Form):
    def __init__(self, name, fields, records, version, decimal):
        super().__init__(name, fields)
        self._records, self._version, self._decimal = records, version, decimal

    def _read(self, deleted):
        out, by_name, odd, unknown = [], {f.name: f for f in self.fields if f.has_answer}, {}, set()
        for n, (status, text) in enumerate(self._records, 1):
            if status == "deleted" and not deleted:
                continue
            record = {"_record": n, "_status": status, **dict.fromkeys(by_name)}
            for name, value in _split(text, self._version):
                if name not in by_name:
                    unknown.add(name)
                    continue
                record[name], understood = _answer(by_name[name], value, self._decimal)
                if not understood:
                    odd.setdefault(name, []).append(n)
            out.append(record)
        for name, where in odd.items():
            self.problems.append(f"{name} has {len(where)} answers that don't fit its type, left as text. The first is in record {where[0]}.")
        if unknown:
            self.problems.append("The records have answers to questions that aren't on the form: " + ", ".join(sorted(unknown)))
        return out


def _split(text: str, version: int):
    if version >= 3:
        return [(name, quoted.replace('""', '"') if whole[len(name) + 1 : len(name) + 2] == '"' else plain) for whole, name, quoted, plain in ((m[0], m[1], m[2] or "", m[3] or "") for m in _NEW.finditer(text))]
    out = []
    for part in re.split(r"(?<!\\),", text):
        name, equals, value = part.replace("\\,", ",").partition("=")
        if equals:
            out.append((name.strip('"'), value))
    return out


def _answer(f: Field, s: str, decimal: str):
    if not s:
        return None, True
    if f.type == "number":
        v = number(s.replace(decimal, "."))
        if v is not None and f.details["type"] == "ftFloat":
            v = float(v)
    elif f.type == "date":
        v = day(s, f.details["type"][2:5].lower())
    elif f.type == "time":
        v = clock(s)
    elif f.type == "yes/no":
        v = {"Y": True, "1": True, "TRUE": True, "N": False, "0": False, "FALSE": False}.get(s.upper())
    else:
        return s, True
    return (s, False) if v is None else (v, True)


def read(path) -> Project:
    path = Path(path)
    data = path.read_bytes()
    if data[:2] == b"PK":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                inside = [i for i in z.infolist() if not i.is_dir()]
                if len(inside) != 1:
                    raise FileError(f"{path.name} should have one file inside, and has {len(inside)}.")
                if inside[0].file_size > MAX_SIZE:
                    raise FileError(f"{path.name} is too big to unzip safely.")
                data = z.read(inside[0])
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError):
            raise FileError(f"{path.name} is damaged and can't be unzipped.") from None
    if b"<!ENTITY" in data:
        raise FileError(f"{path.name} defines XML entities, which EpiData never does, so it wasn't read.")
    try:
        root = ET.fromstring(data)
    except (ET.ParseError, LookupError, ValueError):
        raise FileError(f"{path.name} is damaged, or it isn't an EpiData file.") from None
    for e in root.iter():
        e.tag = e.tag.rpartition("}")[2]
    if root.tag != "EpiData":
        raise FileError(f"{path.name} isn't an EpiData file.")
    if root.get("Password") or root.get("password") or root.find("Crypto") is not None or root.find("Encrypted") is not None:
        raise FileError(f"{path.name} is encrypted, which isn't supported yet. EpiData Manager can save a copy without a password.")
    try:
        return _project(root, path)
    except (ValueError, TypeError) as e:
        if isinstance(e, FileError):
            raise
        raise FileError(f"{path.name} is damaged, or uses something this library doesn't know.") from None


def _project(root, path) -> Project:
    version = int(root.get("version", 1))
    settings = root if version >= 4 else root.find("Settings")
    decimal = settings.get("decimalSeparator", ".") if settings is not None else "."
    sets = {}
    for s in root.iterfind("ValueLabelSets/ValueLabelSet"):
        sets[s.get("id")] = [(v.get("value", ""), _text(v, "Label"), v.get("missing") == "true") for v in s.iter("ValueLabel")]
    parents, titles = {}, {}

    def relations(element, parent):
        for r in element:
            if r.tag in ("Relation", "DataFileRelation", "MasterRelation", "DetailRelation"):
                parents[r.get("dataFileRef")] = parent
                relations(r, r.get("dataFileRef"))
            elif r.tag in ("Relations", "DataFileRelations"):
                relations(r, parent)

    for tag in ("Relations", "DataFileRelations"):
        if root.find(tag) is not None:
            relations(root.find(tag), None)
    files = root.findall("DataFiles/DataFile")
    for d in files:
        titles[d.get("id")] = _text(d, "Caption") or d.get("id") or path.stem
    if len(set(titles.values())) < len(titles):
        titles = {k: k for k in titles}
    if len(files) == 1 and titles[files[0].get("id")].startswith("datafile_id"):
        titles[files[0].get("id")] = path.stem
    forms = []
    for d in files:
        fields = []
        for section in d.iterfind("Sections/Section"):
            left, top = float(section.get("left") or 0), float(section.get("top") or 0)
            if _text(section, "Caption"):
                fields.append(_item(section, "group", _text(section, "Caption"), 0, 0))
            for h in section.iterfind("Headings/Heading"):
                fields.append(_item(h, "label", _text(h, "Caption"), left, top))
            for f in section.iterfind("Fields/Field"):
                kind = TYPES.get(f.get("type"))
                if not kind:
                    raise FileError(f"{path.name} has a question of an unknown type: {f.get('id')}.")
                item = _item(f, kind, _text(f, "Question"), left, top)
                item.max_length = int(f.get("length") or 0) or None
                item.required, item.read_only, item.repeat_last = f.get("entryMode") == "emMustEnter", f.get("entryMode") == "emNoEnter", f.get("repeat") == "true"
                ranges = f.findall("Ranges/Range")
                if len(ranges) == 1:
                    item.lower, item.upper = ranges[0].get("start"), ranges[0].get("end")
                if f.get("valueLabelRef") in sets:
                    item.choices_table = f.get("valueLabelRef")
                    item.details["choices"] = [Choice(_answer(item, v, decimal)[0], label or v, missing) for v, label, missing in sets[f.get("valueLabelRef")]]
                fields.append(item)
        fields.sort(key=lambda f: (f.details["y"], f.details["x"]))
        height, width = (max((f.details[k] for f in fields), default=0) or 1 for k in "yx")
        for f in fields:
            f.position = (f.details["x"] / width, f.details["y"] / height, None, None)
        records = [(_STATUS.get(r.get("status"), "normal"), r.text or "") for r in d.iterfind("Records/Record")]
        form = EpxForm(titles[d.get("id")], fields, records, version, decimal)
        form.parent = titles.get(parents.get(d.get("id")))
        forms.append(form)
    project = Project(path, forms)
    project.format = "EpiData"
    project.title = _text(root, "StudyInfo/Title")
    return project


def _text(element, tag: str) -> str:
    found = element.find(f"{tag}/Text") if element.find(f"{tag}/Text") is not None else element.find(tag)
    return " ".join((found.text or "").split()) if found is not None else ""


def _item(e, kind: str, prompt: str, left: float, top: float) -> Field:
    return Field(name=e.get("id"), prompt=prompt, type=kind, page=1, details={**e.attrib, "x": left + float(e.get("left") or 0), "y": top + float(e.get("top") or 0)})
