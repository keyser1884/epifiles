"""REDCap projects, from either of the ways REDCap lets people take one away.

One is the project's XML file, saved with its records. The other is a CSV export of the raw data, with the project's
data dictionary. Each instrument becomes a form, with a record for every time it was filled in.
"""
from __future__ import annotations

import csv
import io
import re
from datetime import date, datetime
from pathlib import Path

from .model import Choice, Field, FileError, Form, Project, clock, decode, number, read_xml

_TYPES = {"text": "text", "notes": "multiline", "textarea": "multiline", "radio": "option", "dropdown": "codes", "select": "codes", "sql": "codes", "checkbox": "checkbox", "yesno": "yes/no",
          "truefalse": "yes/no", "calc": "number", "slider": "number", "file": "file", "descriptive": "label"}
_STATUS = [("0", "Incomplete"), ("1", "Unverified"), ("2", "Complete")]
_FIXED = ("redcap_event_name", "redcap_repeat_instrument", "redcap_repeat_instance", "redcap_data_access_group")
_LINE_BREAK = re.compile(rb'(?<= Value=")[^"]*[\r\n\t][^"]*(?=")')


class RedcapForm(Form):
    """An instrument. _record is the record's ID, _event is only used in projects with events, and _instance counts repeats."""

    key_columns = ["_record", "_event", "_instance", "_group"]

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
        for (record, event, instance), (group, answers) in self._entries.items():
            row = {"_record": record, "_event": event, "_instance": instance, "_group": group}
            for f in asked:
                row[f.name], understood = _answer(f, answers.get(f.name, ""), self._missing)
                if not understood:
                    odd.setdefault(f.name, []).append(record)
            out.append(row)
        for name, where in odd.items():
            self.problems.append(f"{name} has {len(where)} answers that don't fit its type, left as text. The first is in record {where[0]}.")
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
        fields = [_item(items[i], lists) for g in d.iterfind("ItemGroupRef") for i in groups[g.get("ItemGroupOID")] if i in items]
        forms[d.get("OID")] = RedcapForm(d.get("FormName") or d.get("OID"), fields, d.get("Name") or "", missing)
    project.forms = list(forms.values())
    events = {e.get("OID"): e.get("UniqueEventName") for e in meta.iterfind("StudyEventDef")}
    repeats = {(r.get("UniqueEventName"), r.get("RepeatInstrument")) for r in root.iter("RepeatingInstrument")}
    repeating_events = {r.get("UniqueEventName") for r in root.iter("RepeatingEvent")}
    unknown = set()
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
                filled.append((form, (record, event, int(instance) if instance else None), answers))
        for form, key, answers in filled:
            before = form._entries.setdefault(key, (group, {}))[1]
            if before.keys() & answers.keys():
                raise FileError(f"{path.name} has two sets of answers for {form.name} in record {key[0]}, and nothing to tell them apart.")
            before.update(answers)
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
    names, rows = _table(path, encoding)
    first, described = _table(dictionary, encoding)
    if len(first) < 15 or first[0].lower() not in ("variable / field name", "field_name"):
        raise FileError(f"{dictionary.name} isn't a REDCap data dictionary.")
    forms: dict[str, list[Field]] = {}
    for d in described:
        name, form, section, kind, prompt, options, note, validation, low, high, _, branching, required = (x.strip() for x in d[:13])
        fields = forms.setdefault(form, [])
        details = {"SectionHeader": section, "FieldNote": note, "BranchingLogic": branching}
        prompt = " ".join(prompt.split())
        choices = _choices(options, "|") if kind in ("radio", "dropdown", "checkbox") else []
        if kind == "checkbox":
            fields += [_field(f"{name}___{_code(c)}", _ticked(prompt, c, choices), kind, "", [], required=required == "y", details={**details, "Variable": name}) for c, _ in choices]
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
    for row in rows:
        row = dict(zip(names, row))
        repeated, instance = row.get("redcap_repeat_instrument"), row.get("redcap_repeat_instance")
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
                form._entries[row[key], row.get("redcap_event_name") or None, count] = (row.get("redcap_data_access_group") or None, answers)
    if extra:
        for form in project.forms[:1]:
            form.notes.append(f"{path.name} has columns that {dictionary.name} doesn't describe, which were left out: " + ", ".join(extra))
    return project


def _table(path: Path, encoding) -> tuple[list[str], list[list[str]]]:
    text = decode(path.read_bytes(), encoding).lstrip("\ufeff")
    try:
        rows = [r for r in csv.reader(io.StringIO(text, newline=""), strict=True) if r]
    except csv.Error:
        raise FileError(f"{path.name} isn't a CSV file, or it's damaged.") from None
    if not rows:
        return [], []
    wrong = next((n for n, r in enumerate(rows, 1) if len(r) != len(rows[0])), None)
    if wrong:
        raise FileError(f"{path.name} has {len(rows[wrong - 1])} columns in row {wrong}, and {len(rows[0])} in the first.")
    return [n.strip() for n in rows[0]], rows[1:]
