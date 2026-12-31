"""Writes invented records in each format, and reads them back."""
import json
import re
import struct
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import pytest

import epifiles
from epifiles import Choice, Field, Form, Project, dbase
from epifiles.__main__ import main

DATA = Path(__file__).parent / "data"
SEX = [Choice("1", "Male"), Choice("2", "Female"), Choice("9", "Unknown", True)]
ARM = [Choice("a", "Active"), Choice("p", "Placebo")]
FIELDS = [("name", 'Your name, "Zoë" <&>?', "text"), ("age", "", "number"), ("weight", "Weight", "number"), ("born", "Born", "date"), ("seen", "Seen", "datetime"), ("woke", "Woke", "time"), ("ill", "Ill?", "yes/no"),
          ("sex", "Sex", "option", SEX), ("arm", "Arm", "option", ARM), ("notes", "Notes", "multiline"), ("empty", "", "date"), ("big", "", "number"), ("thanks", "Thank you", "label")]
FIRST = {"name": "Zoë 😀 日本", "age": 34, "weight": 61.5, "born": date(1989, 2, 28), "seen": datetime(2024, 2, 29, 23, 59, 58), "woke": time(6, 30, 5), "ill": True, "sex": "1", "arm": "a", "notes": 'line\nline "q" ' + "é" * 400,
         "empty": None, "big": 2**40}
SECOND = {"name": " lead", "age": -1, "weight": 1e-7, "born": date(1899, 12, 31), "seen": datetime(1960, 1, 1), "woke": time(0), "ill": False, "sex": "9", "arm": "p", "notes": None, "empty": None, "big": -5}


def visits():
    fields = [Field(n, q, t, details={"choices": more[0]} if more else {}) for n, q, t, *more in FIELDS]
    return Project("clinic", [Form("Visits", fields, records=[FIRST, SECOND, {}])])


def back(tmp_path, ending, project=None, **more):
    path = tmp_path / f"out.{ending}"
    notes = (project or visits()).save(path, **more)
    return epifiles.open(path), notes


def answers(form):
    return [{k: v for k, v in r.items() if not k.startswith("_")} for r in form.records()]


def test_json(tmp_path):
    p, notes = back(tmp_path, "json")
    form = p["Visits"]
    assert notes == [] and answers(form) == [FIRST, SECOND, dict.fromkeys(FIRST)] and [r["_record"] for r in form.records()] == [1, 2, 3]
    assert [(f.name, f.prompt, f.type) for f in form.fields] == [f[:3] for f in FIELDS] and form.choices("sex") == SEX
    data = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    assert data["epifiles"] == 1 and data["forms"][0]["records"][0]["born"] == "1989-02-28" and data["forms"][0]["records"][2] == {"_record": 3}


def test_json_keeps_awkward_values_as_they_were(tmp_path):
    values = [date(2024, 1, 2), "2024-01-02", "old", 5, b"\0\xff", datetime(2024, 1, 2, 3, tzinfo=timezone(timedelta(hours=-5))), time(1, 2, 3, 4), True, 1.5]
    p = Project("x", [Form("F", [Field("d", "", "date"), Field("t", "", "text")], records=[{"d": v, "t": v} for v in values])])
    rows = back(tmp_path, "json", p)[0]["F"].records()
    assert [r["d"] for r in rows] == values == [r["t"] for r in rows] and [type(r["d"]) for r in rows] == [type(v) for v in values]


@pytest.mark.parametrize("name, more", [("EColi.mdb", {}), ("grids.mdb", {}), ("epiinfo3.mdb", {}), ("SampleDB.db", {}), ("package.edp7", {"password": "Pässword 1"}), ("odk/central.zip", {"dictionary": DATA / "odk" / "form.xml"})])
def test_json_keeps_whole_projects(tmp_path, name, more):
    p = epifiles.open(DATA / name, **more)
    p.save(tmp_path / "p.json", deleted=True)
    q = epifiles.open(tmp_path / "p.json")
    assert q.format == p.format
    for a, b in zip(p.tables_to_save(True), q.tables_to_save(True), strict=True):
        assert (a.name, a.parent, a.pages, a.check_code, a.records(), a.id_column, a.parent_column) == (b.name, b.parent, b.pages, b.check_code, b.records(), b.id_column, b.parent_column)
        for f, g in zip(a.fields, b.fields, strict=True):
            assert (f.name, f.prompt, f.type, f.page, f.position, f.required, f.lower) == (g.name, g.prompt, g.type, g.page, g.position, g.required, g.lower)
            assert not f.has_answer or a.choices(f.name) == b.choices(g.name)


def test_grids_become_forms_and_still_work(tmp_path):
    p = epifiles.open(DATA / "grids.mdb")
    q = back(tmp_path, "json", p)[0]
    assert [f.name for f in q.forms] == ["Nutrition", "Nutrition_Doses", "PatientVisits"]
    assert q["Nutrition"].grid("Doses") == p["Nutrition"].grid("Doses") != []


@pytest.mark.parametrize("text", ["", "[]", "{}", '{"epifiles": 1}', '{"epifiles": 1, "forms": [{}]}', '{"epifiles": 1, "forms": [{"name": "a", "fields": [], "records": [{"b": 1}]}]}', '{"epifiles": 2, "forms": []}',
                                  '{"epifiles": 1, "forms": [{"name": "a", "fields": [{"name": "d", "type": "date"}], "records": [{"d": {"date": "x"}}]}]}'])
def test_json_that_isnt_ours(tmp_path, text):
    p = tmp_path / "x.json"
    p.write_text(text)
    with pytest.raises(epifiles.FileError):
        epifiles.open(p)


def test_a_form_checks_its_records():
    with pytest.raises(ValueError, match="no question called b"):
        Form("F", [Field("a", "", "text")], records=[{"b": 1}])


def test_excel(tmp_path):
    p, notes = back(tmp_path, "xlsx")
    form = p["Visits"]
    assert answers(form) == [FIRST, {**SECOND, "born": "1899-12-31"}, dict.fromkeys(FIRST)] and "before 1900" in notes[0]
    assert [(f.name, f.prompt, f.type) for f in form.fields] == [f[:3] for f in FIELDS] and form.choices("sex") == SEX


def test_excel_workbooks_from_elsewhere(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.Workbook()
    book.active.title = "Cases"
    for r in (["ID", None, "Seen", "ID", "When"], ["01", 5, datetime(2024, 1, 2), "x", datetime(2024, 1, 2, 3, 4, 5, 250000)], [None, 1.5, None, 7, None]):
        book.active.append(r)
    book.create_sheet("Nothing")
    book.save(tmp_path / "a.xlsx")
    p = epifiles.open(tmp_path / "a.xlsx")
    assert [f.name for f in p.forms] == ["Cases"]
    assert answers(p["Cases"]) == [{"ID": "01", "Column 2": 5, "Seen": date(2024, 1, 2), "ID (2)": "x", "When": datetime(2024, 1, 2, 3, 4, 5, 250000)}, {"ID": None, "Column 2": 1.5, "Seen": None, "ID (2)": 7, "When": None}]
    visits().save(tmp_path / "b.xlsx")
    sheet = openpyxl.load_workbook(tmp_path / "b.xlsx")["Visits"]
    assert [c.value for c in sheet[2]][1:9] == [FIRST["name"], 34, 61.5, datetime(1989, 2, 28), FIRST["seen"], FIRST["woke"], True, "1"]


def test_csv(tmp_path):
    p, notes = back(tmp_path, "csv")
    assert answers(p.forms[0]) == [{**FIRST, "sex": 1}, {**SECOND, "sex": 9}, dict.fromkeys(FIRST)] and "what the questions" in notes[0]
    (tmp_path / "x.csv").write_text("code,n,mixed,day\n007,7,1,2024-02-30\n010,-1.5,a,2024-02-29\n")
    x = epifiles.open(tmp_path / "x.csv").forms[0]
    assert answers(x) == [{"code": "007", "n": 7, "mixed": "1", "day": "2024-02-30"}, {"code": "010", "n": -1.5, "mixed": "a", "day": "2024-02-29"}]


def test_dbase(tmp_path):
    p, notes = back(tmp_path, "dbf")
    form = p.forms[0]
    same = {"NAME", "AGE", "WEIGHT", "BORN", "ILL", "SEX", "ARM", "NOTES", "BIG"}
    for want, got in zip((FIRST, SECOND, dict.fromkeys(FIRST)), answers(form), strict=True):
        assert {k: got[k] for k in same} == {k.upper(): v for k, v in want.items() if k.upper() in same}
    assert any("out.dbt" in n for n in notes) and form["NOTES"].type == "multiline"
    (tmp_path / "out.dbt").unlink()
    form = epifiles.open(tmp_path / "out.dbf").forms[0]
    assert form.records()[0]["NOTES"] is None and "isn't there" in form.problems[0]


def test_dbase_types_it_doesnt_write(tmp_path):
    def field(name, code, width, decimals=0):
        return struct.pack("<11sc4xBB14x", name, code, width, decimals)

    shape = field(b"I", b"I", 4) + field(b"B", b"B", 8) + field(b"Y", b"Y", 8) + field(b"T", b"T", 8) + field(b"F", b"F", 6, 2) + field(b"D", b"D", 8)
    row = lambda mark, day: mark + struct.pack("<idqII", -7, 2.5, 12345, 2440588, 3_600_000) + b"  1.50" + day  # noqa: E731
    rows = row(b" ", b"19700102") + row(b"*", b"19700102") + row(b" ", b"19709999")
    size = 43
    (tmp_path / "f.dbf").write_bytes(struct.pack("<4BIHH20x", 0x30, 70, 1, 1, 4, 33 + len(shape), size) + shape + b"\r" + rows)
    form = epifiles.open(tmp_path / "f.dbf").forms[0]
    assert answers(form) == [{"I": -7, "B": 2.5, "Y": 1.2345, "T": datetime(1970, 1, 1, 1), "F": 1.5, "D": d} for d in (date(1970, 1, 2), "19709999")]
    assert len(form.problems) == 2 and "D has 1 answers" in form.problems[0] and "ends after 3" in form.problems[1]
    for bad in (b"", b"\3" * 40, b"rubbish" * 10):
        (tmp_path / "g.dbf").write_bytes(bad)
        with pytest.raises(epifiles.FileError):
            epifiles.open(tmp_path / "g.dbf")


def test_dbase_code_pages(tmp_path):
    p = Project("x", [Form("F", [Field("a", "", "text")], records=[{"a": "é"}])])
    p.save(tmp_path / "a.dbf")
    raw = bytearray((tmp_path / "a.dbf").read_bytes().replace("é".encode(), b"\x82 "))
    (tmp_path / "a.cpg").unlink()
    raw[29] = 2
    (tmp_path / "a.dbf").write_bytes(raw)
    assert dbase.read(tmp_path / "a.dbf").forms[0].records()[0]["A"] == "é"


@pytest.mark.parametrize("ending", ["dta", "sav", "zsav", "xpt"])
def test_statistics_programs(tmp_path, ending):
    pytest.importorskip("pyreadstat")
    p, notes = back(tmp_path, ending)
    form = p.forms[0]
    for want, got in zip((FIRST, SECOND, dict.fromkeys(FIRST)), answers(form), strict=True):
        want = {**want, "ill": want["ill"] if want["ill"] is None else int(want["ill"]), "sex": want["sex"] and int(want["sex"])}
        if ending == "xpt":
            want["sex"] = want["sex"] and str(want["sex"])
            got["sex"] = got["sex"] and str(got["sex"])
        assert got.pop("weight") == pytest.approx(want.pop("weight")) and got == want
    assert form["weight"].prompt == "Weight" and form["empty"].type == "date"
    if ending != "xpt":
        assert [(c.value, c.label) for c in form.choices("sex")] == [(1, "Male"), (2, "Female"), (9, "Unknown")] and form.choices("ill")[1] == Choice(1, "Yes")
    if ending.endswith("sav"):
        assert [c.missing for c in form.choices("sex")] == [False, False, True] and form.choices("arm") == ARM and notes == []
    if ending == "dta":
        assert "arm's mean was left out" in notes[0]


def test_long_and_clashing_names(tmp_path):
    pytest.importorskip("pyreadstat")
    long = "a_question_with_a_very_long_name_"
    yes = {"choices": [Choice(1, "Yes")]}
    fields = [Field(long + "1", "", "option", details=yes), Field(long + "2", "", "option", details=yes), Field("two words", "", "number"), Field("2nd", "", "number")]
    p = Project("x", [Form("F", fields, records=[{f.name: i for i, f in enumerate(fields)}])])
    q, notes = back(tmp_path, "dta", p)
    assert list(answers(q.forms[0])[0].values()) == [0, 1, 2, 3] and len(notes) == 4 and max(len(f.name) for f in q.forms[0].fields) < 32


def test_r(tmp_path):
    pytest.importorskip("pyreadr")
    p, notes = back(tmp_path, "rds")
    form = p.forms[0]
    got = answers(form)
    assert (got[0]["sex"], got[1]["sex"], got[2]["sex"], got[0]["arm"]) == ("Male", "Unknown", None, "Active")
    same = ["name", "age", "weight", "born", "seen", "notes", "big"]
    assert [[r[k] for k in same] for r in got] == [[r.get(k) for k in same] for r in (FIRST, SECOND, {})]
    assert [r["ill"] for r in got] == [True, False, None] and got[0]["woke"] == "06:30:05" and len(notes) == 3


def test_one_form_to_a_file(tmp_path):
    p = epifiles.open(DATA / "grids.mdb")
    with pytest.raises(epifiles.FileError, match="Say which one"):
        p.save(tmp_path / "a.csv")
    with pytest.raises(epifiles.FileError, match="no form called"):
        p.save(tmp_path / "a.csv", form="x")
    p.save(tmp_path / "a.csv", form="patientvisits")
    assert len(epifiles.open(tmp_path / "a.csv").forms[0].records()) == len(p["PatientVisits"].records())
    with pytest.raises(epifiles.FileError, match="ending of a format"):
        p.save(tmp_path / "a.txt")


def test_time_zones_are_mentioned(tmp_path):
    p = epifiles.open(DATA / "odk" / "central.zip", dictionary=DATA / "odk" / "form.xml")
    q, notes = back(tmp_path, "xlsx", p)
    assert q["visit"].records()[0]["seen"] == datetime(2024, 2, 29, 23, 59, 58) and any("time zones" in n for n in notes)
    assert q["people"].parent == "visit" and q["people"].parent_column == "_parent"


def test_command_line(tmp_path, capsys):
    assert main([str(DATA / "EColi.mdb"), "--save", str(tmp_path / "e.json")]) == 0
    assert "Saved" in capsys.readouterr().out and epifiles.open(tmp_path / "e.json")["FoodHistory"].records()
    assert main([str(DATA / "grids.mdb"), "--save", str(tmp_path / "e.dbf"), "--form", "PatientVisits"]) == 0
    assert "Note: " in capsys.readouterr().out


def test_the_least_a_json_file_can_have(tmp_path):
    (tmp_path / "a.json").write_text('{"epifiles": 1, "forms": [{"name": "cases", "fields": [{"name": "age", "type": "number"}], "records": [{"age": 34}, {}]}]}')
    form = epifiles.open(tmp_path / "a.json").forms[0]
    assert form.records() == [{"_record": 1, "age": 34}, {"_record": 2, "age": None}] and form.id_column == "_record"


def test_files_next_to_the_one_being_saved_are_left_alone(tmp_path):
    p = Project(tmp_path / "x", [Form("A", [Field("n", "", "number")], records=[{"n": 1}])])
    for name, endings in (("s.csdb", (".dat", ".dcf", ".db")), ("s.sav", (".chk", ".prj", ".dbt")), ("t.rec", (".prj", ".dat")), ("s.json", (".chk", ".db"))):
        for e in endings:
            (tmp_path / f"{name[0]}{e}").write_bytes(b"mine")
        p.save(tmp_path / name)
        assert all((tmp_path / f"{name[0]}{e}").read_bytes() == b"mine" for e in endings)
    assert not [f for f in tmp_path.iterdir() if f.name.startswith(".epifiles")]


def test_a_save_that_fails_leaves_the_old_file(tmp_path, monkeypatch):
    from epifiles import saving

    p = Project(tmp_path / "x", [Form("A", [Field("n", "", "number")], records=[{"n": 1}])])
    for name in ("s.xlsx", "s.csv", "s.dta", "s.prj", "s.rec", "s.dbf"):
        p.save(tmp_path / name)
    before = {f: f.read_bytes() for f in tmp_path.iterdir()}
    monkeypatch.setattr(saving, "_general", lambda *a: 1 / 0)
    q = Project(tmp_path / "x", [Form("A", [Field("n", "", "number")], records=[{"n": 2}])])
    for name in ("s.xlsx", "s.csv", "s.dta", "s.prj", "s.rec", "s.dbf"):
        with pytest.raises(ZeroDivisionError):
            q.save(tmp_path / name)
    assert {f: f.read_bytes() for f in tmp_path.iterdir()} == before


def test_the_file_a_project_was_read_from_is_not_replaced(tmp_path):
    Project(tmp_path / "x", [Form("A", [Field("n", "", "number")], records=[{"n": 1}])]).save(tmp_path / "s.prj")
    before = (tmp_path / "s.db").read_bytes()
    for source, target in (("s.db", "s.prj"), ("s.prj", "s.db"), ("s.prj", "s.prj")):
        with pytest.raises(epifiles.FileError, match="was read from"):
            epifiles.open(tmp_path / source).save(tmp_path / target)
    assert (tmp_path / "s.db").read_bytes() == before
    epifiles.open(tmp_path / "s.prj").save(tmp_path / "s.json")
    p = epifiles.open(tmp_path / "s.json")
    p.save(tmp_path / "s.json")  # its own format is for working in


# From a first-time user's review


def test_json_written_by_hand_says_what_is_wrong_with_it(tmp_path):
    def read(form):
        (tmp_path / "a.json").write_text(json.dumps({"epifiles": 1, "forms": [{"name": "t", **form}]}), encoding="utf-8")
        return epifiles.open(tmp_path / "a.json")["t"]

    f = read({"fields": [{"name": "n", "type": "number", "requried": True}, {"name": "d", "type": "date"}, {"name": "x", "type": "dates"}, {"name": "y"}, {"name": "s", "type": "option", "choices": [{"value": "a"}]}],
              "records": [{"n": "abc", "d": "01/02/2024", "x": "2024-02-29", "y": "z", "s": "a"}, {"n": 1, "d": "2024-02-01"}]})
    assert [r["n"] for r in f.records()] == ["abc", 1] and len(f.problems) == 4
    for word, name in (("requried", "n"), ("dates", "x"), ("don't fit", "n"), ("don't fit", "d")):
        assert any(word in p and p.startswith(name + " has") for p in f.problems)
    with pytest.raises(epifiles.FileError, match="name is missing in question 2 of the form t"):
        read({"fields": [{"name": "a"}, {"type": "text"}]})
    with pytest.raises(epifiles.FileError, match="record 1 of the form t"):
        read({"fields": [{"name": "a"}], "records": [{"a": [1]}]})


def test_the_examples_in_json_md(tmp_path):
    from pathlib import Path

    found = re.findall(r"```json\n(.*?)```", (Path(__file__).parents[1] / "JSON.md").read_text(encoding="utf-8"), re.S)
    whole = json.loads(found[0])
    whole["forms"].append(json.loads(found[1]))
    (tmp_path / "a.json").write_text(json.dumps(whole), encoding="utf-8")
    p = epifiles.open(tmp_path / "a.json")
    assert len(p["cases"].records()) == 2 and p["visits"].records()[0]["weight"] == 21.5 and not p["cases"].problems + p["visits"].problems
    assert p.save(tmp_path / "a.db") and epifiles.open(tmp_path / "a.db")["visits"].is_related


def test_companion_files_that_were_there_are_mentioned(tmp_path):
    p = Project("p", [Form("t", [Field("a", "", "text")], records=[{"a": "1"}])])
    (tmp_path / "a.csv").write_text("old", encoding="utf-8")
    (tmp_path / "a.dictionary.csv").write_text("mine", encoding="utf-8")
    assert any("a.dictionary.csv was there already" in n for n in p.save(tmp_path / "a.csv", "redcap"))


def test_very_even_answers_can_be_read_back_from_excel(tmp_path):
    fields = [Field(f"q{n}", "", "yes/no") for n in range(60)]
    Project("p", [Form("t", fields, records=[{f.name: False for f in fields}] * 27000)]).save(tmp_path / "a.xlsx")
    from epifiles.xlsx import read

    assert len(next(iter(read(tmp_path / "a.xlsx").values()))) >= 27000


def test_r_says_that_codes_are_replaced(tmp_path):
    p = Project("p", [Form("t", [Field("s", "", "option", details={"choices": [Choice("1", "Male")]})], records=[{"s": "1"}])])
    assert any("not the codes" in n for n in p.save(tmp_path / "a.rds"))


def test_forms_are_found_by_name(capsys):
    p = Project("p", [Form("t", [Field("a", "", "text")], records=[])])
    assert [f.name for f in p] == ["t"] and "open" not in epifiles.__all__
    with pytest.raises(TypeError, match="project.forms"):
        p[0]
