"""EpiData Manager and EntryClient projects: .epx, which is XML, and .epz, which is the same thing zipped.

There have been several versions. Up to version 2 a record is written as A=1,B=2 and from version 3 as A=1;B="text".
From version 4 the marks used in dates, times and decimals are given on the first element instead of in Settings.
"""
from __future__ import annotations

import io
import re
import zipfile
import zlib
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from .model import Choice, Field, FileError, Form, Project, check_size, clock, day, number, read_xml
from .saving import Column, as_text, code_text, columns, digits, exact, finite, limits, parents, rename, same_keys

TYPES = {"ftBoolean": "yes/no", "ftInteger": "number", "ftAutoInc": "number", "ftFloat": "number", "ftDMYDate": "date", "ftMDYDate": "date", "ftYMDDate": "date", "ftDMYAuto": "date", "ftMDYAuto": "date",
         "ftYMDAuto": "date", "ftTime": "time", "ftTimeAuto": "time", "ftUpperString": "uppercase", "ftString": "text", "ftMemo": "multiline"}
_STATUS = {"rsNormal": "normal", "rsVerified": "verified", "rsDeleted": "deleted"}
_NEW = re.compile(r'(?<![^;])([^=;]+)=(?:"((?:[^"]|"")*)"|([^;]*))(?:;|$)')


class EpxForm(Form):
    def __init__(self, name, fields, records, version, decimal):
        super().__init__(name, fields)
        self._records, self._version, self._decimal = records, version, decimal
        self._keys: list[str] = []  # the questions that tell its records apart
        self._up: EpxForm | None = None

    def link(self, up: EpxForm):
        """Records belong to the one in the other form that has the same answers to its key questions."""
        mine = {f.name: f.type for f in self.fields if f.has_answer}
        if not up._keys or any(mine.get(k) != up[k].type for k in up._keys):
            self.notes.append(f"Nothing says which record of {up.name} each of these belongs to.")
            return
        if len(up._keys) == 1:
            given = [v for v in (dict(_split(text, up._version)).get(up._keys[0]) for status, text in up._records if status != "deleted")]
            if all(given) and len(set(given)) == len(given):
                up.id_column = self.parent_column = up._keys[0]
                return
        self._up, self.parent_column, self.key_columns = up, "_parent", ["_record", "_parent", "_status"]

    def _read(self, deleted):
        out = self._answers(deleted)
        if self._up is not None:
            keys, problems, above = self._up._keys, self._up.problems, {}
            for r in self._up._answers(True):
                if None not in (key := tuple(r[k] for k in keys)) and (key not in above or above[key][1] == "deleted"):
                    above[key] = r["_record"], r["_status"]
            self._up.problems = problems
            for r in out:
                r["_parent"] = above.get(tuple(r[k] for k in keys), (None, ""))[0]
        return out

    def _answers(self, deleted):
        self.problems = list(self.notes)
        out, by_name, odd, unknown = [], {f.name: f for f in self.fields if f.has_answer}, {}, set()
        for n, (status, text) in enumerate(self._records, 1):
            if status == "deleted" and not deleted:
                continue
            record = {"_record": n, **({"_parent": None} if self._up is not None else {}), "_status": status, **dict.fromkeys(by_name)}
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
                check_size(path, inside[0].file_size, len(data))
                data = z.read(inside[0])
        except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError):
            raise FileError(f"{path.name} is damaged and can't be unzipped.") from None
    root = read_xml(path, data, "EpiData", "an EpiData file")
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
        form._keys = [k.get("fieldRef") for k in d.iterfind("KeyFields/Key") if any(f.name == k.get("fieldRef") and f.has_answer for f in fields)]
        forms.append(form)
    for form in forms:
        up = next((f for f in forms if f.name == form.parent), None)
        if up is not None and up is not form:
            form.link(up)
    project = Project(path, forms)
    project.format = "EpiData"
    project.title = _text(root, "StudyInfo/Title")
    return project


def _text(element, tag: str) -> str:
    found = element.find(f"{tag}/Text") if element.find(f"{tag}/Text") is not None else element.find(tag)
    return " ".join((found.text or "").split()) if found is not None else ""


def _item(e, kind: str, prompt: str, left: float, top: float) -> Field:
    return Field(name=e.get("id"), prompt=prompt, type=kind, page=1, details={**e.attrib, "x": left + float(e.get("left") or 0), "y": top + float(e.get("top") or 0)})


# ---------------------------------------------------------------- writing

_SPACE = "http://www.epidata.dk/XML/2.0"
_MARKS = {v: k for k, v in _STATUS.items()}
_BAD = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")  # what XML can't hold


def write_epidata(project, path, deleted: bool = False) -> list[str]:
    """Version 3 of EpiData's own format, whose schema they publish, with every form in one file."""
    path, notes = Path(path), []
    tables = project.tables_to_save(deleted)
    above, now = parents(tables), datetime.now().strftime("%Y/%m/%d %H:%M:%S")
    files, sets, ids, keys = [], [], {}, {}
    same_keys(tables, above, notes, "EpiData")
    order = []

    def add(t):  # each form after the one it belongs to, whose key it needs
        order.append(t)
        for x in tables:
            if above[x.name] == t.name and x not in order:
                add(x)

    for t in tables:
        if above[t.name] is None and t not in order:
            add(t)
    text = lambda s: escape(_BAD.sub("", s or ""), {"\r": "&#13;"})  # noqa: E731
    say = lambda tag, s: f'<{tag}><Text xml:lang="en">{text(s)}</Text></{tag}>' if s else ""  # noqa: E731
    bad = set()
    for n, t in enumerate(order, 1):
        ids[t.name] = f"datafile_id_{n - 1}"
        status = [_MARKS.get(r.get("_status"), "rsNormal") for r in t._rows]
        linked = any(above[x.name] == t.name and x.parent_column for x in tables)
        t.key_columns = [k for k in t.key_columns if k != "_status" and (k != "_record" or linked or t.id_column != "_record")]
        cols = exact(finite(columns(t, notes), t, notes), t, notes, "EpiData")
        limits(cols, t, notes, "EpiData", both=True)
        if keys.get(above[t.name]) and t.parent_column and all(c.name != t.parent_column for c in cols):  # it needs the key even if nothing has one
            t.key_columns = [*(k for k in t.key_columns if k != t.parent_column), t.parent_column]
            cols.insert(0, Column(t.parent_column, Field(t.parent_column, "", "text"), "text", [None] * len(t._rows), []))
        by_name = {c.name: c for c in cols}
        kept = [c for c in cols if c.name in t.key_columns] + [by_name.get(f.name) or Column(f.name, f, "label", [], []) for f in t.fields if f.name in by_name or f.type in ("label", "group") and f.prompt]
        parent = keys.get(above[t.name]) if t.parent_column else None
        taken = {parent.upper()} if parent else set()
        key = next((c for c in kept if c.name == t.id_column), None)
        for c in kept:
            if c is key and c.name.startswith("_"):
                c.name = f"{t.name}_id"
        own = t.parent_column if parent and t.parent_column in by_name else None
        names = rename([c for c in kept if c.name != own], 64, notes, "EpiData", taken=taken, form=t.name)
        names = iter(names)
        names = [parent if c.name == own else next(names) for c in kept]  # the key has the same name in both forms
        for c, name in zip(kept, names):
            if linked and c is key:
                keys[t.name] = name
        fields, heads, answers = [], [], []
        for y, (c, name) in enumerate(zip(kept, names)):
            at = f'top="{10 + 25 * y}" left='
            if c.kind == "label":
                heads.append(f'<Heading id="{name}" {at}"10" type="htH3">{say("Caption", " ".join(c.field.prompt.split()))}</Heading>')
                continue
            kind, length, places, said = _shape(c, t, notes)
            if any(_BAD.search(s) for s in said):
                bad.add(c.name)
            ref = ""
            if c.choices and c.kind in ("number", "text"):
                ref = f' valueLabelRef="labels_{n}_{y}"'
                sets.append(f'<ValueLabelSet id="labels_{n}_{y}" type="{kind}" scope="vlsInternal">' + "".join(
                    f'<ValueLabel order="{i}" value={quoteattr(_BAD.sub("", code_text(x.value)))}{" missing=" + chr(34) + "true" + chr(34) if x.missing else ""}><Label xml:lang="en">{text(x.label or code_text(x.value))}</Label></ValueLabel>' for i, x in enumerate(c.choices, 1)) + "</ValueLabelSet>")
                length = max([length, *(len(code_text(x.value)) for x in c.choices)])
            mode = "emMustEnter" if c.field.required else "emNoEnter" if c.field.read_only else "emDefault"
            low, high = (x if number(x or "") is not None else None for x in (c.field.lower, c.field.upper))
            ranges = f'<Ranges><Range start="{low}" end="{high}"/></Ranges>' if low and high and c.kind == "number" else ""
            fields.append(f'<Field id="{name}" type="{kind}" {at}"200" length="{length}" decimals="{places}" entryMode="{mode}"{" repeat=" + chr(34) + "true" + chr(34) if c.field.repeat_last else ""}{ref}>{say("Question", " ".join((c.field.prompt or name).split()))}{ranges}</Field>')
            answers.append((name, said, c.kind == "text" or kind == "ftString"))
        if not fields:
            notes.append(f"{t.name} has no questions with answers, so it has none in EpiData either.")
        records = []
        for i, mark in enumerate(status):
            given = ";".join(f'{name}="{text(said[i].replace(chr(34), chr(34) * 2))}"' if quoted else f"{name}={said[i]}" for name, said, quoted in answers if said[i] != "")
            records.append(f'<Record status="{mark}">{given}</Record>')
        key = f'<KeyFields>{"".join(f"<Key fieldRef={quoteattr(k)}/>" for k in dict.fromkeys([parent, keys.get(t.name)]) if k)}</KeyFields>' if keys.get(t.name) or parent else ""
        files.append(f'<DataFile id="{ids[t.name]}" created="{now}" modified="{now}" afterRecordState="{"arsReturnToParent" if above[t.name] else "arsNewRecord"}">{say("Caption", t.name)}<Sections><Section id="section_{n}" top="0" left="0" width="800" height="{25 * len(kept) + 40}">'
                     f'<Fields>{"".join(fields)}</Fields><Headings>{"".join(heads)}</Headings></Section></Sections>{key}<Records modified="{now}">\n' + "\n".join(records) + "\n</Records></DataFile>")

    def relation(t) -> str:
        inside = "".join(relation(x) for x in order if above[x.name] == t.name)
        return f'<Relation id="relation_{ids[t.name].rpartition("_")[2]}" dataFileRef="{ids[t.name]}">' + (f"<Relations>{inside}</Relations>" if inside else "") + "</Relation>"

    if bad:
        notes.append(f"These have control characters that XML doesn't allow, which were left out: {', '.join(sorted(bad))}.")
    title = getattr(project, "title", "") or project.name
    whole = (f'<?xml version="1.0" encoding="utf-8"?>\n<EpiData xmlns="{_SPACE}" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:schemaLocation="{_SPACE} {_SPACE}/epx.xsd" version="3" xml:lang="en">'
             '<Settings dateSeparator="/" timeSeparator=":" decimalSeparator="."/><ProjectSettings autoIncStart="1" timedBackupInterval="10" backupOnShutdown="true" showFieldNames="false" showFieldBorders="true"/>'
             f'<StudyInfo><Title><Text xml:lang="en">{text(title)}</Text></Title><Author></Author><Created>{now}</Created><Modified>{now}</Modified></StudyInfo>' + (f"<ValueLabelSets>{''.join(sets)}</ValueLabelSets>" if sets else "")
             + f"<DataFiles>{''.join(files)}</DataFiles><Relations>{''.join(relation(t) for t in order if above[t.name] is None)}</Relations></EpiData>\n").encode("utf-8")
    if path.suffix.lower() == ".epz":
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(path.stem + ".epx", whole)
    else:
        path.write_bytes(whole)
    return notes


def _shape(c: Column, form: Form, notes: list[str]) -> tuple[str, int, int, list[str]]:
    """A question's type, how long its answers are, how many decimal places they have, and the answers as text."""
    if c.kind == "number":
        said = [digits(v) if v is not None else "" for v in c.values]
        if not any("." in s for s in said) and all(len(s) <= 16 for s in said) and not any(isinstance(v, float) for v in c.values):
            return "ftInteger", max([len(s) for s in said] + [1]), 0, said
        places = max((len(s.partition(".")[2]) for s in said), default=0) or 1
        return "ftFloat", max((len(s.partition(".")[0]) for s in said), default=1) + 1 + places, places, said
    if c.kind == "date":
        return "ftDMYDate", 10, 0, [f"{v.day:02}/{v.month:02}/{v.year:04}" if v else "" for v in c.values]
    if c.kind == "time" and not any(v and v.microsecond for v in c.values):
        return "ftTime", 8, 0, [v.strftime("%H:%M:%S") if v else "" for v in c.values]
    if c.kind == "yes/no":
        return "ftBoolean", 1, 0, ["" if v is None else "Y" if v else "N" for v in c.values]
    if c.kind in ("datetime", "time"):
        notes.append(f"{c.name} in {form.name} was written as text, because EpiData has no type for it.")
    said = [as_text(v) for v in c.values]
    return "ftString", max([len(s) for s in said] + [1]), 0, said
