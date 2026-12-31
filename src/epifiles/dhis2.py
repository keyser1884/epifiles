"""DHIS2: tracked entities, enrolments and events, as JSON in the old and the new arrangement or as CSV, and sets of data values
as JSON, CSV or XML. The metadata can be given as a dictionary, which says what the questions and their answers mean."""
from __future__ import annotations

import csv
import functools
import hashlib
import json
import xml.etree.ElementTree as ET
from datetime import date, datetime, time
from pathlib import Path

from .model import Choice, FileError, Form, Project, read_table, read_xml
from .nested import Sheet, as_json, below, gather, load, save_json, spread
from .saving import as_text, columns, digits, finite, mark_of, without_numbering

# What the old arrangement called things
_NEW = {
    "trackedEntityInstance": "trackedEntity", "trackedEntityInstances": "trackedEntities", "eventDate": "occurredAt", "incidentDate": "occurredAt", "dueDate": "scheduledAt", "enrollmentDate": "enrolledAt", "created": "createdAt",
    "lastUpdated": "updatedAt", "lastUpdatedAtClient": "updatedAtClient", "completedDate": "completedAt", "followup": "followUp", "storedDate": "storedAt",
}
_LISTS = {"trackedEntities": "trackedEntity", "enrollments": "enrollment", "events": "event", "relationships": "relationship"}
_KINDS = {
    "NUMBER": "number", "INTEGER": "number", "INTEGER_POSITIVE": "number", "INTEGER_NEGATIVE": "number", "INTEGER_ZERO_OR_POSITIVE": "number", "PERCENTAGE": "number", "UNIT_INTERVAL": "number", "BOOLEAN": "yes/no", "TRUE_ONLY": "yes/no",
    "DATE": "date", "AGE": "date", "DATETIME": "datetime", "TIME": "time",
}
_SET = ["dataElement", "period", "orgUnit", "categoryOptionCombo", "attributeOptionCombo", "value", "storedBy", "created", "lastUpdated", "comment", "followup"]
_SET_CSV = ["dataelement", "period", "orgunit", "categoryoptioncombo", "attributeoptioncombo", "value", "storedby", "timestamp", "comment", "followup"]
_EVENT_CSV = ["event", "status", "program", "programStage", "enrollment", "orgUnit", "occurredAt", "scheduledAt", "geometry", "followUp", "deleted", "createdAt", "createdAtClient", "updatedAt", "updatedAtClient", "completedBy", "completedAt", "updatedBy", "attributeOptionCombo", "attributeCategoryOptions", "assignedUser", "dataElement", "value", "storedBy", "providedElsewhere"]


def is_dhis2(data) -> bool:
    if not isinstance(data, dict):
        return False
    if data.keys() & {"trackedEntityInstances", "trackedEntities", "dataValues", "trackedEntity", "trackedEntityInstance"}:
        return True
    if data.keys() <= _LISTS.keys() and data and not any(data.values()):
        return True  # an export with nothing in it
    first = next((data[k][0] for k in ("events", "enrollments", "relationships", "instances") if isinstance(data.get(k), list) and data[k]), None)
    return isinstance(first, dict) and bool(first.keys() & {"orgUnit", "program", "programStage", "trackedEntityType", "relationshipType"})


def is_metadata(data) -> bool:
    return isinstance(data, dict) and isinstance(data.get("programStages"), list) and isinstance(data.get("dataElements"), list)


def csv_kind(head: list[str]) -> str:
    """Which of DHIS2's CSV files has these headings, if any."""
    names = {h.strip().lower() for h in head}
    return "events" if {"event", "programstage", "dataelement", "value"} <= names else "values" if {"dataelement", "period", "orgunit", "value"} <= names else ""


class _Metadata:
    def __init__(self, path=None):
        data = {} if path is None else load(path)
        try:
            if path is not None and not {"dataElements", "trackedEntityAttributes", "programs", "programStages"} & data.keys():
                raise TypeError
            by_id = {k: {x["id"]: x for x in data.get(k) or []} for k in ("dataElements", "trackedEntityAttributes", "programStages", "programs", "options", "organisationUnits", "categoryOptionCombos", "trackedEntityTypes")}
            self.elements, self.attributes, self.stages, self.programs = (by_id[k] for k in ("dataElements", "trackedEntityAttributes", "programStages", "programs"))
            for p in self.programs.values():
                for s in p.get("programStages") or []:
                    if "programStageDataElements" in s:
                        self.stages.setdefault(s["id"], s)
            self.places, self.combos = by_id["organisationUnits"], by_id["categoryOptionCombos"]
            self.sets: dict[str, list[Choice]] = {}
            for s in data.get("optionSets") or []:
                options = [by_id["options"].get(o["id"], o) for o in s.get("options") or []]
                self.sets[s["id"]] = [Choice(o["code"], o.get("name") or o["code"]) for o in sorted(options, key=lambda o: o.get("sortOrder") or 0) if "code" in o]
        except (KeyError, TypeError, AttributeError):
            raise FileError(f"{Path(path).name} is damaged, or it isn't metadata from DHIS2.") from None

    def question(self, sheet: Sheet, kind: str, uid: str, required: bool = False) -> str:
        """The column for a data element or an attribute, which is named by its code if it has one."""
        columns = sheet.columns
        if (kind, uid) not in columns:
            about = (self.elements if kind == "dataElement" else self.attributes).get(uid, {})
            taken = {n.lower() for n in sheet.fields} | {"_record", "_parent"}
            name = next((n for n in (about.get("code"), uid, f"{kind}_{uid}") if n and n.lower() not in taken), f"{kind}_{uid}_")
            choices = self.sets.get((about.get("optionSet") or {}).get("id"), [])
            f = sheet.ask(name, about.get("formName") or about.get("name") or uid, "option" if choices else _KINDS.get(about.get("valueType"), "text") if about else "?", choices, 2, **{kind: uid}, **({"valueType": about["valueType"]} if "valueType" in about else {}))
            f.required = required
            columns[kind, uid] = name
        return columns[kind, uid]


def _modern(v):
    """The same thing with the names the new arrangement uses."""
    if isinstance(v, list):
        return [_modern(x) for x in v]
    if isinstance(v, dict):
        return {_NEW.get(k, k): x if k in ("geometry", "dataValues", "attributes") else _modern(x) for k, x in v.items()}
    return v


class _Tracker:
    def __init__(self, metadata: _Metadata):
        self.meta, self.sheets, self.rows, self.dropped = metadata, {}, {}, False

    def sheet(self, key, name: str, title: str, parent: Sheet | None, what: str) -> Sheet:
        if key not in self.sheets:
            taken = {s.name.lower() for s in self.sheets.values()}
            while name.lower() in taken:
                name += "_"
            s = self.sheets[key] = Sheet(name, title, parent, [title or name, "Questions"])
            s.what, s.columns = what, {}
            s.ask(_LISTS[what], "", "text", dhis2=what)
        return self.sheets[key]

    def put(self, sheet: Sheet, parent: dict | None, record: dict, listed: tuple) -> dict:
        row = sheet.add(parent)
        kinds = {"orgUnit": ("option", self.places)} if self.meta.places else {}
        spread(self.sheets, sheet, row, record, "", {"attributes", "dataValues", *listed}, kinds, ("geometry",))
        for kind, answers in (("attribute", record.get("attributes")), ("dataElement", record.get("dataValues"))):
            for a in answers or []:
                row[self.meta.question(sheet, kind, a[kind])] = a.get("value")
                self.dropped = self.dropped or bool(a.keys() - {kind, "value", "code", "displayName", "valueType"})
        uid = record.get(_LISTS[sheet.what])
        if uid:
            self.rows[sheet.what, uid] = (sheet, row)
        return row

    @functools.cached_property
    def places(self):
        return [Choice(k, v.get("name") or k) for k, v in self.meta.places.items()]

    def entity(self, r: dict):
        sheet = self.sheet("entities", "trackedEntities", "Tracked entities", None, "trackedEntities")
        row = self.put(sheet, None, r, ("enrollments",))
        for e in r.get("enrollments") or []:
            self.enrollment(e, sheet, row)

    def enrollment(self, r: dict, above: Sheet | None = None, row: dict | None = None):
        if above is None:
            above, row = self.rows.get(("trackedEntities", r.get("trackedEntity")), (None, None))
        sheet = self.sheet(("enrollments", above is None), "enrollments", "Enrolments", above, "enrollments")
        made = self.put(sheet, row, r, ("events",))
        for e in r.get("events") or []:
            self.event(e, sheet, made)

    def event(self, r: dict, above: Sheet | None = None, row: dict | None = None):
        if above is None:
            above, row = self.rows.get(("enrollments", r.get("enrollment")), (None, None))
        self.put(self.stage(r.get("programStage") or r.get("program") or "", above), row, r, ())

    def stage(self, stage: str, above: Sheet | None) -> Sheet:
        about = self.meta.stages.get(stage, {})
        key = ("events", stage, above.name if above else None)
        new = key not in self.sheets
        sheet = self.sheet(key, about.get("name") or f"events_{stage}".rstrip("_"), about.get("name") or "Events", above, "events")
        if new:
            for d in sorted(about.get("programStageDataElements") or [], key=lambda d: d.get("sortOrder") or 0):
                if isinstance(d.get("dataElement"), dict):
                    self.meta.question(sheet, "dataElement", d["dataElement"]["id"], bool(d.get("compulsory")))
        return sheet

    def forms(self) -> list[Form]:
        sheets = list(self.sheets.values())
        for s in sheets:
            for f in s.fields.values():
                if hasattr(s, "what") and f.page == 1:
                    f.details["dhis2"] = s.what
        out = [s.form() for s in sheets]
        for s, form in zip(sheets, out):
            if self.dropped and getattr(s, "columns", None):
                form.notes.append("Who entered each answer and when isn't kept, only the answers.")
        return out


def read(path: Path, data, dictionary=None) -> Project:
    project = Project(path)
    project.format = "DHIS2"
    meta = _Metadata(dictionary)
    try:
        if "dataValues" in data and not data.keys() & {"event", "programStage"}:
            project.forms = [_values(data["dataValues"], data, meta)]
            return project
        data = _modern(data)
        if any(not isinstance(data[k], list) for k in _LISTS if data.get(k) is not None):
            raise TypeError
        tracker = _Tracker(meta)
        if isinstance(data.get("instances"), list):
            for r in data["instances"]:
                what = next((k for k, uid in (("relationships", "relationship"), ("events", "event"), ("enrollments", "enrollment"), ("trackedEntities", "trackedEntity")) if uid in r), "events")
                data.setdefault(what, []).append(r)
        elif not any(isinstance(data.get(k), list) for k in _LISTS) or data.keys() & {"trackedEntity", "enrollment", "event"}:
            data = {"events" if "event" in data else "enrollments" if "enrollment" in data else "trackedEntities": [data]}
        for r in data.get("trackedEntities") or []:
            tracker.entity(r)
        for r in data.get("enrollments") or []:
            tracker.enrollment(r)
        for r in data.get("events") or []:
            tracker.event(r)
        for r in data.get("relationships") or []:
            sheet = tracker.sheet("relationships", "relationships", "Relationships", None, "relationships")
            tracker.put(sheet, None, r, ())
        if not tracker.sheets:
            for stage in meta.stages:
                tracker.stage(stage, None)
        project.forms = tracker.forms()
    except (KeyError, TypeError, AttributeError, RecursionError):
        raise FileError(f"{path.name} is damaged, or it isn't from DHIS2.") from None
    return project


_WHOLE = ("dataSet", "completeDate")  # which belong to a whole set of values


def _values(records: list, top: dict, meta: _Metadata) -> Form:
    """A set of data values stays as it is, one to a row, because each has its own period and place."""
    sheet = Sheet("dataValues", "Data values")
    known = {"dataElement": meta.elements, "orgUnit": meta.places, "categoryOptionCombo": meta.combos, "attributeOptionCombo": meta.combos}
    for name in _SET:
        choices = [Choice(k, v.get("name") or k) for k, v in known.get(name, {}).items()]
        sheet.ask(name, "", "option" if choices else "yes/no" if name == "followup" else "" if name in ("created", "lastUpdated") else "text", choices)
    usual = {k: top[k] for k in ("period", "orgUnit", "attributeOptionCombo", *_WHOLE) if isinstance(top.get(k), str)}
    for r in records:
        row = sheet.add()
        for k, v in {**usual, **{k: v for k, v in r.items() if v not in (None, "")}}.items():
            k = "lastUpdated" if k == "timestamp" else "followup" if k == "followUp" else k
            if not isinstance(v, (dict, list)):
                sheet.ask(k, "", "text")
                row[k] = v
    return sheet.form()


def read_csv(path: Path, dictionary=None, encoding: str | None = None) -> Project:
    head, rows = read_table(path, encoding)
    kind = csv_kind(head)
    if not kind:
        raise FileError(f"{path.name} isn't one of DHIS2's CSV files.")
    names = {n.lower(): n for n in [*_SET, *_NEW, *_EVENT_CSV]}
    head = [names.get(h.lower(), h) for h in head]
    if kind == "values":
        return read(path, {"dataValues": [dict(zip(head, r)) for r in rows]}, dictionary)
    events: dict[str, dict] = {}
    for r in rows:
        cells = {k: v for k, v in zip(head, r) if v != ""}
        answer = {k: cells.pop(k) for k in ("dataElement", "value", "storedBy", "providedElsewhere") if k in cells}
        for k, v in cells.items():
            if v in ("true", "false"):
                cells[k] = v == "true"
            elif k in ("latitude", "longitude"):
                try:
                    cells[k] = float(v)
                except ValueError:
                    pass
        event = events.setdefault(cells.get("event") or f"row {len(events)}", {**cells, "dataValues": []})
        if "dataElement" in answer:
            event["dataValues"].append(answer)
    return read(path, {"events": list(events.values())}, dictionary)


def read_values_xml(path: Path, dictionary=None) -> Project:
    root = read_xml(path, path.read_bytes(), "dataValueSet", "a set of data values from DHIS2")
    records = []
    for e in root.iter("dataValue"):
        records.append({**e.attrib, **{c.tag: c.text for c in e if c.text and c.tag not in e.attrib}})
    return read(path, {**root.attrib, "dataValues": records}, dictionary)


# ---------------------------------------------------------------- writing

def write_dhis2(project, path, deleted: bool = False, org_unit: str | None = None, date: str | None = None) -> list[str]:
    """A project from DHIS2 is written in the new arrangement. Anything else becomes an event programme for each form, with its
    metadata in a file beside it. org_unit is the ID of the place the records belong to, and date the question with the date of each."""
    path = Path(path)
    tables = project.tables_to_save(deleted)
    kind = path.suffix.lower()
    if kind not in (".json", ".csv", ".xml"):
        raise FileError("DHIS2's files end in .json, .csv or .xml.")
    values = next((t for t in tables if t.name == "dataValues"), None) if project.format == "DHIS2" else None
    if values:
        return _write_values(values, path, kind)
    if kind == ".xml":
        raise FileError("Only sets of data values can be written as XML for DHIS2. Use .json.")
    notes: list[str] = []
    data = _nest(tables) if project.format == "DHIS2" else _as_events(project, tables, path, org_unit, date, notes)
    if kind == ".json":
        save_json(path, data)
        return notes
    if data.keys() - {"events"}:
        raise FileError("DHIS2's CSV files only hold events, and this project has tracked entities or enrolments as well. Use .json.")
    _write_events(path, data["events"], notes)
    return notes


def _written(f, v):
    if f.details.get("dhis2") and isinstance(v, date) and not isinstance(v, datetime):
        return f"{v}T00:00:00.000"
    return as_json(v)


def _answer(v) -> str | None:
    if isinstance(v, (bytes, bytearray)):
        return None
    if isinstance(v, datetime):
        return as_json(v)
    if isinstance(v, time):
        return v.strftime("%H:%M")
    return str(v).lower() if isinstance(v, bool) else digits(v).removesuffix(".0") if isinstance(v, float) and v - v == 0 else as_text(v)


def _nest(tables: list[Form]) -> dict:
    kids = below(tables)
    what = {t.name: next((f.details["dhis2"] for f in t.fields if "dhis2" in f.details), None) for t in tables}
    inside = {t for t, w in what.items() if w}

    def build(t: Form, row: dict) -> dict:
        asked = {f.name for f in t.fields if f.details.keys() & {"attribute", "dataElement"}}
        out = gather(kids, t, row, _written, asked | inside)
        for kind, name in (("attribute", "attributes"), ("dataElement", "dataValues")):
            answers = [{kind: f.details[kind], "value": _answer(row[f.name])} for f in t.fields if kind in f.details and row.get(f.name) is not None]
            if answers:
                out[name] = answers
        for child, rows in kids.get(t.name, ()):
            if what[child.name] in ("enrollments", "events"):
                out.setdefault(what[child.name], []).extend(build(child, r) for r in rows.get(row["_record"], ()))
        return {k: v for k, v in out.items() if v != []}

    data: dict = {}
    for t in tables:
        if t.parent is None and what[t.name]:
            data.setdefault(what[t.name], []).extend(build(t, r) for r in t._rows)
    return data


def _uid(*said) -> str:
    """An ID in DHIS2's form: eleven letters and digits, starting with a letter. The same thing always gets the same one."""
    n = int.from_bytes(hashlib.sha256("\x1f".join(map(str, said)).encode("utf-8", "replace")).digest(), "big")
    signs = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    n, first = divmod(n, 52)
    out = signs[first]
    for _ in range(10):
        n, i = divmod(n, 62)
        out += signs[i]
    return out


class _Names:
    """Names cut to the length DHIS2 allows, and all different."""

    def __init__(self):
        self.taken = set()

    def __call__(self, name: str, most: int, what: str) -> str:
        name = " ".join(name.split()) or "unnamed"
        out, n = name[:most], 1
        while (what, out.lower()) in self.taken:
            n += 1
            out = f"{name[: most - len(str(n)) - 1]}_{n}"
        self.taken.add((what, out.lower()))
        return out


def _as_events(project, tables: list[Form], path: Path, place: str | None, when: str | None, notes: list[str]) -> dict:
    meta = {k: [] for k in ("optionSets", "options", "dataElements", "programs", "programStages")}
    name_it, events, undated = _Names(), [], 0
    types = {"number": "NUMBER", "yes/no": "BOOLEAN", "date": "DATE", "datetime": "DATETIME", "time": "TIME", "text": "LONG_TEXT"}
    title = getattr(project, "title", "") or project.name
    found_date = False
    for t in tables:
        t = without_numbering(t, project)
        rows = t._rows
        program, stage = _uid(project.name, t.name, "program"), _uid(project.name, t.name, "stage")
        cols, elements = finite(columns(t, notes, rows), t, notes), []
        for c in cols:
            uid = _uid(project.name, t.name, c.name)
            about = {"id": uid, "name": name_it(f"{t.name} {c.name}", 230, "element"), "shortName": name_it(f"{t.name} {c.name}", 50, "short"), "code": name_it(c.name, 50, "code"), "formName": (c.field.prompt or c.name)[:230], "domainType": "TRACKER", "aggregationType": "NONE", "valueType": types[c.kind]}
            if c.choices:
                about["valueType"] = "TEXT"
                options = _uid(uid, "options")
                refs, codes = [], _Names()
                for n, choice in enumerate(c.choices, 1):
                    o = {"id": _uid(options, n), "code": _answer(choice.value), "name": codes(choice.label or as_text(choice.value), 230, "name"), "sortOrder": n, "optionSet": {"id": options}}
                    refs.append({"id": o["id"]})
                    meta["options"].append(o)
                listed = {_answer(x.value) for x in c.choices}
                extra = [v for v in dict.fromkeys(_answer(v) for v in c.values if v is not None) if v not in listed]
                if extra:
                    notes.append(f"{c.name} in {t.name} has answers that aren't in its list, and DHIS2 won't accept those records: {', '.join(extra[:3])}.")
                meta["optionSets"].append({"id": options, "name": name_it(f"{t.name} {c.name}", 230, "set"), "code": about["code"], "valueType": "TEXT", "options": refs})
                about["optionSet"] = {"id": options}
            meta["dataElements"].append(about)
            elements.append((uid, c))
        meta["programs"].append({"id": program, "name": name_it(f"{title} {t.name}", 230, "program"), "shortName": name_it(f"{title} {t.name}", 50, "program short"), "programType": "WITHOUT_REGISTRATION", "programStages": [{"id": stage}], **({"organisationUnits": [{"id": place}]} if place else {})})
        meta["programStages"].append({"id": stage, "name": t.name[:230], "program": {"id": program}, "sortOrder": 1, "programStageDataElements": [{"id": _uid(stage, uid), "programStage": {"id": stage}, "dataElement": {"id": uid}, "compulsory": c.field.required and None not in c.values, "sortOrder": n} for n, (uid, c) in enumerate(elements, 1)]})
        dated = next((c for c in cols if when and c.name.lower() == when.lower() and c.kind in ("date", "datetime")), None)
        found_date = found_date or dated is not None
        for n in range(len(rows)):
            on = dated.values[n] if dated else None
            undated += on is None
            events.append({"event": _uid(project.name, t.name, "event", n, mark_of(rows[n])), "program": program, "programStage": stage, **({"orgUnit": place} if place else {}), "status": "COMPLETED", **({"occurredAt": as_text(on).replace(" ", "T")[:19]} if on else {}),
                           "dataValues": [{"dataElement": uid, "value": _answer(c.values[n])} for uid, c in elements if c.values[n] is not None]})
    if when and not found_date:
        raise FileError(f"{project.name} has no question called {when} whose answers are dates.")
    beside = path.with_name(path.stem + ".metadata.json")
    save_json(beside, meta)
    notes.append(f"The programmes and their questions are in {beside.name}. Import that into DHIS2 first.")
    if not place:
        notes.append("DHIS2 needs to know which place each record belongs to. Give org_unit, or fill it in before importing.")
    if undated:
        notes.append(f"{undated} records have no date, and DHIS2 needs one. Give date, the name of the question that has it, or fill it in before importing.")
    return {"events": events}


def _write_events(path: Path, events: list[dict], notes: list[str]):
    left = {k for e in events for k, v in e.items() if k not in _EVENT_CSV and k != "dataValues" or isinstance(v, (dict, list)) and k not in ("geometry", "dataValues")}
    if left:
        notes.append(f"DHIS2's CSV files have no column for these, so they were left out: {', '.join(sorted(left))}.")
    with open(path, "w", newline="", encoding="utf-8", errors="replace") as f:
        w = csv.writer(f)
        w.writerow(_EVENT_CSV)
        for e in events:
            shared = {k: json.dumps(v) if isinstance(v, (dict, list)) else _answer(v) for k, v in e.items() if k != "dataValues" and k not in left}
            for a in e.get("dataValues") or [{}]:
                w.writerow([{**shared, **a}.get(c, "") for c in _EVENT_CSV])


def _write_values(t: Form, path: Path, kind: str) -> list[str]:
    rows = [{f.name: r[f.name] if isinstance(r[f.name], bool) else _answer(r[f.name]) for f in t.fields if r[f.name] is not None} for r in t._rows]
    for r in rows if kind == ".json" else ():
        if r.get("deleted") in ("true", "false"):
            r["deleted"] = r["deleted"] == "true"
    top = {k: rows[0][k] for k in _WHOLE if rows and k in rows[0] and all(r.get(k) == rows[0][k] for r in rows)}
    rows = [{k: v for k, v in r.items() if k not in top} for r in rows]
    if kind == ".json":
        save_json(path, {**top, "dataValues": rows})
        return []
    if kind == ".xml":
        ET.register_namespace("", "http://dhis2.org/schema/dxf/2.0")
        root = ET.Element("{http://dhis2.org/schema/dxf/2.0}dataValueSet", top)
        for r in rows:
            ET.SubElement(root, "{http://dhis2.org/schema/dxf/2.0}dataValue", {k: _answer(v) for k, v in r.items()})
        ET.indent(root)
        ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
        return []
    notes = []
    gone = sum(r.get("deleted") in (True, "true") for r in rows)
    if gone:
        rows = [r for r in rows if r.get("deleted") not in (True, "true")]
        notes.append(f"{gone} values are marked as deleted, which DHIS2's CSV files can't say, so they were left out.")
    left = sorted({k for r in rows for k in r} - {*_SET[:7], "lastUpdated", "comment", "followup", "deleted"} | top.keys())
    if left:
        notes.append(f"DHIS2's CSV files have no column for these, so they were left out: {', '.join(left)}.")
    with open(path, "w", newline="", encoding="utf-8", errors="replace") as f:
        w = csv.writer(f, quoting=csv.QUOTE_ALL)
        w.writerow(_SET_CSV)
        for r in rows:
            r["timestamp"] = r.get("lastUpdated")
            w.writerow([_answer(r[k]) if r.get(k) is not None else "" for k in [*_SET[:7], "timestamp", "comment", "followup"]])
    return notes
