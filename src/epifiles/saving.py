"""Writes a project in other programs' formats. Each writer returns notes on whatever its format couldn't hold."""
from __future__ import annotations

import importlib
import inspect
import re
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path

from .model import Choice, Field, FileError, Form

# What people can ask for: the module that writes it, and the endings that mean it
FORMATS = {
    "json": ("native", (".json",)),
    "csv": ("tables", (".csv",)),
    "xlsx": ("tables", (".xlsx",)),
    "stata": ("stats", (".dta",)),
    "spss": ("stats", (".sav", ".zsav")),
    "sas": ("stats", (".xpt",)),
    "r": ("rdata", (".rds",)),
    "dbase": ("dbase", (".dbf",)),
    "cspro": ("cspro", (".csdb", ".dat", ".dcf")),
    "rec": ("rec", (".rec",)),
    "epidata": ("epidata", (".epx", ".epz")),
    "epiinfo7": ("epiinfo7_write", (".prj", ".db")),
    "edp7": ("epiinfo7_write", (".edp7",)),
    "odk": ("odk", (".zip",)),
    "redcap": ("redcap", ()),  # its files end in .csv, so it has to be asked for
    "godata": ("godata", ()),  # and these two end in .json
    "dhis2": ("dhis2", ()),
}


def save(project, path, format: str | None = None, **more) -> list[str]:
    path = Path(path)
    format = format or next((name for name, (_, endings) in FORMATS.items() if path.suffix.lower() in endings), None)
    if format not in FORMATS:
        raise FileError(f"{path.name} doesn't have the ending of a format this library can write. The formats are {', '.join(FORMATS)}.")
    if not project.forms and format != "json":
        raise FileError(f"{project.name} has no forms, so there's nothing to save.")
    module = importlib.import_module("." + FORMATS[format][0], __package__)
    writer = getattr(module, f"write_{format}", None) or module.write
    unknown = more.keys() - inspect.signature(writer).parameters.keys()
    if unknown:
        raise FileError(f"Saving as {format} has no option called {', '.join(sorted(unknown))}." + (" It holds every form." if "form" in unknown else ""))
    return list(dict.fromkeys(writer(project, path, **more)))


@dataclass
class Column:
    """One question's answers, ready for a format where a whole column has one type."""

    name: str
    field: Field
    kind: str  # text, number, date, time, datetime or yes/no
    values: list
    choices: list[Choice]


_SHAPES = {"number": (int, float), "date": date, "time": time, "datetime": datetime, "yes/no": bool, "text": str}


def _shape(v) -> str:
    if isinstance(v, bool):
        return "yes/no"
    return next((k for k, t in _SHAPES.items() if k not in ("date", "yes/no") and isinstance(v, t)), "date" if isinstance(v, date) else "bytes" if isinstance(v, bytes) else "text")


_USUAL = {"number": "number", "date": "date", "time": "time", "datetime": "datetime", "yes/no": "yes/no", "checkbox": "yes/no"}


def columns(form: Form, notes: list[str], rows: list[dict] | None = None, pictures: bool = False, zones: bool = False) -> list[Column]:
    """A form's columns. One with answers of more than one type is written as text, and pictures are left out, and so
    are time zones, unless asked for."""
    rows = form.records(True) if rows is None else rows
    keys = [k for k in form.key_columns if any(r[k] is not None for r in rows) and not (k == "_status" and all(r[k] == "normal" for r in rows))]
    fields = [Field(k, "", "text", 1) for k in keys] + [f for f in form.fields if f.has_answer]
    out = []
    for f in fields:
        values = [r[f.name] for r in rows]
        found = {_shape(v) for v in values if v is not None}
        if pictures and (found == {"bytes"} or f.type == "image" and not found):
            out.append(Column(f.name, f, "bytes", values, []))
            continue
        if "bytes" in found or f.type == "image" and not found:
            notes.append(f"{f.name} in {form.name} holds pictures or files, which were left out.")
            continue
        if not zones and any(isinstance(v, (datetime, time)) and v.tzinfo for v in values):
            notes.append(f"{f.name} in {form.name} has time zones, which were left out. The times are as they were on the clock.")
            values = [v.replace(tzinfo=None) if isinstance(v, (datetime, time)) else v for v in values]
        if len(found) > 1:
            notes.append(f"{f.name} in {form.name} has answers of more than one type, so it was written as text.")
            values = [None if v is None else as_text(v) for v in values]
        kind = found.pop() if len(found) == 1 else "text" if found else _USUAL.get(f.type, "text")
        out.append(Column(f.name, f, kind, values, form.choices(f.name) if f.name not in keys else []))
    return out


def as_text(v) -> str:
    return "" if v is None else v.isoformat(" ") if isinstance(v, datetime) else v.isoformat() if isinstance(v, (date, time)) else str(v)


def one_table(project, path, form: str | None, deleted: bool) -> Form:
    """For formats that hold one table to a file."""
    tables = project.tables_to_save(deleted)
    if form is not None:
        found = [t for t in tables if t.name.lower() == form.lower()]
        if not found:
            raise FileError(f"{project.name} has no form called {form}.")
        return found[0]
    if len(tables) != 1:
        raise FileError(f"{path.suffix} files hold one form, and {project.name} has {len(tables)}. Say which one to write: {', '.join(t.name for t in tables)}.")
    return tables[0]


def without_numbering(form: Form, project) -> Form:
    """Leaves out record numbers that only say what order the records were in."""
    if form.key_columns == ["_record"] and not any(t.parent == form.name for t in project.forms):
        form.key_columns = []
    return form


def rename(cols: list[Column], most: int, notes: list[str], program: str, upper: bool = False, plain: bool = True, lower: bool = False, taken: set | None = None, reserved=(), form: str = "") -> list[str]:
    """Names a program accepts: short enough, made of letters, digits and underscores, and all different."""
    out, taken = [], set() if taken is None else taken
    for c in cols:
        limit = most - (len(str(len(cols))) if program == "Stata" and c.choices else 0)  # its list of labels is named after it, with a number
        wanted = name = c.name.upper() if upper else c.name.lower() if lower else c.name
        name = re.sub(r"\W", "_", name, flags=re.A if plain else 0)
        name = (re.sub(r"^[_\d]+", "", name) or "q" + re.sub(r"\D", "", name))[:limit]
        if program == "REDCap":  # three underscores mean something to it, and it takes out two
            name = re.sub("__+", "_", name).strip("_") or "q"
        n, base = 1, name
        while name.upper() in taken or name.upper() in reserved:
            n += 1
            name = base[: limit - len(str(n)) - 1] + f"_{n}"
        taken.add(name.upper())
        out.append(name)
        if name != wanted:
            notes.append(f"{c.name}{f' in {form}' if form else ''} is called {name}, because of {program}'s rules for names.")
    return out


def digits(v) -> str:
    """A number without an exponent, which older programs don't understand."""
    return str(v) if isinstance(v, int) else format(Decimal(repr(v)), "f")


def finite(cols: list[Column], form: Form, notes: list[str]) -> list[Column]:
    """Takes out the numbers that most programs have no way to write."""
    for c in cols:
        if c.kind == "number" and any(isinstance(v, float) and v - v != 0 for v in c.values):
            notes.append(f"{c.name} in {form.name} has numbers that are infinite or undefined, which were left out.")
            c.values = [None if isinstance(v, float) and v - v != 0 else v for v in c.values]
    return cols


def code_text(v) -> str:
    """A code for an answer as text, so that 1 and 1.0 are the same."""
    return str(v).lower() if isinstance(v, bool) else str(int(v)) if isinstance(v, float) and v.is_integer() else as_text(v)


def coded(c: Column, form: Form, allowed: str, program: str, notes: list[str], many: bool = False) -> tuple[list[tuple[str, str]], dict[str, str]]:
    """A question's codes and labels as a program accepts them, and which of its own codes each became. Answers that weren't in the
    list are added to it, because these programs refuse any that aren't. With many, an answer is several codes with spaces between."""
    listed = {code_text(x.value): x.label for x in c.choices}
    given = [code_text(v) for v in c.values if v is not None]
    extra = [v for v in dict.fromkeys(x for v in given for x in (v.split() if many else [v])) if v not in listed]
    if extra:
        notes.append(f"{c.name} in {form.name} has answers that weren't in its list, so they were added to it: {', '.join(extra[:5])}{'…' if len(extra) > 5 else ''}.")
    out, now, changed = [], {}, []
    for old, label in [*listed.items(), *((x, x) for x in extra)]:
        base = new = re.sub(rf"[^{allowed}]", "_", old, flags=re.A) or "_"
        n = 1
        while new.lower() in {x.lower() for x, _ in out}:
            n += 1
            new = f"{base}_{n}"
        if new != old:
            changed.append(f"{old} is {new}")
        out.append((new, " ".join((label or old).split())))
        now[old] = new
    if changed:
        notes.append(f"Some codes for {c.name} in {form.name} were changed, because of {program}'s rules: {', '.join(changed[:5])}{'…' if len(changed) > 5 else ''}.")
    return out, now


def parents(tables: list[Form]) -> dict[str, str | None]:
    """The form each one belongs to. Epi Info 7 says so on the parent instead, with a button that opens the other form."""
    out = {t.name: t.parent for t in tables}
    for t in tables:
        for f in t.fields:
            if f.type == "relate" and f.related_form in out and out[f.related_form] is None and f.related_form != t.name:
                out[f.related_form] = t.name
    return out


def one_family(project, path, form: str | None, tables: list[Form]) -> list[Form]:
    """For formats that hold one form and the ones that belong to it, in an order that puts each after its parent."""
    above = parents(tables)
    tops = [t for t in tables if above[t.name] is None]
    if form is not None:
        tops = [t for t in tables if t.name.lower() == form.lower()]
        if not tops:
            raise FileError(f"{project.name} has no form called {form}.")
    if len(tops) != 1:
        raise FileError(f"{path.name} can only hold one form and the ones that belong to it, and {project.name} has {len(tops)}. Say which one to write: {', '.join(t.name for t in tops)}.")
    out = []

    def add(t):
        out.append(t)
        for x in tables:
            if above[x.name] == t.name and x not in out:
                add(x)

    add(tops[0])
    return out
