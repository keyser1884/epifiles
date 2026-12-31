"""epifiles' own format: one JSON file that keeps everything the other formats can say, for programs to use directly.

{"epifiles": 1, "name": "visits", "title": "", "source": "Epi Info 7",
 "forms": [{"name": "Cases", "parent": null, "id": "_record", "parent_id": null, "keys": ["_record"], "pages": ["Page 1"], "check_code": "",
            "fields": [{"name": "Sex", "prompt": "Sex?", "type": "option", "page": 1, "choices": [{"value": "f", "label": "Female"}]}],
            "records": [{"_record": 1, "Sex": "f"}]}]}

Dates and times are ISO 8601 text. A value that its question's type wouldn't explain is an object that says what it is,
such as {"date": "2024-02-29"} or {"bytes": "aGVsbG8="}. Anything left out of a field has its usual value, and a record
leaves out questions with no answer.
"""
from __future__ import annotations

import base64
import binascii
import json
import math
import re
from dataclasses import fields as parts
from datetime import date, datetime, time
from pathlib import Path

from .model import Background, Choice, Field, FileError, Form, Project

VERSION = 1
_TIMES = {"date": date, "time": time, "datetime": datetime}
_PARTS = [p.name for p in parts(Field) if p.name not in ("name", "prompt", "type", "details")]
_USUAL = Field("", "", "")


_KEYS = {"name", "prompt", "type", "choices", "details", *_PARTS}
_KINDS = {"text", "multiline", "uppercase", "number", "phone", "date", "time", "datetime", "yes/no", "checkbox", "option", "codes", "legal values", "comment legal", "choices", "list", "location", "guid", "mirror",
          "image", "file", "encrypted", "label", "group", "button", "relate", "grid"}
_FITS = {"number": (int, float), "date": date, "time": time, "datetime": datetime, "yes/no": (bool, int), "checkbox": (bool, int)}


def _pack(v, kind: str = ""):
    if isinstance(v, (datetime, date, time)):
        what = "datetime" if isinstance(v, datetime) else "date" if isinstance(v, date) else "time"
        return v.isoformat() if what == kind else {what: v.isoformat()}
    if isinstance(v, (bytes, bytearray, memoryview)):
        return {"bytes": base64.b64encode(bytes(v)).decode()}
    if isinstance(v, float) and not math.isfinite(v):
        return {"number": str(v)}
    if isinstance(v, str) and kind in _TIMES and _moment(v, kind) is not None:
        return {"text": v}  # it was text, and mustn't come back as a date
    if v is None or isinstance(v, (str, int, float, bool)):
        return v
    return str(v)


_LOOKS = {"date": r"\d{4}-\d\d-\d\d", "time": r"\d\d:\d\d(:\d\d(\.\d{1,6})?)?(Z|[+-]\d\d:\d\d)?", "datetime": r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d(:\d\d(\.\d{1,6})?)?(Z|[+-]\d\d:\d\d(:\d\d)?)?"}


def _moment(s: str, kind: str):
    if not re.fullmatch(_LOOKS[kind], s, re.A):
        return None
    try:  # older Pythons don't know Z, or parts of a second that aren't three or six digits
        return _TIMES[kind].fromisoformat(re.sub(r"\.(\d+)", lambda m: "." + m[1].ljust(6, "0"), s).replace("Z", "+00:00"))
    except ValueError:
        return None


def _unpack(v, kind: str = ""):
    if isinstance(v, dict):
        (what, inside), = v.items()
        if what == "bytes":
            return base64.b64decode(inside, validate=True)
        return inside if what == "text" else float(inside) if what == "number" else _TIMES[what].fromisoformat(inside)
    if isinstance(v, list):
        raise ValueError
    if isinstance(v, str) and kind in _TIMES:
        found = _moment(v, kind)
        return v if found is None else found
    return v


def _details(value):
    """What the original file said about a question, as far as JSON can hold it."""
    if isinstance(value, dict):
        return {str(k): _details(v) for k, v in value.items() if not (isinstance(v, (bytes, Choice)) or v is None)}
    if isinstance(value, (list, tuple)):
        return [_details(v) for v in value]
    return value if isinstance(value, (str, int, bool)) or isinstance(value, float) and math.isfinite(value) else str(value)


def to_dict(project: Project, deleted: bool = False) -> dict:
    forms, pictures = [], []
    for form in project.tables_to_save(deleted):
        asked = {f.name: f.type for f in form.fields}
        out = {"name": form.name, "title": form.title, "parent": form.parent, "id": form.id_column, "parent_id": form.parent_column, "keys": list(form.key_columns), "pages": form.pages, "check_code": form.check_code, "fields": []}
        if form.page_size:
            out["page_size"] = list(form.page_size)
        if any(form.backgrounds):
            out["backgrounds"] = []
            for b in form.backgrounds:
                if b and b.picture and b.picture not in pictures:
                    pictures.append(b.picture)
                out["backgrounds"].append(b and {**({"picture": pictures.index(b.picture)} if b.picture else {}), **({"layout": b.layout} if b.layout else {}), **({"colour": b.colour} if b.colour else {})})
        for f in form.fields:
            item = {"name": f.name, "prompt": f.prompt, "type": f.type}
            item.update({p: getattr(f, p) for p in _PARTS if getattr(f, p) != getattr(_USUAL, p)})
            choices = form.choices(f.name) if f.has_answer else []
            if choices:
                item["choices"] = [{"value": _pack(c.value), "label": c.label, **({"missing": True} if c.missing else {})} for c in choices]
            details = _details({k: v for k, v in f.details.items() if k != "choices"})
            if details:
                item["details"] = details
            out["fields"].append(item)
        out["records"] = [{k: _pack(v, asked.get(k, "")) for k, v in r.items() if v is not None or k in form.key_columns} for r in form.records(True)]
        if form.problems:
            out["problems"] = list(form.problems)
        forms.append(out)
    kept = {(d["name"], repr(r.get(d["id"]))) for d in forms if d["id"] for r in d["records"]}
    links = [k for k in getattr(project, "links", None) or [] if {(k["from_form"], repr(k["from"])), (k["to_form"], repr(k["to"]))} <= kept]
    return {"epifiles": VERSION, "name": project.name, "title": project.title, "source": project.format, **({"repeating_events": sorted(map(str, project.repeating_events))} if getattr(project, "repeating_events", None) else {}), **({"programs": dict(project.programs)} if getattr(project, "programs", None) else {}), **({"links": links} if links else {}), **({"pictures": [base64.b64encode(p).decode() for p in pictures]} if pictures else {}), "forms": forms}


def write(project: Project, path, deleted: bool = False) -> list[str]:
    data = to_dict(project, deleted)
    text = json.dumps(data, ensure_ascii=False, indent=1, allow_nan=False)
    # Unpaired surrogates can turn up in damaged text, and UTF-8 has no way to store them
    try:
        raw = text.encode("utf-8")
    except UnicodeEncodeError:
        raw = json.dumps(json.loads(text), indent=1).encode("ascii")
    Path(path).write_bytes(raw)
    lost = len(getattr(project, "links", None) or []) - len(data.get("links", ()))
    return [f"{lost} links between records were left out, because a record at one end isn't in the copy."] if lost else []


def from_dict(data: dict, path="project.json") -> Project:
    path = Path(path)
    damaged = FileError(f"{path.name} isn't a project saved by this library, or it's damaged.")
    if not isinstance(data, dict) or not isinstance(data.get("epifiles"), int):
        raise damaged
    if data["epifiles"] > VERSION:
        raise FileError(f"{path.name} was saved by a newer version of this library.")
    where, by_hand = "", "source" not in data  # this library always says which program the answers came from
    try:
        project = Project(path)
        project.name, project.title, project.format = data.get("name") or path.stem, data.get("title") or "", data.get("source") or ""
        project.programs = {str(k): str(v) for k, v in (data.get("programs") or {}).items()}
        project.links = [{k: d.get(k) for k in ("from_form", "from", "to_form", "to")} for d in data.get("links") or []]
        project.repeating_events = set(data.get("repeating_events", ()))
        pictures = [base64.b64decode(p, validate=True) for p in data.get("pictures") or []]
        for n, d in enumerate(data["forms"], 1):
            where = f"form {n}"
            where = f"the form {d['name']}"
            fields, odd = [], []
            for m, item in enumerate(d["fields"], 1):
                where = f"question {m} of the form {d['name']}"
                where = f"{item['name']} in the form {d['name']}"
                if by_hand:
                    item = {"type": "text", **item}
                    odd += [f"{item['name']} has {k}, which isn't something a question can have, so it was ignored." for k in item if k not in _KEYS]
                    if item["type"] not in _KINDS:
                        odd.append(f"{item['name']} has a type this library doesn't know, {item['type']}, so its answers were left as they are.")
                more = {p: item[p] for p in _PARTS if p in item}
                if more.get("position") is not None:
                    more["position"] = tuple(more["position"])
                details = dict(item.get("details") or {})
                if "choices" in item:
                    details["choices"] = [Choice(_unpack(c["value"]), c.get("label") or "", c.get("missing", False)) for c in item["choices"]]
                fields.append(Field(item["name"], item.get("prompt") or "", item["type"], details=details, **more))
            kinds = {f.name: f.type for f in fields}
            columns = [*d.get("keys", ["_record"]), *(f.name for f in fields if f.has_answer)]
            rows, wrong = [], {}
            for m, r in enumerate(d.get("records", ()), 1):
                where = f"record {m} of the form {d['name']}"
                unknown = r.keys() - set(columns)
                if unknown:
                    raise FileError(f"{path.name} has answers in {d['name']} to questions it doesn't describe: {', '.join(sorted(unknown))}.")
                rows.append({c: _unpack(r.get(c), kinds.get(c, "")) for c in columns})
                for c in r if by_hand else ():
                    v = rows[-1][c]
                    if v is not None and not isinstance(r[c], dict) and not isinstance(v, _FITS.get(kinds.get(c), object)):
                        wrong.setdefault(c, []).append(m)
            odd += [f"{c} has {len(at)} answers that don't fit its type, left as they are. The first is in record {at[0]}." for c, at in wrong.items()]
            if "keys" not in d and all(r["_record"] is None for r in rows):  # written by hand, or by another program
                rows = [{**r, "_record": n} for n, r in enumerate(rows, 1)]
            form = Form(d["name"], fields, d.get("pages"), d.get("check_code") or "", d.get("parent"), rows, d.get("keys", ["_record"]), d.get("id", None if "keys" in d else "_record"), d.get("parent_id"))
            form.title, form.notes = d.get("title") or "", [*d.get("problems", ()), *odd]
            if d.get("page_size"):
                wide, tall = d["page_size"]
                if not all(type(x) is int and 0 < x < 20000 for x in (wide, tall)):
                    raise ValueError
                form.page_size = (wide, tall)
            for b in d.get("backgrounds") or []:
                if b and b.get("colour") and not re.fullmatch("#[0-9a-f]{6}", b["colour"]):
                    raise ValueError
                form.backgrounds = [*form.backgrounds, b and Background(None if b.get("picture") is None else pictures[b["picture"]], str(b.get("layout") or ""), b.get("colour"))]
            project.forms.append(form)
    except (KeyError, IndexError, TypeError, ValueError, AttributeError, binascii.Error) as e:
        if isinstance(e, FileError):
            raise
        if where:
            what = f"{e.args[0]} is missing" if isinstance(e, KeyError) else "something isn't written as it should be"
            raise FileError(f"{path.name} can't be read: {what} in {where}.") from None
        raise damaged from None
    project.link_grids()
    return project


def read(path) -> Project:
    path = Path(path)
    try:
        data = json.loads(path.read_bytes().decode("utf-8-sig"))
    except (ValueError, RecursionError):
        raise FileError(f"{path.name} isn't JSON, or it's damaged.") from None
    return from_dict(data, path)
