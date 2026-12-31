"""Writes Epi Info 7 projects, as a .prj file with an SQLite database beside it, and Epi Info 7 data packages."""
from __future__ import annotations

import base64
import gzip
import hashlib
import re
import sqlite3
import uuid
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date, datetime, time
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from . import aes, datapackage, epiinfo7
from .epiinfo7 import TYPES
from .epiinfo7_tables import RESERVED, ROWS, TABLES
from .model import Field, FileError, Form, number
from .saving import Column, as_text, code_text, columns, digits, exact, finite, iso_day, limits, mark_of, only_order, parents, rename

_CODES = {v: k for k, v in TYPES.items()}
_PHONE = _CODES["phone"]
_KINDS = {"number": 5, "date": 7, "time": 8, "datetime": 9, "yes/no": 11, "text": 1, "bytes": 14}
_FITS = {5: "number", 7: "date", 8: "time", 9: "datetime", 10: "yes/no", 11: "yes/no", 12: "number", 14: "bytes"}
_SPACE = uuid.UUID("5d3c1f0a-7a0f-5e0e-9d43-0b2f1e8a7c55")  # so that the same record always gets the same ID
_PER_PAGE = 20  # lines
_TALL = {4: 3, 14: 5, 16: 5}  # how many lines a box needs, if not one
_SAME = """UniqueId ControlFontFamily ControlFontStyle ControlFontSize ControlTopPositionPercentage ControlLeftPositionPercentage ControlHeightPercentage ControlWidthPercentage TabIndex HasTabStop PromptFontFamily PromptFontStyle
PromptFontSize PromptTopPositionPercentage PromptLeftPositionPercentage ShouldRepeatLast IsRequired IsReadOnly IsEncrypted ShouldRetainImageSize MaxLength Lower Upper Pattern ShowTextOnRight CheckCodeBefore CheckCodeAfter Sort List
BackgroundColor""".split()
_PATTERNS = {7: "DD-MM-YYYY", 8: "HH:MM:SS", 9: "DD-MM-YYYY HH:MM:SS"}
_DIGITS = 10**15 - 1  # the longest whole number Epi Info shows in full
_BAD = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


@dataclass
class _Item:
    name: str
    code: int  # Epi Info's number for the type
    field: Field
    values: list = field(default_factory=list)
    choices: list = field(default_factory=list)  # text, as the list of answers has it
    grid: _View | None = None
    members: list = field(default_factory=list)  # the questions in a group


@dataclass
class _View:
    name: str
    form: Form
    parent: _View | None
    pages: list[tuple[str, list[_Item]]] = field(default_factory=list)
    ids: list[str] = field(default_factory=list)
    above: list[str | None] = field(default_factory=list)
    status: list[int] = field(default_factory=list)
    numbers: list[int] = field(default_factory=list)  # UniqueKey, which is the order Epi Info shows them in
    came_from: list[int] = field(default_factory=list)  # which page of the original each page was
    known: dict = field(default_factory=dict)  # each record's ID before and after


def _guid(v) -> str | None:
    try:
        return str(uuid.UUID(re.sub(r"^uuid:", "", v))) if isinstance(v, str) else None
    except ValueError:
        return None


def _prepare(project, deleted: bool, notes: list[str]) -> list[_View]:
    """The project's forms with names, types and IDs that Epi Info accepts."""
    tables = project.tables_to_save(deleted)
    ours = {id(t): any("FieldTypeId" in f.details for f in t.fields) for t in tables}
    grids = {f.related_form: t for t in tables for f in t.fields if f.type == "grid" and f.related_form}
    grids = {k: t for k, t in grids.items() if any(x.name == k for x in tables)}
    above = parents(tables)
    taken = {t.name.upper() for t in tables if ours[id(t)]}  # Epi Info finds the forms in a package by name, so its own keep theirs
    names = [t.name if ours[id(t)] or t.name in grids else rename([Column(t.name, None, "", [], [])], 40, notes, "Epi Info", taken=taken, reserved=RESERVED)[0] for t in tables]
    views, keys = {}, {}

    def make(t: Form):
        if t.name in views or t.name in grids:
            return
        parent = above[t.name] if t.parent_column else None
        if parent and parent not in views:
            make(next(x for x in tables if x.name == parent))
        if above[t.name] and not t.parent_column:
            notes.append(f"{t.name}'s records don't say which record of {above[t.name]} each belongs to, so it isn't a related form in Epi Info.")
        v = views[t.name] = _View(names[tables.index(t)], t, views.get(parent))
        raw = [r.get(t.id_column) if t.id_column else n for n, r in enumerate(t._rows)]
        v.ids = [_guid(k) or str(uuid.uuid5(_SPACE, f"{project.name}\x1f{t.name}\x1f{k}\x1f{mark_of(r)}")) for k, r in zip(raw, t._rows)]
        if len(set(v.ids)) < len(v.ids):
            v.ids = [str(uuid.uuid5(_SPACE, f"{project.name}\x1f{t.name}\x1f{n}\x1frow")) for n in range(len(raw))]
        keys[t.name] = v.known = dict(reversed([*zip(raw, v.ids)]))
        before = [r.get("UniqueKey") if "UniqueKey" in t.key_columns else None for r in t._rows]
        good = all(type(k) is int and 0 < k < 2**31 for k in before) and len(set(before)) == len(before)
        v.numbers = before if good else list(range(1, len(v.ids) + 1))
        if t.parent_column:
            known = keys.get(parent, {})
            v.above = [known.get(r[t.parent_column]) or _guid(r[t.parent_column]) for r in t._rows]
            if parent and any(a is None for a in v.above):
                notes.append(f"{sum(a is None for a in v.above)} records of {t.name} don't belong to any record of {parent}.")
        else:
            v.above = [None] * len(t._rows)
        v.status = [0 if r.get("_status") == "deleted" or r.get("RecStatus") == 0 else 1 for r in t._rows]
        checked = sum(r.get("_status") == "verified" for r in t._rows)
        if checked:
            notes.append(f"{checked} records of {t.name} were marked as verified, which Epi Info has no mark for.")
        if t.check_code and not ours[id(t)]:
            notes.append(f"The check code of {t.name} was left out, because it isn't in Epi Info 7's language.")
        _items(t, v, ours[id(t)], notes)

    for t in tables:
        make(t)
    for name, t in grids.items():
        g = next(x for x in tables if x.name == name)
        if t.name in views:
            v, known = views[t.name], keys[t.name]
            rows = [r for r in g._rows if known.get(r[g.parent_column]) or _guid(r[g.parent_column]) in v.ids]
            if len(rows) < len(g._rows):
                notes.append(f"{len(g._rows) - len(rows)} rows of {name} don't belong to any record of {t.name}, so they were left out.")
            grid = _View(names[tables.index(g)], g, v, [("", [])])
            grid.above = [known.get(r[g.parent_column]) or _guid(r[g.parent_column]) for r in rows]
            grid.ids = [str(uuid.uuid5(_SPACE, f"{project.name}\x1f{name}\x1f{n}\x1f{mark_of(r)}")) for n, r in enumerate(rows)]
            grid.status = [1] * len(rows)
            cols = exact(finite(columns(Form(name, g.fields, records=[{f.name: r[f.name] for f in g.fields} for r in rows], key_columns=[]), notes), g, notes), g, notes, "Epi Info")
            for c, n in zip(cols, rename(cols, 64, notes, "Epi Info", plain=False, reserved=_SYSTEM if ours[id(t)] else RESERVED, form=name)):
                grid.pages[0][1].append(_item(c, n, g, False, notes, True))
            for _, items in v.pages:
                for i in items:
                    if i.field.type == "grid" and i.field.related_form == name:
                        i.grid = grid
    return list(views.values())


def _items(t: Form, v: _View, ours: bool, notes: list[str]):
    system = {t.id_column, t.parent_column, "RecStatus", "_status", "UniqueKey"}
    for column in (t.id_column, *([] if v.parent else [t.parent_column])):
        if column and not only_order(t, column) and any(r[column] is not None and not _guid(r[column]) for r in t._rows):
            system.discard(column)  # IDs that mean something become a question, as Epi Info's own have to be GUIDs
    t.key_columns = [k for k in t.key_columns if k not in system]
    cols = {c.name: c for c in exact(finite(columns(t, notes, pictures=True), t, notes), t, notes, "Epi Info", 2**53 if ours else _DIGITS)}
    if not ours:
        fine = [c.name for c in cols.values() if c.kind == "number" and any(isinstance(x, float) and len(digits(x).strip("-0").replace(".", "").lstrip("0")) > 15 for x in c.values)]
        if fine:
            notes.append(f"These in {t.name} have numbers with more than 15 digits. They're all there, but Epi Info rounds them if someone changes the record: {', '.join(fine)}.")
        limits(list(cols.values()), t, notes, "Epi Info", dates=True)
    kept = [cols[k] for k in t.key_columns if k in cols] + [cols.get(f.name) or Column(f.name, f, "none", [], []) for f in t.fields if f.name in cols or not f.has_answer]
    own = {id(c) for c in kept if "FieldTypeId" in c.field.details}  # check code uses these names
    others = iter(rename([c for c in kept if id(c) not in own], 64, notes, "Epi Info", taken={c.name.upper() for c in kept if id(c) in own} if ours else {"PAGE"}, plain=False, reserved=_SYSTEM if ours else RESERVED, form=t.name))
    names = [c.name if id(c) in own else next(others) for c in kept]
    now = {c.name: name for c, name in zip(kept, names)}
    pages: dict[int, list[_Item]] = {n: [] for n in range(1, len(t.pages) + 1)}
    for c, name in zip(kept, names):
        if not ours and c.kind == "none" and not c.field.prompt and c.field.type in ("label", "group"):
            continue
        pages.setdefault(c.field.page or 1, []).append(_item(c, name, t, ours, notes))
        pages[c.field.page or 1][-1].members = [now[m] for m in c.field.members if m in now]
    for n, items in pages.items():
        title = re.sub(r"[^\w ]", " ", t.pages[n - 1] if n <= len(t.pages) else "").strip()[:60] or f"Page {n}"
        placed = ours and any(i.field.position for i in items)
        sheets, used = [[]], 0
        for i in items:
            if not placed and used + _TALL.get(i.code, 1) > _PER_PAGE:
                sheets.append([])
                used = 0
            sheets[-1].append(i)
            used += _TALL.get(i.code, 1)
        for k, sheet in enumerate(sheets, 1):
            v.pages.append((title if k == 1 else f"{title[:55]} {k}", sheet))
            v.came_from.append(n)


def _item(c: Column, name: str, t: Form, ours: bool, notes: list[str], in_grid: bool = False) -> _Item:
    f = c.field
    i = _Item(name, 2, f, c.values)
    if c.kind == "none":
        i.code = _CODES.get(f.type, 2)
        return i
    code = f.details.get("FieldTypeId") if ours else _CODES.get(f.type)
    if f.type == "option" and not ours:
        code = None  # Epi Info's own stores the position of the answer instead of the answer
    if ours and code == 12 and all(x is None for x in c.values):
        i.code = 12
        return i
    fits = code is not None and _FITS.get(code, "text") == c.kind
    if c.choices and c.kind in ("number", "text") and not (fits and code == 12):
        texts = [code_text(x.value) for x in c.choices]
        labels = [x.label or s for x, s in zip(c.choices, texts)]
        i.values = [None if x is None else code_text(x) for x in c.values]
        extra = [x for x in dict.fromkeys(i.values) if x is not None and x not in texts]
        if extra:  # Epi Info would empty these the next time the record was saved
            notes.append(f"{c.name} in {t.name} has answers that weren't in its list, so they were added to it: {', '.join(extra[:5])}{'…' if len(extra) > 5 else ''}.")
            texts, labels = texts + extra, labels + extra
        plain = all(a == b for a, b in zip(texts, labels))
        if plain or code in (17, 18):
            i.code, i.choices = 17, texts
        elif any("-" in s for s in texts):
            i.code, i.choices = 17, texts
            notes.append(f"What {c.name}'s answers mean in {t.name} was left out, because Epi Info can't explain codes that have a hyphen.")
        else:
            i.code, i.choices = 19, [f"{s}-{label}" for s, label in zip(texts, labels)]
        if code == 18:
            notes.append(f"{c.name} in {t.name} filled in other questions, which it doesn't do in the copy.")
        return i
    long = c.kind == "text" and (f.type == "multiline" or any(isinstance(x, str) and (len(x) > 255 or "\n" in x) for x in c.values))
    if long and in_grid:
        i.code = 1
        notes.append(f"{c.name} in {t.name} has answers longer than Epi Info shows in a grid. They're all there, but changing one in Epi Info may cut it short.")
    elif long and not (ours and fits):
        i.code = 4
    elif fits and code not in (15, 16, 17, 18, 19, 20, 21, 27):
        i.code = 1 if code == _PHONE and any(isinstance(x, str) and len(x) > 20 for x in c.values) else code  # a phone number is cut to 20 characters
    else:
        i.code = _KINDS[c.kind]
        if i.code == 11 and f.type == "checkbox":
            i.code = 10
    return i


# ---------------------------------------------------------------- the database


def _stored(i: _Item, v):
    if v is None or isinstance(v, (bytes, int, float)) and not isinstance(v, bool):
        return v
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, datetime):
        return v.isoformat(" ")
    if isinstance(v, date):
        return f"{v} 00:00:00"
    if isinstance(v, time):
        return f"1899-12-30 {v.isoformat()}"
    return re.sub(r"[\ud800-\udfff]", "\ufffd", as_text(v))


_COLUMN = {5: "double", 12: "INTEGER", 10: "yesno", 11: "tinyint", 7: "TEXT", 8: "TEXT", 9: "TEXT", 4: "TEXT", 14: "BLOB"}


def _column(i: _Item) -> str:
    """Epi Info takes these at their word: it won't open a record with an answer longer than its column, and only treats a tinyint as yes or no."""
    return _COLUMN.get(i.code) or ("TEXT" if any(isinstance(v, str) and len(v) > 255 for v in i.values) else "text(255)")


_SYSTEM = {"GLOBALRECORDID", "RECSTATUS", "FKEY", "UNIQUEKEY", "UNIQUEROWID"}
_quote = lambda s: "[" + s.replace("]", "]]") + "]"  # noqa: E731


def write_epiinfo7(project, path, deleted: bool = False) -> list[str]:
    path, notes = Path(path), []
    views = _prepare(project, deleted, notes)
    db, prj = path.with_suffix(".db"), path.with_suffix(".prj")
    now = datetime.now()
    made = str(uuid.uuid4())
    with closing(sqlite3.connect(db)) as c:
        for ddl in TABLES:
            c.execute(ddl)
        for table, rows in ROWS.items():
            c.executemany(f"insert into {table} values ({','.join('?' * len(rows[0]))})", rows)
        c.execute("insert into metaDbInfo values (?,?,?,?,?)", (made, "", path.stem[:64], "7.2.6.0", 0))
        for name, text in getattr(project, "programs", {}).items():
            c.execute("insert into metaPrograms (Name, Content, Comment, DateCreated, DateModified, Author) values (?,?,?,?,?,?)", (name, text, "", now.isoformat(" ", "seconds"), now.isoformat(" ", "seconds"), ""))
        _Writer(c, views).run()
        _links(c, project, views, notes)
        if isinstance(project, epiinfo7.Project):
            _look(c, project, views)
        else:
            _look_kept(c, views)
        c.commit()
    driver = "Epi.Data.SQLite.SQLiteDBFactory, Epi.Data.SQLite"
    where = _seal(f"Provider=Epi.Data.SQLite.1.0.0.0;Data Source={db.name}")
    if prj.exists():  # one that Epi Info made has a string that every copy of it can read, so that's kept
        before = re.search(r'connectionString="([\w+/=]+)"\s+dataDriver="([^"]*)"', prj.read_text(encoding="utf-8-sig", errors="replace"))
        where = before[1] if before and before[2] == driver else where
    prj.write_text(f'<Project id="{made}" name={quoteattr(path.stem)} location="" description="" schemaVersion="102" epiVersion="7.2.6.0" createDate="{now:%m/%d/%Y %H:%M:%S}" useMetadataDbForCollectedData="" useBackgroundOnAllPages="False">\n'
                   f'  <CollectedData>\n    <Database connectionString="{where}" dataDriver="{driver}" />\n  </CollectedData>\n  <Metadata source="2" />\n  <EnterMakeviewInterpreter source="Epi.Core.EnterInterpreter" />\n</Project>', encoding="utf-8", newline="\r\n")
    notes.append(f"An Epi Info 7 project is two files, {prj.name} and {db.name}, which have to stay in the same folder.")
    return notes


def _seal(s: str) -> str:
    """Epi Info expects the name of the database to be encrypted, though it always looks beside the .prj file. This is the key in the
    source that CDC publishes. Some of the versions they release have another."""
    key = hashlib.md5(hashlib.md5(b"80787d6053694493be171dd712e51c61" + b"476ba16073764022bc7f262c6d67ebef").digest()).digest()
    return base64.b64encode(aes.encrypt(s.encode(), key, b"0f8f*d5bd&cb4~9f")).decode()


def _links(c, project, views, notes):
    """Which records were linked to which, such as who infected whom."""
    ids, by_form = {name: k for k, name in c.execute("select ViewId, Name from metaViews")}, {v.form.name: v for v in views}
    lost = 0
    for k in getattr(project, "links", None) or []:
        a, b = by_form.get(k["from_form"]), by_form.get(k["to_form"])
        if a and b and k["from"] in a.known and k["to"] in b.known:
            c.execute("insert into metaLinks (FromRecordGuid, ToRecordGuid, FromViewId, ToViewId) values (?,?,?,?)", (a.known[k["from"]], b.known[k["to"]], ids[a.name], ids[b.name]))
        else:
            lost += 1
    if lost:
        notes.append(f"{lost} links between records were left out, because a record at one end isn't in the copy.")


def _look_kept(c, views):
    """The same, for a form that was an Epi Info form before it was kept in another format."""
    pictures = {}
    for v in views:
        view = c.execute("select ViewId from metaViews where Name = ?", (v.name,)).fetchone()[0]
        if v.form.page_size:
            wide, tall = v.form.page_size
            c.execute("update metaViews set Width = ?, Height = ?, Orientation = ? where ViewId = ?", (min(wide, tall), max(wide, tall), "Landscape" if wide > tall else "Portrait", view))
        for k, n in enumerate(v.came_from):
            b = v.form.backgrounds[n - 1] if n <= len(v.form.backgrounds) else None
            if b is None:
                continue
            if b.picture and b.picture not in pictures:
                pictures[b.picture] = c.execute("insert into metaImages (Image, ImageUniqueValue) values (?,?)", (b.picture, len(b.picture))).lastrowid
            colour = int(b.colour[1:], 16) - 0x1000000 if b.colour else 0  # Epi Info has these as signed numbers, with the opacity first
            made = c.execute("insert into metaBackgrounds (ImageId, ImageLayout, Color) values (?,?,?)", (pictures.get(b.picture), b.layout.title(), colour)).lastrowid
            c.execute("update metaPages set BackgroundId = ? where ViewId = ? and Position = ?", (made, view, k))


def _look(c, project, views):
    """The size of an Epi Info form's pages, and the pictures behind them."""
    db, forms = project._db, {f.name: f for f in project.forms}
    for v in views:
        if v.ids and v.form.name in forms and v.form.name in db:
            for r in db.rows(v.form.name):
                r = {k.lower(): x for k, x in r.items()}
                given = [r.get(k.lower()) for k in epiinfo7.SAVED]
                if any(given) and epiinfo7._key(r.get("globalrecordid")) in v.known:
                    c.execute(f"update {_quote(v.name)} set {', '.join(f'{k} = ?' for k in epiinfo7.SAVED)} where GlobalRecordId = ?", [*(x.isoformat(" ") if isinstance(x, datetime) else x for x in given), v.known[epiinfo7._key(r["globalrecordid"])]])
    for v in db.rows("metaViews"):
        made = next((x for x in views if x.form.name == v["Name"]), None)
        for k in ("Width", "Height", "Orientation", "LabelAlign"):
            if made and v.get(k):
                c.execute(f"update metaViews set {k} = ? where Name = ?", (v[k], made.name))
    if "metaBackgrounds" not in db or "metaImages" not in db:
        return
    pictures = {p["ImageId"]: p for p in db.rows("metaImages") if isinstance(p.get("Image"), bytes)}
    behind = {b["BackgroundId"]: b for b in db.rows("metaBackgrounds")}
    c.executemany("insert into metaImages (ImageId, Image, ImageUniqueValue) values (?,?,?)", [(k, p["Image"], p.get("ImageUniqueValue")) for k, p in pictures.items()])
    c.executemany("insert into metaBackgrounds (BackgroundId, ImageId, ImageLayout, Color) values (?,?,?,?)", [(k, b.get("ImageId") if b.get("ImageId") in pictures else None, b.get("ImageLayout") or "", b.get("Color") or 0) for k, b in behind.items()])
    used = {p["PageId"]: p.get("BackgroundId") for p in db.rows("metaPages")}
    for v in views:
        view = c.execute("select ViewId from metaViews where Name = ?", (v.name,)).fetchone()[0]
        pages = forms[v.form.name]._page_ids if v.form.name in forms else []
        for k, n in enumerate(v.came_from):
            if n <= len(pages) and used.get(pages[n - 1]) in behind:
                c.execute("update metaPages set BackgroundId = ? where ViewId = ? and Position = ?", (used[pages[n - 1]], view, k))


class _Writer:
    def __init__(self, c, views):
        self.c, self.views, self.lists, self.tables = c, views, {}, {"sqlite_sequence", *(re.search(r"\[(\w+)\]", t)[1].lower() for t in TABLES)}

    def insert(self, table: str, **row) -> int:
        return self.c.execute(f"insert into {_quote(table)} ({','.join(map(_quote, row))}) values ({','.join('?' * len(row))})", list(row.values())).lastrowid

    def run(self):
        page_ids, ids, field_ids, waiting = {}, {}, {}, []
        n = 0
        for v in self.views:
            made = lambda: [v.name.lower(), *(f"{v.name}{n + k}".lower() for k in range(1, len(v.pages) + 1)), *(f"{v.name}{n + k}{i.name}".lower() for k, (_, items) in enumerate(v.pages, 1) for i in items if i.grid)]  # noqa: E731
            while any(x in self.tables for x in made()):
                v.name += "_"  # a form called Visit1 would have the same table as the first page of one called Visit
            for k in range(1, len(v.pages) + 1):
                page_ids[id(v), k] = n + k
            self.tables.update(made())
            n += len(v.pages)
            ours = any("FieldTypeId" in f.details for f in v.form.fields)
            ids[id(v)] = self.insert("metaViews", Name=v.name, IsRelatedView=int(v.parent is not None), CheckCode=v.form.check_code if ours else "", CheckCodeBefore="", CheckCodeAfter="", RecordCheckCodeBefore="", RecordCheckCodeAfter="", CheckCodeVariableDefinitions="", Width=780, Height=1016, Orientation="Portrait", LabelAlign="Vertical" if ours else "Horizontal")
        for v in self.views:
            for k, (title, _) in enumerate(v.pages, 1):
                self.insert("metaPages", PageId=page_ids[id(v), k], Name=title, Position=k - 1, CheckCodeBefore="", CheckCodeAfter="", BackgroundId=0, ViewId=ids[id(v)])
        for v in self.views:
            view = ids[id(v)]
            for name, code in (("UniqueKey", 23), ("RECSTATUS", 22), ("GlobalRecordId", 26), *([("FKEY", 24)] if v.parent else [])):
                self.insert("metaFields", UniqueId=str(uuid.uuid4()), Name=name, DataTableName=v.name, FieldTypeId=code, ViewId=view)
            opens = {i.field.related_form for _, items in v.pages for i in items if i.code == 20}
            for child in self.views:
                if child.parent is v and child.form.name not in opens:  # Epi Info reaches a related form with a button
                    v.pages[-1][1].append(_Item(rename([Column(f"Open_{child.name}", None, "", [], [])], 64, [], "", taken={i.name.upper() for _, items in v.pages for i in items})[0], 20, Field("", child.form.title or child.form.name, "relate", related_form=child.form.name)))
            for k, (_, items) in enumerate(v.pages, 1):
                line = 0
                for y, i in enumerate(items):
                    row = self.layout(i, y, line)
                    line += _TALL.get(i.code, 1)
                    if i.choices:
                        row.update(self.choices(v, i))
                    if i.code == 20:
                        child = next((x for x in self.views if x.form.name == i.field.related_form), None)
                        if child is None:
                            continue
                        row.update(RelatedViewId=ids[id(child)], RelateCondition=i.field.details.get("RelateCondition") or "", ShouldReturnToParent=int(bool(i.field.details.get("ShouldReturnToParent"))))  # with it, only the first related record can be reached
                    made = self.insert("metaFields", **row, Name=i.name, PromptText=i.field.prompt, DataTableName=v.name, FieldTypeId=i.code, ViewId=view, PageId=page_ids[id(v), k])
                    if "FieldId" in i.field.details:
                        field_ids[v.form.name, i.field.details["FieldId"]] = made
                    if i.code == 15:
                        waiting.append((made, v.form.name, i.field.details.get("SourceFieldId")))
                    if i.grid:
                        self.grid(i, made, f"{v.name}{page_ids[id(v), k]}{i.name}" if v.ids else "")
                if v.ids:
                    self.answers(v, f"{v.name}{page_ids[id(v), k]}", items)
            if not v.ids:
                continue  # Epi Info makes these tables when data entry starts, and can't show links between records if there are empty ones
            self.c.execute(f"create table {_quote(v.name)} (UniqueKey INTEGER primary key not null, RECSTATUS smallint not null default 1, GlobalRecordId TEXT(255) not null, FirstSaveLogonName TEXT(255), FirstSaveTime TEXT, LastSaveLogonName TEXT(255), LastSaveTime TEXT, FKEY TEXT(255))")
            self.c.executemany(f"insert into {_quote(v.name)} (UniqueKey, RECSTATUS, GlobalRecordId, FKEY) values (?,?,?,?)", list(zip(v.numbers, v.status, v.ids, v.above)))
        for made, form, source in waiting:
            self.c.execute("update metaFields set SourceFieldId = ? where FieldId = ?", (field_ids.get((form, source)), made))

    def layout(self, i: _Item, y: int, line: int) -> dict:
        d = i.field.details
        if "ControlFontFamily" in d:
            return {k: str(d[k]) if isinstance(d[k], uuid.UUID) else d[k] for k in _SAME if d.get(k) is not None}
        top = 0.04 + line * 0.045
        out = {"UniqueId": str(uuid.uuid4()), "ControlFontFamily": "Segoe UI", "ControlFontStyle": "Regular", "ControlFontSize": 9.0, "ControlTopPositionPercentage": top, "ControlLeftPositionPercentage": 0.05 if i.code in (2, 10, 20, 21) else 0.5,
               "ControlHeightPercentage": 0.045 * _TALL.get(i.code, 1) - 0.015, "ControlWidthPercentage": 0.85 if i.code in (2, 10, 21) else 0.4, "TabIndex": float(y), "HasTabStop": 1, "CheckCodeBefore": "", "CheckCodeAfter": ""}
        if i.code not in (2, 20, 21):
            out.update(PromptFontFamily="Segoe UI", PromptFontStyle="Regular", PromptFontSize=9.0, PromptTopPositionPercentage=top, PromptLeftPositionPercentage=0.05, ShouldRepeatLast=int(i.field.repeat_last), IsRequired=int(i.field.required), IsReadOnly=int(i.field.read_only))
        if i.code in _PATTERNS:
            out["Pattern"] = _PATTERNS[i.code]
        if i.code in (6, 10):
            out["Pattern"] = ""
        if i.code == 7:
            # Epi Info reads these in the question's own pattern, and refuses every date if there's only one
            low, high = iso_day(i.field.lower), iso_day(i.field.upper)
            out.update(Lower="", Upper="")
            if low or high:
                out.update({k: f"{d.day:02}-{d.month:02}-{d.year:04}" for k, d in (("Lower", low or date(1, 1, 2)), ("Upper", high or date(9999, 12, 31)))})
        if i.code == 21:
            out.update(List=",".join(i.members), BackgroundColor=-1)
        if i.code == 14:
            out["ShouldRetainImageSize"] = 0
        if i.code in (1, 3, 4):
            out.update(MaxLength=0, IsEncrypted=0)
        if i.code == 5:
            low, high = (x if number(x or "") is not None else "" for x in (i.field.lower, i.field.upper))
            if low or high:  # Epi Info ignores one without the other
                low, high = low or "-999999999999999", high or "999999999999999"
            out.update(Lower=low, Upper=high, Pattern="")
        return out

    def choices(self, v: _View, i: _Item) -> dict:
        same = tuple(i.choices)
        if same not in self.lists:
            base = name = f"code{i.name}"[:60]
            n = 1
            while name.lower() in self.tables:
                n += 1
                name = f"{base}{n}"
            self.tables.add(name.lower())
            self.lists[same] = name, i.name
            self.c.execute(f"create table {_quote(name)} ({_quote(i.name)} {'TEXT' if any(len(s) > 255 for s in i.choices) else 'text(255)'} not null)")
            self.c.executemany(f"insert into {_quote(name)} values (?)", [(s,) for s in i.choices])
        table, column = self.lists[same]
        return {"SourceTableName": table, "CodeColumnName": column if i.code == 17 else None, "TextColumnName": column, "Sort": int(bool(i.field.details.get("Sort"))), "IsExclusiveTable": 0}

    def answers(self, v: _View, table: str, items: list[_Item]):
        items = [i for i in items if i.values or i.code not in (2, 13, 15, 16, 20, 21)]
        self.c.execute(f"create table {_quote(table)} (GlobalRecordId TEXT(255) primary key not null" + "".join(f", {_quote(i.name)} {_column(i)}" for i in items) + ")")
        self.c.executemany(f"insert into {_quote(table)} values (?{',?' * len(items)})", [(key, *(_stored(i, i.values[n]) for i in items)) for n, key in enumerate(v.ids)])

    def grid(self, i: _Item, made: int, table: str):
        g = i.grid
        items, looks = g.pages[0][1], {}
        for x in items:
            f = x.field
            looks[x.name] = {"Text": (f.prompt or x.name)[:64], "ShouldRepeatLast": int(f.repeat_last), "IsRequired": int(f.required), "IsReadOnly": int(f.read_only), "Width": f.details.get("Width") or 100, "Size": 255 if x.code == 1 else 0,
                             "Pattern": f.pattern if x.code in (5, 6, 7, 8, 9) else None, "Lower": f.lower, "Upper": f.upper, **(self.choices(i.grid, x) if x.choices else {})}
        for n, (name, code) in enumerate([("UniqueRowId", 28), ("RECSTATUS", 22), ("GlobalRecordId", 26), ("FKEY", 24), *((x.name, x.code) for x in items)]):
            self.insert("metaGridColumns", Name=name, Position=n, FieldId=made, FieldTypeId=code, **looks.get(name, {"Text": name, "ShouldRepeatLast": 0, "IsRequired": 0, "IsReadOnly": 0, "Width": 100, "Size": 0}))
        if not table:
            return
        self.c.execute(f"create table {_quote(table)} (UniqueKey INTEGER primary key not null, UniqueRowId TEXT(255), GlobalRecordId TEXT(255), RECSTATUS smallint not null default 1, FKEY TEXT(255)" + "".join(f", {_quote(x.name)} {_column(x)}" for x in items) + ")")
        self.c.executemany(f"insert into {_quote(table)} values (?,?,?,1,?{',?' * len(items)})", [(n + 1, key, key, g.above[n], *(_stored(x, x.values[n]) for x in items)) for n, key in enumerate(g.ids)])


# ---------------------------------------------------------------- packages

_TYPE_NAMES = {v: k for k, v in datapackage._NAMES.items()}


def _packed(i: _Item, v) -> str:
    if v is None:
        return ""
    if isinstance(v, bytes):
        return base64.b64encode(v).decode()
    if isinstance(v, bool):
        return str(v) if i.code == 10 else str(int(v))
    if isinstance(v, (date, time)):
        if isinstance(v, time):
            v = datetime.combine(date(1899, 12, 30), v)
        whole = (v if isinstance(v, datetime) else datetime(v.year, v.month, v.day)).replace(tzinfo=None) - datetime(1, 1, 1)
        return str((whole.days * 86_400_000_000 + whole.seconds * 1_000_000 + whole.microseconds) * 10)
    return escape(_BAD.sub("", as_text(v)), {"\r": "&#xD;"})


def write_edp7(project, path, password: str | None = None, deleted: bool = False) -> list[str]:
    """Every form in one package, encrypted with the password."""
    path, notes = Path(path), []
    if not password:
        raise FileError("A data package has to have a password. Give one with password.")
    views = _prepare(project, deleted, notes)
    used = {id(v) for v in views if v.ids}
    for v in reversed(views):  # a related form needs the one it belongs to
        if id(v) in used and v.parent:
            used.add(id(v.parent))
    empty = [v.name for v in views if id(v) not in used]
    if used and empty:  # Epi Info stops at these if nobody has opened the form there yet
        views = [v for v in views if id(v) in used]
        notes.append(f"Forms without records were left out: {', '.join(empty)}.")
    out = [f'<DataPackage Version="7.2.6.0" Created="{datetime.now():%Y-%m-%dT%H:%M:%S}" Name={quoteattr(path.stem)} Id="{uuid.uuid4()}">']
    for v in views:
        level, up = 0, v.parent
        while up:
            level, up = level + 1, up.parent
        items = [(k, i) for k, (_, items) in enumerate(v.pages, 1) for i in items if i.code in _TYPE_NAMES and (i.values or i.field.has_answer)]
        related = f' IsRelatedForm="True" ParentForm={quoteattr(v.parent.name)} DescendantLevel="{level}"' if v.parent else ' IsRelatedForm="False"'
        out.append(f'<Form Name={quoteattr(v.name)} Pages="{len(v.pages)}"{related}><FieldMetadata>' + "".join(f'<FieldInfo Name="{i.name}" FieldType="{_TYPE_NAMES[i.code]}" Page="{k - 1}" />' for k, i in items) + "</FieldMetadata><Data>")
        for n, key in enumerate(v.ids):
            said = "".join(f'<Field Name="{i.name}">{s}</Field>' for _, i in items if (s := _packed(i, i.values[n])) != "")
            out.append(f'<Record Id="{key}"' + (f' Fkey="{v.above[n]}"' if v.above[n] else "") + f' RecStatus="{v.status[n]}">{said}</Record>')
        for _, page in v.pages:
            for i in page:
                if i.grid:
                    cells = i.grid.pages[0][1]
                    out.append(f'<Grid Name="{i.name}" Columns="{len(cells) + 4}" ParentForm={quoteattr(v.name)}><GridMetadata>' + "".join(f'<GridFieldInfo Name="{x.name}" FieldType="{_TYPE_NAMES[x.code]}" />' for x in cells) + "</GridMetadata><GridData>")
                    for n, key in enumerate(i.grid.ids):
                        out.append(f'<Record Id="{key}" FKEY="{i.grid.above[n] or ""}" UniqueRowId="{key}">' + "".join(f'<GridColumn Name="{x.name}">{_packed(x, x.values[n])}</GridColumn>' for x in cells) + "</Record>")
                    out.append("</GridData></Grid>")
        out.append("</Data></Form>")
    text = "".join([*out, "</DataPackage>"]).encode("utf-16-le")
    plain = datapackage._MARK + base64.b64encode(len(text).to_bytes(4, "little", signed=len(text) < 1 << 31) + gzip.compress(text, mtime=0))
    key = hashlib.pbkdf2_hmac("sha1", password.encode(), datapackage._SALT, datapackage._ROUNDS, 32)
    path.write_bytes(aes.encrypt(plain, key, datapackage._START))
    notes.append("A package holds the answers but not the wording of the questions or the lists of answers. Whoever receives it needs the same project in Epi Info.")
    return notes
