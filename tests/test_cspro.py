"""An invented household survey, in the ways CSPro stores one."""
import json
import sqlite3
from contextlib import closing
from datetime import date, datetime

import pytest

import epifiles
from epifiles import Choice, Field, Form, Project

OLD = """[Dictionary]
Version=CSPro 6.2
Label=Household survey
Name=HH_DICT
RecordTypeStart=1
RecordTypeLen=1
Positions=Relative
ZeroFill=Yes
DecimalChar=No

[Level]
Label=Household
Name=HOUSEHOLD

[IdItems]

[Item]
Label=District
Name=DISTRICT
Start=2
Len=2

[Item]
Label=House
Name=HOUSE
Start=4
Len=3

[Record]
Label=Housing
Name=HOUSING
RecordTypeValue='1'
RecordLen=30

[Item]
Label=Roof|Toit
Name=ROOF
Start=7
Len=1

[ValueSet]
Label=Roof
Name=ROOF_VS1
Value=1 2;Tin, or tiles; old|Tuiles
Value=3;Thatch
Value=9;Not reported
Name=MISSING 
Value=' ';Not applicable
Name=NOTAPPL 

[Item]
Label=Rainfall
Name=RAIN
Start=8
Len=4
Decimal=1

[Item]
Label=Visits
Name=VISITS
Start=12
Len=2
Occurrences=3
OccurrenceLabel=1,First
OccurrenceLabel=2,Second

[Item]
Label=Interviewed
Name=INTERVIEWED
Start=18
Len=8
CaptureType=Date
CaptureDateFormat=DDMMYYYY

[Record]
Label=People
Name=PERSON
RecordTypeValue='2'
Required=No
MaxRecords=20
RecordLen=40

[Item]
Label=Name
Name=PNAME
Start=7
Len=8
DataType=Alpha
ZeroFill=No

[Item]
Label=Born
Name=BORN
Start=15
Len=6
ZeroFill=No

[Item]
Label=Year born
Name=BORN_YEAR
Start=15
Len=4
ItemType=SubItem

[Item]
Label=Age
Name=AGE
Start=21
Len=3
ZeroFill=No

[ValueSet]
Label=Age
Name=AGE_VS1
Value=0:120;

[ValueSet]
Label=Age groups
Name=AGE_VS2
Value=0:14;Child
Value=15:120;Adult

[Item]
Label=Blood group
Name=BLOOD
Start=24
Len=2
DataType=Alpha
ZeroFill=No

[ValueSet]
Label=Blood group
Name=BLOOD_VS1
Value='A ';Group A
Value="O'";Group O
"""
DATA = "\ufeff1010011012301  0301022024\r\n201001Zoë     196503 58A\r\n201001Li\u2424na   201912  4O'\r\n~201001Erased\r\n1010029-1.5      00000000\r\n2010029012\r\nX01002\r\n101002\r\n101001\r\n"


@pytest.fixture
def survey(tmp_path):
    (tmp_path / "s.dcf").write_text(OLD, encoding="utf-8")
    (tmp_path / "s.dat").write_text(DATA, encoding="utf-8", newline="")
    return epifiles.open(tmp_path / "s.dat")


def plain(form):
    return [{k: v for k, v in r.items() if not k.startswith("_")} for r in form.records(True)]


def same(p, q):
    assert [(f.name, f.parent, f.title) for f in p.forms] == [(f.name, f.parent, f.title) for f in q.forms]
    for f, g in zip(p.forms, q.forms):
        assert plain(f) == plain(g) and [r.get("_parent") for r in f.records()] == [r.get("_parent") for r in g.records()]
        assert [(x.name, x.prompt, x.type, f.choices(x.name), x.details.get("ranges")) for x in f.fields] == [(x.name, x.prompt, x.type, g.choices(x.name), x.details.get("ranges")) for x in g.fields]


def test_text_file(survey):
    house, people = survey.forms
    assert (survey.format, survey.title, house.name, people.parent) == ("CSPro", "Household survey", "HOUSEHOLD", "HOUSEHOLD")
    first = {"DISTRICT": 1, "HOUSE": 1, "ROOF": 1, "RAIN": 12.3, "VISITS(1)": 1, "VISITS(2)": None, "VISITS(3)": 3, "INTERVIEWED": date(2024, 2, 1)}
    rows = plain(house)
    assert rows[0] == first
    assert rows[1] == {"DISTRICT": 1, "HOUSE": 2, "ROOF": 9, "RAIN": -1.5, "VISITS(1)": None, "VISITS(2)": None, "VISITS(3)": None, "INTERVIEWED": 0}
    assert [r["_parent"] for r in people.records()] == [1, 1, 2]
    assert plain(people)[:2] == [{"PNAME": "Zoë", "BORN": 196503, "BORN_YEAR": 1965, "AGE": 58, "BLOOD": "A"}, {"PNAME": "Li\nna", "BORN": 201912, "BORN_YEAR": 2019, "AGE": 4, "BLOOD": "O'"}]


def test_what_was_odd_is_said(survey):
    survey.forms[0].records()
    said = " ".join(survey.forms[0].problems)
    assert "1 lines have a record type" in said and "The first is line 7" in said
    assert "1 lines repeat a record" in said and "1 questionnaires have the same IDs" in said and "INTERVIEWED has 1 answers" in said


def test_dictionary(survey):
    house, people = survey.forms
    assert house.choices("ROOF") == [Choice(1, "Tin, or tiles; old"), Choice(2, "Tin, or tiles; old"), Choice(3, "Thatch"), Choice(9, "Not reported", True)]
    assert house["ROOF"].prompt == "Roof" and house["VISITS(2)"].prompt == "Visits (Second)" and house["VISITS(3)"].prompt == "Visits (3)" and house["INTERVIEWED"].type == "date"
    assert (people["AGE"].lower, people["AGE"].upper, people["AGE"].type) == ("0", "120", "number") and people.choices("BLOOD") == [Choice("A", "Group A"), Choice("O'", "Group O")]
    assert house.pages == ["Household", "Housing"] and [f.page for f in house.fields][:3] == [1, 1, 2]


def newer():
    item = lambda name, kind, length, **more: {"name": name, "labels": [{"text": name.title(), "language": "EN"}, {"text": "?", "language": "FR"}], "contentType": kind, "length": length, **more}  # noqa: E731
    return {"software": "CSPro", "version": 8.0, "fileType": "dictionary", "name": "D", "labels": [{"text": "Three"}], "languages": [{"name": "EN"}, {"name": "FR"}], "recordType": {"start": 1, "length": 1}, "relativePositions": True, "levels": [
        {"name": "VILLAGE", "labels": [{"text": "Village"}], "ids": {"items": [item("V", "numeric", 2, start=2)]}, "records": [
            {"name": "VREC", "labels": [{"text": "Village"}], "recordType": "V", "occurrences": {"required": True, "maximum": 1}, "items": [item("CHIEF", "alpha", 4)]}]},
        {"name": "HOUSE", "labels": [{"text": "House"}], "ids": {"items": [item("H", "numeric", 1, start=4)]}, "records": [
            {"name": "HREC", "labels": [{"text": "House"}], "recordType": "H", "occurrences": {"required": True, "maximum": 1}, "items": [item("WHEN", "numeric", 6), item("YEAR", "numeric", 4, subitem=True, subitemOffset=0), item("WT", "numeric", 5, decimals=2, decimalMark=True)]},
            {"name": "PREC", "labels": [{"text": "People"}], "recordType": "P", "occurrences": {"required": False, "maximum": 9}, "items": [item("AGE", "numeric", 2, valueSets=[{"name": "A", "labels": [], "values": [{"labels": [{"text": "Baby"}], "pairs": [{"value": "0"}]}, {"labels": [{"text": "Older"}], "pairs": [{"range": ["1", "99"]}]}]}])]}]}]}


def test_levels(tmp_path):
    (tmp_path / "d.dcf").write_text(json.dumps(newer()), encoding="utf-8")
    (tmp_path / "x.txt").write_text("V 1 Abe\nH 11202401 1.50\nP 11 0\nP 1144\nH 12202402-0.25\nV 2 Bo\nH 21\n", encoding="utf-8")
    p = epifiles.open(tmp_path / "x.txt", dictionary=tmp_path / "d.dcf")
    assert [(f.name, f.parent) for f in p.forms] == [("VILLAGE", None), ("HOUSE", "VILLAGE"), ("PREC", "HOUSE")]
    assert plain(p["VILLAGE"]) == [{"V": 1, "CHIEF": "Abe"}, {"V": 2, "CHIEF": "Bo"}] and "more than one language" in p["VILLAGE"].problems[0]
    assert plain(p["HOUSE"]) == [{"H": 1, "WHEN": 202401, "YEAR": 2024, "WT": 1.5}, {"H": 2, "WHEN": 202402, "YEAR": 2024, "WT": -0.25}, {"H": 1, "WHEN": None, "YEAR": None, "WT": None}]
    assert [r["_parent"] for r in p["HOUSE"].records()] == [1, 1, 2] and [(r["_parent"], r["AGE"]) for r in p["PREC"].records()] == [(1, 0), (1, 44)]
    assert p["PREC"]["AGE"].type == "number" and p["PREC"].choices("AGE") == [Choice(0, "Baby")] and p["PREC"]["AGE"].details["ranges"] == [[1, 99, "Older"]]
    for ending in ("dat", "csdb"):
        p.save(tmp_path / f"y.{ending}")
        same(p, epifiles.open(tmp_path / f"y.{ending}"))


@pytest.mark.parametrize("ending", ["dat", "csdb"])
def test_saving(survey, tmp_path, ending):
    path = tmp_path / f"again.{ending}"
    survey.save(path)
    same(survey, epifiles.open(path))


def test_saving_changes_nothing_in_the_files(survey, tmp_path):
    survey.save(tmp_path / "a.dat")
    first = [(tmp_path / f"a.{e}").read_bytes() for e in ("dat", "dcf")]
    epifiles.open(tmp_path / "a.dat").save(tmp_path / "b.csdb")
    epifiles.open(tmp_path / "b.csdb").save(tmp_path / "c.dcf")
    assert [(tmp_path / f"c.{e}").read_bytes() for e in ("dat", "dcf")] == first
    lines = first[0].decode("utf-8-sig").split("\r\n")
    assert lines == [x for x in DATA[1:].split("\r\n") if x[:1] not in ("~", "X") and x not in ("2010029012", "101002", "101001")][:3] + ["1010029-015      00000000", "2010029012", "101001", ""]


def cases(db, sql, *more):
    with closing(sqlite3.connect(db)) as c:
        out = c.execute(sql, *more).fetchall()
        c.commit()
    return out


def test_database(survey, tmp_path):
    path = tmp_path / "s.csdb"
    survey.save(path)
    ids = [r[0] for r in cases(path, "SELECT id FROM cases ORDER BY file_order")]
    cases(path, "UPDATE cases SET deleted = 1 WHERE id = ?", [ids[0]])
    cases(path, "UPDATE cases SET partial_save_mode = 'add' WHERE id = ?", [ids[1]])
    cases(path, "UPDATE housing SET rain = 9.99999999999999e51")
    cases(path, "INSERT INTO notes VALUES (?, 'ROOF', '', 0, 0, 0, 'Not sure', 'AB', 1700000000)", [ids[1]])
    p = epifiles.open(path)
    house, people = p["HOUSEHOLD"], p["PERSON"]
    assert [(r["_id"], r["_status"], r["RAIN"]) for r in house.records()] == [(ids[1], "partial", None), (ids[2], "normal", None)]
    assert len(house.records(True)) == 3 and len(people.records()) == 1 and len(people.records(True)) == 3
    assert [(r["_parent"], r["content"]) for r in p["_notes"].records()] == [(2, "Not sure")]
    p.save(tmp_path / "t.csdb", deleted=True)
    q = epifiles.open(tmp_path / "t.csdb")
    assert [r["_status"] for r in q["HOUSEHOLD"].records(True)] == ["deleted", "partial", "normal"] and q["_notes"].records() == p["_notes"].records()
    assert any("Notes that interviewers" in n for n in p.save(tmp_path / "t.dat"))


def test_older_databases_keep_text(tmp_path):
    path = tmp_path / "old.csdb"
    with closing(sqlite3.connect(path)) as c:
        c.execute("CREATE TABLE meta (schema_version, cspro_version, dictionary)")
        c.execute("INSERT INTO meta VALUES (1, '7.0', ?)", ["\ufeff" + OLD])
        c.execute("CREATE TABLE cases (id, `key`, questionnaire, deleted, file_order, verified)")
        c.execute("INSERT INTO cases VALUES ('a', '01001', ?, 0, 1.0, 1)", ["1010013\r\n201001Ann\r\n"])
        c.commit()
    p = epifiles.open(path)
    assert p["HOUSEHOLD"].records()[0]["ROOF"] == 3 and p["HOUSEHOLD"].records()[0]["_status"] == "verified" and p["PERSON"].records()[0]["PNAME"] == "Ann"


def test_other_surveys_as_cspro(tmp_path):
    fields = [Field("Weight", "Weight (kg)", "number"), Field("When", "", "datetime"), Field("born", "", "date"), Field("ok", "", "yes/no"), Field("sex", "", "option", details={"choices": [Choice("m", "Male"), Choice("f", "Fem|ale")]}),
              Field("big", "", "number"), Field("essay", "", "text"), Field("weight", "", "number"), Field("none", "", "option", details={"choices": [Choice(1, "One")]})]
    rows = [{"Weight": 3.25, "When": datetime(2024, 1, 2, 3, 4), "born": date(2020, 2, 29), "ok": True, "sex": "f", "big": 10**17, "essay": "😀 a\nb", "weight": -0.5}, {"Weight": -10, "essay": "x" * 1200, "ok": False}]
    p = Project("My survey", [Form("Visit", fields, records=rows), Form("Dose", [Field("n", "", "number")], parent="Visit", records=[{"_parent": 2, "n": 5}, {"_parent": 9, "n": 6}], key_columns=["_parent"], parent_column="_parent")])
    for ending in ("dat", "csdb"):
        path = tmp_path / f"v.{ending}"
        notes = " ".join(p.save(path))
        q = epifiles.open(path)
        a, b = plain(q.forms[0])
        assert a == {"VISIT_NUMBER": 1, "WEIGHT_2": 3.25, "WHEN_2": "2024-01-02 03:04:00", "BORN": date(2020, 2, 29), "OK": 1, "SEX": "f", "BIG": "100000000000000000", "ESSAY": "😀 a\nb", "WEIGHT_3": -0.5, "NONE": None}
        assert b["WEIGHT_2"] == -10 and b["ESSAY"] == "x" * 999 and q.forms[0].choices("SEX")[1].label == "Fem/ale" and q.forms[0].choices("NONE") == [Choice(1, "One")]
        assert [(r["_parent"], r["N"]) for r in q.forms[1].records()] == [(2, 5)]
        assert "WEIGHT_2" in notes and "999" in notes and "no room for" in notes and "1 records in Dose don't belong" in notes


def test_what_cant_be_opened(tmp_path):
    (tmp_path / "x.dat").write_text("1")
    with pytest.raises(epifiles.FileError, match=r"\.dcf"):
        epifiles.open(tmp_path / "x.dat")
    for bad in ("", "{}", "[Dictionary]", "[Item]\nLen=x", '{"levels": 1}', "[Level]\nName=a\n[IdItems]\n[Item]\nName=b\nItemType=SubItem\nLen=1"):
        (tmp_path / "x.dcf").write_text(bad)
        with pytest.raises(epifiles.FileError, match="isn't a CSPro dictionary"):
            epifiles.open(tmp_path / "x.dcf")
    for name in ("x.csdb", "x.csdbe"):
        (tmp_path / name).write_bytes(b"rubbish" * 9)
        with pytest.raises(epifiles.FileError):
            epifiles.open(tmp_path / name)
    (tmp_path / "x.dcf").write_text(OLD)
    (tmp_path / "x.dat").write_text("9999\n")
    with pytest.raises(epifiles.FileError, match="another survey"):
        epifiles.open(tmp_path / "x.dat")
    assert epifiles.open(tmp_path / "x.dcf").forms[0].records() == []


def test_a_file_nobody_mentioned_isnt_overwritten(survey, tmp_path):
    (tmp_path / "precious.dcf").write_text("mine")
    with pytest.raises(epifiles.FileError, match="precious.dcf"):
        survey.save(tmp_path / "precious.dat")
    assert (tmp_path / "precious.dcf").read_text() == "mine"
