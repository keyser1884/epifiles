"""Epi Info 7 projects: their forms, fields, check code and records.

Epi Info keeps a form in several tables. One has a row per record with its ID and status. Each page of the form has a
table for its answers, named after the form and the page's number, and so does each grid. The meta tables describe them.
"""
from __future__ import annotations

import csv
import sqlite3
import xml.etree.ElementTree as ET
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .access import AccessFile, FileError

TYPES = {1: "text", 2: "label", 3: "uppercase", 4: "multiline", 5: "number", 6: "phone", 7: "date", 8: "time", 9: "datetime", 10: "checkbox", 11: "yes/no", 12: "option", 13: "button", 14: "image",
         15: "mirror", 16: "grid", 17: "legal values", 18: "codes", 19: "comment legal", 20: "relate", 21: "group", 25: "guid", 27: "list"}
_SYSTEM = {22, 23, 24, 26, 28}  # the record's status and IDs, which every form has
_NO_ANSWER = {"label", "button", "mirror", "grid", "relate", "group"}
_DATE_FORMATS = ("%m/%d/%Y %I:%M:%S %p", "%m/%d/%Y %H:%M:%S", "%m/%d/%Y")


class _SQLiteFile:
    """An SQLite database with the same methods as AccessFile."""

    def __init__(self, path):
        self.path = Path(path)
        with closing(self._connect()) as c:
            self.tables = [n for (n,) in c.execute("select name from sqlite_master where type = 'table' and name not like 'sqlite_%'")]
        self._lower = {n.lower(): n for n in self.tables}

    def _connect(self):
        c = sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)
        c.row_factory = sqlite3.Row
        return c

    def __contains__(self, name):
        return name.lower() in self._lower

    def rows(self, table):
        if table not in self:
            raise KeyError(f"{self.path.name} has no table called {table}.")
        with closing(self._connect()) as c:
            return [dict(r) for r in c.execute('select * from "{}"'.format(self._lower[table.lower()].replace('"', '""')))]


@dataclass
class Field:
    """One item on a form. page is the page's position, from 1."""

    name: str
    prompt: str
    type: str
    page: int | None = None
    required: bool = False
    read_only: bool = False
    repeat_last: bool = False
    lower: str | None = None
    upper: str | None = None
    pattern: str | None = None
    max_length: int | None = None
    choices_table: str | None = None
    choices_column: str | None = None
    members: list[str] = field(default_factory=list)
    related_form: str | None = None
    position: tuple | None = None  # left, top, width and height, as fractions of the page
    details: dict = field(default_factory=dict, repr=False)  # everything Epi Info stores about it

    @property
    def has_answer(self) -> bool:
        return self.type not in _NO_ANSWER


class Form:
    """A form, which Epi Info also calls a view."""

    def __init__(self, project, view, pages, fields):
        self._project, self._id = project, view["ViewId"]
        self.name: str = view["Name"]
        self.is_related = bool(view["IsRelatedView"])
        self.check_code: str = view.get("CheckCode") or ""
        self.pages: list[str] = [p["Name"] for p in pages]
        self._page_ids = [p["PageId"] for p in pages]
        self.fields: list[Field] = fields
        self.problems: list[str] = []

    def __repr__(self):
        return f"Form({self.name!r}, {len(self.pages)} pages, {len(self.fields)} fields)"

    def __getitem__(self, name: str) -> Field:
        for f in self.fields:
            if f.name.lower() == name.lower():
                return f
        raise KeyError(f"{self.name} has no field called {name}.")

    @property
    def has_records(self) -> bool:
        """Epi Info doesn't make a form's tables until data entry starts."""
        return self.name in self._project._db

    def records(self, deleted: bool = False) -> list[dict]:
        """One dictionary per record, with every page's answers joined.

        Records marked as deleted, with a RecStatus of 0, are left out unless deleted is True. In a related form, FKEY
        is the GlobalRecordId of the record it belongs to. Anything odd is noted in problems.
        """
        self.problems = []
        if not self.has_records:
            return []
        db, out = self._project._db, {}
        everyone = set()
        for row in db.rows(self.name):
            row = {k.lower(): v for k, v in row.items()}
            key = _key(row.get("globalrecordid"))
            if key in everyone:
                self.problems.append(f"More than one record has the ID {key}. Only the first was read.")
                continue
            everyone.add(key)
            status = row.get("recstatus")
            if status == 0 and not deleted:
                continue
            out[key] = {"GlobalRecordId": key, "FKEY": _key(row.get("fkey")), "UniqueKey": row.get("uniquekey"), "RecStatus": status}
        for number, page in enumerate(self._page_ids, 1):
            fields = [f for f in self.fields if f.page == number and f.has_answer]
            table = f"{self.name}{page}"
            answers = {}
            if table in db:
                for row in db.rows(table):
                    row = {k.lower(): v for k, v in row.items()}
                    key = _key(row.get("globalrecordid"))
                    if key not in everyone:
                        self.problems.append(f"{table} has answers for a record that doesn't exist: {key}.")
                    elif key in answers:
                        self.problems.append(f"{table} has more than one set of answers for {key}. Only the first was read.")
                    else:
                        answers[key] = row
                missing = len(out.keys() - answers.keys())
                if missing and fields:
                    self.problems.append(f"{missing} records have nothing stored for page {number}.")
                if answers:
                    row = next(iter(answers.values()))
                    self.problems += [f"{table} has no column for {f.name}." for f in fields if f.name.lower() not in row]
            elif fields and out:
                self.problems.append(f"The table for page {number}, {table}, is missing.")
            for key, record in out.items():
                row = answers.get(key, {})
                for f in fields:
                    record[f.name] = _answer(f.type, row.get(f.name.lower()))
        return list(out.values())

    def grid(self, name: str) -> list[dict]:
        """The rows of a grid. FKEY is the GlobalRecordId of the record each one belongs to."""
        f = self[name]
        if f.type != "grid":
            raise ValueError(f"{f.name} isn't a grid.")
        columns = [(c["Name"], TYPES.get(c["FieldTypeId"], "text")) for c in self._project._grid_columns(f.details["FieldId"])]
        table = f"{self.name}{self._page_ids[f.page - 1]}{f.name}"
        if table not in self._project._db:
            return []
        out = []
        for row in self._project._db.rows(table):
            row = {k.lower(): v for k, v in row.items()}
            if row.get("recstatus") != 0:
                out.append({"FKEY": _key(row.get("fkey")), **{n: _answer(t, row.get(n.lower())) for n, t in columns}})
        return out

    def choices(self, name: str) -> list[str]:
        """What a drop-down list offers, in the order stored."""
        f = self[name]
        if not f.choices_table or f.choices_table not in self._project._db:
            return []
        rows = self._project._db.rows(f.choices_table)
        column = next((c for c in (rows[0] if rows else ()) if c.lower() == (f.choices_column or "").lower()), None)
        return [str(r[column]) for r in rows if r[column] is not None] if column else []

    def to_frame(self, deleted: bool = False):
        """The records as a pandas table."""
        import pandas as pd

        return pd.DataFrame(self.records(deleted), columns=self._columns())

    def _columns(self) -> list[str]:
        return ["GlobalRecordId", "FKEY", "UniqueKey", "RecStatus", *(f.name for n in range(1, len(self.pages) + 1) for f in self.fields if f.page == n and f.has_answer)]

    def to_csv(self, path, deleted: bool = False) -> int:
        """Writes the records to a file that Excel opens correctly, and returns how many there were. Pictures are left out."""
        images = {f.name for f in self.fields if f.type == "image"}
        return _write(path, [c for c in self._columns() if c not in images], self.records(deleted))


class Project:
    """An Epi Info 7 project. Open its .prj file, or the database itself."""

    def __init__(self, path, password: str | None = None):
        self.path = Path(path)
        if not self.path.exists():
            raise FileNotFoundError(f"There's no file at {self.path}.")
        database = _database_for(self.path) if self.path.suffix.lower() == ".prj" else self.path
        with open(database, "rb") as f:
            start = f.read(16)
        self._db = _SQLiteFile(database) if start == b"SQLite format 3\0" else AccessFile(database, password)
        self.database = database
        self.name = self.path.stem
        for needed in ("metaViews", "metaPages", "metaFields"):
            if needed not in self._db:
                raise FileError(f"{database.name} is a database, but it isn't an Epi Info 7 project.")
        try:
            self._load()
        except (KeyError, TypeError, AttributeError):
            raise FileError(f"{database.name} is damaged, or its forms are stored in a way this library doesn't know.") from None

    def _load(self):
        views = sorted(self._db.rows("metaViews"), key=lambda v: v["ViewId"])
        pages = sorted(self._db.rows("metaPages"), key=lambda p: (p["Position"], p["PageId"]))
        fields = self._db.rows("metaFields")
        names = {v["ViewId"]: v["Name"] for v in views}
        self.forms: list[Form] = []
        for v in views:
            mine = [p for p in pages if p["ViewId"] == v["ViewId"]]
            number = {p["PageId"]: i for i, p in enumerate(mine, 1)}
            made = [_field(f, number, names) for f in fields if f["ViewId"] == v["ViewId"] and f["FieldTypeId"] not in _SYSTEM]
            made.sort(key=lambda f: (f.page or 0, f.details.get("TabIndex") or 0, f.details["FieldId"]))
            self.forms.append(Form(self, v, mine, made))

    def __repr__(self):
        return f"Project({self.name!r}, forms={[f.name for f in self.forms]})"

    def __getitem__(self, name: str) -> Form:
        for f in self.forms:
            if f.name.lower() == name.lower():
                return f
        raise KeyError(f"{self.name} has no form called {name}.")

    @property
    def tables(self) -> list[str]:
        """Every table in the database, including any that don't belong to a form."""
        return list(self._db.tables)

    def table(self, name: str) -> list[dict]:
        """A table exactly as it's stored."""
        return self._db.rows(name)

    @property
    def programs(self) -> dict[str, str]:
        """Saved Classic Analysis programs."""
        return {p["Name"]: p["Content"] or "" for p in self._db.rows("metaPrograms")} if "metaPrograms" in self._db else {}

    def _grid_columns(self, field_id):
        rows = [c for c in self._db.rows("metaGridColumns") if c["FieldId"] == field_id and c["FieldTypeId"] not in _SYSTEM]
        return sorted(rows, key=lambda c: c.get("Position") or 0)

    def export(self, folder, deleted: bool = False) -> dict[str, int]:
        """Writes a CSV file for each form and grid that has a table, and returns how many rows each one has."""
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        out = {}
        for form in self.forms:
            if not form.has_records:
                continue
            out[form.name] = form.to_csv(folder / f"{form.name}.csv", deleted)
            for f in form.fields:
                if f.type == "grid":
                    rows, name = form.grid(f.name), f"{form.name}_{f.name}"
                    out[name] = _write(folder / f"{name}.csv", list(rows[0]) if rows else ["FKEY", *(c["Name"] for c in self._grid_columns(f.details["FieldId"]))], rows)
        return out


def _write(path, columns, rows) -> int:
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(columns)
        for r in rows:
            w.writerow(["" if r[c] is None else r[c] for c in columns])
    return len(rows)


def _key(v) -> str | None:
    return None if v in (None, "") else str(v).strip("{}").lower()


def _database_for(prj: Path) -> Path:
    try:
        root = ET.parse(prj).getroot()
    except ET.ParseError:
        raise FileError(f"{prj.name} isn't an Epi Info 7 project file.") from None
    driver = root.find("CollectedData/Database")
    if driver is None:
        raise FileError(f"{prj.name} isn't an Epi Info 7 project file.")
    kind = driver.get("dataDriver", "")
    for word in ("SqlServer", "MySQL", "PostgreSQL", "MongoDB"):
        if word in kind:
            raise FileError(f"{prj.name} keeps its data on a {word} server, which isn't supported.")
    # The project file holds the location in encrypted form, but it's the file with the same name in the same folder
    found = [p for p in prj.parent.iterdir() if p.stem.lower() == prj.stem.lower() and p.suffix.lower() in (".mdb", ".accdb", ".db", ".sqlite")]
    if len(found) != 1:
        raise FileError(f"{'No' if not found else 'More than one'} database called {prj.stem} is next to {prj.name}. Open the .mdb or .db file itself instead.")
    return found[0]


def _field(f, page_number, form_names) -> Field:
    box = tuple(f.get(f"Control{k}Percentage") for k in ("LeftPosition", "TopPosition", "Width", "Height"))
    kind = TYPES.get(f["FieldTypeId"], f"unknown ({f['FieldTypeId']})")
    listed = (f.get("List") or "").split("||")[0]
    text = lambda k: f.get(k) or None  # noqa: E731
    return Field(name=f["Name"], prompt=f.get("PromptText") or "", type=kind, page=page_number.get(f.get("PageId")), required=bool(f.get("IsRequired")), read_only=bool(f.get("IsReadOnly")),
                 repeat_last=bool(f.get("ShouldRepeatLast")), lower=text("Lower"), upper=text("Upper"), pattern=text("Pattern"), max_length=f.get("MaxLength"), choices_table=text("SourceTableName"),
                 choices_column=text("TextColumnName"), members=[x for x in listed.split(",") if x], related_form=form_names.get(f.get("RelatedViewId")), position=box if None not in box else None, details=f)


def _answer(kind: str, v):
    """The stored value as the plainest Python type for the kind of field. A date it can't make sense of is left as it is."""
    if v is None or v == "":
        return None
    if kind in ("checkbox", "yes/no"):
        return bool(v) if v in (0, 1, True, False) else v
    if kind in ("date", "time", "datetime"):
        if isinstance(v, str):
            v = _parse(v)
        if isinstance(v, datetime):
            return v.date() if kind == "date" else v.time() if kind == "time" else v
    return v


def _parse(s: str) -> datetime | str:
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        pass
    for f in _DATE_FORMATS:
        try:
            return datetime.strptime(s, f)
        except ValueError:
            pass
    return s
