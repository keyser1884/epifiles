"""Makes tests/data: awkward databases, and the answers Microsoft's Access driver gives for them and for CDC's samples.

Windows only, and only needed to change the test data: python tools/make_test_data.py PATH_TO_EPI_INFO_SOURCE
"""
import datetime
import json
import random
import shutil
import sys
import uuid
from decimal import Decimal
from pathlib import Path

import pyodbc

ROOT = Path(__file__).parents[1]
DATA = ROOT / "tests" / "data"
sys.path.insert(0, str(ROOT / "tests"))
from answers import digest  # noqa: E402

SAMPLES = ["Projects/EColi/EColi.mdb", "Projects/EColi/EColi.prj", "Projects/Nutrition/Nutrition.mdb", "Projects/JohnSnow/JohnSnow.mdb", "Projects/Sample/SampleDB.db"]


def connect(path, password="", exclusive=False):
    return pyodbc.connect(f"DRIVER={{Microsoft Access Driver (*.mdb, *.accdb)}};DBQ={path};PWD={password};ExtendedAnsiSQL=1;Exclusive={int(exclusive)}", autocommit=True)


def awkward(path):
    """Everything about the format that CDC's samples don't exercise."""
    r = random.Random(1)
    with connect(path) as c:
        c.execute("create table Mixed (Id long, Doomed text(20), Small byte, Whole short, Cash currency, Single_ real, Exact decimal(18,4), Unique_ guid, Yes_ bit, Moment datetime, Words text(255), Story memo, Picture longbinary)")
        c.execute("create table Empty_ (Id long, Words text(50))")
        c.execute("create table OnlyNumbers (Id long, Amount double)")
        words = ["", "plain", "Ünïcödé", "Борщ", "食中毒", "mixed Борщ and plain", "ends in 毒", "emoji 🦠", "tab\tand\nline", "x" * 255, "é" * 255, "Ā" * 200, "a\u0100b\u0100c"]
        dates = [datetime.datetime(*d) for d in [(1854, 8, 31, 6, 30), (1899, 12, 29, 18, 0), (1899, 12, 30), (1899, 12, 31, 12), (1800, 3, 1), (2026, 12, 30, 23, 59, 59), (9998, 12, 31), (1899, 12, 30, 13, 45)]]
        for i in range(150):
            blank = lambda v: None if r.random() < 0.15 else v  # noqa: E731
            c.execute("insert into Mixed values (?,?,?,?,?,?,?,?,?,?,?,?,?)", i, "gone", blank(r.randrange(256)), blank(r.randrange(-32768, 32768)), blank(Decimal(r.randrange(-10**9, 10**9)) / 10000),
                      blank(r.random() * 1000), blank(Decimal(r.randrange(-10**15, 10**15)) / 10000), blank("{" + str(uuid.UUID(int=r.getrandbits(128))) + "}"), r.random() < 0.5, blank(dates[i % len(dates)]),
                      blank(words[i % len(words)]), blank(words[i % len(words)] * r.choice([1, 3, 40, 600])), blank(r.randbytes(r.choice([1, 50, 3000, 9000] if i % 10 else [20000]))))
            if i < 60:
                c.execute("insert into OnlyNumbers values (?, ?)", i, blank(r.random()))
        # Rows that have to move because they grew, rows deleted, and columns removed and added later
        for i in range(0, 150, 7):
            c.execute("update Mixed set Words = ? where Id = ?", "grown " * 40, i)
        c.execute("delete from Mixed where Id mod 11 = 3")
        c.execute("alter table Mixed drop column Doomed")
        c.execute("alter table Mixed add column Later text(30)")
        c.execute("alter table Mixed add column LaterYes bit")
        c.execute("update Mixed set Later = 'added', LaterYes = true where Id mod 5 = 0")


def grids(path):
    """Fills in a grid, a related form, a deleted record and a page with nothing stored, in CDC's Nutrition sample."""
    with connect(path) as c:
        form, visits = "Nutrition", "PatientVisits"
        ids = [x[0] for x in c.execute(f"select GlobalRecordId from {form} order by UniqueKey")]
        c.execute(f"update {form} set RecStatus = 0 where GlobalRecordId = ?", ids[0])
        page = c.execute("select PageId from metaPages where ViewId = 2").fetchone()[0]
        orphan = c.execute(f"select top 1 GlobalRecordId from {visits} order by UniqueKey").fetchone()[0]
        c.execute(f"delete from {visits}{page} where GlobalRecordId = ?", orphan)

        c.execute("insert into metaFields (Name, PromptText, FieldTypeId, ViewId, PageId, TabIndex) values ('Doses', 'Doses given', 16, 1, 1, 99)")
        n = c.execute("select FieldId from metaFields where Name = 'Doses'").fetchone()[0]
        for i, (name, kind) in enumerate([("RecStatus", 22), ("FKEY", 24), ("GivenOn", 7), ("Drug", 1), ("Finished", 11)]):
            c.execute("insert into metaGridColumns ([Name], [Text], FieldTypeId, FieldId, [Position], [Width]) values (?, ?, ?, ?, ?, 50)", name, name, kind, n, i)
        c.execute(f"create table {form}1Doses (UniqueKey counter, UniqueRowId text(255), GlobalRecordId text(255), RecStatus short, FKEY text(255), GivenOn datetime, Drug text(50), Finished byte)")
        for status, day, drug, done in [(1, 3, "Zinc", 1), (1, 9, "ORS", 0), (0, 10, "Mistake", 1), (1, 12, None, None)]:
            c.execute(f"insert into {form}1Doses (GlobalRecordId, RecStatus, FKEY, GivenOn, Drug, Finished) values (?,?,?,?,?,?)", str(uuid.UUID(int=day)), status, ids[1], datetime.datetime(2026, 5, day), drug, done)


def main(source):
    core = next(Path(source).rglob("Epi.Core/Projects")).parent
    shutil.rmtree(DATA, ignore_errors=True)
    DATA.mkdir(parents=True)
    for s in SAMPLES:
        shutil.copy(core / s, DATA)
    empty = core.parent / "Epi.Data.Office" / "Resources"
    for made, start in [("awkward.mdb", "Access2003.mdb"), ("awkward.accdb", "Access2007.accdb")]:
        shutil.copy(empty / start, DATA / made)
        awkward(DATA / made)
    shutil.copy(DATA / "Nutrition.mdb", DATA / "grids.mdb")
    grids(DATA / "grids.mdb")
    shutil.copy(empty / "Access2003.mdb", DATA / "password.mdb")
    with connect(DATA / "password.mdb", exclusive=True) as c:
        c.execute("create table Secret (Id long, Words text(50))")
        c.execute("insert into Secret values (1, 'quiet')")
        c.execute("alter database password [letmein] NULL")
    answers = {}
    for path in sorted([*DATA.glob("*.mdb"), *DATA.glob("*.accdb")]):
        with connect(path, "letmein" if path.stem == "password" else "") as c:
            for name in [t.table_name for t in c.cursor().tables(tableType="TABLE")]:
                q = c.cursor().execute(f"select * from [{name}]")
                columns = [d[0] for d in q.description]
                rows = [dict(zip(columns, r)) for r in q.fetchall()]
                answers.setdefault(path.name, {})[name] = [len(rows), digest(rows)]
    (DATA / "answers.json").write_text(json.dumps(answers, indent=1), encoding="utf-8")
    print({k: len(v) for k, v in answers.items()}, sum(p.stat().st_size for p in DATA.iterdir()) // 1024, "KB")


if __name__ == "__main__":
    main(sys.argv[1])
