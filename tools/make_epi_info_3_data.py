"""Makes tests/data/epiinfo3.mdb, an invented Epi Info 3 project in Access 97 format, and the answers Jet gives for it.

Windows only, and only needed to change the test data: python tools/make_epi_info_3_data.py
"""
import json
import random
import re
import subprocess
import tempfile
from pathlib import Path

from compare_access_97 import POWERSHELL, ROOT, jet
from answers import digest

DATA = ROOT / "tests" / "data"
VIEW = ("PageNumber short, Name text(64), Prompt memo, Type text(20), Index long, Dsize double, Fsize double, Formatstring text(255), Plocx double, Plocy double, Flocx double, Flocy double, "
        "Taborder short, Pfont text(64), Pfontsize single, Pfonttype text(64), Ffont text(64), Ffontsize single, Ffonttype text(64), Lists memo, Checkcode memo, Database text(255), Datafield text(64), Datatable text(64)")


def quote(v):
    if v is None:
        return "null"
    if isinstance(v, str) and re.fullmatch(r"#[\d :-]+#", v):  # a date
        return v
    return "'" + v.replace("'", "''") + "'" if isinstance(v, str) else str(v)


def create(table, columns):
    """Every name is in brackets, since several are words that Jet keeps for itself."""
    return f"create table [{table}] ({', '.join('[{}] {}'.format(*c.split(' ', 1)) for c in columns.split(', '))})"


def insert(table, **values):
    return f"insert into [{table}] ({', '.join(f'[{k}]' for k in values)}) values ({', '.join(map(quote, values.values()))})"


def field(view, page, order, name, kind, prompt="", lists="", shown=None, table="DATA2", **more):
    where = dict(Plocx=5, Plocy=10 * order, Flocx=30, Flocy=10 * order, Dsize=0.25, Fsize=0.03)
    return insert(view, PageNumber=page, Name=name, Type=kind, Prompt=prompt or name, Lists=lists, Formatstring=shown, Taborder=order, **{"Datatable": table, **where, **more})


def link(view, name, table):
    return insert(view, PageNumber=0, Name=name, Type="SOURCE", Database="C:\\old\\copy.mdb", Datatable=table)


def project():
    v, w = "viewCases", "viewContacts"
    yield create(v, VIEW)
    yield create(w, VIEW)
    yield insert(v, PageNumber=0, Name="GENERAL", Type="", Formatstring="Epi Info 2000, Version 3.3", Datatable="DATA2")
    yield insert(v, PageNumber=0, Name="VIEW", Type="", Checkcode="ASSIGN Seen = SYSTEMDATE")
    yield insert(v, PageNumber=-1, Name="Person", Type="Background")
    yield insert(v, PageNumber=-2, Name="Illness", Type="Background")
    for name, table in [("DATA1", "OldCases"), ("DATA2", "Cases"), ("DATA3", "CasesMore"), ("CODE1", "codeSex"), ("CODE2", "codeTown"), ("RELVIEW1", "viewGone"), ("RELVIEW2", "viewContacts")]:
        yield link(v, name, table)
    yield field(v, 1, 0, "Title", "TEXTONLY", "Case details", table="")
    yield field(v, 1, 2, "Surname", "UPPERCASE", lists="M", shown="20")
    yield field(v, 1, 1, "CaseNo", "AUTOIDNUM", lists="N")
    yield field(v, 1, 3, "Sex", "COMBO", lists="W(CODE1,Sex)", shown="1")
    yield field(v, 1, 4, "Town", "COMBO", lists="RC(CODE2,Town*Town , Region*Region)")
    yield field(v, 1, 5, "Region", "TEXTBOX", lists="R", shown="0")
    yield field(v, 1, 6, "Age", "NUMBER", lists="MG[0,120]", shown="###;###")
    yield field(v, 1, 7, "Who", "GROUP", lists=" Surname; Sex; Age;", Plocx=2, Plocy=4, Flocx=0.5, Flocy=0.4)
    yield field(v, 2, 1, "Onset", "DATE", shown="##-##-####;DD-MM-YYYY", table="DATA3")
    yield field(v, 2, 2, "At", "TIME", shown="##-##-##;HH:MM:SS", table="DATA3")
    yield field(v, 2, 3, "Fever", "CHECKBOX", table="DATA3")
    yield field(v, 2, 4, "Died", "YES/NO", table="DATA3", Checkcode="GOTO Outcome")
    yield field(v, 2, 5, "Outcome", "OPTFRAME", lists="Home,;Hospital,;Not known", table="DATA3")
    yield field(v, 2, 6, "Notes", "MULTILINE", table="DATA3", Datafield="NotesText")
    yield field(v, 2, 7, "See", "RELATE", lists="Many", table="RELVIEW2", Pfonttype="RELVIEW2")
    yield field(v, 2, 8, "Lost", "TEXTBOX", table="DATA3")
    yield field(v, 2, 9, "Next", "COMMANDBUTTON")
    yield field(v, 2, 10, "Meals", "GRID")
    yield link(w, "DATA1", "Contacts")
    yield field(w, 1, 1, "Name", "TEXTBOX", table="DATA1")
    yield create("codeSex", "Sex text(10)")
    yield create("codeTown", "Town text(30), Region text(30)")
    yield from (insert("codeSex", Sex=s) for s in ("Female", "Male"))
    yield from (insert("codeTown", Town=t, Region=r) for t, r in [("Zürich", "ZH"), ("Genève", "GE")])
    yield create("Programs", "Name text(50), Content memo")
    yield insert("Programs", Name="Means", Content="READ 'x.mdb':viewCases")
    yield create("Cases", "CaseNo long, Surname text(20), Sex text(10), Town text(30), Region text(30), Age double, UniqueKey long, RECSTATUS short")
    yield create("CasesMore", "Onset datetime, At datetime, Fever bit, Died byte, Outcome text(20), NotesText memo, UniqueKey long")
    yield create("Contacts", "Name text(50), UniqueKey long, FKEY long, Recstatus short")
    yield insert("Cases", CaseNo=1, Surname="ÅBERG", Sex="Female", Town="Zürich", Region="ZH", Age=34, UniqueKey=1, RECSTATUS=1)
    yield insert("Cases", CaseNo=2, Surname="DELETED", UniqueKey=2, RECSTATUS=0)
    yield insert("Cases", CaseNo=3, Surname="O'NEILL", Age=0.5, UniqueKey=3, RECSTATUS=1)
    yield insert("Cases", CaseNo=4, Surname="NO SECOND PAGE", UniqueKey=4, RECSTATUS=1)
    yield insert("CasesMore", Onset="#2009-03-14#", At="#1899-12-30 13:45:10#", Fever=-1, Died=1, Outcome="Hospital", NotesText="long note " * 500, UniqueKey=1)
    yield insert("CasesMore", Fever=0, UniqueKey=2)
    yield insert("CasesMore", Fever=0, Died=0, UniqueKey=3)
    yield insert("CasesMore", Fever=0, UniqueKey=99)
    yield insert("Contacts", Name="Ann", UniqueKey=1, FKEY=3, Recstatus=1)


def awkward():
    """Rows of every length up to the most a page holds, since Access 97 stores positions beyond 256 bytes in an odd way."""
    r = random.Random(1)
    yield create("Lengths", "Id long, Doomed text(10), A text(255), Yes_ bit, B text(255), Cash currency, C text(255), D memo, E text(255), F text(255), G text(255), Small byte, Moment datetime, Half single, Whole short")
    letters = "abcdefghij Ünïcödé €‘’ ŠšŽž ß"
    text = lambda n: "".join(r.choice(letters) for _ in range(n))  # noqa: E731
    for i in range(420):
        sizes = [min(255, max(0, i * 3 // (k + 1) - 60 * k + r.randrange(9))) for k in range(6)]
        r.shuffle(sizes)
        a, b, c, e, f, g = (text(n).strip() or None if n else r.choice([None, ""]) for n in sizes)
        yield insert("Lengths", Id=i, Doomed="gone", A=a, Yes_=-(i % 2), B=b, Cash=r.randrange(-10**9, 10**9) / 10000, C=c, D=r.choice([None, "x", text(300), text(2500), text(7000) if i % 40 == 0 else "y"]),
                     E=e, F=f, G=g, Small=i % 256, Moment=r.choice([None, "#1854-08-31 06:30:00#", "#2026-12-30 23:59:59#", "#1899-12-29 18:00:00#"]), Half=r.random(), Whole=-i)
    # Every row length from just under 256 and 512 bytes to just over
    yield create("Edges", "Id long, A text(255), B text(255), C text(255)")
    for i, size in enumerate([*range(230, 275), *range(485, 535)]):
        parts = [size // 3 + (size % 3 > k) for k in range(3)]
        yield insert("Edges", Id=i, A="a" * parts[0], B="b" * parts[1], C="\x81\x9d" + "c" * (parts[2] - 2))
    yield f"update Lengths set G = '{'grown ' * 40}' where Id mod 13 = 0 and Id < 200"
    yield "delete from Lengths where Id mod 11 = 3"
    yield "alter table Lengths drop column Doomed"
    yield "alter table Lengths add column Later text(30)"
    yield "alter table Lengths add column LaterYes bit"
    yield "update Lengths set Later = 'added', LaterYes = true where Id mod 5 = 0"


def make(path, statements, password=""):
    path.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        sql = Path(folder) / "make.sql"
        sql.write_text("\n".join(statements), encoding="utf-8")
        r = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", Path(__file__).with_name("make_access_97.ps1"), path, sql, password], capture_output=True, text=True)
    if r.returncode or r.stderr:
        raise SystemExit(r.stderr or r.stdout)


if __name__ == "__main__":
    make(DATA / "epiinfo3.mdb", [*project(), *awkward()])
    make(DATA / "password97.mdb", ["create table T (A text(5))", "insert into T values ('in')"], "letmein")
    answers = {t: [len(rows), digest(rows)] for t, rows in jet(DATA / "epiinfo3.mdb").items()}
    (DATA / "answers97.json").write_text(json.dumps(answers, indent=1), encoding="utf-8")
    print({t: n for t, (n, _) in answers.items()})
