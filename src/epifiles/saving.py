"""Writes a project in other programs' formats. Each writer returns notes on whatever its format couldn't hold."""
from __future__ import annotations

import importlib
import re
from dataclasses import dataclass
from datetime import date, datetime, time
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
    "godata": ("godata", ()),  # its files end in .json, so it has to be asked for
    "dhis2": ("dhis2", ()),
}


def save(project, path, format: str | None = None, **more) -> list[str]:
    path = Path(path)
    format = format or next((name for name, (_, endings) in FORMATS.items() if path.suffix.lower() in endings), None)
    if format not in FORMATS:
        raise FileError(f"{path.name} doesn't have the ending of a format this library can write. The formats are {', '.join(FORMATS)}.")
    module = importlib.import_module("." + FORMATS[format][0], __package__)
    writer = getattr(module, f"write_{format}", None) or module.write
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


def columns(form: Form, notes: list[str], rows: list[dict] | None = None) -> list[Column]:
    """A form's columns. One with answers of more than one type is written as text, and pictures are left out."""
    rows = form.records(True) if rows is None else rows
    keys = [k for k in form.key_columns if any(r[k] is not None for r in rows) and not (k == "_status" and all(r[k] == "normal" for r in rows))]
    fields = [Field(k, "", "text", 1) for k in keys] + [f for f in form.fields if f.has_answer]
    out = []
    for f in fields:
        values = [r[f.name] for r in rows]
        found = {_shape(v) for v in values if v is not None}
        if "bytes" in found or f.type == "image" and not found:
            notes.append(f"{f.name} in {form.name} holds pictures or files, which were left out.")
            continue
        if any(isinstance(v, (datetime, time)) and v.tzinfo for v in values):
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


def rename(cols: list[Column], most: int, notes: list[str], program: str, upper: bool = False, plain: bool = True, taken: set | None = None, reserved=()) -> list[str]:
    """Names a program accepts: short enough, made of letters, digits and underscores, and all different."""
    out, taken = [], set() if taken is None else taken
    for c in cols:
        limit = most - (len(str(len(cols))) if program == "Stata" and c.choices else 0)  # its list of labels is named after it, with a number
        name = re.sub(r"\W", "_", c.name, flags=re.A if plain else 0)
        name = re.sub(r"^[_\d]+", "", name) or "q" + re.sub(r"\D", "", name)
        name = (name.upper() if upper else name)[:limit]
        n, base = 1, name
        while name.upper() in taken or name.upper() in reserved:
            n += 1
            name = base[: limit - len(str(n)) - 1] + f"_{n}"
        taken.add(name.upper())
        out.append(name)
        if name != (c.name.upper() if upper else c.name):
            notes.append(f"{c.name} is called {name}, because of {program}'s rules for names.")
    return out
