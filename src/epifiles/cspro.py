"""CSPro: a dictionary (.dcf) that says what a questionnaire holds, and its cases, in a text file or a database (.csdb).

A case is a questionnaire. Its IDs and the records it can only have one of become one form, and each record it can have
several of, such as the people in a household, becomes a form that belongs to it.
"""
from __future__ import annotations

import json
import re
import sqlite3
import uuid
from collections import Counter
from contextlib import closing
from copy import copy
from datetime import date
from decimal import Decimal
from pathlib import Path

from .cspro_words import RESERVED
from .model import Choice, Field, FileError, Form, PasswordError, Project, day, decode, plain_tables
from .saving import Column, as_text, columns, finite, one_family, only_order, rename

_NEWLINE = "\u2424"  # stands for a new line inside an answer
_HOUSEKEEPING = {"_record", "_parent", "_id", "_status"}
_NOTES = "_notes"
_NOTE_PLACES = [("level_key", "IDs below the first level"), ("record_occurrence", "Which of the records"), ("item_occurrence", "Which time in the record"), ("subitem_occurrence", "Which part")]
_NOTE_FIELDS = [("field_name", "Question"), ("content", "Note"), ("operator_id", "Written by"), ("modified_time", "Written at"), *_NOTE_PLACES]


# ---------------------------------------------------------------- dictionaries

def _old_dictionary(text: str) -> dict:
    """Until version 8, a dictionary was a list of settings in sections. This puts one into the newer arrangement."""
    d = {"levels": [], "relativePositions": True, "recordType": {"start": 0, "length": 0}}
    at, items, value, zero, mark = d, None, None, False, False
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("["):
            section, value = line.strip("[]").lower(), None
            if section == "level":
                at = {"ids": {"items": []}, "records": []}
                d["levels"].append(at)
            elif section == "iditems":
                items = d["levels"][-1]["ids"]["items"]
            elif section == "record":
                at = {"items": [], "occurrences": {"required": True, "maximum": 1}}
                d["levels"][-1]["records"].append(at)
                items = at["items"]
            elif section == "item":
                at = {"contentType": "numeric", "zeroFill": zero, "decimalMark": mark}
                items.append(at)
            elif section == "valueset":
                at = {"values": []}
                items[-1].setdefault("valueSets", []).append(at)
            elif section != "dictionary":
                at = {}  # relations, languages and so on
            continue
        key, _, s = line.partition("=")
        key, s = key.strip().lower(), s.strip()
        if key == "label":
            (value if value is not None else at)["labels"] = [{"text": s.split("|")[0]}]
        elif key == "name" and value is not None:
            value["special"] = s.split()[0].strip(",") if s else ""
        elif key == "name":
            at["name"] = s
        elif key == "note":
            at["note"] = (at.get("note", "") + s).replace("\\r\\n", "\n")
        elif key == "value":
            where, _, label = _split_value(s)
            value = {"labels": [{"text": label.split("|")[0]}], "pairs": where}
            at["values"].append(value)
        elif key == "recordtypestart":
            d["recordType"]["start"] = int(s)
        elif key == "recordtypelen":
            d["recordType"]["length"] = int(s)
        elif key == "positions":
            d["relativePositions"] = s.lower() == "relative"
        elif key == "zerofill":
            at["zeroFill"] = s.lower() == "yes"
            zero = at["zeroFill"] if at is d else zero
        elif key == "decimalchar":
            at["decimalMark"] = s.lower() == "yes"
            mark = at["decimalMark"] if at is d else mark
        elif key == "recordtypevalue":
            at["recordType"] = s[1:-1] if s[:1] in "'\"" and s[-1:] == s[:1] and len(s) > 1 else s
        elif key == "required":
            at["occurrences"]["required"] = s.lower() == "yes"
        elif key == "maxrecords":
            at["occurrences"]["maximum"] = int(s)
        elif key == "occurrences":
            at["occurrences"] = {"maximum": int(s)}
        elif key in ("occurrencelabel", "occurencelabel"):
            n, _, label = s.partition(",")
            at.setdefault("occurrences", {}).setdefault("labels", []).append({"occurrence": int(n), "labels": [{"text": label.split("|")[0]}]})
        elif key in ("start", "len", "decimal"):
            at[{"len": "length", "decimal": "decimals"}.get(key, key)] = int(s)
        elif key == "datatype":
            at["contentType"] = s[:1].lower() + s[1:]
        elif key == "itemtype":
            at["subitem"] = s.lower() == "subitem"
        elif key == "capturetype":
            at["capture"] = {"type": s.lower()}
        elif key == "capturedateformat":
            at.setdefault("capture", {})["dateFormat"] = s
    return d


def _split_value(s: str):
    """The codes in an old value line, such as 1:5 9, and what they mean."""
    pairs, i = [], 0
    word = re.compile(r"""\s*(?:'([^']*)'|"([^"]*)"|([^\s:;'"]+))\s*(:)?""")
    while m := word.match(s, i):
        code = next((g for g in m.groups()[:3] if g is not None), "")
        i = m.end()
        if m[4] and (n := word.match(s, i)):
            pairs.append({"range": [code, next(g for g in n.groups()[:3] if g is not None)]})
            i = n.end()
        else:
            pairs.append({"value": code})
    return pairs, None, s[i:].partition(";")[2]


def _label(o: dict) -> str:
    labels = o.get("labels") or []
    return labels[0].get("text", "") if labels else ""


_LONGEST = 1_000_000  # characters in a record


def read_dictionary(text: str, name: str) -> dict:
    """A dictionary's levels, records and items, with every item's place worked out."""
    text = text.lstrip("\ufeff \r\n")
    try:
        d = json.loads(text) if text.startswith("{") else _old_dictionary(text)
        if d.get("fileType", "dictionary") != "dictionary" or not d["levels"]:
            raise KeyError
        kind = d["recordType"]
        ends = [kind["start"] + kind["length"], 1, *(i["start"] + i["length"] for level in d["levels"] for i in level["ids"]["items"])]
        first, total = max(ends), 0
        if first > _LONGEST:
            raise KeyError
        for level in d["levels"]:
            level["name"].lower()
            for record in (level["ids"], *level["records"]):
                place = parent = None
                place, used = first, set()
                for i in record["items"]:
                    i.setdefault("length", 1)
                    i["of"] = max((i.get("occurrences") or {}).get("maximum", 1), 1)
                    i["name"].lower()
                    if i.get("subitem"):
                        if parent is None:
                            raise KeyError
                        i.setdefault("start", parent["start"] + i.get("subitemOffset", 0))
                        i["step"] = i["length"] if i["of"] > 1 else parent["length"]
                        i["of"] = max(i["of"], parent["of"])
                        i["offset"] = i["start"] - parent["start"]
                    else:
                        i.setdefault("start", place)
                        i["step"], parent = i["length"], i
                        place += i["length"] * i["of"]
                    total += i["of"]
                    if i["start"] < 1 or i["length"] < 1 or total > 100_000 or i["start"] + i["step"] * i["of"] > _LONGEST:
                        raise KeyError
                    used.add(i["name"])
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):
        raise FileError(f"{name} is damaged, or it isn't a CSPro dictionary.") from None
    return d


_FULL_DATES = {"DDMMYYYY": "dmy", "MMDDYYYY": "mdy", "YYYYMMDD": "ymd", "YYYYDDMM": "ydm"}


def _date_order(item: dict) -> str | None:
    capture = item.get("capture") or {}
    return _FULL_DATES.get(capture.get("dateFormat") or "", None) if capture.get("type") == "date" and item["contentType"] == "numeric" and item["length"] == 8 else None


def _code(s, item: dict):
    s = str(s)
    if item["contentType"] != "numeric":
        return s.rstrip()
    v = _number(s, 0)
    return s.strip() if v is None else v


def _value_set(item: dict) -> tuple[list[Choice], list[list]]:
    """The first list of an item's answers: the codes, and the ranges with what each means."""
    choices, ranges = [], []
    for value in ((item.get("valueSets") or [{}])[0].get("values") or []):
        label, special = _label(value), (value.get("special") or "").upper()
        for pair in value.get("pairs") or []:
            if "range" in pair:
                ranges.append([_code(x, item) for x in pair["range"][:2]] + [label])
            elif str(pair.get("value", "")).strip():
                choices.append(Choice(_code(pair["value"], item), label, special in ("MISSING", "REFUSED", "DEFAULT")))
    return choices, ranges


def _fields(items: list[dict], page: int, record: dict | None, is_id: bool = False) -> list[Field]:
    out = []
    for i in items:
        choices, ranges = _value_set(i)
        content = i["contentType"]
        kind = "date" if _date_order(i) else "option" if choices and not ranges else {"numeric": "number", "alpha": "text"}.get(content, "file")
        labels = {o["occurrence"]: _label(o) for o in (i.get("occurrences") or {}).get("labels") or []}
        for n in range(1, i["of"] + 1):
            prompt = _label(i)
            if i["of"] > 1:
                prompt = f"{prompt} ({labels.get(n) or n})"
            f = Field(f"{i['name']}({n})" if i["of"] > 1 else i["name"], prompt, kind, page, max_length=i["length"] if content == "alpha" else None)
            if len(ranges) == 1 and content == "numeric":
                f.lower, f.upper = (str(x) for x in ranges[0][:2])
            f.details = {"choices": choices, "cspro": {**{k: v for k, v in i.items() if k != "occurrences"}, "occurrence": n, "occurrence_label": labels.get(n, ""), "id": is_id, "record": record}}
            if ranges:
                f.details["ranges"] = ranges
            if i.get("note"):
                f.details["note"] = i["note"]
            out.append(f)
    return out


def _forms(d: dict) -> tuple[list[Form], list[tuple]]:
    """The forms, and for each level the form it became, and the forms its repeated records became."""
    forms, plan, parent = [], [], None
    order = 0
    for n, level in enumerate(d["levels"]):
        fields, pages, several = _fields(level["ids"]["items"], 1, None, True), [_label(level)], {}
        for r in level["records"]:
            order += 1
            many = r["occurrences"].get("maximum", 1)
            about = {"name": r["name"], "label": _label(r), "type": r.get("recordType", ""), "required": bool(r["occurrences"].get("required")), "maximum": many, "order": order}
            if many > 1:
                form = Form(r["name"], _fields(r["items"], 1, about), [_label(r)], parent=level["name"], records=[], key_columns=["_record", "_parent"], id_column="_record", parent_column="_parent")
                form.title = _label(r)
                several[r["name"]] = form
            else:
                pages.append(_label(r))
                fields += _fields(r["items"], len(pages), about)
        keys = ["_record", "_id", "_status"] if n == 0 else ["_record", "_parent"]
        main = Form(level["name"], fields, pages, parent=parent, records=[], key_columns=keys, id_column="_record", parent_column=None if n == 0 else "_parent")
        main.title = _label(level)
        forms += [main, *several.values()]
        plan.append((level, main, several))
        parent = level["name"]
    return forms, plan


class CSPro(Project):
    format = "CSPro"


def _project(path: Path, d: dict) -> tuple[CSPro, list[tuple]]:
    forms, plan = _forms(d)
    project = CSPro(path, forms)
    project.title, project.dictionary = _label(d), d.get("name", "")
    if len(d.get("languages") or []) > 1:
        forms[0].notes.append("The questions are in more than one language. Only the first was read.")
    return project, plan


# ---------------------------------------------------------------- answers

def _number(s: str, decimals: int):
    """CSPro's rules for a number: a sign, digits, and a decimal point or comma. Without one, decimals says where it is."""
    m = re.fullmatch(r"\s*([-+]?)\s*(\d*)(?:([.,])(\d*))?\s*", s, re.A)
    if not m or not (m[2] or m[4]):
        return None
    if m[3]:
        return float(f"{m[1]}{m[2] or 0}.{m[4] or 0}")
    n = int(m[1] + m[2])
    return n if not decimals else float(Decimal(n).scaleb(-decimals))


class _Reader:
    """Turns stored answers into values, and counts the ones that don't fit."""

    def __init__(self):
        self.odd: dict[tuple, list] = {}

    def text(self, form: Form, f: Field, s: str, record: int):
        i = f.details["cspro"]
        if i["contentType"] != "numeric":
            return s.rstrip(" ").replace(_NEWLINE, "\n") or None
        if not s.strip():
            return None
        v = _number(s, i.get("decimals", 0))
        if v is None:
            self.odd.setdefault((form.name, f.name), []).append(record)
            return s.strip()
        return self.number(form, f, v, record)

    def number(self, form: Form, f: Field, v, record: int):
        i = f.details["cspro"]
        if isinstance(v, float) and v.is_integer() and not i.get("decimals"):
            v = int(v)
        order = _date_order(i)
        if not order or any(c.value == v for c in f.details["choices"]):
            return v
        s, at, parts = f"{v:08}", 0, []
        for p in order:
            parts.append(s[at : at + (4 if p == "y" else 2)])
            at += 4 if p == "y" else 2
        d = day("/".join(parts), order) if len(s) == 8 else None
        if d is None:
            self.odd.setdefault((form.name, f.name), []).append(record)
        return v if d is None else d

    def note(self, forms: list[Form]):
        for form in forms:
            for (name, question), where in self.odd.items():
                if name == form.name:
                    form.notes.append(f"{question} has {len(where)} answers that aren't what CSPro allows there, left as they are. The first is in record {where[0]}.")


def _cut(line: str):
    """CSPro counts characters as Windows does, so one from outside the usual set, such as an emoji, takes up two places."""
    if line and max(line) > "\uffff":
        raw = line.encode("utf-16-le", "surrogatepass")
        return lambda start, length: raw[2 * start - 2 : 2 * (start + length) - 2].decode("utf-16-le", "replace")
    return lambda start, length: line[start - 1 : start - 1 + length]


def _width(s: str) -> int:
    return len(s.encode("utf-16-le", "surrogatepass")) // 2


def _parse(d: dict, plan: list[tuple], lines, reader: _Reader, numbers: Counter, first: dict | None = None):
    """Reads cases written as text, one record to a line. lines yields (line number, text)."""
    kind = d["recordType"]
    types, singles = {}, {}
    for level, main, several in plan:
        for r in level["records"]:
            types[(r.get("recordType") or "").ljust(kind["length"])] = (level, r, main, several.get(r["name"]))
            singles[r["name"]] = [f for f in main.fields if not f.details["cspro"]["id"] and f.details["cspro"]["record"]["name"] == r["name"]]
    ids = [[f for f in main.fields if f.details["cspro"]["id"]] for _, main, _ in plan]
    depth = {level["name"]: n for n, (level, _, _) in enumerate(plan)}
    unknown, extra, seen, now = [], [], set(), []  # now: for each level, its key and its row
    twice = 0

    def add(form, parent=None):
        numbers[form.name] += 1
        row = {**dict.fromkeys(form._columns()), "_record": numbers[form.name]}
        if parent is not None:
            row["_parent"] = parent["_record"]
        form._rows.append(row)
        return row

    for n, line in lines:
        cut = _cut(line)
        found = types.get(cut(kind["start"], kind["length"]).ljust(kind["length"]) if kind["length"] else "")
        keys = [tuple(cut(f.details["cspro"]["start"], f.details["cspro"]["length"]).ljust(f.details["cspro"]["length"]) for f in fields) for fields in ids]
        if found is None:
            unknown.append(n)
            continue
        level, record, main, form = found
        for k in range(depth[level["name"]] + 1):
            if k < len(now) and now[k][0] == keys[k]:
                continue
            del now[k:]
            row = add(plan[k][1], now[-1][1] if now else None)
            now.append((keys[k], row, set()))
            for f, s in zip(ids[k], keys[k]):
                row[f.name] = reader.text(plan[k][1], f, s, row["_record"])
            if k == 0:
                row.update(first or {"_status": "normal"})
                twice += keys[0] in seen
                seen.add(keys[0])
        del now[depth[level["name"]] + 1 :]
        row, done = now[-1][1:]
        if form is not None:
            row, fields, form = add(form, row), form.fields, form
        elif record["name"] in done:
            extra.append(n)
            continue
        else:
            done.add(record["name"])
            fields, form = singles[record["name"]], main
        for f in fields:
            i = f.details["cspro"]
            row[f.name] = reader.text(form, f, cut(i["start"] + (i["occurrence"] - 1) * i["step"], i["length"]), row["_record"])
    notes = plan[0][1].notes
    if unknown:
        notes.append(f"{len(unknown)} lines have a record type the dictionary doesn't have, and were left out. The first is line {unknown[0]}.")
    if extra:
        notes.append(f"{len(extra)} lines repeat a record that a questionnaire can only have one of, and were left out. The first is line {extra[0]}.")
    if twice:
        notes.append(f"{twice} questionnaires have the same IDs as an earlier one. All of them were read.")


def is_dictionary(path) -> bool:
    return Path(path).suffix.lower() == ".dcf"


def _dictionary_text(path: Path) -> str:
    if not path.is_file():
        raise FileNotFoundError(f"There's no file at {path}.")
    raw = path.read_bytes()
    return raw.decode("utf-16", "replace") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else decode(raw, None)


def read(path: Path, dictionary=None, encoding: str | None = None) -> Project:
    """Reads a text data file, or a dictionary alone, which gives the questions without any answers."""
    alone = dictionary is None and is_dictionary(path)
    if dictionary is None and not alone:
        beside = path.with_suffix(".dcf")
        others = [beside] if beside.is_file() else sorted(p for p in path.parent.iterdir() if is_dictionary(p) and not p.name.lower().endswith(".wrk.dcf"))
        if len(others) != 1:
            raise FileError(f"{path.name} doesn't say what it holds. If it came from CSPro, give its dictionary, the .dcf file, as well.")
        dictionary = others[0]
    dictionary = path if alone else Path(dictionary)
    d = read_dictionary(_dictionary_text(dictionary), dictionary.name)
    project, plan = _project(path, d)
    if alone:
        project.forms[0].notes.append("This is the dictionary, so there are no records. Open the data file to read them.")
        return project
    text = decode(path.read_bytes(), encoding).lstrip("\ufeff")
    if "\0" in text[:1000]:
        raise FileError(f"{path.name} isn't a text file from CSPro.")
    lines = [(n, line) for n, line in enumerate(re.split(r"\r\n|\r|\n", text), 1) if line and not line.startswith("~")]  # ~ marks what was erased
    reader = _Reader()
    _parse(d, plan, lines, reader, Counter())
    if lines and not project.forms[0]._rows:
        raise FileError(f"No line of {path.name} matches {dictionary.name}. It may be the dictionary of another survey.")
    reader.note(project.forms)
    for ending, what in ((".csnot", "Notes that interviewers wrote"), (".sts", "Which questionnaires were verified or only partly finished")):
        if (path.parent / (path.name + ending)).is_file():
            project.forms[0].notes.append(f"{what} are in {path.name}{ending}, which isn't read.")
    return project


# ---------------------------------------------------------------- databases

def is_database(path: Path) -> bool:
    return path.suffix.lower() in (".csdb", ".csdbe")


def read_database(path: Path) -> Project:
    if path.read_bytes()[:15] != b"SQLite format 3":
        if path.suffix.lower() == ".csdbe":
            raise PasswordError(f"{path.name} is encrypted, which isn't supported. CSPro's Data Manager can save a copy without a password.")
        raise FileError(f"{path.name} is damaged, or it isn't a CSPro database.")
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            db.text_factory = lambda b: b.decode("utf-8", "replace")
            db.row_factory = sqlite3.Row
            return _read_database(path, db)
    except sqlite3.Error as e:
        raise FileError(f"{path.name} is damaged, or it isn't a CSPro database ({e}).") from None


def _read_database(path: Path, db) -> Project:
    tables = {n.lower() for n in plain_tables(db, path.name)}
    if not {"meta", "cases"} <= tables:
        raise FileError(f"{path.name} is damaged, or it isn't a CSPro database.")
    d = read_dictionary(db.execute("SELECT dictionary FROM meta").fetchone()[0], path.name)
    project, plan = _project(path, d)
    reader, numbers = _Reader(), Counter()
    cases = [dict(r) for r in db.execute("SELECT * FROM cases ORDER BY file_order")]
    main = plan[0][1]
    root = {}

    project.case_details = {}  # what only another CSPro database has room for

    def about(case):
        project.case_details[case["id"]] = case
        status = "deleted" if case["deleted"] else "partial" if case.get("partial_save_mode") else "verified" if case.get("verified") else "normal"
        return {"_id": case["id"], "_status": status}

    if "level-1" not in tables:  # before version 7.4 each case was kept as text
        for case in cases:
            lines = [(n, x) for n, x in enumerate(re.split(r"\r\n|\r|\n", case["questionnaire"] or ""), 1) if x and not x.startswith("~")]
            before = numbers[main.name]
            _parse(d, plan, lines, reader, numbers, about(case))
            if numbers[main.name] > before:
                root[case["id"]] = main._rows[-1]
    else:
        files = {r[0]: r[1] for r in db.execute('SELECT signature, data FROM "binary-data"')} if "binary-data" in tables else {}

        def fill(form, fields, stored, row):
            for f in fields:
                i, name = f.details["cspro"], f.name.lower()
                if f.type == "file":
                    n = f"({i['occurrence']})" if i["of"] > 1 else ""
                    row[f.name] = files.get(stored.get(f"{i['name'].lower()}-signature{n}"))
                    continue
                v = stored.get(name)
                if v is None:
                    continue
                if i["contentType"] == "alpha":
                    row[f.name] = str(v).rstrip(" ") or None
                elif isinstance(v, str):
                    row[f.name] = reader.text(form, f, v, row["_record"])
                elif abs(v) < 1e40:  # CSPro's own codes for no answer are larger than any real one
                    row[f.name] = reader.number(form, f, v, row["_record"])

        above = {}
        for n, (level, form, several) in enumerate(plan):
            table, up = f"level-{n + 1}", "case-id" if n == 0 else f"level-{n}-id"
            stored = [{k.lower(): r[k] for k in r.keys()} for r in db.execute(f'SELECT * FROM "{table}"')]
            if n == 0:
                order = {c["id"]: k for k, c in enumerate(cases)}
                stored = sorted((s for s in stored if s[up] in order), key=lambda s: order[s[up]])
            else:
                stored = sorted((s for s in stored if s[up] in above), key=lambda s: (above[s[up]]["_record"], s["occ"], s[table + "-id"]))
            here = {}
            for s in stored:
                numbers[form.name] += 1
                row = {**dict.fromkeys(form._columns()), "_record": numbers[form.name]}
                if n == 0:
                    row.update(about(cases[order[s[up]]]))
                    root[s[up]] = row
                else:
                    row["_parent"] = above[s[up]]["_record"]
                fill(form, [f for f in form.fields if f.details["cspro"]["id"]], s, row)
                here[s[table + "-id"]] = row
                form._rows.append(row)
            for r in level["records"]:
                name = r["name"].lower()
                if name not in tables:
                    form.notes.append(f"{path.name} has no table for {r['name']}.")
                    continue
                quoted = name.replace('"', '""')
                found = [{k.lower(): x[k] for k in x.keys()} for x in db.execute(f'SELECT * FROM "{quoted}"')]
                found = sorted((s for s in found if s[table + "-id"] in here), key=lambda s: (here[s[table + "-id"]]["_record"], s.get("occ", 1), s[name + "-id"]))
                many = several.get(r["name"])
                fields = many.fields if many else [f for f in form.fields if (f.details["cspro"]["record"] or {}).get("name") == r["name"]]
                for s in found:
                    row = here[s[table + "-id"]]
                    if many:
                        numbers[many.name] += 1
                        row = {**dict.fromkeys(many._columns()), "_record": numbers[many.name], "_parent": row["_record"]}
                        many._rows.append(row)
                    fill(many or form, fields, s, row)
            above = here
    reader.note(project.forms)
    if "notes" in tables:
        written = [{"_parent": root[r["case_id"]]["_record"], **{k: r[k] if k in r.keys() else None for k, _ in _NOTE_FIELDS}} for r in db.execute("SELECT * FROM notes ORDER BY rowid") if r["case_id"] in root]
        if written:
            kinds = [Field(k, q, "number" if k == "modified_time" or k.endswith("_occurrence") else "text", 1) for k, q in _NOTE_FIELDS]
            project.forms.append(Form(_NOTES, kinds, ["Notes that interviewers wrote"], parent=main.name, records=written, key_columns=["_parent"], parent_column="_parent"))
    for form in project.forms:
        form._read = _without_deleted(form, project, main)
    return project


def _without_deleted(form: Form, project: Project, main: Form):
    parents = {f.name: f for f in project.forms}

    def gone(f) -> set:
        if f is main:
            return {r["_record"] for r in f._rows if r["_status"] == "deleted"}
        up = gone(parents[f.parent])
        return {n for n, r in enumerate(f._rows) if r["_parent"] in up} if "_record" not in f.key_columns else {r["_record"] for r in f._rows if r["_parent"] in up}

    def read(deleted: bool):
        form.problems = list(form.notes)
        out = gone(form) if not deleted else set()
        return [dict(r) for n, r in enumerate(form._rows) if (r["_record"] if "_record" in r else n) not in out]

    return read


# ---------------------------------------------------------------- writing

def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("|", "/")).strip()[:255]


def _names(wanted: list, most: int, notes: list, taken: set) -> list[str]:
    """Names from a CSPro dictionary, which can be long, are already ones it allows."""
    return rename(wanted, most, notes, "CSPro", upper=True, taken=taken, reserved=RESERVED if most == 32 else ())


_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


class _Item:
    """One item as it will be written: its shape, and its answers, one list for each time it's repeated."""

    def __init__(self, column, notes: list[str], where: str):
        self.column, self.field = column, column.field
        self.old = self.field.details.get("cspro") or {}
        self.values = [column.values]
        self.labels = [self.old.get("occurrence_label", "")]
        self.choices, self.sets = list(column.choices), []
        self.start, self.offset, self.parent, self.name = 0, None, None, ""
        self.decimals, self.zero, self.mark, self.date = 0, False, True, False
        kind = column.kind
        if kind in ("time", "datetime"):
            notes.append(f"{column.name} in {where} is written as text, because CSPro has no type for a time.")
        if kind == "yes/no":
            as_number = [c.value if type(c.value) in (int, float) else {"1": 1, "true": 1, "yes": 1, "y": 1, "0": 0, "false": 0, "no": 0, "n": 0}.get(str(c.value).strip().lower()) for c in self.choices]
            if None in as_number or len(set(as_number)) < len(as_number):
                notes.append(f"{column.name} in {where} is only yes or no now, without the wording it had for it.")
                self.choices = []
            self.choices = [Choice(v, c.label, c.missing) for v, c in zip(as_number, self.choices)]
            self.values, self.choices = [[None if v is None else int(v) for v in column.values]], self.choices or [Choice(1, "Yes"), Choice(0, "No")]
            kind = "number"
        elif kind == "date":
            self.values, self.date = [[None if v is None else v.year * 10000 + v.month * 100 + v.day for v in column.values]], True
        elif kind != "number":
            self.values = [[None if v is None else as_text(v) for v in column.values]]
            if any(_CONTROL.search(v) for v in self.values[0] if v):
                notes.append(f"{column.name} in {where} has control characters, which CSPro's files can't have, so they were left out.")
                self.values = [[_CONTROL.sub("", v) if v else v for v in self.values[0]]]
        codes = [c.value for c in self.choices]
        self.numeric = kind in ("number", "date")
        if all(v is None for v in column.values) and kind == "text":
            self.numeric = self.old["contentType"] == "numeric" if self.old else bool(codes) and all(isinstance(c, (int, float)) for c in codes)
            self.date = self.numeric and self.field.type == "date"
        self.date = self.date or _date_order(self.old or {"contentType": "", "length": 0}) is not None
        if self.numeric and not all(isinstance(c, (int, float)) for c in codes):
            if any(v is not None for v in column.values):
                self.choices = [c for c in self.choices if isinstance(c.value, (int, float))]
            else:
                self.numeric = False
        self.where, self.notes = where, notes

    def settle(self):
        """Chooses how wide the item has to be, keeping what a CSPro dictionary said if the answers still fit."""
        old, texts = self.old, None
        if old.get("contentType") == ("numeric" if self.numeric else "alpha"):
            self.length, self.decimals, self.zero = old["length"], old.get("decimals", 0), bool(old.get("zeroFill"))
            self.mark = bool(old.get("decimalMark")) if self.decimals else True
            texts = [[self.text(v) for v in vs] for vs in self.values]
            if any(t is None for ts in texts for t in ts):
                texts, self.offset = None, None
            else:
                same = [Choice(c.value, c.label, c.missing) for c in _value_set(old)[0]] == self.choices
                self.sets = old.get("valueSets") or [] if same else []
        if texts is None:
            self.zero = self.date
            if self.numeric and any(isinstance(v, str) for vs in self.values for v in vs):
                self.numeric, self.values = False, [[None if v is None else as_text(v) for v in vs] for vs in self.values]
            found = [v for vs in self.values for v in vs if v is not None] + [c.value for c in self.choices]
            if self.numeric:
                found = [v for v in found if isinstance(v, int) or v == v and abs(v) != float("inf")]
                places = max([0, *(max(0, -Decimal(repr(v)).normalize().as_tuple().exponent) for v in found if isinstance(v, float))])
                whole = max([1, *(len(str(int(v))) + (v < 0 and int(v) == 0) for v in found)])
                self.decimals = min(places, 9, max(14 - whole, 0))
                if places > self.decimals:
                    self.notes.append(f"{self.field.name} in {self.where} was rounded to {self.decimals} decimal places, the most CSPro has room for.")
                self.length = whole + (self.decimals + 1 if self.decimals else 0)
                if self.date:
                    self.length = 8
                if self.decimals and max([0, *(len(f"{v:.{self.decimals}f}") for v in found)]) > self.length:
                    self.length += 1
                if self.length > 15 or any(isinstance(v, float) and (v != v or abs(v) == float("inf")) for vs in self.values for v in vs):
                    self.notes.append(f"{self.field.name} in {self.where} has numbers CSPro has no room for, so it was written as text.")
                    self.numeric, self.decimals = False, 0
                    self.values = [[None if v is None else str(v) for v in vs] for vs in self.values]
                    self.choices = [Choice(str(c.value), c.label, c.missing) for c in self.choices]
                    found = [v for vs in self.values for v in vs if v is not None] + [c.value for c in self.choices]
            if not self.numeric:
                self.choices = [Choice(as_text(c.value), c.label, c.missing) for c in self.choices]
                longest = max([1, *(_width(as_text(v)) for v in found)])
                if longest > 999:
                    self.notes.append(f"{self.field.name} in {self.where} has answers longer than CSPro's limit of 999 characters, which were cut short.")
                self.length = min(longest, 999)
            texts = [[self.text(v, True) for v in vs] for vs in self.values]
        self.texts = texts
        return self

    def text(self, v, cut: bool = False) -> str | None:
        """An answer as CSPro writes it, or None if it doesn't fit."""
        if v is None:
            return " " * self.length
        if not self.numeric:
            s = re.sub("\r\n?|\n", _NEWLINE, v)
            if _width(s) > self.length:
                if not cut:
                    return None
                s = s.encode("utf-16-le", "surrogatepass")[: 2 * self.length].decode("utf-16-le", "ignore")
            return s + " " * (self.length - _width(s))
        if isinstance(v, str):
            return None if _width(v) > self.length or _number(v, 0) is not None else v.rjust(self.length)
        if v != v or abs(v) == float("inf"):
            return None
        d = Decimal(repr(v))
        n = round(d.scaleb(self.decimals))
        if not cut and Decimal(n) != d.scaleb(self.decimals):
            return None
        digits = str(abs(n)).rjust(self.decimals + 1, "0")
        if self.decimals:
            digits = digits[: -self.decimals] + ("." if self.mark else "") + digits[-self.decimals :]
        sign = "-" if n < 0 else ""
        s = sign + digits.rjust(self.length - len(sign), "0") if self.zero else (sign + digits).rjust(self.length)
        return s if len(s) <= self.length else None


class _Record:
    def __init__(self, name, label, type_, required, maximum, items, form, order=0):
        self.name, self.label, self.type, self.required, self.maximum, self.items, self.form, self.order = name, label, type_, required, maximum, items, form, order


class _Level:
    def __init__(self, form):
        self.form, self.ids, self.records, self.name = form, [], [], ""


def _undated(v, item: dict):
    order = _date_order(item)
    if not isinstance(v, date) or not order:
        return v.year * 10000 + v.month * 100 + v.day if isinstance(v, date) else v
    return int("".join(f"{v.year:04}" if p == "y" else f"{v.month if p == 'm' else v.day:02}" for p in order))


def _items(form: Form, rows: list[dict], notes: list[str], leave_out: set) -> list[_Item]:
    form = copy(form)
    form.key_columns = [k for k in form.key_columns if k not in leave_out]
    out, repeated = [], {}
    # An item that CSPro says is a number stays one, even if some of its answers aren't: they're written back as they were
    kept = {f.name for f in form.fields if (f.details.get("cspro") or {}).get("contentType") == "numeric" and all(v is None or type(v) in (int, float, str, date) for v in (r[f.name] for r in rows))}
    others = copy(form)
    others.fields = [f for f in form.fields if f.name not in kept]
    made = {c.name: c for c in finite(columns(others, notes, rows), others, notes, labels=True)}
    for f in form.fields:
        if f.name in kept:
            made[f.name] = Column(f.name, f, "number", [_undated(r[f.name], f.details["cspro"]) for r in rows], form.choices(f.name))
    for c in [made[n] for n in [*form.key_columns, *(f.name for f in form.fields)] if n in made]:
        item = _Item(c, notes, form.name)
        old = item.old
        if old.get("of", 1) > 1:
            key = ((old.get("record") or {}).get("name"), old["name"])
            if key in repeated and old["occurrence"] == len(repeated[key].values) + 1 and repeated[key].numeric == item.numeric:
                repeated[key].values.append(item.values[0])
                repeated[key].labels += item.labels
                continue
            if old["occurrence"] == 1:
                repeated[key] = item
        out.append(item)
    return out


def _tree(project, form: str | None, deleted: bool, path: Path, notes: list[str]) -> tuple[list[Form], Form | None]:
    """The forms to write, one list entry for each level, with the notes interviewers wrote apart."""
    tables = project.tables_to_save(deleted)
    written = next((t for t in tables if t.name == _NOTES), None)
    tables = [t for t in tables if t is not written]
    tables = one_family(project, path, form, tables, notes)
    main, levels = tables[0], []
    while main is not None:
        below = [t for t in tables if t.parent == main.name and t is not main]
        deeper = [t for t in below if any(x.parent == t.name for x in tables) or any((f.details.get("cspro") or {}).get("id") for f in t.fields)]
        if len(deeper) > 1 or len(levels) == 2 and deeper:
            raise FileError(f"CSPro can't hold {main.name}: " + ("more than one of the forms that belong to it has forms of its own." if len(deeper) > 1 else "forms can only belong to each other three deep."))
        levels.append((main, [t for t in below if t not in deeper]))
        main = deeper[0] if deeper else None
    return levels, written


class _Named:
    def __init__(self, name):
        self.name, self.choices = name, []


def _build(project, path: Path, form: str | None, deleted: bool, notes: list[str]):
    tree, written = _tree(project, form, deleted, path, notes)
    ours = project.format == "CSPro"
    levels, taken, longest = [], set(), 255 if ours else 32  # CSPro 7 allows longer names, but earlier ones didn't
    title = getattr(project, "title", "") or project.name
    dictionary = _names([_Named(getattr(project, "dictionary", "") or f"{project.name}_DICT")], longest, [], taken)[0]
    order = 0
    for n, (main, several) in enumerate(tree):
        level = _Level(main)
        rows = main._rows
        level.rows = rows
        out = set(_HOUSEKEEPING) if ours else {main.parent_column if n else None} | ({main.id_column or "_record"} if only_order(main, main.id_column or "_record") else set())
        items = _items(main, rows, notes, out)
        level.ids = [i for i in items if i.old.get("id")]
        level.name = _names([_Named(main.name if ours else f"{main.name}_LEVEL")], longest, [], taken)[0]
        level.label = main.title or main.name
        if not level.ids:
            numbers, last = [], Counter()
            for r in rows:
                up = r[main.parent_column] if n else None
                last[up] += 1
                numbers.append(last[up])
            f = Field(f"{main.name}_NUMBER", "Number", "number", 1)
            level.ids = [_Item(type("Column", (), {"name": f.name, "field": f, "kind": "number", "values": numbers, "choices": []})(), notes, main.name)]
            level.ids[0].made = True
        rest = [i for i in items if i not in level.ids]
        groups: dict[str, _Record] = {}
        for i in rest:
            r = i.old.get("record") if ours else None
            r = r or {"name": f"{main.name}_REC", "label": main.title or main.name, "type": "", "required": True, "order": order}
            key = r["name"]
            if key not in groups:
                groups[key] = _Record(key, r["label"], r["type"], r["required"], 1, [], main, r["order"])
            groups[key].items.append(i)
        level.records = list(groups.values())
        for t in several:
            r = next((f.details["cspro"]["record"] for f in t.fields if "cspro" in f.details), {}) if ours else {}
            most = max([1, *Counter(x[t.parent_column] for x in t._rows).values()])
            items = _items(t, t._rows, notes, set(_HOUSEKEEPING) if ours else {t.parent_column} | ({t.id_column} if only_order(t, t.id_column) else set()))
            if not items:
                notes.append(f"{t.name} has no questions CSPro can hold, so it was left out.")
                continue
            level.records.append(_Record(r.get("name") or f"{t.name}_REC", r.get("label") or t.title or t.name, r.get("type", ""), bool(r.get("required")), max(most, r.get("maximum", 2), 2), items, t, r.get("order", order + 1)))
        if ours:
            level.records.sort(key=lambda r: r.order)
        if not level.records:  # every level needs a record
            level.records = [_Record(f"{main.name}_REC", main.title or main.name, "", True, 1, [], main)]
        level.records = [part for r in level.records for part in _split(r)]
        order += 100
        levels.append(level)
    for level in levels:
        for i in level.ids:
            i.settle()
    every = [r for level in levels for r in level.records]
    for level in levels:
        for r, name in zip(level.records, _names([_Named(r.name) for r in level.records], longest, [], taken)):
            r.name = name
    for level in levels:
        for items in (level.ids, *(r.items for r in level.records)):
            for i, name in zip(items, _names([_Named(i.old["name"] if i.old.get("of", 1) > 1 and len(i.values) > 1 else i.field.name) for i in items], longest, notes, taken)):
                i.name = name
    types = [r.type for r in every]
    if types == [""]:  # with only one kind of record, nothing has to say which it is
        pass
    elif len(set(types)) < len(types) or len({len(t) for t in types}) != 1 or not types[0].strip():
        codes = "123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        types = [codes[n] for n in range(len(every))] if len(every) <= len(codes) else [f"{n:03}" for n in range(1, len(every) + 1)]
    for r, t in zip(every, types):
        r.type = t
    width = len(types[0])
    place = 1 + width
    long = [i.field.name for level in levels for i in [*level.ids, *(i for r in level.records for i in r.items)] if any(len(s or "") > 255 for s in (i.field.prompt, *(c.label for c in i.choices)))]
    if long:
        notes.append(f"CSPro has room for 255 characters of wording, so some was cut short for: {', '.join(dict.fromkeys(long))}.")
    for level in levels:
        for i in level.ids:
            i.start = place
            place += i.length
    for r in every:
        at, parent = place, None
        for i in r.items:
            old = i.old
            fits = ours and old.get("subitem") and parent is not None and i.offset is not None and len(i.values) == len(parent.values) and i.offset + i.length <= parent.length
            if fits and all(a[i.offset : i.offset + i.length] == b for x, y in zip(parent.texts, i.texts) for a, b in zip(x, y)):
                i.start, i.parent = parent.start + i.offset, parent
            else:
                i.start, at = at, at + i.length * len(i.values)
                parent = i
    return dictionary, title, width, levels, written


def _split(r: _Record) -> list[_Record]:
    """A record can only be so long, so a form with a great many questions needs several."""
    parts, size = [[]], 0
    for i in r.items:
        i.settle()
        i.offset = i.old.get("offset") if i.old.get("subitem") and i.length == i.old["length"] else None
        size += i.length * len(i.values)
        if size > 31_000 and parts[-1]:
            parts.append([])
            size = i.length * len(i.values)
        parts[-1].append(i)
    return [r] if len(parts) == 1 else [_Record(f"{r.name}_{n}", r.label, "", r.required, r.maximum, p, r.form, r.order) for n, p in enumerate(parts, 1)]


def _quoted(s: str) -> str:
    return f'"{s}"' if "'" in s else f"'{s}'"


def _dictionary_lines(dictionary, title, width, levels, taken_sets=None) -> str:
    """Written as CSPro 7 did, which later versions also read."""
    out = ["[Dictionary]", "Version=CSPro 7.0", f"Label={_clean(title)}", f"Name={dictionary}", f"RecordTypeStart={1 if width else 0}", f"RecordTypeLen={width}", "Positions=Relative", "ZeroFill=No", "DecimalChar=Yes", ""]
    names = {dictionary, *(x.name for level in levels for x in (level, *level.records, *level.ids, *(i for r in level.records for i in r.items)))}

    def item(i: _Item):
        out.extend(["[Item]", f"Label={_clean(i.field.prompt.removesuffix(f' ({i.labels[0] or 1})') if len(i.values) > 1 else i.field.prompt) or i.name}", f"Name={i.name}", f"Start={i.start}", f"Len={i.length}"])
        if i.parent:
            out.append("ItemType=SubItem")
        if not i.numeric:
            out.append("DataType=Alpha")
        if len(i.values) > 1 and not i.parent:
            out.append(f"Occurrences={len(i.values)}")
        if i.decimals:
            out.extend([f"Decimal={i.decimals}", *(["DecimalChar=Yes"] if i.mark else ["DecimalChar=No"])])
        if i.zero:
            out.append("ZeroFill=Yes")
        capture = i.old.get("capture") or {}
        if i.date:
            order = capture.get("dateFormat") if _date_order(i.old or {"contentType": "", "length": 0}) else "YYYYMMDD"
            out.extend(["CaptureType=Date", f"CaptureDateFormat={order}"])
        if len(i.values) > 1 and not i.parent:
            out.extend(f"OccurrenceLabel={n},{_clean(x)}" for n, x in enumerate(i.labels, 1) if x)
        out.append("")
        sets = i.sets or ([{"labels": [{"text": i.field.prompt}], "values": [{"labels": [{"text": c.label}], "pairs": [{"value": c.value}], **({"special": "MISSING"} if c.missing and i.numeric else {})} for c in i.choices]}] if i.choices else [])
        missing = 0
        for n, s in enumerate(sets, 1):
            tail = f"_VS{n}"
            name = _clean(s.get("name") or i.name[: 32 - len(tail)] + tail).upper()
            while name in names:
                n += 1
                name = i.name[: 32 - len(f"_VS{n}")] + f"_VS{n}"
            names.add(name)
            out.extend(["[ValueSet]", f"Label={_clean(_label(s)) or i.name}", f"Name={name}"])
            missing = 0
            for v in s.get("values") or []:
                codes = [":".join(_code_text(x, i.numeric) for x in p["range"]) if "range" in p else _code_text(p.get("value", ""), i.numeric) for p in v.get("pairs") or []]
                out.append(f"Value={' '.join(codes)};{_clean(_label(v))}")
                if v.get("special"):
                    missing += 1
                    if i.sets or missing == 1:  # only one code can mean missing
                        out.append(f"Name={_clean(v['special'])}")
            out.append("")

    for level in levels:
        out.extend(["[Level]", f"Label={_clean(level.label) or level.name}", f"Name={level.name}", "", "[IdItems]", ""])
        for i in level.ids:
            item(i)
        for r in level.records:
            end = max([1, *(i.start + i.length * len(i.values) - 1 for i in (*r.items, *level.ids))])
            out.extend(["[Record]", f"Label={_clean(r.label) or r.name}", f"Name={r.name}", f"RecordTypeValue={_quoted(r.type)}"])
            if not r.required:
                out.append("Required=No")
            if r.maximum > 1:
                out.append(f"MaxRecords={r.maximum}")
            out.extend([f"RecordLen={end}", ""])
            for i in r.items:
                item(i)
    return "\r\n".join(out) + "\r\n"


def _code_text(v, numeric: bool) -> str:
    s = str(v)
    return _quoted(s) if not numeric or not s.strip() else s.strip()


def _nodes(levels: list[_Level]):
    """Every level's rows, in order: (level number, row number, the row numbers above it)."""
    below = []
    for n, level in enumerate(levels[1:], 1):
        found = {}
        for k, r in enumerate(level.rows):
            found.setdefault(r[level.form.parent_column], []).append(k)
        below.append(found)

    def walk(n, k, above):
        yield n, k, above
        if n + 1 < len(levels):
            own = levels[n].rows[k].get(levels[n].form.id_column)
            for j in below[n].get(own, ()):
                yield from walk(n + 1, j, [*above, k])

    for k in range(len(levels[0].rows)):
        yield k, walk(0, k, [])


def _lost(levels: list[_Level], notes: list[str]):
    """Records whose parent isn't there have no questionnaire to go in."""
    for n, level in enumerate(levels):
        own = {r.get(level.form.id_column) for r in level.rows}
        for t in {id(r.form): r.form for r in level.records if r.form is not level.form}.values():
            gone = sum(r[t.parent_column] not in own for r in t._rows)
            if gone:
                notes.append(f"{gone} records in {t.name} don't belong to any in {level.form.name}, and were left out.")
        unmarked = [i.name for i in [*level.ids, *(i for r in level.records for i in r.items)] if not i.sets and not i.numeric and any(c.missing for c in i.choices)]
        if unmarked:
            notes.append(f"CSPro can only mark numbers as standing for a missing answer, so these have ordinary answers instead: {', '.join(unmarked)}.")
        if n + 1 < len(levels):
            t = levels[n + 1].form
            gone = sum(r[t.parent_column] not in own for r in t._rows)
            if gone:
                notes.append(f"{gone} records in {t.name} don't belong to any in {level.form.name}, and were left out.")


def _children(record: _Record) -> dict:
    out = {}
    for k, r in enumerate(record.form._rows):
        out.setdefault(r[record.form.parent_column], []).append(k)
    return out


def write(project, path, form=None, deleted=False) -> list[str]:
    path = Path(path)
    if is_database(path):
        return _write_database(project, path, form, deleted)
    data, dcf = (path.with_suffix(".dat"), path) if is_dictionary(path) else (path, path.with_suffix(".dcf"))
    other = data if path == dcf else dcf
    if other.exists() and not path.exists():
        raise FileError(f"CSPro needs two files, {data.name} and {dcf.name}, and there's already a file called {other.name}. Choose another name.")
    notes: list[str] = []
    made = _build(project, path, form, deleted, notes)
    dictionary, title, width, levels, written = made
    _lost(levels, notes)
    other = sum(r.get("_status") in ("deleted", "partial", "verified") for r in levels[0].rows) if project.format == "CSPro" else 0
    if other:
        notes.append(f"{other} questionnaires were deleted, verified or only partly finished. These files have no room to say so, so they're ordinary ones now. A CSPro database (.csdb) can hold that.")
    if written and written._rows:
        notes.append("Notes that interviewers wrote were left out. A CSPro database (.csdb) can hold them.")
    lines = []
    repeated = {id(r): _children(r) for level in levels for r in level.records if r.form is not level.form}
    last = [None] * len(levels)
    for _, nodes in _nodes(levels):
        for n, k, above in nodes:
            level = levels[n]
            mine = [i.texts[0][k] for i in level.ids]
            if mine == last[n]:
                raise FileError(f"Two records in a row in {level.form.name} have the same IDs ({' '.join(s.strip() for s in mine)}), and CSPro's text files would run them together. A CSPro database (.csdb) can hold both.")
            last[n:] = [mine, *[None] * (len(levels) - n - 1)]
            ids = "".join(i.texts[0][j] for lv, j in zip(levels, [*above, k]) for i in lv.ids)
            ids += " " * sum(i.length for lv in levels[n + 1 :] for i in lv.ids)
            own = level.rows[k].get(level.form.id_column)
            before = len(lines)
            for r in level.records:
                rows = repeated[id(r)].pop(own, ()) if id(r) in repeated else (k,)
                for j in rows:
                    answers = "".join(ts[j] for i in r.items if not i.parent for ts in i.texts)
                    if answers.strip() or id(r) in repeated:
                        lines.append((r.type + ids + answers).rstrip(" ") if answers.strip() else r.type + ids)
            if len(lines) == before:
                lines.append(level.records[0].type + ids)
    dcf.write_bytes(b"\xef\xbb\xbf" + _dictionary_lines(dictionary, title, width, levels).encode("utf-8", "replace"))
    data.write_bytes(b"\xef\xbb\xbf" + "".join(x + "\r\n" for x in lines).encode("utf-8", "replace"))
    notes.append(f"CSPro needs both files: the answers are in {data.name}, and the questions in {dcf.name}.")
    return notes


_TABLES = """
CREATE TABLE meta (schema_version INTEGER NOT NULL,cspro_version TEXT NOT NULL,dictionary TEXT NOT NULL,dictionary_structure TEXT NOT NULL,dictionary_timestamp INT NOT NULL);
CREATE TABLE file_revisions (id INTEGER NOT NULL PRIMARY KEY,device_id TEXT NOT NULL,timestamp INTEGER NOT NULL default (strftime('%s','now')));
CREATE TABLE sync_history (id INTEGER NOT NULL PRIMARY KEY,file_revision INTEGER NOT NULL,device_id TEXT NOT NULL,device_name TEXT,user_name TEXT,timestamp INTEGER NOT NULL default (strftime('%s','now')),universe TEXT NULL,direction INTEGER NULL,server_revision TEXT NULL,partial INTEGER default 0,last_id TEXT NULL default NULL);
CREATE TABLE cases (id TEXT NOT NULL,`key` TEXT NOT NULL,label TEXT,questionnaire TEXT NOT NULL,last_modified_revision INTEGER NOT NULL,deleted INTEGER NOT NULL DEFAULT 0,file_order REAL NOT NULL UNIQUE,verified INTEGER NOT NULL DEFAULT 0,partial_save_mode TEXT NULL,partial_save_field_name TEXT NULL,partial_save_level_key TEXT NULL,partial_save_record_occurrence INTEGER NULL,partial_save_item_occurrence INTEGER NULL,partial_save_subitem_occurrence INTEGER NULL,FOREIGN KEY(last_modified_revision) REFERENCES file_revisions(id));
CREATE TABLE vector_clock (case_id TEXT,device TEXT,revision INTEGER,FOREIGN KEY(case_id) REFERENCES cases(id));
CREATE TABLE notes (case_id TEXT NOT NULL,field_name TEXT NOT NULL,level_key TEXT NOT NULL,record_occurrence INTEGER NOT NULL,item_occurrence INTEGER NOT NULL,subitem_occurrence INTEGER NOT NULL,content TEXT NOT NULL,operator_id TEXT NOT NULL,modified_time INTEGER NOT NULL,FOREIGN KEY(case_id) REFERENCES cases(id));
CREATE INDEX `notes-case-id` ON notes(case_id);
CREATE UNIQUE INDEX `cases-id` ON cases(id);
CREATE INDEX `cases-deleted-key-file-order` on cases(deleted, key, file_order);
CREATE INDEX `cases-last-modified-revision-key` on cases(last_modified_revision, key);
CREATE UNIQUE INDEX `vector-clock-case-id-device` ON vector_clock(case_id, device);
CREATE TABLE `binary-data`(`signature` TEXT PRIMARY KEY NOT NULL,`data` BLOB,`last_modified_revision` INTEGER,FOREIGN KEY(`last_modified_revision`) REFERENCES `file_revisions`(`id`));
CREATE INDEX `binary-data-last_modified_revision` ON `binary-data`(`last_modified_revision`);
CREATE TABLE `case-binary-data`(`id` INTEGER PRIMARY KEY NOT NULL,`case-id` TEXT,`binary-data-signature` TEXT,FOREIGN KEY(`case-id`) REFERENCES `cases`(`id`) ON DELETE CASCADE);
CREATE TABLE `binary-sync-history`(`id` INTEGER PRIMARY KEY NOT NULL,`binary-data-signature` TEXT,`sync-history-id` INTEGER,FOREIGN KEY(`binary-data-signature`) REFERENCES `binary-data`(`signature`),FOREIGN KEY(`sync-history-id`) REFERENCES `sync_history`(`id`));
CREATE INDEX `case-binary-data-case-id` ON `case-binary-data`(`case-id`);
CREATE INDEX `case-binary-data-binary-data-signature` ON `case-binary-data`(`binary-data-signature`);
CREATE UNIQUE INDEX `case-binary-data-case-id-binary-data-signature` ON `case-binary-data`(`case-id`,`binary-data-signature`);
CREATE INDEX `binary-sync-history-binary-data-signature` ON `binary-sync-history`(`binary-data-signature`);
CREATE INDEX `binary-sync-history-sync-history-id` ON `binary-sync-history`(`sync-history-id`);
CREATE TABLE `binary-sync-history-archive`(`id` INTEGER PRIMARY KEY NOT NULL,`binary-sync-history-id` INTEGER,`binary-data-signature` TEXT,`sync-history-id` INTEGER);
CREATE INDEX `binary-sync-history-archive-binary-data-signature` ON `binary-sync-history-archive`(`binary-data-signature`);
CREATE INDEX `binary-sync-history-archive-sync-history-id` ON `binary-sync-history-archive`(`sync-history-id`);
"""


_PARTIAL = ["partial_save_mode", "partial_save_field_name", "partial_save_level_key", "partial_save_record_occurrence", "partial_save_item_occurrence", "partial_save_subitem_occurrence"]


def _write_database(project, path: Path, form, deleted) -> list[str]:
    notes: list[str] = []
    dictionary, title, width, levels, written = _build(project, path, form, deleted, notes)
    _lost(levels, notes)
    text = "\ufeff" + _dictionary_lines(dictionary, title, width, levels)
    path.unlink(missing_ok=True)
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA page_size = 32768")
        db.executescript(_TABLES)
        db.execute("INSERT INTO meta VALUES (3, '7.4.0', ?, '', strftime('%s','now'))", [text])
        db.execute("INSERT INTO file_revisions (id, device_id) VALUES (1, 'epifiles')")
        into = {}

        def table(name, up, up_type, items, occurs, parent):
            cols = [f"`{name}-id` INTEGER PRIMARY KEY NOT NULL", f"`{up}` {up_type} NOT NULL", *(["`occ` INTEGER NOT NULL DEFAULT 1"] if occurs else [])]
            for i in items:
                cols += [f"`{i.name.lower()}{f'({n})' if len(i.values) > 1 else ''}` {'INTEGER' if i.numeric else 'TEXT'}" for n in range(1, len(i.values) + 1)]
            if len(cols) > 1990:
                raise FileError(f"{name} has too many questions for a CSPro database. The text format, .dat, can hold them.")
            db.execute(f"CREATE TABLE `{name}`({','.join(cols)}{f',FOREIGN KEY(`{up}`) REFERENCES `{parent}`(`{up}`) ON DELETE CASCADE' if parent else ''})")
            db.execute(f"CREATE {'' if parent else 'UNIQUE '}INDEX `{name}-{up}` ON `{name}`(`{up}`)")
            into[name] = f"INSERT INTO `{name}` VALUES ({','.join('?' * len(cols))})"

        for n, level in enumerate(levels, 1):
            table(f"level-{n}", "case-id" if n == 1 else f"level-{n - 1}-id", "TEXT" if n == 1 else "INTEGER", level.ids, n > 1, None if n == 1 else f"level-{n - 1}")
            for r in level.records:
                table(r.name.lower(), f"level-{n}-id", "INTEGER", r.items, r.maximum > 1, f"level-{n}")
        repeated = {id(r): _children(r) for level in levels for r in level.records if r.form is not level.form}
        last, used, details = Counter(), {}, getattr(project, "case_details", {})

        def answers(items, j):
            return [_stored(i, vs[j], ts[j]) for i in items for vs, ts in zip(i.values, i.texts)]

        for k, nodes in _nodes(levels):
            row = levels[0].rows[k]
            case = str(row.get("_id") or "")
            if not re.fullmatch(r"[0-9a-fA-F-]{36}", case) or case in used:
                case = str(uuid.uuid4())
            used[case] = row
            status = row.get("_status")
            was = details.get(case, {})
            partial = [was.get(x) for x in _PARTIAL]
            if status == "partial":
                partial[0] = partial[0] or "add"
            elif status != "deleted":
                partial = [None] * len(partial)
            db.execute(f"INSERT INTO cases (id, `key`, label, questionnaire, last_modified_revision, deleted, file_order, verified, {', '.join(_PARTIAL)}) VALUES (?, ?, ?, '', 1, ?, ?, ?{', ?' * len(_PARTIAL)})",
                       [case, "".join(i.texts[0][k] for i in levels[0].ids), was.get("label") or "", status == "deleted", k + 1, status == "verified" or status != "normal" and bool(was.get("verified")), *partial])
            db.execute("INSERT INTO vector_clock VALUES (?, 'epifiles', 1)", [case])
            above, occ = {0: case}, Counter()
            for n, j, _ in nodes:
                name = f"level-{n + 1}"
                last[name] += 1
                occ[n], occ[n + 1] = occ[n] + 1, 0
                above[n + 1] = last[name]
                db.execute(into[name], [last[name], above[n], *([occ[n]] if n else []), *answers(levels[n].ids, j)])
                own = levels[n].rows[j].get(levels[n].form.id_column)
                for r in levels[n].records:
                    rows = repeated[id(r)].pop(own, ()) if id(r) in repeated else (j,)
                    for o, x in enumerate(rows, 1):
                        a = answers(r.items, x)
                        if id(r) in repeated or any(v is not None and str(v).strip() for v in a):
                            last[r.name] += 1
                            db.execute(into[r.name.lower()], [last[r.name], last[name], *([o] if r.maximum > 1 else []), *a])
        if written:
            cases = {row.get(levels[0].form.id_column): case for case, row in used.items()}
            for w in written._rows:
                if w["_parent"] in cases:
                    db.execute("INSERT INTO notes VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", [cases[w["_parent"]], w["field_name"] or "", w.get("level_key") or "", *(int(w.get(k) or 0) for k, _ in _NOTE_PLACES[1:]), w["content"] or "", w["operator_id"] or "", w["modified_time"] or 0])
        db.commit()
    return notes


def _stored(i: _Item, v, text: str):
    if i.numeric:
        return v if v is None or isinstance(v, str) else float(text) if i.decimals and i.mark else round(v, i.decimals) if i.decimals else int(v)
    return text.replace(_NEWLINE, "\n")
