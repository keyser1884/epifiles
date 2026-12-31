"""Epi Info 7 projects: their forms, fields, check code and records.

Epi Info keeps a form in several tables. One has a row per record with its ID and status. Each page of the form has a
table for its answers, named after the form and the page's number, and so does each grid. The meta tables describe them.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from .access import AccessFile
from .model import Background, NoSuchName, Choice, Field, FileError, Form as BaseForm, Project as BaseProject, WrongKind, plain_tables, read_xml

TYPES = {1: "text", 2: "label", 3: "uppercase", 4: "multiline", 5: "number", 6: "phone", 7: "date", 8: "time", 9: "datetime", 10: "checkbox", 11: "yes/no", 12: "option", 13: "button", 14: "image",
         15: "mirror", 16: "grid", 17: "legal values", 18: "codes", 19: "comment legal", 20: "relate", 21: "group", 25: "guid", 27: "list"}
_SYSTEM = {22, 23, 24, 26, 28}  # the record's status and IDs, which every form has
_DATE_FORMATS = ("%m/%d/%Y %I:%M:%S %p", "%m/%d/%Y %H:%M:%S", "%m/%d/%Y")


class _SQLiteFile:
    """An SQLite database with the same methods as AccessFile."""

    def __init__(self, path):
        self.path = Path(path)
        with closing(self._connect()) as c:
            self.tables = [n for n in plain_tables(c, self.path.name) if not n.lower().startswith("sqlite_")]
        self._lower = {n.lower(): n for n in self.tables}

    def _connect(self):
        c = sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)
        c.row_factory = sqlite3.Row
        return c

    def __contains__(self, name):
        return name.lower() in self._lower

    def rows(self, table):
        if table not in self:
            raise NoSuchName(f"{self.path.name} has no table called {table}.")
        with closing(self._connect()) as c:
            return [dict(r) for r in c.execute('select * from "{}"'.format(self._lower[table.lower()].replace('"', '""')))]


SAVED = ("FirstSaveLogonName", "FirstSaveTime", "LastSaveLogonName", "LastSaveTime")


class Form(BaseForm):
    """A form, which Epi Info also calls a view."""

    key_columns = ["GlobalRecordId", "FKEY", "UniqueKey", "RecStatus"]
    id_column, parent_column = "GlobalRecordId", "FKEY"

    def __init__(self, project, view, pages, fields):
        super().__init__(view["Name"], fields, [p["Name"] for p in pages], view.get("CheckCode") or "")
        self._project = project
        self._related = bool(view["IsRelatedView"])
        self._page_ids = [p["PageId"] for p in pages]

    @property
    def is_related(self) -> bool:
        return self._related

    @property
    def has_records(self) -> bool:
        """Epi Info doesn't make a form's tables until data entry starts."""
        return self.name in self._project._db

    def _read(self, deleted: bool) -> list[dict]:
        """Joins every page's answers. In a related form, FKEY is the GlobalRecordId of the record it belongs to."""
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
        if all(isinstance(r["UniqueKey"], int) for r in out.values()):  # the order they were entered in
            out = dict(sorted(out.items(), key=lambda x: x[1]["UniqueKey"]))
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
                    record[f.name] = answer(f.type, row.get(f.name.lower()))
        return list(out.values())

    def grid(self, name: str) -> list[dict]:
        """The rows of a grid. FKEY is the GlobalRecordId of the record each one belongs to."""
        f = self[name]
        if f.type != "grid":
            raise WrongKind(f"{f.name} isn't a grid.")
        columns = [(c["Name"], TYPES.get(c["FieldTypeId"], "text")) for c in self._project._grid_columns(f.details["FieldId"])]
        table = f"{self.name}{self._page_ids[f.page - 1]}{f.name}"
        if table not in self._project._db:
            return []
        out = []
        for row in self._project._db.rows(table):
            row = {k.lower(): v for k, v in row.items()}
            if row.get("recstatus") != 0:
                out.append({"FKEY": _key(row.get("fkey")), **{n: answer(t, row.get(n.lower())) for n, t in columns}})
        return out

    def _grid_kinds(self, name: str) -> list[tuple[str, str]]:
        return [(c["Name"], TYPES.get(c["FieldTypeId"], "text")) for c in self._project._grid_columns(self[name].details["FieldId"])]

    def _grid_columns(self, name: str) -> list[str]:
        return [c["Name"] for c in self._project._grid_columns(self[name].details["FieldId"])]

    def _grid_fields(self, name: str) -> list[Field]:
        out = []
        for c in self._project._grid_columns(self[name].details["FieldId"]):
            f = _field({**c, "PromptText": c.get("Text") if c.get("Text") != c["Name"] else ""}, {}, {})
            f.page, listed = 1, self._list(f)
            f.details = {**{k: c[k] for k in ("Width", "Sort") if c.get(k)}, **({"choices": listed} if listed else {})}
            out.append(f)
        return out

    def choices(self, name: str) -> list[Choice]:
        f = self[name]
        if f.type == "option":  # the answer is the position of the one that was picked
            return [Choice(n, s) for n, s in enumerate(f.members)]
        return self._list(f)

    def _list(self, f: Field) -> list[Choice]:
        if not f.choices_table or f.choices_table not in self._project._db:
            return []
        rows = self._project._db.rows(f.choices_table)
        column = next((c for c in (rows[0] if rows else ()) if c.lower() == (f.choices_column or "").lower()), None)
        values = [str(r[column]) for r in rows if r[column] is not None] if column else []
        if f.type == "comment legal":  # the list has f-Female, and only the f is stored
            return [Choice(v.partition("-")[0], v.partition("-")[2].strip() or v) for v in values]
        return [Choice(v, v) for v in values]


class Project(BaseProject):
    """An Epi Info 7 project. Open its .prj file, or the database itself."""

    format = "Epi Info 7"

    def __init__(self, path, password: str | None = None, db=None):
        super().__init__(path)
        database = _database_for(self.path) if self.path.suffix.lower() == ".prj" else self.path
        self._db = db or open_database(database, password)
        self.database = database
        for needed in ("metaViews", "metaPages", "metaFields"):
            if needed not in self._db:
                raise FileError(f"{database.name} is a database, but it isn't an Epi Info project. epifiles.AccessFile can read the tables of any Access database.")
        try:
            self._load()
        except (KeyError, TypeError, AttributeError):
            raise FileError(f"{database.name} is damaged, or its forms are stored in a way this library doesn't know.") from None

    def _load(self):
        views = sorted(self._db.rows("metaViews"), key=lambda v: v["ViewId"])
        pages = sorted(self._db.rows("metaPages"), key=lambda p: (p["Position"], p["PageId"]))
        fields = self._db.rows("metaFields")
        names = {v["ViewId"]: v["Name"] for v in views}
        behind = self._backgrounds()
        for v in views:
            mine = [p for p in pages if p["ViewId"] == v["ViewId"]]
            number = {p["PageId"]: i for i, p in enumerate(mine, 1)}
            made = [_field(f, number, names) for f in fields if f["ViewId"] == v["ViewId"] and f["FieldTypeId"] not in _SYSTEM]
            made.sort(key=lambda f: (f.page or 0, f.details.get("TabIndex") or 0, f.details["FieldId"]))
            form = Form(self, v, mine, made)
            size = [v.get("Width"), v.get("Height")]
            if all(isinstance(n, int) and 0 < n < 20000 for n in size):
                form.page_size = tuple(reversed(size)) if str(v.get("Orientation") or "").lower() == "landscape" else tuple(size)
            looks = [behind.get(p.get("BackgroundId")) for p in mine]
            form.backgrounds = looks if any(looks) else []
            self.forms.append(form)

    def _backgrounds(self) -> dict:
        if "metaBackgrounds" not in self._db or "metaImages" not in self._db:
            return {}
        pictures = {p["ImageId"]: p.get("Image") for p in self._db.rows("metaImages")}
        out = {}
        for b in self._db.rows("metaBackgrounds"):
            picture, colour = pictures.get(b.get("ImageId")), b.get("Color") or 0
            layout = str(b.get("ImageLayout") or "").lower()
            made = Background(picture if isinstance(picture, bytes) and picture else None, layout if layout in ("tile", "stretch", "center") else "", f"#{colour & 0xFFFFFF:06x}" if isinstance(colour, int) and colour else None)
            if made.picture or made.colour:
                out[b["BackgroundId"]] = made
        return out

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

    @property
    def links(self) -> list[dict]:
        """Records that data entry linked to each other, such as who infected whom, by GlobalRecordId."""
        names = {v["ViewId"]: v["Name"] for v in self._db.rows("metaViews")}
        return [{"from_form": names.get(k["FromViewId"]), "from": _key(k["FromRecordGuid"]), "to_form": names.get(k["ToViewId"]), "to": _key(k["ToRecordGuid"])} for k in self._db.rows("metaLinks")] if "metaLinks" in self._db else []

    @property
    def other_tables(self) -> list[str]:
        """Tables that don't belong to a form, such as ones imported for analysis. Those whose names start with code are lists of answers."""
        used = {f.choices_table.lower() for form in self.forms for f in form.fields if f.choices_table}
        used |= {str(c.get("SourceTableName") or "").lower() for c in (self._db.rows("metaGridColumns") if "metaGridColumns" in self._db else [])}
        for form in self.forms:
            used |= {form.name.lower(), *(f"{form.name}{p}".lower() for p in form._page_ids), *(f"{form.name}{form._page_ids[f.page - 1]}{f.name}".lower() for f in form.fields if f.type == "grid" and f.page)}
        return [t for t in self.tables if t.lower() not in used and not t.lower().startswith(("code", "meta", "msys", "sqlite_", "~", "usys"))]

    @property
    def says_who_saved(self) -> bool:
        return any(v not in (None, "") for form in self.forms if form.has_records for r in self._db.rows(form.name) for k, v in r.items() if k.lower() in {s.lower() for s in SAVED})

    def _grid_columns(self, field_id):
        rows = [c for c in self._db.rows("metaGridColumns") if c["FieldId"] == field_id and c["FieldTypeId"] not in _SYSTEM]
        return sorted(rows, key=lambda c: c.get("Position") or 0)


def open_database(path, password: str | None = None):
    with open(path, "rb") as f:
        start = f.read(16)
    return _SQLiteFile(path) if start == b"SQLite format 3\0" else AccessFile(path, password)


def _key(v) -> str | None:
    return None if v in (None, "") else str(v).strip("{}").lower()


def _database_for(prj: Path) -> Path:
    root = read_xml(prj, prj.read_bytes(), None, "an Epi Info 7 project file")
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


def answer(kind: str, v):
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
