"""Stata, SPSS and SAS files, by way of pyreadstat: pip install epifiles[stats]."""
from __future__ import annotations

import math
import re
from datetime import date, datetime, time
from pathlib import Path

from .access import _shortest
from .model import Choice, Field, FileError, Project
from .saving import as_text, columns, exact, finite, one_table, rename, without_numbering
from .tables import headings, make_form

_READERS = {".dta": ("read_dta", "Stata"), ".sav": ("read_sav", "SPSS"), ".zsav": ("read_sav", "SPSS"), ".por": ("read_por", "SPSS"), ".sas7bdat": ("read_sas7bdat", "SAS"), ".xpt": ("read_xport", "SAS")}


def _library():
    try:
        import pyreadstat
    except ImportError:
        raise FileError("Stata, SPSS and SAS files need another library. Install it with: pip install \"epifiles[stats]\"") from None
    return pyreadstat


def read(path, encoding: str | None = None) -> Project:
    path = Path(path)
    lib = _library()
    reader, program = _READERS[path.suffix.lower()]
    more = {"user_missing": True} if path.suffix.lower() in (".dta", ".sav", ".zsav", ".sas7bdat") else {}
    try:
        data, meta = getattr(lib, reader)(str(path), output_format="dict", **({"encoding": encoding} if encoding else {}), **more)
    except (lib.ReadstatError, lib.PyreadstatError, ValueError, UnicodeDecodeError, OverflowError) as e:
        raise FileError(f"{path.name} couldn't be read as a {program} file: {e}") from None
    fields, made = [], []
    names = headings(meta.column_names)
    for name, own, said in zip(names, meta.column_names, meta.column_labels):
        values = [_plain(v) for v in data[own]]
        if meta.readstat_variable_types.get(own) == "float":  # Stata's shorter decimals, which would make 6.2 into 6.199999809
            values = [_plain(_shortest(v)) if isinstance(v, float) else v for v in values]
        if (meta.original_variable_types.get(own) or "").startswith("%tcHH"):  # Stata's only way to show a time of day
            values = [v.time() if isinstance(v, datetime) else v for v in values]
        kinds = {type(v) for v in values if v is not None}
        labels = meta.variable_value_labels.get(own, {})
        gaps = meta.missing_ranges.get(own, [])
        gone = set(meta.missing_user_values.get(own, []))
        missing = lambda v: v in gone or any(_within(v, g) for g in gaps)  # noqa: B023, E731
        choices = [Choice(_plain(v), str(label), missing(v)) for v, label in labels.items()]
        listed = {c.value for c in choices}
        within = {v for v in values if v is not None and not isinstance(v, str) and missing(v)}  # a range doesn't list its codes, so the ones that were used are
        for v in [*(g["lo"] for g in gaps if g["lo"] == g["hi"]), *sorted(gone), *sorted(within)]:
            if _plain(v) not in listed:
                listed.add(_plain(v))
                choices.append(Choice(_plain(v), str(_plain(v)), True))
        shape = meta.original_variable_types.get(own) or ""
        kind = "text"
        if kinds and kinds <= {int, float} or kinds and kinds - {str} and kinds <= {int, float, str} and gone:
            kind = "number"
        elif len(kinds) == 1:
            kind = {date: "date", datetime: "datetime", time: "time", bool: "yes/no"}.get(next(iter(kinds)), "text")
        elif not kinds and meta.readstat_variable_types.get(own) != "string":
            kind = "time" if shape.startswith(("%tcHH", "TIME")) else "datetime" if shape.startswith(("%tc", "DATETIME")) else "date" if shape.startswith(("%td", "DATE", "ADATE", "EDATE", "SDATE", "YYMMDD", "MMDDYY", "DDMMYY")) else "number"
        details = {"format": shape}
        if choices:
            details["choices"] = choices
        fields.append(Field(name, said or "", "option" if kind in ("number", "text") and not all(c.missing for c in choices) else kind, page=1, details=details))
        made.append(values)
    form = make_form(path.stem, fields, [list(r) for r in zip(*made)])
    form.title = meta.file_label or ""
    project = Project(path, [form])
    project.format, project.title = program, form.title
    return project


def _within(v, gap: dict) -> bool:
    """Whether an answer is in a range of codes for no answer. Dates have them too, but text only has single codes."""
    lo, hi = gap["lo"], gap["hi"]
    numbers = all(isinstance(x, (int, float)) for x in (v, lo, hi))
    return lo == v or not isinstance(v, str) and (numbers or type(v) is type(lo) is type(hi)) and lo <= v <= hi


def _plain(v):
    if v is None or isinstance(v, float) and math.isnan(v) or isinstance(v, str) and not v.strip():
        return None
    if isinstance(v, float) and v.is_integer() and abs(v) < 2**53:
        return int(v)
    return v


def _coded(c, notes, program):
    """The column with its codes as numbers if every one of them is a number, since that's the only kind Stata can label."""
    whole = lambda s: isinstance(s, str) and re.fullmatch(r"0|-?[1-9]\d{0,15}", s, re.A) and abs(int(s)) <= 2**53  # noqa: E731
    if c.choices and c.kind == "text":
        if not all(x.missing for x in c.choices) and all(whole(x.value) for x in c.choices) and all(v is None or whole(v) for v in c.values):
            c.kind, c.values = "number", [None if v is None else int(v) for v in c.values]
            c.choices = [Choice(int(x.value), x.label, x.missing) for x in c.choices]
        elif program == "Stata":
            notes.append(f"{program} can only say what codes mean if they are numbers, so what {c.name}'s mean was left out.")
            c.choices = []
    if program == "Stata" and c.kind == "number" and any(isinstance(x.value, float) for x in c.choices):
        notes.append(f"Stata can only say what whole numbers mean, so what {c.name}'s other codes mean was left out.")
        c.choices = [x for x in c.choices if isinstance(x.value, int)]
    if c.kind == "yes/no":
        c.kind, c.values, c.choices = "number", [None if v is None else int(v) for v in c.values], [Choice(n, next((x.label for x in c.choices if x.value in (bool(n), str(bool(n)).lower())), usual)) for n, usual in ((0, "No"), (1, "Yes"))]
    return c


# Words that can't be the name of a question
_RESERVED = {"Stata": {"BYTE", "DOUBLE", "FLOAT", "IF", "IN", "INT", "LONG", "STRL", "USING", "WITH", *(f"STR{n}" for n in range(1, 2046))}, "SPSS": {"ALL", "AND", "BY", "EQ", "GE", "GT", "LE", "LT", "NE", "NOT", "OR", "TO", "WITH"}, "SAS": set()}
_MOST = 32_767  # bytes in one answer


def _cut(s: str, most: int) -> str:
    return s.encode("utf-8", "replace")[:most].decode("utf-8", "ignore")


def _shorten(cols, table, notes, program):
    for c in cols:
        long = sum(isinstance(v, str) and len(v.encode("utf-8", "replace")) > _MOST for v in c.values)
        if long:
            notes.append(f"{long} answers to {c.name} in {table.name} are longer than {program}'s limit of 32,767 bytes, and were cut short.")
            c.values = [_cut(v, _MOST) if isinstance(v, str) else v for v in c.values]


def _finish(write, *given, **more):
    """Runs one of pyreadstat's writers, whose errors are its own kind."""
    try:
        write(*given, **more)
    except (_library().ReadstatError, _library().PyreadstatError, OverflowError, UnicodeError) as e:
        raise FileError(f"The program's format can't hold this project: {e}") from None


def _write(project, path, form, deleted, program, limit):
    _library()
    import pandas as pd

    notes = []
    table = without_numbering(one_table(project, path, form, deleted), project)
    cols = [_coded(c, notes, program) for c in exact(finite(columns(table, notes, gaps=True), table, notes, labels=program != "SAS"), table, notes, program)]
    if not cols:
        raise FileError(f"{table.name} has no columns to write.")
    for c in cols:
        if c.choices and c.kind in ("date", "time", "datetime"):
            notes.append(f"{c.name} is a {c.kind}, and what some of its answers mean, such as {as_text(c.choices[0].value)}, was left out.")
            c.choices = []
    names = rename(cols, limit, notes, program, plain=program != "SPSS", reserved=_RESERVED[program])
    if program != "Stata":
        _shorten(cols, table, notes, program)
    data = {}
    for name, c in zip(names, cols):
        if c.kind != "text" and not any(v is not None for v in c.values):
            data[name] = pd.Series([None] * len(c.values), dtype="float64")
        elif c.kind == "number" and not any(isinstance(v, str) for v in c.values):
            whole = all(v is None or isinstance(v, int) for v in c.values)
            data[name] = pd.Series([None if v is None else v for v in c.values], dtype="Int64" if whole else "float64")
        elif c.kind == "text":
            data[name] = pd.Series(["" if v is None else v for v in c.values], dtype=object)
        else:
            data[name] = pd.Series(c.values, dtype=object)
    labels = [c.field.prompt or None for c in cols]
    return notes, table, cols, names, pd.DataFrame(data), labels


def _labels(cols, names):
    return {n: {x.value: x.label for x in c.choices if x.value is not None} for n, c in zip(names, cols) if c.choices}


def write_stata(project, path, form=None, deleted=False):
    notes, table, cols, names, frame, labels = _write(project, path, form, deleted, "Stata", 32)
    for i, said in enumerate(labels):
        if said and len(said) > 80:
            notes.append(f"{cols[i].name}'s question is longer than Stata's limit of 80 characters, and was cut short.")
            labels[i] = said[:80]
    formats = {n: {"date": "%td", "datetime": "%tc", "time": "%tcHH:MM:SS"}[c.kind] for n, c in zip(names, cols) if c.kind in ("date", "datetime", "time")}
    for c in cols:
        far = [x for x in c.choices if isinstance(x.value, int) and not -(2**31) < x.value < 2**31 - 27]
        if far:
            notes.append(f"Stata can't say what codes as big as {far[0].value} mean, so what {c.name}'s mean was left out.")
            c.choices = [x for x in c.choices if x not in far]
    if any(x.missing for c in cols for x in c.choices):
        notes.append("Some codes stand for a missing answer. They're ordinary answers in Stata.")
    _finish(_library().write_dta, frame, str(path), file_label=(table.title or "")[:80], column_labels=labels, variable_value_labels=_labels(cols, names), variable_format=formats)
    return notes


def _as_range(codes: list, others: list) -> list | None:
    """More than three codes for no answer, as SPSS can keep them: a range, or a range and one more code. None if an ordinary answer is in the way."""
    if not all(isinstance(v, (int, float)) for v in codes):
        return None
    codes = sorted(codes)
    real = [v for v in others if isinstance(v, (int, float)) and v not in codes]
    for some, one in ((codes, []), (codes[1:], codes[:1]), (codes[:-1], codes[-1:])):
        if not any(some[0] <= v <= some[-1] for v in real):
            return [{"lo": some[0], "hi": some[-1]}, *one]
    return None


def write_spss(project, path, form=None, deleted=False):
    notes, table, cols, names, frame, labels = _write(project, path, form, deleted, "SPSS", 64)
    gaps = {n: [x.value for x in c.choices if x.missing] for n, c in zip(names, cols)}
    for c, n in zip(cols, names):
        if len(gaps[n]) > 3:
            gaps[n] = _as_range(gaps[n], [*c.values, *(x.value for x in c.choices)]) or gaps[n]
    for n, g in list(gaps.items()):
        if len(g) > 3:
            notes.append(f"{n} has more than three codes for missing answers, and SPSS only allows three.")
            gaps[n] = g[:3]
    for n, g in list(gaps.items()):
        if any(isinstance(x, str) and len(x.encode()) > 8 for x in g):
            notes.append(f"{n} has codes for missing answers that are longer than the 8 characters SPSS allows, so they're ordinary answers.")
            gaps[n] = []
    for c in cols:
        if any(isinstance(x.value, str) and len(x.value.encode()) > 120 for x in c.choices):
            notes.append(f"{c.name} has codes too long for SPSS to say what they mean, so that was left out.")
            c.choices = []
    cut = [c.name for c, x in zip(cols, labels) if len((x or "").encode()) > 255 or any(len((y.label or "").encode()) > 120 for y in c.choices)]
    if cut:
        notes.append(f"SPSS allows 255 bytes for a question and 120 for what an answer means. These were cut short: {', '.join(cut)}.")
        for c in cols:
            c.choices = [Choice(y.value, _cut(y.label or "", 120), y.missing) for y in c.choices]
    formats = {n: {"date": "DATE11", "datetime": "DATETIME20", "time": "TIME8"}[c.kind] for n, c in zip(names, cols) if c.kind in ("date", "datetime", "time") and frame[n].isna().all()}
    _finish(_library().write_sav, frame, str(path), file_label=(table.title or "")[:64], column_labels=[_cut(x or "", 255) or None for x in labels], variable_value_labels=_labels(cols, names), missing_ranges={n: g for n, g in gaps.items() if g}, variable_format=formats,
                         compress=Path(path).suffix.lower() == ".zsav")
    return notes


def write_sas(project, path, form=None, deleted=False):
    notes, table, cols, names, frame, labels = _write(project, path, form, deleted, "SAS", 32)
    blank = 0
    if all(c.kind == "text" for c in cols):
        for row in zip(*(reversed(c.values) for c in cols)):
            if any((v or "").strip(" ") for v in row):
                break
            blank += 1
    if blank:
        notes.append(f"The last {f'{blank} records are' if blank > 1 else 'record is'} blank, and SAS transport files have no way to show that, so {'they' if blank > 1 else 'it'} will be missing.")
    if any(c.choices for c in cols):
        notes.append("SAS transport files hold the questions but not what the codes mean.")
    long = any(isinstance(v, str) and len(v.encode("utf-8", "replace")) > 200 for c in cols for v in c.values) or any(x and len(x) > 40 for x in labels)
    version = 8 if long or any(len(n) > 8 for n in [*names, table.name]) else 5
    if version == 8:
        notes.append("The names or answers are too long for the original SAS transport format, so this is version 8. In SAS, open it with the %XPT2LOC macro.")
    formats = {n: {"date": "DATE9.", "datetime": "DATETIME20.", "time": "TIME8."}[c.kind] for n, c in zip(names, cols) if c.kind in ("date", "datetime", "time")}
    _finish(_library().write_xport, frame, str(path), file_label=(table.title or "")[:40], column_labels=[_cut(x or "", 255) or None for x in labels], table_name=rename([type("Name", (), {"name": table.name, "choices": []})()], 32, [], "SAS")[0], file_format_version=version, variable_format=formats)
    return notes
