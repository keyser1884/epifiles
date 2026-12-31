"""Records collected with ODK or KoboToolbox, read with the form they were collected on.

The form is an XLSForm workbook, or the XForm XML made from one. The records are the .zip or .csv that ODK Central
exports, the .xlsx or .csv that KoboToolbox exports, or submissions as the phone sends them, in XML. A group that
repeats becomes a form of its own, and each of its records says which record it belongs to.
"""
from __future__ import annotations

import io
import re
import uuid
import zipfile
import zlib
from datetime import date, datetime, time
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from . import saving, xlsx
from .model import Choice, Field, FileError, Form, Project, check_size, number, read_table, read_xml

_TYPES = {"string": "text", "text": "text", "int": "number", "integer": "number", "decimal": "number", "range": "number", "select1": "option", "select": "choices", "rank": "choices", "note": "label", "date": "date",
          "time": "time", "datetime": "datetime", "geopoint": "location", "geotrace": "location", "geoshape": "location", "binary": "file", "image": "file", "audio": "file", "video": "file", "file": "file",
          "background-audio": "file", "audit": "file", "start": "datetime", "end": "datetime", "today": "date", "phonenumber": "phone", "boolean": "yes/no", "start-geopoint": "location"}
_ALIASES = {"select one": "select_one", "select1": "select_one", "select one from": "select_one", "add select one prompt using": "select_one", "select multiple": "select_multiple", "select multiple from": "select_multiple",
            "select all that apply": "select_multiple", "select all that apply from": "select_multiple", "add select multiple prompt using": "select_multiple", "select one external": "select_one_external"}
_SYNONYMS = {"int": "integer", "photo": "image", "location": "geopoint", "gps": "geopoint", "date time": "datetime", "phone number": "phonenumber", "trigger": "acknowledge", "string": "text", "start time": "start", "end time": "end"}
_POINT = ("latitude", "longitude", "altitude", "accuracy", "precision")
_CENTRAL = {"SubmissionDate": "datetime", "SubmitterID": "number", "SubmitterName": "text", "AttachmentsPresent": "number", "AttachmentsExpected": "number", "Status": "text", "ReviewState": "text", "DeviceID": "text",
            "Edits": "number", "FormVersion": "text"}
_KOBO = {"_id": "number", "_uuid": "text", "_submission_time": "datetime", "_validation_status": "text", "_notes": "text", "_status": "text", "_submitted_by": "text", "__version__": "text", "_tags": "text"}
_BETWEEN = ("/", "-", ".", ":", "|", "_", "__", " ")
_NOT_KEPT = re.compile(r"(?:.*[-/.:])?reserved_name_for_field_list_labels.*|_index|_parent_table_name|_parent_index|_submission_.+|KEY|PARENT_KEY|SET-OF-.*|(?:.*[-/.:])?instanceID", re.S)


class OdkForm(Form):
    """The questions asked once, or a group that repeats. _parent is the _record of the record it belongs to."""

    key_columns = ["_record", "_parent"]
    parent_column = "_parent"

    def __init__(self, name, title, path, parent=None):
        super().__init__(name, [], [title or name], parent=parent.name if parent else None)
        self._path, self._above = path, parent
        self._entries: list[tuple] = []
        self.notes: list[str] = []

    def _read(self, deleted):
        self.problems = list(self.notes)
        out, odd = [], {}
        asked = [f for f in self.fields if f.has_answer]
        for key, parent, answers in self._entries:
            row = {"_record": key, "_parent": parent}
            for f in asked:
                row[f.name], understood = _answer(f, answers.get(f.name))
                if not understood:
                    odd.setdefault(f.name, []).append(key)
            out.append(row)
        for name, where in odd.items():
            self.problems.append(f"{name} has {len(where)} answers that don't fit its type or its list, left as they are. The first is in record {where[0]}.")
        return out

    def _label(self, f, meaning, value):
        if f.type == "choices" and isinstance(value, str):
            return "; ".join(meaning.get(v, v) for v in value.split())
        return super()._label(f, meaning, value)


def _text(v) -> str:
    """A cell as text. Whole numbers don't gain a decimal point, and dates are written the way the forms write them."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float) and v.is_integer() and abs(v) < 1e15:
        return str(int(v))
    return "" if v is None else v.isoformat() if isinstance(v, (datetime, time)) else str(v)


def _answer(f: Field, v):
    s = _text(v)
    if not s.strip():
        return None, True
    if f.type in ("option", "choices"):
        known = {c.value for c in f.details.get("choices", ())}
        s = s.strip() if f.type == "option" else " ".join(s.split())
        return s, not known or f.details.get("open", False) or all(x in known for x in ([s] if f.type == "option" else s.split()))
    try:
        if f.type == "number":
            out = number(s)
        elif f.type == "yes/no":
            out = {"true": True, "1": True, "false": False, "0": False}.get(s.strip().lower())
        elif f.type == "date":  # ODK Collect can add a time of midnight
            out = date.fromisoformat(re.sub(r"T00:00(:00(\.0+)?)?(Z|[+-]\d\d:?\d\d)?$", "", s.strip()))
        elif f.type == "datetime":
            out = datetime.fromisoformat(_offset(s))
        elif f.type == "time":
            out = time.fromisoformat(_offset(s))
        else:
            out = s
    except ValueError:
        out = None
    return (s, False) if out is None else (out, True)


def _offset(s: str) -> str:
    """Older Pythons only read the time zone in full."""
    s = re.sub(r"Z$", "+00:00", s.strip())
    return re.sub(r"([+-]\d\d)(\d\d)?$", lambda m: f"{m[1]}:{m[2] or '00'}", s) if "T" in s or ":" in s else s


# The form


class _Builder:
    """Collects a form's questions, whichever kind of file they come from."""

    def __init__(self, name, title):
        self.title = title
        self.forms = [OdkForm(name, title, ())]

    def repeat(self, path, label, within):
        taken, name = {f.name.lower() for f in self.forms}, path[-1]
        if name.lower() in taken:
            name = "/".join(path)
        self.forms.append(OdkForm(name, label, path, within))
        return self.forms[-1]

    def add(self, form, path, prompt, kind, **more):
        details = {"path": "/".join(path), **more.pop("details", {})}
        form.fields.append(Field(name="/".join(path[len(form._path) :]), prompt=prompt, type=kind, page=1, details=details, **more))

    def done(self):
        for form in self.forms:
            short = [f.name.rpartition("/")[2].lower() for f in form.fields]
            for f, s in zip(form.fields, short):
                if short.count(s) == 1:  # the groups are only needed to tell apart questions with the same name
                    f.name = f.name.rpartition("/")[2]
        return self


def read_form(path) -> _Builder:
    path = Path(path)
    if path.suffix.lower() == ".xlsx":
        return _xlsform(path)
    if path.suffix.lower() == ".xml":
        return _xform(path)
    if path.suffix.lower() == ".xls":
        raise FileError(f"{path.name} is in Excel's old format. Save it as .xlsx and use that.")
    raise FileError(f"{path.name} isn't a form this library can read. It needs the .xlsx or .xml file that the form was made from.")


def _rows(sheet) -> list[dict]:
    """A sheet's rows by column heading. Headings are matched loosely, as ODK does."""
    top = next((i for i, r in enumerate(sheet) if any(v is not None for v in r)), None)
    if top is None:
        return []
    heads = [re.sub(r"\s*::?\s*", "::", _text(h).strip(), count=1) for h in sheet[top]]
    heads = [h if "::" in h and h.lower().split("::")[0] in ("label", "hint") else h.lower().replace(" ", "_") for h in heads]
    heads = [h.split("::")[0].lower() + "::" + h.split("::")[1] if "::" in h else h for h in heads]
    out = []
    for r in sheet[top + 1 :]:
        row = {}
        for h, v in zip(heads, r):
            s = _text(v).strip()
            if h and s:
                row.setdefault(h, s.upper() if isinstance(v, bool) else s)  # Excel takes a choice called FALSE for the value
        if row:
            out.append(row)
    return out


def _says_yes(s) -> bool:
    return (s or "").strip().lower() in ("yes", "true", "true()", "1")


def _xlsform(path) -> _Builder:
    sheets = {name.strip().lower(): rows for name, rows in xlsx.read(path).items()}
    if len(sheets) == 1:
        sheets = {"survey": next(iter(sheets.values()))}
    if "survey" not in sheets:
        raise FileError(f"{path.name} isn't a form. It has no sheet called survey.")
    survey = _rows(sheets["survey"])
    settings = (_rows(sheets.get("settings", [])) or [{}])[0]
    language = settings.get("default_language")

    def label(row):
        named = {k[7:]: v for k, v in row.items() if k.startswith("label::")}
        return " ".join((named.get(language) or row.get("label") or next(iter(named.values()), "")).split())

    lists: dict[str, list[Choice]] = {}
    external: dict[str, list[Choice]] = {}
    for sheet in ("choices", "external_choices", "kobo--score-choices", "kobo--rank-items"):
        for r in _rows(sheets.get(sheet, [])):
            value, group = r.get("name") or r.get("value"), r.get("list_name")
            if value and group:
                (external if sheet == "external_choices" else lists).setdefault(group, []).append(Choice(value, label(r) or value))
    b = _Builder(settings.get("form_id") or settings.get("id_string") or path.stem, settings.get("form_title") or settings.get("title") or "")
    form, at, open_groups = b.forms[0], (), []
    for r in survey:
        written = re.sub(r"\s+", " ", r.get("type", ""))
        kind = written.lower().replace("_", " ")
        if not kind or _says_yes(r.get("disabled")):
            continue
        name = r.get("name") or r.get("$autoname") or r.get("$given_name") or ""
        started, ended = re.fullmatch(r"begin (.+)", kind), re.fullmatch(r"end (.+)", kind)
        if ended:
            if not open_groups:
                raise FileError(f"{path.name} ends a group that it never started.")
            form, at, _ = open_groups.pop()
            continue
        if started:
            what = started[1].split()[0]
            open_groups.append((form, at, (what, r)))
            at = (*at, name) if name else at
            if what in ("repeat", "looped"):
                if not name:
                    raise FileError(f"{path.name} has a repeat with no name.")
                count = r.get("repeat_count")
                if count and not re.fullmatch(r"\$\{[^{}]+\}", count):  # ODK works it out in a question of its own
                    b.add(form, (*at[:-1], f"{name}_count"), "", "text")
                form = b.repeat(at, label(r), form)
            continue
        inside = open_groups[-1][2] if open_groups else (None, {})
        shape, choices, details = None, None, {"type": written}
        if kind in ("score row", "rank level"):  # KoboToolbox's own kinds of group
            source = inside[1].get("kobo--score-choices") or inside[1].get("kobo--rank-items")
            shape, choices = "option", lists.get(source)
        else:
            found = re.fullmatch(r"(.+?)(?: (?:from )?(\S+))?( or[ _]other| or specify other)?", written, re.I)
            first, source, other = found[1].lower().replace("_", " "), found[2], found[3]
            first = _ALIASES.get(first, first).replace(" ", "_")
            if first.startswith(("select_one", "select_multiple", "rank")):
                shape = "option" if first.startswith("select_one") else "choices"
                choices = (external if first == "select_one_external" else lists).get(source)
                if choices is not None and other and all(c.value != "other" for c in choices):
                    choices.append(Choice("other", "Other"))
                details["list"] = source
            else:
                other, known = None, _SYNONYMS.get(kind, kind.replace(" ", "-") if kind in ("start geopoint", "background audio") else kind)
                shape = _TYPES.get(known, "text")
                if known in ("calculate", "hidden"):
                    shape = _TYPES.get((r.get("bind::type") or "string").lower(), "text")
        if not name:
            if shape == "label":
                continue
            raise FileError(f"{path.name} has a question with no name: {label(r) or written}.")
        if choices:
            details["choices"] = choices
        details.update({k: v for k, v in r.items() if k not in ("type", "name")})
        b.add(form, (*at, name), label(r), shape, required=_says_yes(r.get("required")), read_only=_says_yes(r.get("readonly") or r.get("read_only")), details=details)
        if details.get("list") and other:
            b.add(form, (*at, f"{name}_other"), "Specify other.", "text")
    if open_groups:
        raise FileError(f"{path.name} starts a group that it never ends.")
    return b.done()


def _words(e) -> str:
    return " ".join("".join(e.itertext()).split()) if e is not None else ""


def _xform(path) -> _Builder:
    root = read_xml(path, path.read_bytes(), "html", "a form")
    model, body = root.find("head/model"), root.find("body")
    instances = model.findall("instance") if model is not None else []
    if not instances or not len(instances[0]) or body is None:
        raise FileError(f"{path.name} isn't a form.")
    top = instances[0][0]
    full = lambda ref: "/" + "/".join(p for p in (ref if ref.startswith("/") else f"{top.tag}/{ref}").split("/") if p).replace(" ", "")  # noqa: E731
    plain = lambda ref: "/".join(p.rpartition(":")[2] for p in full(ref).split("/"))  # noqa: E731
    languages = model.findall("itext/translation")
    language = next((t for t in languages if t.get("default") is not None), languages[0] if languages else None)
    words = {}
    for t in [language, *languages] if languages else ():  # a dash stands for a missing translation
        for text in t.iterfind("text"):
            said = _words(next((v for v in text.iterfind("value") if not v.get("form")), None))
            if words.get(text.get("id"), "-") == "-":
                words[text.get("id")] = said

    def label(e):
        found = e.find("label") if e is not None else None
        if found is None:
            return ""
        ref = re.search(r"jr:itext\(\s*['\"](.+?)['\"]\s*\)", found.get("ref") or "")
        return words.get(ref[1], "") if ref else _words(found)

    lists = {}
    for i in instances[1:]:
        for it in i.iterfind("root/item"):
            lists.setdefault(i.get("id"), []).append({c.tag: _words(c) for c in it})
    binds = {plain(x.get("nodeset")): x for x in model.iterfind("bind") if x.get("nodeset")}
    named = {x.get("id"): plain(x.get("nodeset")) for x in model.iterfind("bind") if x.get("id") and x.get("nodeset")}
    asked, repeats = {}, {}
    for parent in body.iter():
        for e in parent:
            ref = e.get("nodeset") if e.tag == "repeat" else e.get("ref") or None
            where = plain(ref) if ref else named.get(e.get("bind"))
            if where and e.tag == "repeat":
                repeats[where] = label(parent)
            elif where and e.tag in ("input", "select", "select1", "rank", "upload", "trigger", "range", "secret"):
                asked.setdefault(where, e)
    title = _words(root.find("head/title"))
    b = _Builder(top.get("id") or path.stem, title)

    def choices(e):
        items = [Choice(_words(i.find("value")), label(i)) for i in e.iterfind("item")]
        listed = e.find("itemset")
        if listed is not None:
            source = re.match(r"\s*(?:randomize\(\s*)?instance\(\s*['\"](.+?)['\"]", listed.get("nodeset") or "")
            value, shown = (listed.find(k).get("ref") if listed.find(k) is not None else "" for k in ("value", "label"))
            by_id = re.fullmatch(r"jr:itext\((.+)\)", shown or "")
            for i in lists.get(source[1], ()) if source else ():
                text = words.get(i.get(by_id[1].strip()), "") if by_id else i.get(shown, "")
                items.append(Choice(i.get(value, ""), text or i.get(value, "")))
        return items

    def walk(e, at, form):
        seen = set()
        for c in e:
            where, path = "/".join(("", top.tag, *at, c.tag)), (*at, c.tag)
            if c.tag in seen:  # a repeat can be there twice, once as a pattern for new ones
                continue
            seen.add(c.tag)
            if where in repeats:
                walk(c, path, b.repeat(path, repeats[where], form))
            elif len(c):
                walk(c, path, form)
            elif (path[0] != "meta" or path[1:] in (("instanceName",), ("audit",), ("entity", "label"))) and not c.tag.startswith("reserved_name_for_field_list_labels"):
                bind, control = binds.get(where), asked.get(where)
                kind = ((bind.get("type") if bind is not None else None) or "string").rpartition(":")[2].lower()
                shape, tag = _TYPES.get(kind, "text"), control.tag if control is not None else ""
                details = {"type": kind}
                if tag in ("select", "select1", "rank"):
                    shape = "option" if tag == "select1" else "choices"
                    details["choices"] = choices(control)
                    if not details["choices"]:
                        del details["choices"]
                fixed = bind is not None and _says_yes(bind.get("readonly"))
                if fixed and shape == "text" and tag == "input" and bind.get("calculate") is None:
                    shape = "label"  # which is how a note is stored
                if bind is not None:
                    details.update(bind.attrib)
                if tag == "upload" and control.get("mediatype"):
                    details["media"] = control.get("mediatype")
                b.add(form, path, label(control), shape, required=bind is not None and _says_yes(bind.get("required")), read_only=fixed, details=details)

    walk(top, (), b.forms[0])
    return b.done()


# The records


def read(path, dictionary, encoding: str | None = None) -> Project:
    path = Path(path)
    b, project = read_form(dictionary), Project(path)
    project.title, project.forms = b.title, b.forms
    kind = path.suffix.lower()
    if kind == ".xlsx":
        _kobo(project, xlsx.read(path, formulas=True))  # an answer that starts with = is stored as a formula
    elif kind == ".csv":
        head, rows = read_table(path, encoding)
        if "KEY" in head:
            _central(project, {p.stem: read_table(p, encoding) for p in sorted(path.parent.glob("*.csv")) if p == path or p.stem.startswith(path.stem + "-")}, path.stem)
        else:
            _kobo(project, {"": [head, *rows]})
    elif kind == ".xml":
        _submissions(project, [(path, path.read_bytes())])
    else:
        _zip(project, path, encoding)
    return project


def _zip(project, path, encoding):
    try:
        data = path.read_bytes()
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            wanted = [i for i in z.infolist() if i.filename.lower().endswith((".csv", ".xml")) and not i.filename.startswith("__MACOSX/")]
            check_size(path, sum(i.file_size for i in wanted), len(data))
            files, names = {i.filename: z.read(i) for i in wanted}, z.namelist()
    except (zipfile.BadZipFile, zlib.error, RuntimeError, NotImplementedError, EOFError):
        raise FileError(f"{path.name} is damaged, or it isn't a .zip file without a password.") from None
    tables = {n[:-4]: read_table(Path(n), encoding, d) for n, d in files.items() if n.lower().endswith(".csv") and "/" not in n}
    tables = {n: t for n, t in tables.items() if "KEY" in t[0]}
    mains = [n for n, (head, _) in tables.items() if "PARENT_KEY" not in head]
    if len(mains) == 1:
        return _central(project, tables, mains[0])
    if mains:
        raise FileError(f"{path.name} has records from more than one form: {', '.join(sorted(mains))}.")
    found = [(Path(n), d) for n, d in sorted(files.items()) if n.lower().endswith(".xml")]
    if not found and names:
        raise FileError(f"{path.name} has no records that this library recognises.")
    _submissions(project, found)


def _columns(form, head, point) -> tuple[dict, dict, set]:
    """Which columns hold each question's answer, what the columns that belong to no question are called, and any names
    that more than one question has and that can't be told apart."""
    left: dict[str, list[int]] = {}
    for i, h in enumerate(head):
        left.setdefault(h, []).append(i)
    take = lambda h: left[h].pop(0) if left.get(h) else None  # noqa: E731
    found = {}
    # Exports can include the groups a question is in or leave them out, and KoboToolbox lets people choose what goes between
    spellings = []
    for f in form.fields:
        path = f.details["path"].split("/")
        within = path[len(form._path) :]
        spellings.append([(between, tuple(p)) for p in (within, path) if len(p) > 1 for between in _BETWEEN] + [(between, (path[-1],)) for between in _BETWEEN])
    # A question called hh_size and one called size in the group hh can both look like hh_size
    whole = {}
    for f, names in zip(form.fields, spellings):
        whole.setdefault(names[-1][1][-1], []).append({between.join(p) for between, p in names if len(p) > 1})
    unclear = set()
    for grouped in (True, False):
        if not grouped:
            waiting = [f.details["path"].rpartition("/")[2] for f in form.fields if f.name not in found]
            unclear = {n for n in waiting if waiting.count(n) > len(left.get(n, ())) > 0}
        for f, names in zip(form.fields, spellings):
            listed = {c.value for c in f.details.get("choices", ())}
            for between, parts in names:
                if f.name in found or (len(parts) > 1) != grouped or not grouped and parts[-1] in unclear:
                    continue
                name = between.join(parts)
                if grouped and len(left.get(name, ())) == 1 and any(not own & left.keys() for own in whole.get(name, ())):
                    continue
                at, places, ticks = None, [], {}
                if f.type == "location":
                    places = [take(between.join([*parts[:-1], point(parts[-1], part)])) for part in _POINT]
                    places = places if any(p is not None for p in places) else []
                at = take(name)
                if at is None and places:
                    at = take(parts[-1])  # KoboToolbox leaves the groups off this one
                if f.type == "choices":
                    for mark in dict.fromkeys((between, "/")):  # ODK Central always has / here
                        for h in [h for h in left if h.startswith(name + mark) and left[h]]:
                            code = h[len(name + mark) :]
                            if code in listed or at is not None and mark == "/":
                                ticks[code] = take(h)
                if at is not None or places or ticks:
                    found[f.name] = (at, places, ticks)
    return found, {i: h for h, where in left.items() for i in where}, unclear


def _fill(project, form, head, rows, extra, point, key, source):
    """Adds a table's records to a form. key gives a row's own key and its parent's."""
    found, unused, unclear = _columns(form, head, point)
    said = {f.prompt for f in form.fields if f.name not in found and f.prompt}
    if said & {h for h in unused.values() if not _NOT_KEPT.fullmatch(h) and h not in extra}:
        raise FileError(f"{source} has the wording of the questions instead of their names. Export it with XML values and headers, not labels.")
    for name in sorted(unclear):
        form.notes.append(f"The form has more than one question called {name}, and {source} doesn't say which one its column belongs to. It was read separately. Export it with the names of the groups included.")
    added = {}
    for i, h in sorted(unused.items()):
        if not h or h not in extra and _NOT_KEPT.fullmatch(h):
            continue
        name = h if h in extra else re.split(r"[-/.:]", h)[-1] if re.fullmatch(r"meta[-/.:]instanceName", h) else h
        if any(f.name == name for f in form.fields):
            name = f"{name} (column {i + 1})"
        form.fields.append(Field(name, "", extra.get(h, "text"), page=1, details={"path": h, "added": True}))
        added[name] = i
        if h not in extra and h not in unclear and name != "instanceName":
            form.notes.append(f"{source} has a column the form doesn't describe, {h}, which was read as text.")
    missing = [f.name for f in form.fields if f.has_answer and f.name not in found and f.name not in added]
    if missing and rows:
        form.notes.append(f"{source} has no column for " + ", ".join(missing) + ".")
    if not found and any(f.has_answer for f in form.fields if f.name not in added):
        raise FileError(f"{source} doesn't match the form. If it came from KoboToolbox, export it with XML values and headers, not labels.")
    asked = {name: form[name] for name in found}
    flat = {}
    for n, row in enumerate(rows, 1):
        row = [*row, *[None] * (len(head) - len(row))]
        answers = {name: row[i] for name, i in added.items()}
        for name, (at, parts, ticks) in found.items():
            v = row[at] if at is not None else None
            if parts and v is None:
                said = [_text(row[p]) if p is not None else "" for p in parts]
                if said[0] and said[1] and not said[2] and any(said[3:]):  # the third number would be taken for the altitude
                    said[2] = "0"
                    flat[name] = flat.get(name, 0) + 1
                v = " ".join(t for t in said if t)
            elif at is None and ticks:
                v = " ".join(code for code, i in ticks.items() if _text(row[i]).lower() in ("1", "true"))
            answers[name] = v
            if asked[name].type == "label" and _text(v).strip():
                asked[name].type = "text"  # a question that can't be changed looks like a note, but can have an answer
        form._entries.append((*key(row, n), answers))
    for name, times in flat.items():
        form.notes.append(f"{name} has {times} places with an accuracy but no altitude, which was read as 0, because ODK puts the altitude first.")


def _repeat_tables(project, tables, path_name):
    """Matches the other tables to the groups that repeat, by name and then by which questions they have."""
    left = [f for f in project.forms if f._above]
    for name, (head, rows) in tables.items():
        fits = [f for f in left if _same_name(name, f._path[-1])]
        if not fits:
            project.forms[0].notes.append(f"{path_name} has a table the form doesn't describe, {name}, which was left out.")
            continue
        form = max(fits, key=lambda f: len(_columns(f, head, lambda n, p: f"{n}-{p.capitalize()}")[0]))
        left.remove(form)
        yield form, head, rows
    for f in left:
        if project.forms[0]._entries:
            f.notes.append(f"{path_name} has no table for this group. It may be that nobody answered it.")


def _same_name(sheet: str, name: str) -> bool:
    """Excel's sheet names can't be long or have some characters, so KoboToolbox shortens them, and numbers any that clash."""
    sheet, name = (re.sub(r"[\[\]:*?/\\]", "_", s) for s in (sheet, name))
    short = re.fullmatch(r"(.*)\.\.\.(?: \(\d+\))?", sheet)
    return sheet == name or bool(short and name.startswith(short[1])) or bool(re.fullmatch(re.escape(name) + r"~\d+", sheet))


def _central(project, tables, main):
    project.format = "ODK Central"
    point = lambda name, part: f"{name}-{part.capitalize()}"  # noqa: E731
    head, rows = tables[main]
    at = head.index("KEY")
    form = project.forms[0]
    _fill(project, form, head, rows, _CENTRAL, point, lambda r, n: (r[at], None), f"{main}.csv")
    if "Status" in head:
        locked = sum(bool(r[head.index("Status")]) for r in rows)
        if locked:
            form.notes.append(f"{locked} records are encrypted or incomplete, so they have no answers. Status says why.")
    others = {n[len(main) + 1 :]: t for n, t in tables.items() if n != main and n.startswith(main + "-") and "PARENT_KEY" in t[0]}
    # Groups that share a name are numbered in the order they come in the form
    order = {}
    for f in project.forms[1:]:
        order.setdefault(f._path[-1], []).append(f)
    for n in list(others):
        numbered = re.fullmatch(r"(.+)~(\d+)", n)
        if numbered and len(order.get(numbered[1], ())) >= int(numbered[2]):
            f, (h, r) = order[numbered[1]][int(numbered[2]) - 1], others.pop(n)
            _fill(project, f, h, r, {}, point, _keys(h), f"{main}-{n}.csv")
            f._filled = True
    rest = [f for f in project.forms if not getattr(f, "_filled", False)]
    for f, h, r in _repeat_tables(_Part(rest), others, f"{main}.csv"):
        _fill(project, f, h, r, {}, point, _keys(h), f"{main}-{f._path[-1]}.csv")


class _Part:
    def __init__(self, forms):
        self.forms = forms


def _keys(head):
    own, parent = head.index("KEY"), head.index("PARENT_KEY")
    return lambda r, n: (r[own], r[parent])


def _kobo(project, sheets):
    project.format = "KoboToolbox"
    tables = {n: ([_text(h).strip() for h in rows[0]] if rows else [], rows[1:]) for n, rows in sheets.items()}
    if not tables:
        raise FileError(f"{project.path.name} is empty.")
    main = next(iter(tables))
    point = lambda name, part: f"_{name}_{part}"  # noqa: E731

    def keys(head):
        own, parent = (head.index(h) if h in head else None for h in ("_index", "_parent_index"))
        whole = lambda r, i: number(_text(r[i])) if i is not None else None  # noqa: E731
        return lambda r, n: (whole(r, own) or n, whole(r, parent))

    head, rows = tables.pop(main)
    if head:
        _fill(project, project.forms[0], head, rows, _KOBO, point, keys(head), main or project.path.name)
    for form, h, r in _repeat_tables(project, tables, project.path.name):
        if h:
            _fill(project, form, h, r, {}, point, keys(h), f"{form.name} in {project.path.name}")


def _submissions(project, files):
    project.format = "ODK submissions"
    main = project.forms[0]
    below = {f._path: f for f in project.forms}
    unknown, seen = {}, set()

    def walk(e, at, form, key, answers, fields):
        counts = {}
        for c in e:
            path = (*at, c.tag)
            if path in below:
                counts[c.tag] = counts.get(c.tag, 0) + 1
                inner, own = below[path], {}
                name = "/".join([key[1], *path[len(form._path) : -1], f"{c.tag}[{counts[c.tag]}]"])
                entry = (name, key[1], own)
                inner._entries.append(entry)
                walk(c, path, inner, (key[1], name), own, {f.details["path"]: f for f in inner.fields})
            elif "/".join(path) in fields:
                f = fields["/".join(path)]
                answers[f.name] = "".join(c.itertext()) if len(c) else c.text
                if f.type == "label" and (answers[f.name] or "").strip():
                    f.type = "text"  # a question that can't be changed looks like a note, but can have an answer
            elif len(c):
                walk(c, path, form, key, answers, fields)
            elif path[0] != "meta" and (c.text or "").strip():
                unknown.setdefault("/".join(path), None)

    for n, (path, data) in enumerate(files, 1):
        root = _any_xml(path, data)
        if root.tag in ("html", "manifest") or root.get("id") is None:
            if len(files) == 1:
                raise FileError(f"{path.name} isn't a submission.")
            continue
        if root.get("id") != main.name:
            raise FileError(f"{path.name} was collected on a form called {root.get('id')}, not {main.name}.")
        key = (root.findtext("meta/instanceID") or root.get("instanceID") or str(n)).strip()
        if key in seen:
            main.notes.append(f"More than one submission has the ID {key}. Only the first was read.")
            continue
        seen.add(key)
        answers = {}
        main._entries.append((key, None, answers))
        if root.find("base64EncryptedKey") is not None:
            main.notes.append(f"Submission {key} is encrypted, so it has no answers.")
            continue
        walk(root, (), main, (None, key), answers, {f.details["path"]: f for f in main.fields})
    if unknown:
        main.notes.append("Some submissions have answers the form doesn't describe, which were left out: " + ", ".join(unknown) + ".")


def _any_xml(path, data):
    return read_xml(path, data, None, "a submission")


# ---------------------------------------------------------------- writing

_NUMBER = re.compile(r"-?\d+(\.\d+)?")


def _place(s: str) -> bool:
    """Latitude and longitude, and sometimes the altitude and how accurate it is."""
    parts = s.split()
    return 2 <= len(parts) <= 4 and all(_NUMBER.fullmatch(p) for p in parts)

_BAD = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
_FILES = ("image", "audio", "video", "file")


def write_odk(project, path, form: str | None = None, deleted: bool = False) -> list[str]:
    """One form and the ones that belong to it: the records as submissions, in a .zip, and the form as an XLSForm workbook."""
    from .tables import write_workbook

    path, notes = Path(path), []
    tables = project.tables_to_save(deleted)
    family = saving.one_family(project, path, form, tables, notes)
    top, above = family[0], saving.parents(tables)
    names = dict(zip((t.name for t in family), saving.rename([saving.Column(t.name, None, "", [], []) for t in family], 64, notes, "ODK", reserved={"META", "DATA"})))
    survey, lists = {t.name: [] for t in family}, [["list_name", "name", "label"]]
    answers, below, grouped, missing, truth = {}, {}, False, False, False
    for n, t in enumerate(family):
        ids = [r.get(t.id_column) for r in t._rows] if t.id_column else [None] * len(t._rows)
        keep = {t.parent_column} if t is not top else set()
        if t.id_column and (all(isinstance(i, str) and i.startswith("uuid:") for i in ids) if t is top else t.id_column.startswith("_") and all(isinstance(i, int) or str(i).startswith(f"{r[t.parent_column]}/") for i, r in zip(ids, t._rows))):
            keep.add(t.id_column)  # what ODK has of its own, or a number that only says what order they were in
        if t is top and t.id_column == "_record" and ids == list(range(1, len(ids) + 1)):
            keep.add("_record")
        t.key_columns = [k for k in t.key_columns if k not in keep]
        cols = {c.name: c for c in saving.finite(saving.columns(t, notes, zones=True), t, notes) if c.name not in keep}
        saving.limits(list(cols.values()), t, notes, "ODK")
        kept = [cols[k] for k in t.key_columns if k in cols] + [cols.get(f.name) or saving.Column(f.name, f, "label", [], []) for f in t.fields if f.name in cols or f.type in ("label", "group") and f.prompt]
        called = saving.rename(kept, 64, notes, "ODK", taken={names[x.name].upper() for x in family if above[x.name] == t.name}, reserved={"META"}, form=t.name)
        said = []
        for y, (c, name) in enumerate(zip(kept, called)):
            f = c.field
            grouped |= t is top and "/" in str(f.details.get("path", ""))
            missing |= any(x.missing for x in c.choices)
            kind, look, texts = _kind(c, t, f"list_{n}_{y}", lists, notes)
            truth |= kind == "select_one yes_no"
            limits = [f". {sign} {x}" for sign, x in ((">=", f.lower), ("<=", f.upper)) if c.kind == "number" and number(x or "") is not None]
            prompt = _said(f.prompt) or name
            survey[t.name].append([kind, name, prompt, "yes" if f.required and kind != "note" else None, " and ".join(limits) or None, look])
            if kind != "note":
                said.append((name, texts))
        answers[t.name] = said
        if t is not top:
            groups = below.setdefault(t.name, {})
            for i, r in enumerate(t._rows):
                groups.setdefault(r[t.parent_column], []).append(i)
            known = {r.get(next(x for x in family if x.name == above[t.name]).id_column) for r in next(x for x in family if x.name == above[t.name])._rows}
            orphans = sum(len(v) for k, v in groups.items() if k not in known)
            if orphans:
                notes.append(f"{orphans} records of {t.name} don't belong to any record of {above[t.name]}, so they were left out.")
    if truth:
        lists += [["yes_no", "yes", "Yes"], ["yes_no", "no", "No"]]
        notes.append("ODK has no question that is only true or false, so those are a choice of yes and no.")
    if missing:
        notes.append("Some codes stand for a missing answer. ODK has no way to say so, so they're ordinary answers now.")
    if grouped:
        notes.append("The groups that questions were in weren't kept, apart from ones that repeat.")

    def sheet(t):
        for row in survey[t.name]:
            yield row
        for x in family:
            if above[x.name] == t.name:
                yield ["begin repeat", names[x.name], _said(x.title or x.name), None, None, None]
                yield from sheet(x)
                yield ["end repeat", None, None, None, None, None]

    def entry(t, i) -> str:
        out = "".join(f"<{name}>{texts[i]}</{name}>" if texts[i] else f"<{name}/>" for name, texts in answers[t.name])
        for x in family:
            if above[x.name] == t.name:
                tag = names[x.name]
                out += "".join(f"<{tag}>{entry(x, k)}</{tag}>" for k in below[x.name].pop(t._rows[i].get(t.id_column), ()))
        return out

    title, own = top.title or getattr(project, "title", "") or top.name, names[top.name]
    workbook = path.with_suffix(".form.xlsx")
    write_workbook(workbook, [("survey", [["type", "name", "label", "required", "constraint", "appearance"], *sheet(top)]), ("choices", lists), ("settings", [["form_title", "form_id", "version"], [title, own, "1"]])])
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for i, r in enumerate(top._rows):
            key = r.get(top.id_column)
            if not (isinstance(key, str) and key.startswith("uuid:")):
                key = f"uuid:{uuid.uuid5(uuid.NAMESPACE_OID, f'{project.name}|{top.name}|{i}|{saving.mark_of(r)}')}"
            z.writestr(f"{own}/instances/{i + 1:07}/submission.xml", f'<?xml version="1.0" encoding="utf-8"?>\n<data id={quoteattr(own)} version="1">{entry(top, i)}<meta><instanceID>{escape(_BAD.sub("", key))}</instanceID></meta></data>'.encode())
    notes.append(f"The form is in {workbook.name}. In ODK or KoboToolbox, that goes in first.")
    return notes


def _said(label) -> str:
    """Wording that ODK won't take for the name of a question."""
    return " ".join((label or "").replace("${", "$ {").split())


def _kind(c, t, name: str, lists: list, notes: list[str]) -> tuple[str, str | None, list[str]]:
    """A question's type in an XLSForm, how it looks, and its answers as XML."""
    f, own = c.field, str(c.field.details.get("type", "")).lower().replace("_", " ")
    xml = lambda v: escape(_BAD.sub("", "" if v is None else saving.as_text(v)), {"\r": "&#13;"})  # noqa: E731
    if c.kind == "label":
        return "note", None, []
    if c.choices and c.kind in ("number", "text"):
        many = f.type == "choices"
        listed, now = saving.coded(c, t, r"\S", "ODK", notes, many)
        lists += [[name, code, _said(label)] for code, label in listed]
        said = ["" if v is None else " ".join(now[x] for x in saving.code_text(v).split()) if many else now[saving.code_text(v)] for v in c.values]
        return f"select_{'multiple' if many else 'one'} {name}", None, [escape(_BAD.sub("", s)) for s in said]
    if c.kind == "yes/no":
        return "select_one yes_no", None, ["" if v is None else "yes" if v else "no" for v in c.values]
    if c.kind == "number":
        whole = all(isinstance(v, int) for v in c.values if v is not None)
        return "integer" if whole else "decimal", None, ["" if v is None else saving.digits(v) for v in c.values]
    if c.kind in ("date", "time"):
        return c.kind, None, [v.isoformat() if v is not None else "" for v in c.values]
    if c.kind == "datetime":
        return "dateTime", None, [v.isoformat() if v is not None else "" for v in c.values]
    if any(_BAD.search(v) for v in c.values if v):
        notes.append(f"{c.name} in {t.name} has control characters that XML doesn't allow, which were left out.")
    said = [xml(v) for v in c.values]
    if f.type == "location":
        one = all(_place(v) for v in c.values if v)
        many = all(all(map(_place, v.strip().rstrip(";").split(";"))) for v in c.values if v)
        return own if own in ("geotrace", "geoshape") and many else "geopoint" if one else "text", None, said
    if f.type == "file":
        if any(said):
            notes.append(f"{c.name} in {t.name} has the names of files, but not the files.")
        media = str(f.details.get("media", "")).partition("/")[0]
        return own if own in _FILES else media if media in _FILES else "file", None, said
    return "text", "multiline" if f.type == "multiline" or any("\n" in v for v in said) else None, said
