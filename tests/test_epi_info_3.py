"""epiinfo3.mdb is an invented project in Access 97 format. tools/make_epi_info_3_data.py makes it with Windows' own Jet engine."""
import json
import random
from datetime import date, time
from pathlib import Path

import pytest
from answers import as_the_driver_does, digest

import epifiles
from epifiles import Choice

DATA = Path(__file__).parent / "data"
ANSWERS = json.loads((DATA / "answers97.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def project():
    return epifiles.open(DATA / "epiinfo3.mdb")


@pytest.mark.parametrize("table", ANSWERS)
def test_access_97_same_as_jet(project, table):
    rows = as_the_driver_does(project._db, table, project.table(table))
    assert [len(rows), digest(rows)] == ANSWERS[table]


def test_access_97_tables(project):
    assert set(project.tables) == set(ANSWERS)


def test_access_97_password():
    path = DATA / "password97.mdb"
    with pytest.raises(epifiles.PasswordError, match="has a password"):
        epifiles.AccessFile(path)
    with pytest.raises(epifiles.PasswordError, match="isn't the password"):
        epifiles.AccessFile(path, "wrong")
    assert epifiles.AccessFile(path, "letmein").rows("T") == [{"A": "in"}]


def test_forms(project):
    assert project.format == "Epi Info 3"
    cases, contacts = project.forms
    assert (cases.name, cases.pages, cases.parent, contacts.name, contacts.parent) == ("Cases", ["Person", "Illness"], None, "Contacts", "Cases")
    assert cases.check_code == "* VIEW\nASSIGN Seen = SYSTEMDATE\n\n* Died\nGOTO Outcome"
    assert project.programs == {"Means": "READ 'x.mdb':viewCases"}


def test_fields(project):
    form = project["Cases"]
    assert [(f.name, f.type) for f in form.fields if f.page == 1] == [
        ("Title", "label"), ("CaseNo", "number"), ("Surname", "uppercase"), ("Sex", "legal values"), ("Town", "codes"), ("Region", "text"), ("Age", "number"), ("Who", "group")]
    assert [f.type for f in form.fields if f.page == 2] == ["date", "time", "checkbox", "yes/no", "option", "multiline", "relate", "text", "button", "grid"]
    assert [f.name for f in form.fields if f.required] == ["Surname", "Age"]
    assert [f.name for f in form.fields if f.read_only] == ["CaseNo"]
    assert [f.name for f in form.fields if f.repeat_last] == ["Town", "Region"]
    assert (form["Age"].lower, form["Age"].upper, form["Age"].pattern, form["Onset"].pattern) == ("0", "120", "###", "DD-MM-YYYY")
    assert (form["Surname"].max_length, form["Region"].max_length) == (20, None)
    assert form["Who"].members == ["Surname", "Sex", "Age"]
    assert form["See"].related_form == "Contacts"
    assert form["Surname"].position == (0.3, 0.2, 0.25, 0.03)
    assert form["Who"].position == (0.02, 0.04, 0.5, 0.4)


def test_choices(project):
    form = project["Cases"]
    assert form.choices("Sex") == [Choice("Female", "Female"), Choice("Male", "Male")]
    assert [c.value for c in form.choices("Town")] == ["Zürich", "Genève"]
    assert [c.value for c in form.choices("Outcome")] == ["Home", "Hospital", "Not known"]
    assert form.choices("Region") == []


def test_records(project):
    form = project["Cases"]
    first, third, fourth = form.records()
    assert first == {"UniqueKey": 1, "FKEY": None, "RecStatus": 1, "CaseNo": 1, "Surname": "ÅBERG", "Sex": "Female", "Town": "Zürich", "Region": "ZH", "Age": 34.0, "Onset": date(2009, 3, 14),
                     "At": time(13, 45, 10), "Fever": True, "Died": True, "Outcome": "Hospital", "Notes": "long note " * 500, "Lost": None}
    assert (third["Fever"], third["Died"], third["Age"]) == (False, False, 0.5)
    assert (fourth["Surname"], fourth["Fever"], fourth["Onset"]) == ("NO SECOND PAGE", None, None)
    assert [p.split(" ")[0] for p in form.problems] == ["Meals", "CasesMore", "There"] and "99" in form.problems[1] and "Lost" in form.problems[2]
    assert [r["UniqueKey"] for r in form.records(deleted=True)] == [1, 2, 3, 4]
    assert project["Contacts"].records() == [{"UniqueKey": 1, "FKEY": 3, "RecStatus": 1, "Name": "Ann"}]


def test_grids_are_refused_not_guessed(project):
    with pytest.raises(epifiles.FileError, match="aren't read"):
        project["Cases"].grid("Meals")
    with pytest.raises(ValueError, match="isn't a grid"):
        project["Cases"].grid("Sex")


def test_export(project, tmp_path):
    assert project.export(tmp_path) == {"Cases": 3, "Contacts": 1}
    assert (tmp_path / "Contacts.csv").read_text(encoding="utf-8-sig").splitlines() == ["UniqueKey,FKEY,RecStatus,Name", "1,3,1,Ann"]


def test_damaged_access_97_files_fail_cleanly(tmp_path):
    good, r = (DATA / "epiinfo3.mdb").read_bytes(), random.Random(3)
    for i in range(25):
        bad = bytearray(good)
        for _ in range(200):
            bad[r.randrange(0x80, len(bad))] = r.randrange(256)
        (tmp_path / "bad.mdb").write_bytes(bad)
        try:
            for form in epifiles.open(tmp_path / "bad.mdb").forms:
                form.records()
                for f in form.fields:
                    form.choices(f.name)
        except epifiles.FileError:
            pass
