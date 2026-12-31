"""Records that hold lists of other records, as JSON from web systems does, laid out as forms that belong to each other."""
from __future__ import annotations

import json
import re
from datetime import date, datetime, time
from pathlib import Path

from .model import Field, FileError, Form, number
from .saving import as_text

_STAMP = re.compile(r"\d{4}-\d\d-\d\d(?:[T ]\d\d:\d\d(?::\d\d(?:\.\d+)?)?(?:Z|[+-]\d\d:?\d\d)?)?", re.A)


def load(path) -> object:
    path = Path(path)
    try:
        return json.loads(path.read_bytes().decode("utf-8-sig"))
    except (ValueError, RecursionError):
        raise FileError(f"{path.name} isn't JSON, or it's damaged.") from None


def moment(s: str):
    """The date and time in ISO 8601 text, or None."""
    if not isinstance(s, str) or not _STAMP.fullmatch(s.strip()):
        return None
    s = re.sub(r"\.(\d+)", lambda m: "." + m[1][:6].ljust(6, "0"), s.strip().replace("Z", "+00:00"))
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return None


def _as(kind: str, v):
    """v as an answer of this kind, or None if it isn't one."""
    if kind == "number":
        return v if isinstance(v, (int, float)) and not isinstance(v, bool) else number(v) if isinstance(v, str) else None
    if kind in ("yes/no", "checkbox"):
        return v if isinstance(v, bool) else {"true": True, "false": False, "1": True, "0": False}.get(str(v).lower())
    if kind == "date":
        t = moment(v)
        return None if t is None else t.date()
    if kind == "datetime":
        return moment(v)
    if kind == "time":
        try:
            return time.fromisoformat(v) if isinstance(v, str) and re.fullmatch(r"\d\d:\d\d(:\d\d)?", v, re.A) else None
        except ValueError:
            return None
    return v if isinstance(v, str) else json.dumps(v) if isinstance(v, (dict, list, bool)) else str(v)


def _kind(values: list, guess: bool) -> str:
    said = [v for v in values if v is not None and v != ""]
    if not said:
        return "text"
    if all(isinstance(v, bool) for v in said):
        return "yes/no"
    if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in said):
        return "number"
    if not all(isinstance(v, str) for v in said):
        return "text"
    times = [moment(v) for v in said]
    if all(times):
        return "date" if all(len(v) == 10 or t.time() == time(0) for v, t in zip(said, times)) else "datetime"
    if guess and {v for v in said} <= {"true", "false"}:
        return "yes/no"
    # Numbers with leading zeros are codes, so they stay as text
    return "number" if guess and all(re.fullmatch(r"-?(0|[1-9]\d{0,14})(\.\d+)?", v, re.A) for v in said) and all(str(json.loads(v)) == v for v in said) else "text"  # 1.10 is a code too


class Sheet:
    """A form being put together, whose questions turn up as its records are read."""

    def __init__(self, name: str, title: str = "", parent: Sheet | None = None, pages: list[str] | None = None, path: str = ""):
        self.name, self.title, self.parent, self.pages, self.path = name, title, parent, pages or [title], path
        self.fields: dict[str, Field] = {}
        self.rows: list[dict] = []
        self.notes: list[str] = []

    def add(self, parent: dict | None = None) -> dict:
        row = {"_record": len(self.rows) + 1, **({"_parent": parent["_record"]} if self.parent else {})}
        self.rows.append(row)
        return row

    def ask(self, name: str, prompt: str = "", kind: str = "", choices=(), page: int = 1, **details) -> Field:
        """The question with this name, which is added if it's new. A question without a kind is given one that fits
        its answers, and one whose kind is ? as well, even if its numbers were written as text."""
        if name not in self.fields:
            if choices:
                details["choices"] = list(choices)
            self.fields[name] = Field(name, prompt or words(name), kind, page, details=details)
        return self.fields[name]

    def form(self) -> Form:
        notes = list(self.notes)
        for f in self.fields.values():
            if not f.has_answer:
                continue
            values = [r.get(f.name) for r in self.rows]
            f.type = _kind(values, f.type == "?") if f.type in ("", "?") else f.type
            if f.type == "date" and any(t and t.time() != time(0) for t in map(moment, values)):
                f.type = "datetime"  # a time in a question that should only have a day is still somebody's answer
            odd = []
            for r, v in zip(self.rows, values):
                if v is None or v == "":
                    r[f.name] = None
                    continue
                made = _as(f.type, v)
                if made is None:
                    odd.append(r["_record"])
                    made = _as("text", v)
                r[f.name] = made
            if odd:
                notes.append(f"{f.name} has {len(odd)} answers that aren't of its type, {f.type}, left as text. The first is in record {odd[0]}.")
        up = self.parent
        form = Form(self.name, list(self.fields.values()), self.pages, parent=up.name if up else None, records=self.rows, key_columns=["_record", "_parent"] if up else ["_record"], id_column="_record", parent_column="_parent" if up else None)
        form.title, form.notes = self.title, notes
        return form


def words(name: str) -> str:
    """dateOfOnset as Date of onset."""
    s = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name.replace("_", " ").replace(".", " ")).strip()
    return s[:1].upper() + s[1:].lower() if s and not s.isupper() else s


def spread(sheets: dict, sheet: Sheet, row: dict, record: dict, prefix: str = "", skip=(), kinds=None, whole=()):
    """Puts a record's answers in a row. One inside another is named with a dot, and a list becomes a form of its own.

    kinds gives the type and choices of answers that are known, by name. Anything in whole is kept as JSON.
    """
    for k, v in record.items():
        name = f"{prefix}{k}"
        if name in skip or v is None:
            continue
        kind, choices = (kinds or {}).get(name, ("", ()))
        if name in whole:
            sheet.ask(name, "", "text", whole=True)
            row[name] = json.dumps(v, ensure_ascii=False)
        elif isinstance(v, dict):
            spread(sheets, sheet, row, v, name + ".", skip, kinds, whole)
        elif isinstance(v, list):
            if not v:
                continue
            below = f"{sheet.name}_{name}"
            if below not in sheets:
                sheets[below] = Sheet(below, words(name), sheet, path=name)
            for item in v:
                inner = {x.partition("[].")[2]: y for x, y in (kinds or {}).items() if x.startswith(name + "[].")}
                spread(sheets, sheets[below], sheets[below].add(row), item if isinstance(item, dict) else {"value": item}, "", (), inner, whole)
        else:
            sheet.ask(name, "", kind, choices)
            row[name] = v


def below(tables: list[Form]) -> dict[str, list]:
    """For each form, the forms that belong to it, and which of their records belong to each of its records."""
    out: dict[str, list] = {}
    for t in tables:
        if t.parent is not None:
            rows: dict = {}
            for r in t._rows:
                rows.setdefault(r[t.parent_column], []).append(r)
            out.setdefault(t.parent, []).append((t, rows))
    return out


def _put(out: dict, name: str, v):
    """Puts something where its name, with dots in it, says."""
    at, *path = name.split(".")
    for p in path:
        out = out.setdefault(at, {}) if isinstance(out, dict) else {}
        at = p
    if isinstance(out, dict):
        out[at] = v


def gather(kids: dict[str, list], form: Form, row: dict, write, skip=()) -> dict:
    """The opposite of spread: a record from a row, with the records of the forms that belong to it. write turns an answer into JSON."""
    out = {}
    for f in form.fields:
        v = row.get(f.name)
        if v is None or not f.has_answer or f.name in skip:
            continue
        if f.details.get("whole") and isinstance(v, str):
            try:
                out[f.name] = json.loads(v)
                continue
            except ValueError:
                pass
        _put(out, f.name, write(f, v))
    for t, by in kids.get(form.name, ()):
        if t.name.startswith(form.name + "_") and t.name not in skip:
            rows = [gather(kids, t, r, write, skip) for r in by.get(row["_record"], ())]
            if rows:
                _put(out, t.name[len(form.name) + 1 :], [r["value"] for r in rows] if all(r.keys() == {"value"} for r in rows) else rows)
    return out


def as_json(v):
    """An answer as JSON can hold it."""
    if isinstance(v, (bytes, bytearray)):
        return None
    if isinstance(v, datetime):
        return v.isoformat(timespec="milliseconds").replace("+00:00", "Z")
    return as_text(v) if isinstance(v, (date, time)) else v


def save_json(path: Path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1, allow_nan=False), encoding="utf-8", errors="replace", newline="\n")


def read_other(path: Path, data) -> list[Form]:
    """JSON from anywhere else: a list of records, or an object with lists of them."""
    lists = {path.stem: data} if isinstance(data, list) else {k: v for k, v in data.items() if isinstance(v, list)} if isinstance(data, dict) else {}
    lists = {k: v for k, v in lists.items() if v and all(isinstance(r, dict) for r in v)}
    sheets: dict[str, Sheet] = {}
    for name, records in lists.items():
        sheet = sheets[name] = Sheet(name)
        for r in records:
            spread(sheets, sheet, sheet.add(), r)
    if not sheets:
        raise FileError(f"{path.name} doesn't hold a list of records, or it's a kind of JSON this library doesn't know.")
    return [s.form() for s in sheets.values()]

