import csv
import datetime
import json
import shutil
import struct
from pathlib import Path

import pytest
from answers import as_the_driver_does, digest

import epifiles
from epifiles.__main__ import main

DATA = Path(__file__).parent / "data"
ANSWERS = json.loads((DATA / "answers.json").read_text(encoding="utf-8"))
TABLES = [(f, t) for f, tables in ANSWERS.items() for t in tables]


@pytest.fixture(scope="module")
def opened():
    return {f: epifiles.AccessFile(DATA / f, "letmein" if f == "password.mdb" else None) for f in ANSWERS}


@pytest.mark.parametrize("file, table", TABLES)
def test_same_as_microsofts_driver(opened, file, table):
    rows = as_the_driver_does(opened[file], table, opened[file].rows(table))
    assert [len(rows), digest(rows)] == ANSWERS[file][table]


def test_same_tables(opened):
    for file, tables in ANSWERS.items():
        assert set(opened[file].tables) == set(tables)


def test_password():
    with pytest.raises(epifiles.PasswordError, match="has a password"):
        epifiles.AccessFile(DATA / "password.mdb")
    with pytest.raises(epifiles.PasswordError, match="isn't the password"):
        epifiles.AccessFile(DATA / "password.mdb", "wrong")


def test_encrypted_file_does_not_ask_for_a_password(tmp_path):
    data = bytearray((DATA / "awkward.accdb").read_bytes())
    data[0x299:0x29D] = b"\x8f\x03\x04\x00"  # as Access 2007 and 2013 write it
    (tmp_path / "encrypted.accdb").write_bytes(data)
    for password in (None, "right or wrong"):
        with pytest.raises(epifiles.FileError, match="encrypted") as e:
            epifiles.AccessFile(tmp_path / "encrypted.accdb", password)
        assert not isinstance(e.value, epifiles.PasswordError)


def test_form():
    p = epifiles.open(DATA / "EColi.prj")
    form = p["foodhistory"]
    assert [f.name for f in p.forms] == ["FoodHistory", "FoodHistory_NoCheckCode"]
    assert len(form.pages) == 2 and "Field DOB" in form.check_code
    ill = form["ILL"]
    assert (ill.type, ill.prompt, ill.page) == ("yes/no", "Was the patient ill?", 1)
    assert (form["DateofInterview"].lower, form["DateofInterview"].upper) == ("01-15-2011", "12-31-2012")
    assert form.choices("Sex") == [epifiles.Choice(x, x) for x in ("F-Female", "M-Male", "U-Unknown")]
    records = form.records()
    assert len(records) == 359 and not form.problems
    first = next(r for r in records if r["CaseID"] == 247)
    assert (first["LastName"], first["ILL"], first["OnsetDate"], first["Fever"], first["Vomiting"]) == ("Jackson", True, datetime.date(2011, 5, 4), True, False)
    assert not p["FoodHistory_NoCheckCode"].has_records and p["FoodHistory_NoCheckCode"].records() == []


def test_related_forms_grids_and_deleted_records():
    p = epifiles.open(DATA / "grids.mdb")
    parents, visits = p["Nutrition"], p["PatientVisits"]
    assert parents["Visits"].related_form == "PatientVisits" and visits.is_related
    assert (len(parents.records()), len(parents.records(deleted=True))) == (2, 3)
    everyone = {r["GlobalRecordId"] for r in parents.records(deleted=True)}
    assert len(visits.records()) == 11 and {r["FKEY"] for r in visits.records()} <= everyone
    assert visits.problems == ["1 records have nothing stored for page 1."]
    doses = parents.grid("Doses")
    assert [(d["GivenOn"], d["Drug"], d["Finished"]) for d in doses] == [(datetime.date(2026, 5, 3), "Zinc", True), (datetime.date(2026, 5, 9), "ORS", False), (datetime.date(2026, 5, 12), None, None)]
    assert {d["FKEY"] for d in doses} <= everyone
    with pytest.raises(ValueError):
        parents.grid("Visits")


def test_sqlite_project():
    p = epifiles.open(DATA / "SampleDB.db")
    oswego = p["Oswego"].records()
    assert len(oswego) == 75 and sum(r["ILL"] for r in oswego) == 46
    vanilla = [r for r in oswego if r["VANILLA"]]
    assert (len(vanilla), sum(r["ILL"] for r in vanilla)) == (54, 43)  # the published attack rate for the ice cream
    assert any(isinstance(r["DATEONSET"], datetime.datetime) for r in oswego)


def test_frame_and_csv(tmp_path, capsys):
    form = epifiles.open(DATA / "EColi.mdb")["FoodHistory"]
    frame = form.to_frame()
    assert frame.shape[0] == 359 and list(frame)[:4] == ["GlobalRecordId", "FKEY", "UniqueKey", "RecStatus"]
    assert main([str(DATA / "grids.mdb"), str(tmp_path)]) == 0
    assert "Nutrition: 1 pages" in capsys.readouterr().out
    with open(tmp_path / "Nutrition_Doses.csv", encoding="utf-8-sig", newline="") as f:
        assert [r["Drug"] for r in csv.DictReader(f)] == ["Zinc", "ORS", ""]


def test_never_changes_the_file(tmp_path):
    for name in ("EColi.mdb", "SampleDB.db"):
        copy = tmp_path / name
        shutil.copy(DATA / name, copy)
        epifiles.open(copy).export(tmp_path / "out")
        assert copy.read_bytes() == (DATA / name).read_bytes()
        assert {p.name for p in tmp_path.iterdir()} <= {"EColi.mdb", "SampleDB.db", "out"}


def test_unusable_files(tmp_path):
    (tmp_path / "a.mdb").write_text("not a database, but long enough to look at")
    (tmp_path / "b.prj").write_text('<Project><CollectedData><Database dataDriver="Epi.Data.SqlServer.SqlDBFactory" /></CollectedData></Project>')
    (tmp_path / "c.prj").write_text("GEOGCS[]")
    (tmp_path / "d.mdb").write_bytes((DATA / "EColi.mdb").read_bytes()[:300_000])
    shutil.copy(DATA / "EColi.prj", tmp_path / "Alone.prj")
    for name in ("a.mdb", "b.prj", "c.prj", "d.mdb", "Alone.prj"):
        with pytest.raises(epifiles.FileError):
            epifiles.open(tmp_path / name).forms[0].records()
    with pytest.raises(epifiles.FileError, match="isn't an Epi Info project"):
        epifiles.open(DATA / "awkward.mdb")


def test_damaged_files_fail_cleanly(tmp_path):
    """Random damage must give an error or an answer, never a hang or an unexpected kind of failure."""
    import random

    good = (DATA / "Nutrition.mdb").read_bytes()
    r = random.Random(3)
    for i in range(60):
        bad = bytearray(good)
        for _ in range(r.choice([1, 20, 400])):
            struct.pack_into("<I", bad, r.randrange(4096, len(bad) - 4), r.getrandbits(32))
        (tmp_path / "bad.mdb").write_bytes(bad)
        try:
            for form in epifiles.open(tmp_path / "bad.mdb").forms:
                form.records()
        except epifiles.FileError:
            pass


def test_columns_it_cannot_read_are_left_out_and_named(tmp_path):
    """Marks one column as calculated and gives another an unknown type, by changing their entries in the file."""
    db = epifiles.AccessFile(DATA / "JohnSnow.mdb")
    page, data = db._find("metaPages"), bytearray((DATA / "JohnSnow.mdb").read_bytes())
    columns = [c.name for c in db.columns("metaPages")]
    first = page * 4096 + 63 + 12 * struct.unpack_from("<I", data, page * 4096 + 51)[0]
    data[first + 16] |= 0xC0
    data[first + 25] = 70
    (tmp_path / "changed.mdb").write_bytes(data)
    changed = epifiles.AccessFile(tmp_path / "changed.mdb")
    assert db.unsupported("metaPages") == []
    assert changed.unsupported("metaPages") == columns[:2]
    assert list(changed.rows("metaPages")[0]) == columns[2:] == [c.name for c in changed.columns("metaPages")]
