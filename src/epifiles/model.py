"""What every format is turned into: a project has forms, and a form has fields and records."""
from __future__ import annotations

import csv
import functools
import io
import re
import threading
import xml.etree.ElementTree as ET
import xml.parsers.expat as expat
from copy import copy
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

NO_ANSWER = {"label", "button", "mirror", "grid", "relate", "group"}


class FileError(ValueError):
    """The file can't be read: it's damaged, or it isn't a kind this library supports."""


class PasswordError(FileError):
    """The file has a password, and it wasn't given or is wrong."""


class _Misuse(Exception):
    """A mistake in how the library was called, rather than in a file."""


class NoSuchName(_Misuse, KeyError):
    pass


class WrongKind(_Misuse, ValueError):
    pass


def guarded(read):
    """Damaged files can go wrong anywhere, so whatever does is reported in the same way."""
    @functools.wraps(read)
    def safely(self, *given, **more):
        try:
            return read(self, *given, **more)
        except (FileError, OSError, _Misuse):
            raise
        except Exception as e:
            whose = getattr(self, "name", None) or getattr(getattr(self, "path", None), "name", "The file")
            raise FileError(f"{whose} couldn't be read. The file is damaged, or it holds something this library doesn't know.") from e

    return safely


MOST_PAGES = 10_000


def check_size(path, size: int, packed: int):
    """Refuses a small file that would unzip into something enormous."""
    if size > 1 << 30 or size > max(32 << 20, 400 * packed):
        raise FileError(f"{path.name} is too big to unzip safely.")


def plain_tables(db, name: str) -> list[str]:
    """The tables in an SQLite database. Views and calculated columns can be made to run forever, and no survey program uses them."""
    out = []
    for kind, table, sql in db.execute("select type, name, sql from sqlite_master where type in ('table', 'view')").fetchall():
        if kind == "view" or (sql or "").upper().lstrip().startswith("CREATE VIRTUAL"):
            continue
        if any(c[6] in (2, 3) for c in db.execute('pragma table_xinfo("{}")'.format(table.replace('"', '""')))):
            raise FileError(f"{name} has calculated columns in {table}, which this library doesn't read.")
        out.append(table)
    return out


@dataclass
class Choice:
    """One of the answers a question allows. missing marks codes that stand for no answer, such as 9 for unknown."""

    value: object
    label: str
    missing: bool = False


@dataclass(frozen=True)
class Background:
    """What's behind a page. layout is how the picture is placed: tile, stretch, center, or nothing for the top left corner."""

    picture: bytes | None = field(default=None, repr=False)
    layout: str = ""
    colour: str | None = None  # such as #ffffea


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
    details: dict = field(default_factory=dict, repr=False)  # everything the file says about it

    @property
    def has_answer(self) -> bool:
        return self.type not in NO_ANSWER


class Form:
    """A form, and the records collected with it."""

    key_columns = ["_record", "_status"]  # _status is normal, verified or deleted
    id_column: str | None = "_record"  # the one that tells records apart, if one does
    parent_column: str | None = None  # the one with the ID of the record in the parent form
    reads_grids = True
    title = ""
    page_size: tuple[int, int] | None = None  # width and height in pixels, at 96 to the inch
    backgrounds: list[Background | None] = []  # one for each page, if any page has one

    def __init__(self, name: str, fields: list[Field], pages: list[str] | None = None, check_code: str = "", parent: str | None = None, records: list[dict] | None = None,
                 key_columns: list[str] | None = None, id_column: str | None = None, parent_column: str | None = None):
        """records makes a form that isn't from a file. Without key_columns, its records are numbered from 1."""
        self.name, self.fields, self.check_code, self.parent = name, fields, check_code, parent
        self.pages: list[str] = pages or [""]
        self.problems: list[str] = []
        self.notes: list[str] = []
        self._rows, self._grid_forms = None, {}
        if records is not None:
            self.reads_grids = False
            self.key_columns, self.id_column, self.parent_column = (key_columns, id_column, parent_column) if key_columns is not None else (["_record"], "_record", None)
            for f in fields:
                f.page = f.page or 1
            if max((f.page for f in fields), default=1) > MOST_PAGES:
                raise FileError(f"{name} has a question on page {max(f.page for f in fields)}, which can't be right.")
            self.pages += [""] * (max((f.page for f in fields), default=1) - len(self.pages))
            twice = [f.name for f in fields if f.has_answer and f.name in self.key_columns]
            if twice:
                raise ValueError(f"{name} already has a column called {twice[0]}, so a question can't have that name.")
            known = {*self.key_columns, *(f.name for f in fields if f.has_answer)}
            for r in records:
                if r.keys() - known:
                    raise ValueError(f"{name} has no question called {', '.join(sorted(r.keys() - known))}.")
            self._rows = [{**{c: None for c in self._columns()}, **({} if key_columns is not None else {"_record": n}), **r} for n, r in enumerate(records, 1)]

    def __init_subclass__(cls):
        """Each format has its own way of reading these."""
        for name in ("choices", "grid", "_grid_kinds"):
            if name in vars(cls):
                setattr(cls, name, guarded(vars(cls)[name]))

    def __repr__(self):
        return f"Form({self.name!r}, {len(self.pages)} pages, {len(self.fields)} fields)"

    def __getitem__(self, name: str) -> Field:
        for f in self.fields:
            if f.name.lower() == name.lower():
                return f
        raise NoSuchName(f"{self.name} has no field called {name}.")

    @property
    def is_related(self) -> bool:
        return self.parent is not None

    @property
    def has_records(self) -> bool:
        return True

    def _read(self, deleted: bool) -> list[dict]:
        self.problems = list(self.notes)
        return [dict(r) for r in self._rows or ()]

    @guarded
    def records(self, deleted: bool = False, labels: bool = False) -> list[dict]:
        """One dictionary per record. A question with no answer is None.

        Records marked as deleted are left out unless deleted is True. With labels, coded answers are replaced by what
        they mean. Anything odd is noted in problems.
        """
        self.problems = []
        records = self._read(deleted)
        if labels:
            for f in self.fields:
                meaning = {c.value: c.label for c in self.choices(f.name)} if f.has_answer else {}
                if meaning:
                    for r in records:
                        r[f.name] = self._label(f, meaning, r[f.name])
        return records

    def _label(self, f: Field, meaning: dict, value):
        said = meaning.get(value, value)
        return value if not isinstance(value, bool) and said == str(value) else said  # a list that only repeats its codes says nothing about them

    def choices(self, name: str) -> list[Choice]:
        """The answers a question allows, in the order stored, if it has a list of them."""
        return self[name].details.get("choices", [])

    def grid(self, name: str) -> list[dict]:
        f = self[name]
        if f.type != "grid":
            raise WrongKind(f"{f.name} isn't a grid.")
        return self._grid_forms[f.name].records() if f.name in self._grid_forms else []

    def _grid_columns(self, name: str) -> list[str]:
        return []

    def _grid_kinds(self, name: str) -> list[tuple[str, str]]:
        """A grid's columns and the types of their answers."""
        return []

    def _grid_fields(self, name: str) -> list[Field]:
        return [Field(c, "", kind, 1) for c, kind in self._grid_kinds(name)]

    def _columns(self) -> list[str]:
        return [*self.key_columns, *(f.name for n in range(1, len(self.pages) + 1) for f in self.fields if f.page == n and f.has_answer)]

    def to_frame(self, deleted: bool = False, labels: bool = False):
        """The records as a pandas table."""
        try:
            import pandas as pd
        except ImportError:
            raise FileError("Tables need pandas, which isn't installed. Install it with: pip install \"epifiles[pandas]\"") from None

        return pd.DataFrame(self.records(deleted, labels), columns=self._columns())

    def to_csv(self, path, deleted: bool = False, labels: bool = False) -> int:
        """Writes the records to a file that Excel opens correctly, and returns how many there were. Pictures are left out."""
        images = {f.name for f in self.fields if f.type == "image"}
        return write_csv(path, [c for c in self._columns() if c not in images], self.records(deleted, labels))


class Project:
    """An opened file. Its forms are in forms, or by name: project["Survey"]."""

    format = ""
    title = ""

    def __init__(self, path, forms: list[Form] = ()):
        self.path = Path(path)
        self.name = self.path.stem
        self.forms: list[Form] = list(forms)

    def __repr__(self):
        return f"Project({self.name!r}, {self.format}, forms={[f.name for f in self.forms]})"

    def __iter__(self):
        return iter(self.forms)

    def __getitem__(self, name: str) -> Form:
        if not isinstance(name, str):
            raise TypeError(f"Forms are found by name, such as project[{self.forms[0].name if self.forms else 'cases'!r}]. For one by number, use project.forms[{name!r}].")
        for f in self.forms:
            if f.name.lower() == name.lower():
                return f
        raise NoSuchName(f"{self.name} has no form called {name}.")

    def tables_to_save(self, deleted: bool = False) -> list[Form]:
        """Every form with its records read, and every grid as a form of its own."""
        out, names = [], {f.name for f in self.forms}
        for form in self.forms:
            rows, keys = form.records(deleted), list(form.key_columns)
            if form.id_column not in keys and form.id_column in form._columns() and "_record" in keys:  # a question tells the records apart, so their numbers aren't needed
                keys.remove("_record")
                rows = [{k: v for k, v in r.items() if k != "_record"} for r in rows]
            fields = [copy(f) for f in form.fields]
            for f in fields:
                f.details = {**f.details, "choices": form.choices(f.name)} if f.has_answer else f.details
            made = Form(form.name, fields, list(form.pages), form.check_code, form.parent, rows, keys, form.id_column, form.parent_column)
            made.title, made.notes = form.title or "", list(form.problems)
            made.page_size, made.backgrounds = form.page_size, list(form.backgrounds)
            out.append(made)
            for f in fields:
                if f.type == "grid" and form.reads_grids:
                    name = f"{form.name}_{f.name}"
                    while name in names:
                        name += "_"
                    names.add(name)
                    f.related_form = name
                    out.append(Form(name, form._grid_fields(f.name), None, "", form.name, form.grid(f.name), ["FKEY"], None, "FKEY"))
        return out

    def link_grids(self):
        for form in self.forms:
            for f in form.fields:
                other = next((x for x in self.forms if x.name == f.related_form), None) if f.type == "grid" else None
                if other:
                    form._grid_forms[f.name] = other

    def save(self, path, format: str | None = None, **more) -> list[str]:
        """Writes the project in the format its ending says, or the one named in format, and replaces any file already there.

        Returns notes on what was lost or changed. These can be given as well:
        form: the only form to write, with any that belong to it. Some formats need this.
        deleted: True to include records marked as deleted.
        labels: True to write what codes mean instead of the codes. Only for CSV.
        password: for an Epi Info data package (.edp7), which has to have one.
        org_unit, date: for DHIS2, the ID of the place the records belong to, and the name of the question with their dates.
        """
        from .saving import save

        return save(self, path, format, **more)

    def export(self, folder, deleted: bool = False, labels: bool = False) -> dict[str, int]:
        """Writes a CSV file for each form and grid that has a table, and returns how many rows each one has."""
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        out, taken = {}, set()

        def place(name: str) -> Path:
            base = safe = safe_name(name)
            n = 1
            while safe.lower() in taken:
                n += 1
                safe = f"{base}_{n}"
            taken.add(safe.lower())
            path = folder / f"{safe}.csv"
            if path.exists() and self.format and self.path.exists() and path.samefile(self.path):
                raise FileError(f"That would replace {path.name}, which is the file being read. Choose another folder.")
            return path

        for form in self.forms:
            if not form.has_records:
                continue
            out[form.name] = form.to_csv(place(form.name), deleted, labels)
            for f in form.fields:
                if f.type == "grid" and form.reads_grids:
                    rows, name = form.grid(f.name), f"{form.name}_{f.name}"
                    out[name] = write_csv(place(name), ["FKEY", *form._grid_columns(f.name)], rows)
        return out


def safe_name(name: str) -> str:
    """A form's name comes from the file, so it mustn't be able to choose another folder."""
    return "".join("_" if c in '<>:"/\\|?*' or ord(c) < 32 else c for c in name).strip(". ") or "form"


def write_csv(path, columns, rows) -> int:
    out = io.StringIO(newline="")
    csv.writer(out, quoting=csv.QUOTE_ALL if any(";" in c for c in columns) else csv.QUOTE_MINIMAL).writerow(columns)
    csv.writer(out).writerows(["" if r[c] is None else r[c] for c in columns] for r in rows)
    Path(path).write_bytes(out.getvalue().encode("utf-8-sig", "replace"))
    return len(rows)


def decode(raw: bytes, encoding: str | None) -> str:
    """Old programs didn't record how text was stored, so unless told, this tries UTF-8 and then Windows' Western European."""
    if encoding:
        return raw.decode(encoding, "replace")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", "replace")


class _Started(Exception):
    pass


def _refuse_entities(path: Path, data: bytes):
    """Entities can only be defined before the first element, so this stops there. Looking for the word isn't enough, because of encodings."""
    def found(*_):
        raise FileError(f"{path.name} defines XML entities, which this library doesn't accept, for safety.")

    def started(*_):
        raise _Started

    p = expat.ParserCreate()
    p.EntityDeclHandler, p.StartElementHandler = found, started
    try:
        p.Parse(data, True)
    except (_Started, expat.ExpatError, LookupError, ValueError) as e:
        if isinstance(e, FileError):
            raise


def xml_parts(path: Path, data: bytes, top: str, within: str, each: str, what: str):
    """The elements called each, one at a time, so that a large file doesn't have to be held as elements all at once. They're in one
    called within, which is in the first element, called top."""
    _refuse_entities(path, data)
    above = []
    try:
        for event, e in ET.iterparse(io.BytesIO(data), ("start", "end")):
            if event == "start":
                e.tag = e.tag.rpartition("}")[2]
                if not above and e.tag != top:
                    raise FileError(f"{path.name} isn't {what}.")
                above.append(e)
                continue
            above.pop()
            if len(above) == 2 and e.tag == each and above[1].tag == within:
                yield e
            if len(above) in (1, 2):
                above[-1].clear()
    except (ET.ParseError, LookupError) as e:
        raise FileError(f"{path.name} isn't {what}, or it's damaged.") from e


def read_xml(path: Path, data: bytes, top: str | None, what: str):
    """The first element of an XML file, which must be called top if that's given. Namespaces are dropped from every name."""
    _refuse_entities(path, data)
    try:
        root = ET.fromstring(data)
    except (ET.ParseError, LookupError, ValueError):
        raise FileError(f"{path.name} is damaged, or it isn't {what}.") from None
    for e in root.iter():
        e.tag = e.tag.rpartition("}")[2]
        if any("}" in a for a in e.attrib):
            e.attrib = {a.rpartition("}")[2]: v for a, v in e.attrib.items()}
    if top and root.tag != top:
        raise FileError(f"{path.name} isn't {what}.")
    return root


def number(s: str):
    """The number written in s, or None if it isn't one. Only plain numbers count, not Python's other spellings."""
    s = s.strip()
    if not s or s.strip("0123456789+-.eE"):
        return None
    try:
        return int(s)
    except ValueError:
        try:
            return float(s)
        except ValueError:
            return None


def day(s: str, order: str, years_from: int | None = None):
    """A full date whose parts are in the given order, such as dmy, or None.

    A two-digit year only counts if years_from says which hundred years it belongs to: from 1930, 29 is 2029.
    """
    parts = s.replace("-", "/").replace(".", "/").split("/")
    if len(parts) != 3 or not all(p.strip().isdecimal() for p in parts):
        return None
    d = dict(zip(order, parts))
    year = int(d["y"])
    if len(d["y"].strip()) == 2 and years_from is not None:
        year = years_from + (year - years_from) % 100
    elif len(d["y"].strip()) != 4:
        return None
    try:
        return datetime(year, int(d["m"]), int(d["d"])).date()
    except (ValueError, OverflowError):
        return None


def clock(s: str):
    parts = s.replace(".", ":").split(":")
    try:
        return datetime(2000, 1, 1, *(int(p) for p in parts)).time() if 2 <= len(parts) <= 3 else None
    except (ValueError, OverflowError):
        return None


_LIMIT = threading.Lock()


def read_table(path: Path, encoding: str | None = None, data: bytes | None = None) -> tuple[list[str], list[list[str]]]:
    """A CSV file's headings and its rows. Columns can be separated by semicolons instead of commas."""
    text = decode(path.read_bytes() if data is None else data, encoding).lstrip("\ufeff")
    first = re.sub(r'"[^"]*"', "", text.partition("\n")[0])
    with _LIMIT:  # answers can be longer than Python expects, and the limit is the whole program's
        before = csv.field_size_limit(2**31 - 1)
        try:
            rows = [r for r in csv.reader(io.StringIO(text, newline=""), strict=True, delimiter=";" if first.count(";") > first.count(",") else ",") if r]
        except csv.Error:
            raise FileError(f"{path.name} isn't a CSV file, or it's damaged.") from None
        finally:
            csv.field_size_limit(before)
    if not rows:
        return [], []
    wrong = next((n for n, r in enumerate(rows, 1) if len(r) != len(rows[0])), None)
    if wrong:
        raise FileError(f"{path.name} has {len(rows[wrong - 1])} columns in row {wrong}, and {len(rows[0])} in the first.")
    return [n.strip() for n in rows[0]], rows[1:]
