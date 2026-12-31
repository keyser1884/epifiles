"""Projects from Epi Info 3, which called itself Epi Info 2000 at first. They are Access databases.

Each form is described by a table whose name starts with view. It has a row for every field, page and link. Links are
rows such as DATA1, CODE1 and RELVIEW1, and name the tables holding the records, a list of answers, or a related form.
"""
from __future__ import annotations

import re

from .epiinfo7 import answer
from .model import Choice, Field, FileError, Form as BaseForm, Project as BaseProject

TYPES = {"autoidnum": "number", "textbox": "text", "text": "text", "textonly": "label", "uppercase": "uppercase", "multiline": "multiline", "number": "number", "phonenumber": "phone", "date": "date",
         "time": "time", "datetime": "datetime", "checkbox": "checkbox", "yes/no": "yes/no", "optframe": "option", "commandbutton": "button", "image": "image", "mirror": "mirror", "grid": "grid",
         "relate": "relate", "group": "group"}
_NEEDED = {"PageNumber", "Name", "Prompt", "Type", "Lists", "Datatable"}


def _views(db) -> list[str]:
    return [t for t in db.tables if t.lower().startswith("view") and _NEEDED <= {c.name for c in db.columns(t)}] if hasattr(db, "columns") else []


def is_project(db) -> bool:
    return "metaViews" not in db and bool(_views(db))


class Form(BaseForm):
    """A form, which Epi Info also calls a view. In a related form, FKEY is the UniqueKey of the record it belongs to."""

    key_columns = ["UniqueKey", "FKEY", "RecStatus"]
    id_column, parent_column = "UniqueKey", "FKEY"
    reads_grids = False

    def __init__(self, db, name: str, rows: list[dict]):
        self._db = db
        self._links = {r["Name"].upper(): r for r in rows if r["PageNumber"] == 0 and r["Name"]}
        fields = [_field(r, self._links) for r in rows if (r["PageNumber"] or 0) > 0 and r["Name"] and r["Type"]]
        fields.sort(key=lambda f: (f.page, f.details.get("Taborder") or 0))
        names = {-r["PageNumber"]: r["Name"] or "" for r in rows if (r["PageNumber"] or 0) < 0}
        pages = [names.get(n, "") for n in range(1, max([1, *names, *(f.page for f in fields)]) + 1)]
        code = [f"* {r['Name']}\n{r['Checkcode'].strip()}" for r in rows if (r.get("Checkcode") or "").strip()]
        super().__init__(name, fields, pages, "\n\n".join(code))

    def _tables(self) -> dict[str, str]:
        """The tables that hold the records, by the name of the link to each. Links left over from old copies are ignored."""
        used = {(f.details["Datatable"] or "").upper() for f in self.fields if f.has_answer}
        return {k: r["Datatable"] for k, r in self._links.items() if k in used and re.fullmatch(r"DATA\d+", k) and r["Datatable"]}

    @property
    def has_records(self) -> bool:
        return any(t in self._db for t in self._tables().values())

    def _read(self, deleted: bool) -> list[dict]:
        tables, out, dropped = self._tables(), {}, set()
        self.problems += [f"{f.name} is a grid, and grids in Epi Info 3 projects aren't read." for f in self.fields if f.type == "grid"]
        fields = [f for f in self.fields if f.has_answer]
        found = {f.name: False for f in fields}
        for n, table in enumerate(dict.fromkeys(tables.values())):
            if table not in self._db:
                self.problems.append(f"There is no table called {table} in this file. Either nothing was entered, or the records are in another file.")
                continue
            columns = {c.name.lower() for c in self._db.columns(table)}
            here = [(f, column) for f in fields if (column := (f.details.get("Datafield") or f.name).lower()) in columns and tables.get((f.details["Datatable"] or "").upper(), table) == table]
            for f, _ in here:
                found[f.name] = True
            if "uniquekey" not in columns:
                self.problems.append(f"{table} has no UniqueKey, so its records can't be told apart and weren't read.")
                continue
            seen = set()
            for row in self._db.rows(table):
                row = {k.lower(): v for k, v in row.items()}
                key = row["uniquekey"]
                if key in seen:
                    self.problems.append(f"{table} has more than one record with the UniqueKey {key}. Only the first was read.")
                    continue
                seen.add(key)
                if key in dropped:
                    continue
                if key not in out:
                    if n:
                        self.problems.append(f"{table} has answers for a record that isn't in the form's first table: {key}.")
                        continue
                    status = row.get("recstatus")
                    if status == 0 and not deleted:
                        dropped.add(key)
                        continue
                    out[key] = {"UniqueKey": key, "FKEY": row.get("fkey"), "RecStatus": status, **{f.name: None for f in fields}}
                for f, column in here:
                    out[key][f.name] = answer(f.type, row[column])
        if out:
            self.problems += [f"There is no column for {name}." for name, ok in found.items() if not ok]
        return list(out.values())

    def grid(self, name: str) -> list[dict]:
        if self[name].type != "grid":
            return super().grid(name)
        raise FileError("Grids in Epi Info 3 projects aren't read.")

    def choices(self, name: str) -> list[Choice]:
        f = self[name]
        if f.type == "option":
            return [Choice(x, x) for x in f.details["options"]]
        if not f.choices_table or f.choices_table not in self._db:
            return []
        column = next((c.name for c in self._db.columns(f.choices_table) if c.name.lower() == (f.choices_column or "").lower()), None)
        return [Choice(str(r[column]), str(r[column])) for r in self._db.rows(f.choices_table) if r[column] is not None] if column else []


class Project(BaseProject):
    """An Epi Info 3 project."""

    format = "Epi Info 3"

    def __init__(self, path, db):
        super().__init__(path)
        self._db = db
        try:
            self.forms = [Form(db, t[4:], db.rows(t)) for t in _views(db)]
        except (KeyError, TypeError, AttributeError):
            raise FileError(f"{self.path.name} is damaged, or its forms are stored in a way this library doesn't know.") from None
        for form in self.forms:
            for f in form.fields:
                if f.related_form in {x.name for x in self.forms} - {form.name}:
                    child = self[f.related_form]
                    child.parent = child.parent or form.name

    @property
    def tables(self) -> list[str]:
        """Every table in the database, including any that don't belong to a form."""
        return list(self._db.tables)

    def table(self, name: str) -> list[dict]:
        """A table exactly as it's stored."""
        return self._db.rows(name)

    @property
    def programs(self) -> dict[str, str]:
        """Saved Analysis programs."""
        return {p["Name"]: p["Content"] or "" for p in self._db.rows("Programs")} if "Programs" in self._db else {}


def _field(r: dict, links: dict) -> Field:
    kind, lists, shown = r["Type"].lower(), (r["Lists"] or "").strip(), r.get("Formatstring") or ""
    linked = lambda name: (links.get((name or "").strip().upper()) or {}).get("Datatable") or None  # noqa: E731
    # Such as MW(CODE1,Sex): letters for the settings, then the link to a list and its columns, or a range in brackets
    flags, inside = re.match(r"([^(\[]*)(?:\((.*)\))?", lists, re.S).groups()
    flags = flags.upper() if kind not in ("group", "optframe", "relate") else ""
    limits = re.search(r"G\[([^,\]]*),([^\]]*)\]", lists, re.I) if kind not in ("group", "optframe") else None
    table = column = None
    if kind == "combo":
        kind = "legal values" if "W" in flags else "codes" if "C" in flags else "comment legal"
        parts = (inside or "").split(",")
        table, column = linked(parts[0]), parts[1].split("*")[-1].strip() if len(parts) > 1 else None
    else:
        kind = TYPES.get(kind, f"unknown ({r['Type']})")
    details = dict(r)
    if kind == "option":
        details["options"] = [x.replace(",", "").strip() for x in lists.split(";") if x.strip(" ,")]
    box = (r.get("Plocx"), r.get("Plocy"), r.get("Flocx"), r.get("Flocy")) if kind == "group" else (r.get("Flocx"), r.get("Flocy"), r.get("Dsize"), r.get("Fsize"))
    related = linked(r["Datatable"]) or linked(r.get("Pfonttype")) if kind == "relate" else None
    return Field(name=r["Name"], prompt=r["Prompt"] or "", type=kind, page=r["PageNumber"], required="M" in flags, read_only="N" in flags, repeat_last="R" in flags,
                 lower=limits and limits[1].strip() or None, upper=limits and limits[2].strip() or None, pattern=shown.split(";")[-1] or None if kind in ("number", "phone", "date", "time", "datetime") else None,
                 max_length=int(shown) if kind in ("text", "uppercase") and shown.isdigit() and int(shown) else None, choices_table=table, choices_column=column,
                 members=[x.strip() for x in lists.split(";") if x.strip()] if kind == "group" else [], related_form=related[4:] if related and related.lower().startswith("view") else None,
                 position=(box[0] / 100, box[1] / 100, *box[2:]) if None not in box else None, details=details)
