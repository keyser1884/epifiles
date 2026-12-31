"""Writes a project in other programs' formats. Each writer returns notes on whatever its format couldn't hold."""
from __future__ import annotations

import importlib
import hashlib
import inspect
import os
import re
import shutil
import tempfile
from collections import Counter
from copy import copy
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path

from .model import Choice, Field, FileError, Form, number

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


# Files with the same name that a writer replaces, keeps something from or takes away
_BESIDE = {"rec": (".chk",), "epiinfo7": (".prj",), "dbase": (".dbt", ".fpt", ".cpg"), "cspro": (".dat", ".dcf")}


def save(project, path, format: str | None = None, **more) -> list[str]:
    path = Path(path)
    if format is not None and format.lower() not in FORMATS:
        raise FileError(f"There's no format called {format}. The formats are {', '.join(FORMATS)}.")
    format = format.lower() if format else next((name for name, (_, endings) in FORMATS.items() if path.suffix.lower() in endings), None)
    if format is None:
        raise FileError(f"{path.name} doesn't have the ending of a format this library can write. The endings are {', '.join(e for _, endings in FORMATS.values() for e in endings)}.")
    if not path.parent.is_dir():
        raise FileError(f"There's no folder called {path.parent}.")
    if not project.forms and format != "json":
        raise FileError(f"{project.name} has no forms, so there's nothing to save.")
    module = importlib.import_module("." + FORMATS[format][0], __package__)
    writer = getattr(module, f"write_{format}", None) or module.write
    takes = inspect.signature(writer).parameters.keys()
    if "form" in more and "form" not in takes:
        project = _part(project, more.pop("form"))
    more = {k: v for k, v in more.items() if k in takes or v}
    if more.keys() - takes:
        raise FileError(f"Saving as {format} has no option called {', '.join(sorted(more.keys() - takes))}.")
    above, lost = parents(project.forms), []
    if format != "json":
        lost = [f.name for f in project.forms if f.parent is not None and above[f.name] is None]
        if lost:
            project = copy(project)
            project.forms = [copy(f) for f in project.forms]
            for f in project.forms:
                f.parent = None if f.name in lost else f.parent
    # It's all written somewhere else first, so that a save that fails leaves whatever was there before
    draft = Path(tempfile.mkdtemp(prefix=".epifiles-", dir=path.parent))
    try:
        beside = {path.with_suffix(e).name for e in _BESIDE.get(format, ())}
        for name in beside:
            if (path.parent / name).is_file():  # a writer only needs to know that these are there, apart from a .prj
                (shutil.copyfile if name.lower().endswith(".prj") else lambda _, to: to.touch())(path.parent / name, draft / name)
        notes = [*writer(project, draft / path.name, **more), *_general(project, format)]
        if lost:
            notes.append(f"These belong to a form that isn't in the project, or to each other in a circle, so they were saved as forms of their own: {', '.join(lost)}.")
        for name in list(beside):
            f = draft / name
            if f.exists() and not f.stat().st_size:  # the writer left it alone, so the real one stays as it is
                f.unlink()
                beside.discard(name)
        for f in draft.iterdir():
            if format != "json" and _is_source(project, path.parent / f.name):
                raise FileError(f"That would replace {f.name}, which {project.name} was read from. Choose another name.")
            if f.name != path.name and (path.parent / f.name).exists() and not path.exists():
                raise FileError(f"Saving {path.name} also writes {f.name}, and there's already a file called that. Choose another name.")
        for f in draft.iterdir():
            if f.stem != path.stem and (path.parent / f.name).exists():
                notes.append(f"{f.name} was there already, and was replaced along with {path.name}.")
            os.replace(f, path.parent / f.name)
            beside.discard(f.name)
        for name in beside:
            (path.parent / name).unlink(missing_ok=True)
    finally:
        shutil.rmtree(draft, ignore_errors=True)
    return list(dict.fromkeys(notes))


def _part(project, form: str | None):
    """A project with only one form, and the ones that belong to it."""
    if form is None:
        return project
    above, keep = parents(project.forms), [named(project, form, project.forms).name]
    for _ in project.forms:
        keep += [f.name for f in project.forms if above[f.name] in keep and f.name not in keep]
    out = copy(project)
    out.forms = [f for f in project.forms if f.name in keep]
    return out


# Files that are read together
_TOGETHER = {**dict.fromkeys((".prj", ".db", ".mdb", ".accdb"), {".prj", ".db", ".mdb", ".accdb"}), ".rec": {".rec", ".chk"}, ".dbf": {".dbf", ".dbt", ".fpt", ".cpg"}, **dict.fromkeys((".dat", ".dcf"), {".dat", ".dcf"})}


def _is_source(project, target: Path) -> bool:
    source = project.path
    if not project.format or not target.exists() or not source.exists():
        return False
    return target.samefile(source) or target.resolve().with_suffix("") == source.resolve().with_suffix("") and target.suffix.lower() in _TOGETHER.get(source.suffix.lower(), ())


_NO_LIMITS = {"csv", "stata", "spss", "sas", "r", "dbase", "godata", "dhis2", "edp7", "cspro"}


def _general(project, format: str) -> list[str]:
    """What has to be said whichever writer it was."""
    notes = []
    others = getattr(project, "other_tables", None)
    if others:
        notes.append(f"{len(others)} tables that don't belong to a form were left out: {', '.join(others[:5])}{'…' if len(others) > 5 else ''}.")
    if format != "epiinfo7" and getattr(project, "says_who_saved", False):
        notes.append("Who saved each record, and when, was left out.")
    if format not in ("json", "epiinfo7"):
        having = [f.name for f in project.forms if f.check_code]
        if having:
            notes.append(f"The check code was left out for: {', '.join(having)}.")
        if getattr(project, "programs", None):
            notes.append(f"Saved analysis programs were left out: {', '.join(project.programs)}.")
        if getattr(project, "links", None):
            notes.append(f"Links between records, such as who infected whom, were left out. There were {len(project.links)}.")
    if format in ("epiinfo7", "edp7", "godata", "dhis2", "cspro") and format != project.format.lower():
        having = [f"{f.name} in {t.name}" for t in project.forms for f in t.fields if f.has_answer and sum(x.missing for x in t.choices(f.name)) > (format == "cspro")]
        if having:
            notes.append(f"Codes for missing answers are ordinary answers now for {len(having)} questions, such as {having[0]}." + (" CSPro can only have one for each." if format == "cspro" else ""))
    if format in _NO_LIMITS and not (format == project.format.lower()):
        having = [f"{f.name} in {t.name}" for t in project.forms for f in t.fields if f.has_answer and (f.lower or f.upper)]
        if having:
            notes.append(f"The highest and lowest answers allowed were left out for {len(having)} questions, such as {having[0]}.")
    return notes + [f"When {f.name} was read: {p}" for f in project.forms for p in f.problems]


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


def columns(form: Form, notes: list[str], rows: list[dict] | None = None, pictures: bool = False, zones: bool = False, gaps: bool = False) -> list[Column]:
    """A form's columns. One with answers of more than one type is written as text, and pictures are left out, and so
    are time zones, unless asked for. gaps keeps codes for missing answers when a question has no others, which most programs
    would take for the only answers allowed."""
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
        choices = form.choices(f.name) if f.name not in keys else []
        if choices and not gaps and all(x.missing for x in choices) and f.type not in ("option", "codes", "legal values", "comment legal", "choices"):
            notes.append(f"{f.name} in {form.name} has codes for missing answers but no list of the others, so they're ordinary answers now: {', '.join(code_text(x.value) for x in choices[:5])}.")
            choices = []
        if choices and all(v is None for v in values) and kind not in ("date", "time", "datetime"):
            kind = "text" if any(isinstance(x.value, str) for x in choices) else "number"
        # A list can have its codes as text when the answers are numbers, or the other way round
        if choices and kind == "number" and any(isinstance(x.value, str) for x in choices):
            as_numbers = [number(x.value) if isinstance(x.value, str) else x.value for x in choices]
            if any(n is None or isinstance(x.value, str) and code_text(n) != x.value for n, x in zip(as_numbers, choices)):
                kind, values = "text", [None if v is None else code_text(v) for v in values]
            else:
                choices = [Choice(n, x.label, x.missing) for n, x in zip(as_numbers, choices)]
        if choices and kind == "text" and any(not isinstance(x.value, str) for x in choices):
            choices = [Choice(code_text(x.value), x.label, x.missing) for x in choices]
        out.append(Column(f.name, f, kind, values, choices))
    return out


def as_text(v) -> str:
    return "" if v is None else v.isoformat(" ") if isinstance(v, datetime) else v.isoformat() if isinstance(v, (date, time)) else str(v)


def one_table(project, path, form: str | None, deleted: bool) -> Form:
    """For formats that hold one table to a file."""
    tables = project.tables_to_save(deleted)
    if form is not None:
        return named(project, form, tables)
    if len(tables) != 1:
        raise FileError(f"{path.suffix} files hold one form, and {project.name} has {len(tables)}. Say which one to write: {', '.join(t.name for t in tables)}.")
    return tables[0]


def without_numbering(form: Form, project) -> Form:
    """Leaves out record numbers that only say what order the records were in."""
    if form.key_columns == ["_record"] and [r["_record"] for r in form._rows] == list(range(1, len(form._rows) + 1)) and not any(t.parent == form.name for t in project.forms):
        form.key_columns = []
    return form


def rename(cols: list[Column], most: int, notes: list[str], program: str, upper: bool = False, plain: bool = True, lower: bool = False, taken: set | None = None, reserved=(), form: str = "") -> list[str]:
    """Names a program accepts: short enough, made of letters, digits and underscores, and all different."""
    out, taken = [], set() if taken is None else taken
    for c in cols:
        limit = most - (len(str(len(cols))) if program == "Stata" and c.choices else 0)  # its list of labels is named after it, with a number
        wanted = name = c.name.upper() if upper else c.name.lower() if lower else c.name
        name = re.sub(r"\W", "_", name, flags=re.A if plain else 0)
        name = re.sub(r"^[_\d]+", "", name) or "q" + re.sub(r"\D", "", name)
        cut = (lambda s, n: s.encode()[:n].decode(errors="ignore")) if program == "SPSS" else (lambda s, n: s[:n])  # which counts bytes
        name = cut(name, limit)
        if program == "REDCap":  # three underscores mean something to it, and it takes out two
            name = re.sub("__+", "_", name).strip("_") or "q"
        n, base = 1, name
        while name.upper() in taken or name.upper() in reserved:
            n += 1
            name = cut(base, limit - len(str(n)) - 1) + f"_{n}"
        taken.add(name.upper())
        out.append(name)
        if name != wanted:
            notes.append(f"{c.name}{f' in {form}' if form else ''} is called {name}, because of {program}'s rules for names.")
    return out


def digits(v) -> str:
    """A number without an exponent, which older programs don't understand."""
    return str(v) if isinstance(v, int) else format(Decimal(repr(v)), "f")


def exact(cols: list[Column], form: Form, notes: list[str], program: str, most: int = 2**53) -> list[Column]:
    """Turns whole numbers that a program would round, such as long IDs, into text."""
    for c in cols:
        if c.kind == "number" and any(isinstance(v, int) and abs(v) > most for v in c.values):
            notes.append(f"{c.name} in {form.name} has whole numbers too long for {program} to keep exactly, so it was written as text.")
            c.kind, c.values = "text", [None if v is None else code_text(v) for v in c.values]
            c.choices = [Choice(code_text(x.value), x.label, x.missing) for x in c.choices]
    return cols


def same_keys(tables: list[Form], above: dict, notes: list[str], program: str, most: int = 2**53):
    """Makes the IDs of a form and the ones that forms belonging to it give for it text, if any has to be, so that they still match."""
    for t in tables:
        family = [(t, t.id_column)] + [(x, x.parent_column) for x in tables if above[x.name] == t.name]
        family = [(x, k) for x, k in family if k]
        if not t.id_column or len(family) < 2:
            continue
        ids = [r[k] for x, k in family for r in x._rows if r[k] is not None]
        if any(isinstance(v, str) for v in ids) and any(not isinstance(v, str) for v in ids) or any(isinstance(v, int) and abs(v) > most for v in ids):
            notes.append(f"{t.id_column} in {t.name} has IDs that {program} would round or that aren't all of one type, so they were written as text.")
            for x, k in family:
                x._rows = [{**r, k: None if r[k] is None else code_text(r[k])} for r in x._rows]


def iso_day(s) -> date | None:
    try:
        return date.fromisoformat(s) if re.fullmatch(r"\d{4}-\d\d-\d\d", s or "", re.A) else None
    except ValueError:
        return None


def limits(cols: list[Column], form: Form, notes: list[str], program: str, both: bool = False, dates: bool = False):
    """Says which questions have limits that a program can't be told about."""
    lost = [c.name for c in cols if (c.field.lower or c.field.upper) and (c.kind != "number" or any(x and number(x) is None for x in (c.field.lower, c.field.upper)) or both and not (c.field.lower and c.field.upper))
            and not (dates and c.kind == "date" and all(x is None or iso_day(x) for x in (c.field.lower or None, c.field.upper or None)))]
    if lost:
        notes.append(f"The highest and lowest answers allowed weren't kept for these in {form.name}, because of how {program} stores them: {', '.join(lost)}.")


_PLAIN = {"yes", "no", "true", "false", "", "0", "1"}


def finite(cols: list[Column], form: Form, notes: list[str], labels: bool = False) -> list[Column]:
    """Takes out the numbers that most programs have no way to write. labels says that what yes and no stand for is kept."""
    lost = [] if labels else [c.name for c in cols if c.kind == "yes/no" and any(str(x.label).lower() not in _PLAIN for x in c.choices)]
    if lost:
        notes.append(f"These in {form.name} are only yes or no now, without the wording they had for it: {', '.join(lost)}.")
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
    out, now, changed, taken, counts = [], {}, [], set(), {}
    for old, label in [*listed.items(), *((x, x) for x in extra)]:
        base = new = re.sub(rf"[^{allowed}]", "_", old, flags=re.A) or "_"
        while new.lower() in taken:
            n = counts[base] = counts.get(base, 1) + 1
            new = f"{base}_{n}"
        taken.add(new.lower())
        if new != old:
            changed.append(f"{old} is {new}")
        out.append((new, " ".join((label or old).split())))
        now[old] = new
    if changed:
        notes.append(f"Some codes for {c.name} in {form.name} were changed, because of {program}'s rules: {', '.join(changed[:5])}{'…' if len(changed) > 5 else ''}.")
    return out, now


def parents(tables: list[Form]) -> dict[str, str | None]:
    """The form each one belongs to. Epi Info 7 says so on the parent instead, with a button that opens the other form."""
    names = {t.name for t in tables}
    out = {t.name: t.parent if t.parent in names else None for t in tables}
    for name in out:  # forms that belong to each other in a circle have no first one, so one is chosen
        if any(out[x] == name for x in _line(out, name)):
            out[name] = None
    for t in tables:
        for f in t.fields:
            if f.type == "relate" and f.related_form in out and out[f.related_form] is None and f.related_form not in _line(out, t.name):
                out[f.related_form] = t.name
    return out


def _line(above: dict, name: str | None) -> list[str]:
    """A form, the one it belongs to, the one that belongs to, and so on."""
    out = []
    while name is not None and name not in out:
        out.append(name)
        name = above.get(name)
    return out


def named(project, form: str, tables: list[Form]) -> Form:
    found = next((t for t in tables if t.name == form), None) or next((t for t in tables if t.name.lower() == form.lower()), None)
    if found is None:
        raise FileError(f"{project.name} has no form called {form}. It has {', '.join(t.name for t in tables)}.")
    return found


def only_order(form: Form, column: str | None) -> bool:
    """Whether a column of IDs is only the order the records were in, which their order still says."""
    if column is None:
        return False
    up = form.parent_column
    return all(isinstance(r[column], int) or up and column != up and str(r[column]).startswith(f"{r[up]}/") for r in form._rows) and column.startswith("_")


def mark_of(row: dict) -> str:
    """Something to make an ID from, so that two files with the same name don't give different records the same one."""
    return hashlib.sha256(repr(sorted(row.items(), key=lambda kv: kv[0])).encode("utf-8", "replace")).hexdigest()


def one_family(project, path, form: str | None, tables: list[Form], notes: list[str]) -> list[Form]:
    """For formats that hold one form and the ones that belong to it, in an order that puts each after its parent."""
    above = parents(tables)
    tops = [t for t in tables if above[t.name] is None]
    if form is not None:
        tops = [named(project, form, tables)]
    if len(tops) != 1:
        raise FileError(f"{path.name} can only hold one form and the ones that belong to it, and {project.name} has {len(tops)}. Say which one to write: {', '.join(t.name for t in tops)}.")
    for t in tables:
        t.parent = above[t.name]
    out, lost, seen = [], [], set()

    def add(t, linked):
        seen.add(t.name)
        (out if linked else lost).append(t)
        for x in tables:
            if x.parent == t.name and x.name not in seen:
                add(x, linked and x.parent_column is not None)

    add(tops[0], True)
    if lost:
        notes.append(f"Nothing says which record of {tops[0].name} each record in these belongs to, so they were left out: {', '.join(t.name for t in lost)}.")
    for t in out:
        ids = [r.get(t.id_column) for r in t._rows] if any(x.parent == t.name for x in out) else []
        twice = [i for i, n in Counter(ids).items() if n > 1]
        if twice:
            notes.append(f"More than one record of {t.name} has the ID {twice[0]}, so the records that belong to it were put with the first.")
    return out
