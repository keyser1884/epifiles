"""REDCap projects, from either of the ways REDCap lets people take one away.

One is the project's XML file, saved with its records. The other is a CSV export of the raw data, with the project's
data dictionary. Each instrument becomes a form, with a record for every time it was filled in.
"""
from __future__ import annotations

import csv
import re
from datetime import date, datetime, time
from pathlib import Path

from . import saving
from .model import Choice, Field, FileError, Form, Project, clock, number, read_table, read_xml

_TYPES = {"text": "text", "notes": "multiline", "textarea": "multiline", "radio": "option", "dropdown": "codes", "select": "codes", "sql": "codes", "checkbox": "checkbox", "yesno": "yes/no",
          "truefalse": "yes/no", "calc": "number", "slider": "number", "file": "file", "descriptive": "label"}
_STATUS = [("0", "Incomplete"), ("1", "Unverified"), ("2", "Complete")]
_MORE = ("Identifier", "CustomAlignment", "QuestionNumber", "MatrixGroupName", "MatrixRanking", "FieldAnnotation")
_FIXED = ("redcap_event_name", "redcap_repeat_instrument", "redcap_repeat_instance", "redcap_data_access_group")
_LINE_BREAK = re.compile(rb'(?<= Value=")[^"]*(?=")')


class RedcapForm(Form):
    """An instrument. _record is the record's ID, _event is only used in projects with events, and _instance counts repeats."""

    key_columns = ["_record", "_event", "_instance", "_group"]
    id_column = None  # a record can be there once for every event and repeat

    def __init__(self, name, fields, title="", missing=()):
        super().__init__(name, fields, [title or name])
        self._entries: dict[tuple, dict] = {}
        self.notes: list[str] = []
        self._missing = {code for code, _ in missing}
        for f in fields:
            if missing and f.details.get("choices"):
                f.details["choices"] = f.details["choices"] + [Choice(c, label, True) for c, label in missing]

    def _read(self, deleted):
        self.problems = list(self.notes)
        out, odd = [], {}
        asked = [f for f in self.fields if f.has_answer]
        listed = {f.name: {c.value for c in f.details["choices"]} for f in asked if f.details.get("choices")}
        # A record's ID can be a number that starts with zeros, which have to stay
        ids = {f.name for f in asked if f.type == "number" and all(a.get(f.name, "") in ("", key[0]) for key, (_, a) in self._entries.items())
               and any((v := number(a.get(f.name, ""))) is not None and saving.digits(v) != a[f.name] for _, a in self._entries.values())}
        unlisted = {}
        for (record, event, instance), (group, answers) in self._entries.items():
            row = {"_record": record, "_event": event, "_instance": instance, "_group": group}
            for f in asked:
                s = answers.get(f.name, "")
                row[f.name], understood = (s or None, True) if f.name in ids else _answer(f, s, self._missing)
                if s and f.name in listed and s not in listed[f.name] and s not in self._missing:
                    unlisted.setdefault(f.name, []).append(record)
                if not understood:
                    odd.setdefault(f.name, []).append(record)
            out.append(row)
        for name, where in odd.items():
            self.problems.append(f"{name} has {len(where)} answers that don't fit its type, left as text. The first is in record {where[0]}.")
        for name, where in unlisted.items():
            self.problems.append(f"{name} has {len(where)} answers that aren't in its list. The first is in record {where[0]}.")
        return out


def _answer(f: Field, s: str, missing):
    if s == "":
        # A checkbox is only stored if it's ticked
        return (False if f.type == "checkbox" else None), True
    if s in missing or f.details.get("choices"):
        return s, True
    if s == "[not completed]" and f.name.endswith("_timestamp"):
        return None, True
    v = s
    if f.type == "number":
        v = number(s.replace(",", ".") if "comma" in f.details["validation"] else s)
        if v is None and f.details["kind"] == "calc":
            return s, True  # a calculation can also give text or a date
    elif f.type in ("checkbox", "yes/no"):
        v = {"1": True, "0": False}.get(s)
    elif f.type in ("date", "datetime"):
        try:
            v = date.fromisoformat(s) if f.type == "date" else datetime.fromisoformat(s)
        except ValueError:
            v = None
    elif f.type == "time":
        v = clock(s)
    return (s, False) if v is None else (v, True)


def _field(name, prompt, kind, validation, choices, **more) -> Field:
    v = validation.lower()
    shape = _TYPES.get(kind, "text")
    if kind == "text":
        shape = ("date" if v.startswith("date_") else "datetime" if v.startswith("datetime_") else "time" if v in ("time", "time_hh_mm_ss") else "phone" if v.startswith("phone") else
                 "number" if v in ("int", "integer", "float") or v.startswith("number") else "text")
    details = {"kind": kind, "validation": v, **more.pop("details", {})}
    if choices and shape not in ("checkbox", "yes/no"):
        details["choices"] = [Choice(c, label) for c, label in choices]
    if "comma" in v:
        more.update({k: more[k].replace(",", ".") for k in ("lower", "upper") if more.get(k)})
    return Field(name=name, prompt=prompt, type=shape, page=1, details=details, **more)


def read(path) -> Project:
    """Reads a project's XML file."""
    path = Path(path)
    data = _LINE_BREAK.sub(lambda m: re.sub(rb"\r\n|[\r\n\t]", lambda c: b"&#9;" if c[0] == b"\t" else b"&#10;", m[0]), path.read_bytes())
    root = read_xml(path, data, "ODM", "a REDCap project")
    if root.get("SourceSystem", "REDCap") != "REDCap":
        raise FileError(f"{path.name} is in CDISC's ODM format, but it didn't come from REDCap, and only REDCap's kind is supported.")
    try:
        return _from_xml(root, path)
    except (AttributeError, KeyError, TypeError, ValueError) as e:
        if isinstance(e, FileError):
            raise
        raise FileError(f"{path.name} is damaged, or uses something this library doesn't know.") from None


def _words(e, tag) -> str:
    found = e.find(tag) if e is not None else None
    return " ".join("".join(found.itertext()).split()) if found is not None else ""


def _from_xml(root, path) -> Project:
    study = root.find("Study")
    meta = study.find("MetaDataVersion")
    lists = {c.get("OID"): c for c in meta.iterfind("CodeList")}
    items = {i.get("OID"): i for i in meta.iterfind("ItemDef")}
    groups = {g.get("OID"): [r.get("ItemOID") for r in g.iterfind("ItemRef")] for g in meta.iterfind("ItemGroupDef")}
    missing = _choices(study.findtext("GlobalVariables/MissingDataCodes") or "", "\n")
    project = Project(path)
    project.format, project.title = "REDCap", _words(study, "GlobalVariables/StudyName")
    forms = {}
    for d in meta.iterfind("FormDef"):
        fields = [_item(items[i], lists) for g in d.iterfind("ItemGroupRef") for i in groups[g.get("ItemGroupOID")] if i in items and i not in _FIXED]
        forms[d.get("OID")] = RedcapForm(d.get("FormName") or d.get("OID"), fields, d.get("Name") or "", missing)
    project.forms = list(forms.values())
    events = {e.get("OID"): e.get("UniqueEventName") for e in meta.iterfind("StudyEventDef")}
    repeats = {(r.get("UniqueEventName"), r.get("RepeatInstrument")) for r in root.iter("RepeatingInstrument")}
    repeating_events = {r.get("UniqueEventName") for r in root.iter("RepeatingEvent")}
    project.repeating_events = repeating_events
    unknown, lost = set(), {}
    asked = {name: {f.name for f in form.fields} for name, form in forms.items()}
    for subject in root.iterfind("ClinicalData/SubjectData"):
        record, group, filled = subject.get("SubjectKey"), None, []
        for parent in (subject, *subject.iterfind("StudyEventData")):
            event = parent.get("UniqueEventName") or events.get(parent.get("StudyEventOID"))
            for entry in parent.iterfind("FormData"):
                form = forms.get(entry.get("FormOID"))
                if form is None:
                    unknown.add(entry.get("FormOID"))
                    continue
                instance = entry.get("FormRepeatKey") if (event, form.name) in repeats or not events and form.name in {n for _, n in repeats} else parent.get("StudyEventRepeatKey") if event in repeating_events else None
                answers = {}
                for i in entry.iter("ItemData"):
                    answers[i.get("ItemOID")] = i.get("Value") or ""
                for i in entry.iter("ItemDataBase64Binary"):
                    answers[i.get("ItemOID")] = i.get("DocName") or "file"
                group = answers.pop("redcap_data_access_group", "") or group
                for name in [n for n, v in answers.items() if v and n not in asked[entry.get("FormOID")] and n not in _FIXED]:
                    lost.setdefault(entry.get("FormOID"), {})[name] = None
                filled.append((form, (record, event, int(instance) if instance else None), answers))
        for form, key, answers in filled:
            before = form._entries.setdefault(key, (group, {}))[1]
            if before.keys() & answers.keys():
                raise FileError(f"{path.name} has two sets of answers for {form.name} in record {key[0]}, and nothing to tell them apart.")
            before.update(answers)
    for name, items in lost.items():
        forms[name].notes.append(f"{path.name} has answers to questions that it doesn't describe, which were left out: {', '.join(items)}.")
    if unknown:
        raise FileError(f"{path.name} has answers for instruments it doesn't describe: {', '.join(sorted(map(str, unknown)))}.")
    return project


def _item(e, lists) -> Field:
    ref = e.find("CodeListRef")
    kind, coded = e.get("FieldType") or "text", lists.get(ref.get("CodeListOID")) if ref is not None else None
    choices = [(c.get("CodedValue"), _words(c, "Decode")) for c in coded.iterfind("CodeListItem")] if coded is not None else []
    prompt, details = _words(e, "Question/TranslatedText"), dict(e.attrib)
    if kind == "checkbox":
        code = e.get("OID").partition("___")[2]
        every = _choices(coded.get("CheckboxChoices") or "", "|") if coded is not None else []
        details.update(Variable=e.get("OID").partition("___")[0], Question=prompt, Options=" | ".join(f"{c}, {label}" for c, label in every))
        prompt = _ticked(prompt, code, every)
    limits = {c.get("Comparator"): c.findtext("CheckValue") for c in e.iterfind("RangeCheck")}
    return _field(e.get("OID"), prompt, kind, e.get("TextValidationType") or ("datetime_" if e.get("DataType") == "datetime" else ""), choices, required=e.get("RequiredField") == "y",
                  lower=limits.get("GE"), upper=limits.get("LE"), details=details)


def _code(code: str) -> str:
    """How a checkbox's code appears in the name of its column."""
    return re.sub(r"[^a-z0-9_]", "_", code.lower())


def _ticked(prompt: str, code: str, choices) -> str:
    label = next((label for c, label in choices if _code(c) == _code(code)), code)
    return f"{prompt}: {label}" if prompt else label


def _choices(text: str, between: str) -> list[tuple[str, str]]:
    """Such as 1, Yes | 0, No."""
    out = []
    for part in text.split(between):
        code, _, label = part.partition(",")
        if code.strip():
            out.append((code.strip(), " ".join(label.split())))
    return out


def read_csv(path, dictionary, encoding: str | None = None) -> Project:
    """Reads a CSV export of the raw data, using the project's data dictionary."""
    path, dictionary = Path(path), Path(dictionary)
    names, rows = read_table(path, encoding)
    first, described = read_table(dictionary, encoding)
    if len(first) < 15 or first[0].lower() not in ("variable / field name", "field_name"):
        raise FileError(f"{dictionary.name} isn't a REDCap data dictionary.")
    forms: dict[str, list[Field]] = {}
    for d in described:
        name, form, section, kind, prompt, options, note, validation, low, high, _, branching, required = (x.strip() for x in d[:13])
        fields = forms.setdefault(form, [])
        details = {"SectionHeader": section, "FieldNote": note, "BranchingLogic": branching, **{k: v.strip() for k, v in zip(_MORE, (d[10], *d[13:])) if v.strip()}}
        if options and kind in ("calc", "slider", "sql"):
            details["Calculation" if kind == "calc" else "SliderLabels" if kind == "slider" else "Query"] = options
        prompt = " ".join(prompt.split())
        choices = _choices(options, "|") if kind in ("radio", "dropdown", "checkbox") else []
        if kind == "checkbox":
            fields += [_field(f"{name}___{_code(c)}", _ticked(prompt, c, choices), kind, "", [], required=required == "y", details={**details, "Variable": name, "Question": prompt, "Options": options}) for c, _ in choices]
        else:
            fields.append(_field(name, prompt, kind, validation, choices, required=required == "y", lower=low or None, upper=high or None, details=details))
    project = Project(path)
    project.format = "REDCap"
    for name, fields in forms.items():
        fields.append(_field(f"{name}_complete", "Complete?", "dropdown", "", _STATUS))
        project.forms.append(RedcapForm(name, fields))
    if not names:
        return project
    key, known = names[0], {f.name for form in project.forms for f in form.fields} | set(_FIXED)
    if key != described[0][0].strip():
        raise FileError(f"{path.name} doesn't match {dictionary.name}: its first column is {key}, and the first question is {described[0][0]}.")
    for n, form in enumerate(project.forms):  # surveys add these
        added = [_field(f"{form.name}_timestamp", "Survey Timestamp", "text", "datetime_", [])] if f"{form.name}_timestamp" in names else []
        if n == 0 and "redcap_survey_identifier" in names:
            added.insert(0, _field("redcap_survey_identifier", "Survey Identifier", "text", "", []))
        form.fields[:0] = added
        known |= {f.name for f in added}
    extra = [n for n in names if n not in known]
    if not set(names) & known - {key, *_FIXED}:
        raise FileError(f"{path.name} doesn't match {dictionary.name}. Export the raw data, not the labels.")
    project.repeating_events = set()
    filled, empty = set(), {}
    for row in rows:
        row = dict(zip(names, row))
        repeated, instance = row.get("redcap_repeat_instrument"), row.get("redcap_repeat_instance")
        if instance and not repeated:
            project.repeating_events.add(row.get("redcap_event_name"))
        if repeated and all(repeated != form.name for form in project.forms):
            raise FileError(f"{path.name} has answers for an instrument that {dictionary.name} doesn't describe: {repeated}. Export the raw data, not the labels.")
        kept = False
        for n, form in enumerate(project.forms):
            answers = {f.name: row[f.name] for f in form.fields if f.name in row}
            ticks = {f.name for f in form.fields if f.type == "checkbox"}
            # An export has 0 for a box that isn't ticked and for the status of a form that was never opened
            used = any(v != "" and k != key and not (v == "0" and (k in ticks or k == f"{form.name}_complete")) for k, v in answers.items())
            # The answers to a repeated instrument are in rows of their own
            if repeated == form.name or not repeated and (used or n == 0 and not row.get("redcap_event_name")):
                try:
                    count = int(instance) if instance else None
                except ValueError:
                    raise FileError(f"{path.name} has a repeat number that isn't a number: {instance}.") from None
                at, kept = (row[key], row.get("redcap_event_name") or None, count), True
                if used and (form.name, at) in filled:
                    raise FileError(f"{path.name} has two sets of answers for {form.name} in record {row[key]}, and nothing to tell them apart.")
                if used or at not in form._entries:
                    form._entries[at] = (row.get("redcap_data_access_group") or None, answers)
                if used:
                    filled.add((form.name, at))
        if not kept:
            empty.setdefault(row[key], (row, {f.name: row[f.name] for f in project.forms[0].fields if f.name in row}))
    known_records = {at[0] for form in project.forms for at in form._entries}
    for record, (row, answers) in empty.items():  # nobody has answered anything, but the record is there
        if record not in known_records:
            project.forms[0]._entries[record, row.get("redcap_event_name") or None, None] = (row.get("redcap_data_access_group") or None, answers)
    if extra:
        for form in project.forms[:1]:
            form.notes.append(f"{path.name} has columns that {dictionary.name} doesn't describe, which were left out: " + ", ".join(extra))
    return project


# ---------------------------------------------------------------- writing

_HEADINGS = ["Variable / Field Name", "Form Name", "Section Header", "Field Type", "Field Label", "Choices, Calculations, OR Slider Labels", "Field Note", "Text Validation Type OR Show Slider Number", "Text Validation Min",
             "Text Validation Max", "Identifier?", "Branching Logic (Show field only if...)", "Required Field?", "Custom Alignment", "Question Number (surveys only)", "Matrix Group Name", "Matrix Ranking?", "Field Annotation"]
_KINDS = {"textarea": "notes", "select": "dropdown"}


def write_redcap(project, path, form: str | None = None, deleted: bool = False) -> list[str]:
    """The records as REDCap imports them, in CSV, and a data dictionary that makes the project they belong in."""
    path, notes = Path(path), []
    tables = project.tables_to_save(deleted)
    if tables and all(t.key_columns == RedcapForm.key_columns for t in tables):
        described, heads, rows = _same(project, [saving.named(project, form, tables)] if form is not None else tables, notes)
    else:
        described, heads, rows = _new(project, path, form, tables, notes)
    dictionary = path.with_suffix(".dictionary.csv")
    for file, body in ((dictionary, [_HEADINGS, *described]), (path, [heads, *([r.get(h, "") for h in heads] for r in rows)])):
        with open(file, "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerows(body)
    notes.append(f"What the questions are is in {dictionary.name}. In REDCap, that goes in first, as the project's data dictionary.")
    if any(r.get("redcap_repeat_instance") for r in rows):
        repeated = sorted({r["redcap_repeat_instrument"] for r in rows if r.get("redcap_repeat_instrument")})
        notes.append(("These have to be made repeating instruments in REDCap before the records go in: " + ", ".join(repeated) if repeated else "The events have to be made repeating ones in REDCap before the records go in") + ".")
    if any(r.get("redcap_event_name") for r in rows):
        notes.append("The project has events, which have to be set up in REDCap before the records go in.")
    return notes


def _row(name, form, kind, prompt, **more) -> list[str]:
    said = {"Variable / Field Name": name, "Form Name": form, "Field Type": kind, "Field Label": prompt, **more}
    return [said.get(h) or "" for h in _HEADINGS]


def _said(v, validation: str = "") -> str:
    if isinstance(v, bool):
        return str(int(v))
    if isinstance(v, (int, float)):
        s = saving.digits(v)
        return s.replace(".", ",") if "comma" in validation else s
    if isinstance(v, datetime):
        return v.strftime("%H:%M" if validation.startswith("datetime_") and "seconds" not in validation and not v.second else "%H:%M:%S").join((f"{v.date()} ", ""))
    if isinstance(v, time):
        return v.strftime("%H:%M" if validation == "time" and not v.second else "%H:%M:%S")
    return saving.as_text(v)


def _same(project, tables, notes):
    """A project that came from REDCap keeps its own names, types and events."""
    repeating = getattr(project, "repeating_events", set())
    described, asked, rows, grouped = [], [], {}, False
    key = next((f.name for f in tables[0].fields if f.has_answer and not f.name.startswith("redcap_") and f.name != f"{tables[0].name}_timestamp"), None)
    if key is None or tables[0]._rows and all(r[key] is None for r in tables[0]._rows) or any(r[key] is not None and saving.code_text(r[key]) != str(r["_record"]) for r in tables[0]._rows):
        key = "record_id"  # the instrument that has the ID isn't there
        while any(f.name == key for t in tables for f in t.fields):
            key += "_"
        described.append(_row(key, tables[0].name, "text", "Record ID"))
    for t in tables:
        boxes = set()
        for f in t.fields:
            d = f.details
            kind = _KINDS.get(d.get("kind"), d.get("kind") or "text")
            if kind == "sql":
                kind = "dropdown"
                notes.append(f"{f.name} got its answers from a query, which can't be put in by hand, so it has the answers themselves.")
            if f.has_answer:
                asked.append(f.name)
            if kind == "file":
                _no_files(t, f.name, [r[f.name] for r in t._rows], notes)
            if f.name in (f"{t.name}_complete", f"{t.name}_timestamp", "redcap_survey_identifier"):
                continue
            name, prompt, options = f.name, f.prompt, " | ".join(f"{c.value}, {_label(c.label)}" for c in t.choices(f.name)) if f.has_answer else ""
            if kind == "checkbox":
                name = d.get("Variable") or f.name.partition("___")[0]
                if name in boxes:
                    continue
                boxes.add(name)
                prompt = d.get("Question", f.prompt.rpartition(": ")[0])
                options = d.get("Options") or " | ".join(f"{x.name.partition('___')[2]}, {_label(x.prompt.rpartition(': ')[2])}" for x in t.fields if x.name.startswith(name + "___"))
            more = {h: d.get(k) for h, k in (("Section Header", "SectionHeader"), ("Field Note", "FieldNote"), ("Identifier?", "Identifier"), ("Branching Logic (Show field only if...)", "BranchingLogic"), ("Custom Alignment", "CustomAlignment"),
                                             ("Question Number (surveys only)", "QuestionNumber"), ("Matrix Group Name", "MatrixGroupName"), ("Matrix Ranking?", "MatrixRanking"), ("Field Annotation", "FieldAnnotation"))}
            commas = lambda s: s.replace(".", ",") if s and "comma" in d.get("validation", "") else s  # noqa: E731, B023
            validation = d.get("validation", "") if kind in ("text", "slider", "file", "dropdown") else ""
            described.append(_row(name, t.name, kind, prompt, **more, **{"Choices, Calculations, OR Slider Labels": d.get("Calculation") or d.get("SliderLabels") or options, "Text Validation Type OR Show Slider Number": {"int": "integer", "float": "number"}.get(validation, validation),
                                                                       "Text Validation Min": commas(f.lower), "Text Validation Max": commas(f.upper), "Required Field?": "y" if f.required else ""}))
        for r in t._rows:
            record, event, instance, group = (r[k] for k in t.key_columns)
            repeated = t.name if instance and event not in repeating else ""
            row = rows.setdefault((record, event, repeated, instance), {key: record, "redcap_event_name": event or "", "redcap_repeat_instrument": repeated, "redcap_repeat_instance": instance or ""})
            if group:
                row["redcap_data_access_group"], grouped = group, True
            for f in t.fields:
                if f.has_answer and f.name != key:
                    row[f.name] = _said(r[f.name], f.details.get("validation", ""))
    if any(c.missing for t in tables for f in t.fields if f.has_answer for c in t.choices(f.name)):
        notes.append("The project has codes for missing answers, which are ordinary answers in the data dictionary. REDCap has them in its settings.")
    rows = list(rows.values())
    fixed = [h for h in _FIXED[:3] if any(r[h] or h == _FIXED[1] and r[_FIXED[2]] for r in rows)] + (["redcap_data_access_group"] if grouped else [])
    return described, [key, *fixed, *(n for n in dict.fromkeys(asked) if n != key)], rows


def _no_files(t, name, values, notes):
    if any(v is not None for v in values):
        notes.append(f"{name} in {t.name} has the names of files, but not the files. REDCap doesn't take those with the records, so they have to be put in by hand.")


def _label(s) -> str:
    return " ".join(str(s).replace("|", "/").split())


def _new(project, path, form, tables, notes):
    """Anything else becomes a project where the forms that belong to the first one are instruments that repeat."""
    family = saving.one_family(project, path, form, tables, notes)
    top, above = family[0], saving.parents(tables)
    instruments = saving.rename([saving.Column(t.name, None, "", [], []) for t in family], 50, notes, "REDCap", lower=True)
    taken = {n.upper() for n in _FIXED} | {f"{i}_{end}".upper() for i in instruments for end in ("complete", "timestamp")}
    described, asked, rows, places = [], [], [], {}
    missing = False
    for t, instrument in zip(family, instruments):
        ids = [r.get(t.id_column) for r in t._rows] if t.id_column else [None] * len(t._rows)
        counted = None in ids or len({saving.code_text(i) for i in ids}) < len(ids)
        if t is top:
            main = saving.rename([saving.Column("record_id" if counted else t.id_column.lstrip("_") + "_id" * (t.id_column == "_record"), None, "", [], [])], 100, [], "REDCap", lower=True, taken=taken)[0]
            described.append(_row(main, instrument, "text", "Record ID"))
            keep = {t.id_column} if not counted else set()
            made = [{main: str(n) if counted else saving.code_text(i)} for n, i in enumerate(ids, 1)]
            rows += made
            places[t.name] = {i: (r[main], None) for i, r in reversed([*zip(ids, made)])}
        else:
            known, counts, keep, made, orphans = places[above[t.name]], {}, {t.parent_column}, [], 0
            deep = above[t.name] != top.name
            up = saving.rename([saving.Column(f"{instrument}_belongs_to", None, "", [], [])], 100, [], "REDCap", taken=taken)[0] if deep else None
            if deep:
                described.append(_row(up, instrument, "text", f"Which {above[t.name]} this belongs to", **{"Text Validation Type OR Show Slider Number": "integer"}))
                asked.append(up)
            places[t.name] = {}
            for r, i in zip(t._rows, ids):
                if r[t.parent_column] not in known:
                    orphans += 1
                    made.append(None)
                    continue
                record, instance = known[r[t.parent_column]]
                counts[record] = counts.get(record, 0) + 1
                made.append({main: record, "redcap_repeat_instrument": instrument, "redcap_repeat_instance": str(counts[record]), **({up: str(instance)} if deep else {})})
                places[t.name].setdefault(i, (record, counts[record]))
            if orphans:
                notes.append(f"{orphans} records of {t.name} don't belong to any record of {above[t.name]}, so they were left out.")
            rows += [r for r in made if r]
            if t.id_column and (t.id_column.startswith("_") or not any(x in family for x in tables if above[x.name] == t.name)) and all(isinstance(i, int) or i is None or str(i).startswith(f"{r[t.parent_column]}/") for i, r in zip(ids, t._rows)):
                keep = keep | {t.id_column}  # a number that only says what order they were in
        t.key_columns = [k for k in t.key_columns if k not in keep]
        cols = {c.name: c for c in saving.finite(saving.columns(t, notes), t, notes) if c.name not in keep}
        saving.limits(list(cols.values()), t, notes, "REDCap", dates=True)
        kept = [cols[k] for k in t.key_columns if k in cols] + [cols.get(f.name) or saving.Column(f.name, f, "label", [], []) for f in t.fields if f.name in cols or f.type in ("label", "group") and f.prompt]
        for c, name in zip(kept, saving.rename(kept, 100, notes, "REDCap", lower=True, taken=taken, form=t.name)):
            f = c.field
            prompt = " ".join((f.prompt or "").split()) or ("" if c.kind == "label" else c.name)
            more = {"Required Field?": "y"} if f.required else {}
            missing |= any(x.missing for x in c.choices)
            if f.type == "file":
                _no_files(t, c.name, c.values, notes)
            if f.type == "choices" and c.choices:
                listed, now = saving.coded(c, t, "A-Za-z0-9_", "REDCap", notes, many=True)
                described.append(_row(name, instrument, "checkbox", prompt, **more, **{"Choices, Calculations, OR Slider Labels": " | ".join(f"{a}, {_label(b)}" for a, b in listed)}))
                boxes = {code: f"{name}___{_code(code)}" for code, _ in listed}
                asked += boxes.values()
                for r, v in zip(made, c.values):
                    if r is not None:
                        ticked = {now[x] for x in saving.code_text(v).split()} if v is not None else ()
                        r.update({box: str(int(code in ticked)) for code, box in boxes.items()})
                continue
            now, kind, validation, options = None, "text", "", ""
            if c.kind == "label":
                kind = "descriptive"
            elif c.choices and c.kind in ("number", "text"):
                listed, now = saving.coded(c, t, "A-Za-z0-9_.-", "REDCap", notes)
                kind, options = "radio" if len(listed) < 8 else "dropdown", " | ".join(f"{a}, {_label(b)}" for a, b in listed)
            elif c.kind == "number":
                validation = "number" if any(isinstance(v, float) for v in c.values) else "integer"
                more.update({"Text Validation Min": f.lower if number(f.lower or "") is not None else "", "Text Validation Max": f.upper if number(f.upper or "") is not None else ""})
            elif c.kind in ("date", "datetime", "time"):
                validation = {"date": "date_ymd", "datetime": "datetime_seconds_ymd", "time": "time_hh_mm_ss"}[c.kind]
                if c.kind == "date":
                    more.update({"Text Validation Min": f.lower if saving.iso_day(f.lower) else "", "Text Validation Max": f.upper if saving.iso_day(f.upper) else ""})
                if any(getattr(v, "microsecond", 0) for v in c.values):
                    notes.append(f"{c.name} in {t.name} has parts of a second, which REDCap doesn't keep.")
            elif c.kind == "yes/no":
                kind = "yesno"
            elif f.type == "multiline" or any(isinstance(v, str) and "\n" in v for v in c.values):
                kind = "notes"
            described.append(_row(name, instrument, kind, prompt, **more, **{"Choices, Calculations, OR Slider Labels": options, "Text Validation Type OR Show Slider Number": validation}))
            if c.kind != "label":
                asked.append(name)
                for r, v in zip(made, c.values):
                    if r is not None and v is not None:
                        r[name] = now[saving.code_text(v)] if now else _said(v)
        asked.append(f"{instrument}_complete")
        for r in made:
            if r:
                r[f"{instrument}_complete"] = "0"
    if missing:
        notes.append("Some codes stand for a missing answer. REDCap has those in a project's settings, so they're ordinary answers in the data dictionary.")
    repeats = ["redcap_repeat_instrument", "redcap_repeat_instance"] if len(family) > 1 else []
    return described, [main, *repeats, *asked], rows
