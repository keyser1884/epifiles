"""Plain tables: CSV files and Excel workbooks with a row for each record and the questions' names along the top."""
from __future__ import annotations

import json
import re
import zipfile
from datetime import date, datetime, time
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from . import xlsx
from .model import Choice, Field, FileError, Form, Project, number, read_table
from .model import write_csv as write_rows
from .saving import _shape, as_text, columns, finite, one_table, without_numbering

# Columns that only make sense with a second file
_NEEDS_DICTIONARY = {"redcap_event_name", "redcap_repeat_instrument", "redcap_repeat_instance", "PARENT_KEY", "SubmissionDate", "_uuid", "_submission__uuid", "_submission_time"}
_ABOUT = ["form", "name", "question", "type", "page", "required", "lower", "upper"]
_LISTS = ["form", "name", "value", "label", "missing"]
_FORMS = ["form", "sheet", "title", "parent", "id", "parent_id", "keys"]


def make_form(name: str, fields: list[Field], rows: list[list]) -> Form:
    """A form whose records are numbered, unless it has a column that already does that."""
    names = [f.name for f in fields]
    if "_record" in names:
        unique = len({r[names.index("_record")] for r in rows}) == len(rows)
        return Form(name, [f for f in fields if f.name != "_record"], records=[dict(zip(names, r)) for r in rows], key_columns=["_record"], id_column="_record" if unique else None)
    return Form(name, fields, records=[dict(zip(names, r)) for r in rows])


def headings(head: list) -> list[str]:
    """A name for every column, all different."""
    out, taken, counts = [], set(), {}
    for i, h in enumerate(head, 1):
        base = name = as_text(h).strip() or f"Column {i}"
        while name.lower() in taken:
            n = counts[base] = counts.get(base, 1) + 1
            name = f"{base} ({n})"
        taken.add(name.lower())
        out.append(name)
    return out


def _guess(values: list[str]) -> tuple[str, list]:
    """What type a column of text is, and its values. Numbers with leading zeros are codes, so they stay as text."""
    said = [v for v in values if v is not None]
    for kind, looks, make in (("number", r"-?(0|[1-9]\d{0,14})(\.\d+)?([eE][+-]?\d+)?|-?\.\d+", number), ("date", r"\d{4}-\d\d-\d\d", date.fromisoformat),
                              ("datetime", r"\d{4}-\d\d-\d\d[ T]\d\d:\d\d(:\d\d(\.\d{3}|\.\d{6})?)?", datetime.fromisoformat), ("time", r"\d\d:\d\d(:\d\d)?", time.fromisoformat)):
        if said and all(re.fullmatch(looks, v, re.A) for v in said):
            try:
                return kind, [None if v is None else make(v) for v in values]
            except ValueError:
                pass
    if said and {v.lower() for v in said} <= {"true", "false"}:
        return "yes/no", [None if v is None else v.lower() == "true" for v in values]
    return "text", values


def read_csv(path, encoding: str | None = None) -> Project:
    path = Path(path)
    head, rows = read_table(path, encoding)
    if not head:
        raise FileError(f"{path.name} is empty.")
    if _NEEDS_DICTIONARY & set(head) and "_record" not in head:
        raise FileError(f"{path.name} doesn't say what its columns mean. Give the project's data dictionary as well if it came from REDCap, or the form if it came from ODK or KoboToolbox.")
    names, fields, made = headings(head), [], []
    for i, name in enumerate(names):
        kind, values = _guess([r[i] if r[i].strip() else None for r in rows])
        fields.append(Field(name, "", kind, page=1))
        made.append(values)
    project = Project(path, [make_form(path.stem, fields, [list(r) for r in zip(*made)])])
    project.format = "CSV"
    return project


def write_csv(project, path, form=None, deleted=False, labels=False):
    table = without_numbering(one_table(project, path, form, deleted), project)
    notes = []
    rows = table.records(True, labels)
    images = [f.name for f in table.fields if f.has_answer and any(isinstance(r[f.name], bytes) for r in rows)]
    notes += [f"{n} in {table.name} holds pictures, which were left out." for n in images]
    write_rows(path, [c for c in table._columns() if c not in images], rows)
    notes.append("CSV files hold the answers but not what the questions" + ("" if labels else " or codes") + " mean.")
    return notes


def read_xlsx(path) -> Project:
    path = Path(path)
    errors: dict = {}
    sheets = xlsx.read(path, errors=errors)
    project = Project(path)
    if [str(v) for v in (sheets.get("Forms") or [[]])[0]] == _FORMS and "Questions" in sheets and "Choices" in sheets:
        return _own(project, sheets)
    project.format = "Excel"
    for name, rows in sheets.items():
        rows = [r for r in rows if any(v is not None for v in r)]
        if not rows:
            continue
        width = max(map(len, rows))
        head, *rows = ([*r, *[None] * (width - len(r))] for r in rows)
        if _NEEDS_DICTIONARY & {str(h) for h in head}:
            raise FileError(f"{path.name} doesn't say what its columns mean. If it came from KoboToolbox, give the form as well.")
        fields, made = [], []
        for i, title in enumerate(headings(head)):
            values = [r[i] for r in rows]
            found = {_shape(v) for v in values if v is not None}
            if found == {"datetime"} and all(v is None or v.time() == time() for v in values):
                found, values = {"date"}, [v and v.date() for v in values]
            fields.append(Field(title, "", found.pop() if len(found) == 1 else "text", page=1))
            made.append(values)
        form = make_form(name, fields, [list(r) for r in zip(*made)])
        for i, n in sorted(errors.get(name, {}).items()):
            if i < len(fields):
                form.notes.append(f"{fields[i].name} has {n} {'cell' if n == 1 else 'cells'} with an error from Excel, such as #REF!, so {'it was' if n == 1 else 'they were'} left blank.")
        project.forms.append(form)
    if not project.forms:
        raise FileError(f"{path.name} is empty.")
    return project


def _own(project, sheets) -> Project:
    """A workbook that write_xlsx made, which has sheets that explain the others."""
    def table(name):
        head, *rows = sheets[name] or [[]]
        return [dict(zip(head, [*r, *[None] * (len(head) - len(r))])) for r in rows]

    try:
        about, lists = table("Questions"), table("Choices")
        for d in table("Forms"):
            fields = []
            for q in (q for q in about if q["form"] == d["form"]):
                choices = [Choice(c["value"], str(c["label"] or ""), bool(c["missing"])) for c in lists if c["form"] == d["form"] and c["name"] == q["name"]]
                fields.append(Field(q["name"], q["question"] or "", q["type"], q["page"] or 1, bool(q["required"]), lower=q["lower"], upper=q["upper"], details={"choices": choices} if choices else {}))
            kinds, keys = {f.name: f.type for f in fields}, json.loads(d["keys"] or "[]")
            dates = {k for k, kind in kinds.items() if kind == "date"}
            rows = table(d["sheet"])
            sheets[d["sheet"]] = None  # it isn't needed any more, and can be large
            for r in rows:
                r.pop(None, None)
                for k in dates & r.keys():
                    if isinstance(r[k], datetime):
                        r[k] = r[k].date()
            form = Form(d["form"], fields, None, "", d["parent"], rows, keys, d["id"], d["parent_id"])
            form.title = d["title"] or ""
            project.forms.append(form)
    except (KeyError, TypeError, ValueError, AttributeError):
        raise FileError(f"{project.path.name} was saved by this library, but it's been changed in a way that makes its sheets disagree.") from None
    project.format = "Excel"
    return project


_START = datetime(1899, 12, 30)
_STYLES = """<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><numFmts count="2"><numFmt numFmtId="164" formatCode="yyyy\\-mm\\-dd"/><numFmt numFmtId="165" formatCode="yyyy\\-mm\\-dd\\ hh:mm:ss"/></numFmts>
<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts><fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>
<borders count="1"><border/></borders><cellStyleXfs count="1"><xf numFmtId="0"/></cellStyleXfs><cellXfs count="5"><xf numFmtId="0"/><xf numFmtId="164" applyNumberFormat="1"/><xf numFmtId="165" applyNumberFormat="1"/><xf numFmtId="21" applyNumberFormat="1"/><xf numFmtId="0" fontId="1" applyFont="1"/></cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>"""


_DIGITS = 10**15 - 1


def _cell(v, style="") -> str:
    if v is None or v == "":
        return "<c/>"
    if isinstance(v, bool):
        return f'<c t="b"><v>{int(v)}</v></c>'
    if isinstance(v, (int, float)):
        return f"<c><v>{v!r}</v></c>"
    if isinstance(v, time):
        return f'<c s="3"><v>{(v.hour * 3600 + v.minute * 60 + v.second + v.microsecond / 1e6) / 86400!r}</v></c>'
    if isinstance(v, date):
        whole = v if isinstance(v, datetime) else datetime(v.year, v.month, v.day)
        gap = whole - _START
        n = gap.days - (gap.days < 61) + (gap.seconds + gap.microseconds / 1e6) / 86400
        return f'<c s="{2 if isinstance(v, datetime) else 1}"><v>{int(n) if n.is_integer() else repr(n)}</v></c>'
    s = re.sub(r"_(?=x[0-9A-Fa-f]{4}_)", "_x005F_", v)
    s = re.sub(r"[\x00-\x08\x0b-\x1f\ud800-\udfff\ufffe\uffff]", lambda m: f"_x{ord(m[0]):04X}_", s)
    return f'<c t="inlineStr"{style}><is><t xml:space="preserve">{escape(s)}</t></is></c>'


def _for_excel(v):
    """Excel has no dates before 1900, and only keeps 15 digits."""
    if isinstance(v, float) and v - v != 0:
        return None
    if isinstance(v, int) and abs(v) > _DIGITS or isinstance(v, date) and v.year < 1900 or v is not None and not isinstance(v, (str, int, float, date, time)):
        return as_text(v)
    return v


def write_xlsx(project, path, deleted=False):
    notes, sheets, taken = [], [], {"forms", "questions", "choices"}
    forms, about, lists = [_FORMS], [_ABOUT], [_LISTS]
    for t in project.tables_to_save(deleted):
        name = base = re.sub(r"[\[\]:*?/\\\x00-\x1f\ud800-\udfff\ufffe\uffff]", "_", t.name).strip("'")[:31] or "Form"
        n = 1
        while name.lower() in taken:
            n += 1
            name = base[: 30 - len(str(n))] + f"_{n}"
        taken.add(name.lower())
        cols = columns(t, notes, gaps=True)
        # Unlike most formats, a column here can have cells of different types
        rows = t.records(True)
        finite(cols, t, notes, labels=True)
        for c in cols:
            if any(isinstance(r[c.name], int) and abs(r[c.name]) > _DIGITS for r in rows):
                notes.append(f"{c.name} in {t.name} has numbers longer than the 15 digits Excel keeps, so those were written as text.")
            if any(isinstance(r[c.name], (datetime, time)) and r[c.name].microsecond % 1000 for r in rows):
                notes.append(f"{c.name} in {t.name} has times that Excel rounds to a thousandth of a second.")
        body = [[c.name for c in cols]]
        for i, r in enumerate(rows):
            body.append([_for_excel(r[c.name].replace(tzinfo=None) if isinstance(r[c.name], (datetime, time)) else r[c.name]) for c in cols])
        if len(body) > 1_048_576 or len(cols) > 16_384:
            raise FileError(f"{t.name} is too big for an Excel sheet.")
        long = sum(isinstance(v, str) and len(v) > 32_767 for r in body for v in r)
        if long:
            notes.append(f"{long} answers in {t.name} are longer than Excel's limit of 32,767 characters, and were cut short.")
            body = [[v[:32_767] if isinstance(v, str) else v for v in r] for r in body]
        if any(isinstance(v, date) and v.year < 1900 for c in cols for v in c.values):
            notes.append(f"{t.name} has dates before 1900, which Excel doesn't have, so they were written as text.")
        sheets.append((name, body))
        keys = [k for k in t.key_columns if any(c.name == k for c in cols)]
        forms.append([t.name, name, t.title, t.parent, *(k if any(c.name == k for c in cols) else None for k in (t.id_column, t.parent_column)), json.dumps(keys, ensure_ascii=False)])
        about += [[t.name, f.name, f.prompt, f.type, f.page, f.required, f.lower, f.upper] for f in t.fields if not f.has_answer or any(c.name == f.name for c in cols)]
        lists += [[t.name, f.name, _for_excel(c.value), c.label, c.missing] for f in t.fields if f.has_answer for c in t.choices(f.name)]
    notes = [n for n in notes if "more than one type" not in n]
    write_workbook(path, sheets + [("Forms", forms), ("Questions", about), ("Choices", lists)])
    return notes


def write_workbook(path, sheets: list[tuple[str, list[list]]]):
    """Sheets with a name and rows of cells. The first row is the headings."""
    space, kind = "http://schemas.openxmlformats.org/spreadsheetml/2006/main", "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    top = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", top + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                   '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
                   + "".join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>' for i in range(1, len(sheets) + 1)) + "</Types>")
        z.writestr("_rels/.rels", top + f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="{kind}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        z.writestr("xl/workbook.xml", top + f'<workbook xmlns="{space}" xmlns:r="{kind}"><sheets>' + "".join(f'<sheet name={quoteattr(n)} sheetId="{i}" r:id="rId{i}"/>' for i, (n, _) in enumerate(sheets, 1)) + "</sheets></workbook>")
        z.writestr("xl/_rels/workbook.xml.rels", top + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   + "".join(f'<Relationship Id="rId{i}" Type="{kind}/worksheet" Target="worksheets/sheet{i}.xml"/>' for i in range(1, len(sheets) + 1)) + f'<Relationship Id="rId{len(sheets) + 1}" Type="{kind}/styles" Target="styles.xml"/></Relationships>')
        z.writestr("xl/styles.xml", top + _STYLES)
        for i, (_, body) in enumerate(sheets, 1):
            with z.open(f"xl/worksheets/sheet{i}.xml", "w", force_zip64=True) as f:
                f.write((top + f'<worksheet xmlns="{space}"><sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews><sheetData>').encode())
                for n, r in enumerate(body):
                    f.write(("<row>" + "".join(_cell(v, "" if n else ' s="4"') for v in r) + "</row>").encode())
                f.write(b"</sheetData></worksheet>")


