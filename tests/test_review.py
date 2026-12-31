"""Faults that a review found, so that they stay fixed. Each is something that was lost or changed without a word."""
import csv
import json
import re
import sqlite3
from contextlib import closing
from datetime import date, time
from pathlib import Path

import pytest

import epifiles
from epifiles import Choice, Field, FileError, Form, Project, xlsx

DATA = Path(__file__).parent / "data"
LINKED = {"key_columns": ["_record", "_parent"], "id_column": "_record", "parent_column": "_parent"}


def F(name, kind="text", choices=None, **more):  # noqa: N802
    return Field(name, more.pop("prompt", ""), kind, details={"choices": [Choice(*c) for c in choices]} if choices else {}, **more)


def one(fields, rows, name="t", **more):
    return Project("t", [Form(name, fields, records=rows, **more)])


def again(p, path, format=None, dictionary=None, **more):
    notes = p.save(path, format, **more)
    return epifiles.open(path, dictionary=path.with_name(path.stem + dictionary) if dictionary else None), notes


def query(path, sql):
    with closing(sqlite3.connect(path)) as c:
        return c.execute(sql).fetchall()


# Related forms


def test_related_forms_from_epi_info_go_with_their_parent(tmp_path):
    q, _ = again(epifiles.open(DATA / "SampleDB.db"), tmp_path / "s.dat", form="Surveillance")
    assert sum(len(f.records()) for f in q.forms[1:]) == 14
    _, notes = again(epifiles.open(DATA / "SampleDB.db"), tmp_path / "s.json", "godata", form="Surveillance")
    assert any("left out: RHepatitis, RLyme, RMeningitis" in n for n in notes)


def test_forms_that_do_not_say_whose_they_are(tmp_path):
    a, b = Form("a", [F("x")], records=[{"x": "1"}]), Form("b", [F("y")], parent="a", records=[{"y": "2"}])
    c, d = Form("c", [F("z")], parent="b", records=[{"_record": 1, "_parent": 1, "z": "3"}], **LINKED), Form("d", [F("w")], parent="c", records=[{"_record": 1, "_parent": 1, "w": "4"}], **LINKED)
    for name, format in (("x.dat", None), ("x.csv", "redcap"), ("x.zip", None)):
        assert any("left out: b, c, d" in n for n in Project("t", [a, b, c, d]).save(tmp_path / name, format))


def test_children_of_an_id_used_twice_are_written_once(tmp_path):
    a = Form("hh", [F("n", "number")], key_columns=["hid"], id_column="hid", records=[{"hid": "H1", "n": 1}, {"hid": "H1", "n": 2}])
    b = Form("kid", [F("m")], parent="hh", key_columns=["hid"], parent_column="hid", records=[{"hid": "H1", "m": "x"}])
    for name, format, dictionary in (("x.dat", None, None), ("x.csdb", None, None), ("x.csv", "redcap", ".dictionary.csv"), ("x.zip", None, ".form.xlsx")):
        q, notes = again(Project("t", [a, b]), tmp_path / name, format, dictionary)
        assert len(q.forms[1].records()) == 1 and any("More than one record of hh has the ID H1" in n for n in notes)


def test_two_files_with_the_same_name_do_not_share_ids(tmp_path):
    ids = {}
    for month in ("jan", "feb"):
        p = one([F("m")], [{"m": month}])
        p.save(tmp_path / "a.json", "dhis2")
        p.save(tmp_path / "a.zip")
        p.save(tmp_path / "a.db")
        odk = epifiles.open(tmp_path / "a.zip", dictionary=tmp_path / "a.form.xlsx")
        ids[month] = json.loads((tmp_path / "a.json").read_text())["events"][0]["event"], odk.forms[0].records()[0]["_record"], query(tmp_path / "a.db", "select GlobalRecordId from t")[0][0]
    assert not set(ids["jan"]) & set(ids["feb"])


# IDs


def test_ids_that_are_not_just_an_order_are_kept(tmp_path):
    p = one([F("age", "number")], [{"_record": 101, "age": 34}, {"_record": 205, "age": 51}], key_columns=["_record"], id_column="_record")
    p.save(tmp_path / "a.csv")
    assert (tmp_path / "a.csv").read_text(encoding="utf-8-sig").splitlines() == ["_record,age", "101,34", "205,51"]
    redcap = epifiles.redcap.RedcapForm("visits", [F("w", "number")])
    redcap._entries = {("S-9", None, 1): (None, {}), ("S-9", None, 2): (None, {})}
    for name, format in (("a.dat", None), ("a.json", "godata")):
        Project("t", [redcap]).save(tmp_path / name, format)
        assert (tmp_path / name).read_text(encoding="utf-8-sig").count("S-9") == 2


def test_epi_info_keeps_other_programs_ids(tmp_path):
    p = one([F("D", "number")], [{"VID": 101, "PID": "P-7", "D": 1}], key_columns=["VID", "PID"], id_column="VID", parent_column="PID")
    r = again(p, tmp_path / "a.db")[0].forms[0].records()[0]
    assert (r["VID"], r["PID"], r["D"]) == (101, "P-7", 1)


def test_long_whole_numbers_stay_exact(tmp_path):
    ids = [1234567890123456789, 1234567890123456790]
    for name in ("a.xlsx", "a.rds", "a.sav", "a.dta", "a.db", "a.dbf", "a.rec"):
        q, _ = again(one([F("num", "number")], [{"num": n} for n in ids]), tmp_path / name)
        assert [str(r[q.forms[0].fields[-1].name]) for r in q.forms[0].records()] == [str(n) for n in ids], name
    for name in ("b.rds", "b.dbf", "b.db", "b.xlsx"):
        one([F("num", "number")], [{"num": 10**400}]).save(tmp_path / name)


# Epi Info 7


def test_epi_info_types_are_the_ones_it_reads(tmp_path):
    p = one([F("Fever", "checkbox"), F("Photo", "image")], [{"Fever": True, "Photo": b"\xff\xd8"}])
    p.save(tmp_path / "a.db")
    assert "[Fever] yesno" in query(tmp_path / "a.db", "select sql from sqlite_master where name = 't1'")[0][0]
    assert query(tmp_path / "a.db", "select ShouldRetainImageSize from metaFields where Name = 'Photo'") == [(0,)]


def test_epi_info_grids_have_what_it_needs(tmp_path):
    epifiles.open(DATA / "grids.mdb").save(tmp_path / "g.db")
    rows = query(tmp_path / "g.db", "select Name, FieldTypeId, Size from metaGridColumns")
    assert ("UniqueRowId", 28, 0) in rows and all(size is not None for _, _, size in rows)


def test_epi_info_lists_have_every_answer(tmp_path):
    q, notes = again(one([F("Sex", "option", [("1", "Male"), ("2", "Female")])], [{"Sex": "9"}]), tmp_path / "a.db")
    assert [c.value for c in q.forms[0].choices("Sex")] == ["1", "2", "9"] and any("weren't in its list" in n for n in notes)


def test_epi_info_forms_keep_their_names(tmp_path):
    p = one([F("Edad", "number")], [{"Edad": 3}], name="Examen_Físico")
    p.forms[0].fields[0].details["FieldTypeId"] = 5
    assert again(p, tmp_path / "a.db")[0].forms[0].name == "Examen_Físico"


def test_epi_info_grid_rows_without_a_record(tmp_path):
    form = Form("A", [Field("G", "", "grid", related_form="A_G")], records=[{}])
    form.reads_grids = False
    grid = Form("A_G", [F("Note")], parent="A", key_columns=["FKEY"], parent_column="FKEY", records=[{"FKEY": 1, "Note": "x" * 300}, {"FKEY": 7, "Note": "lost"}])
    p = Project("t", [form, grid])
    p.save(tmp_path / "a.db")
    q, notes = again(p, tmp_path / "a.db")
    assert [r["Note"] for r in q["A"].grid("G")] == ["x" * 300]
    assert any("1 rows of A_G don't belong" in n for n in notes) and any("in a grid" in n for n in notes)


# EpiData and .rec


def test_epidata_key_is_the_id_and_not_a_question_with_its_name(tmp_path):
    a = Form("patient", [F("patient_id", "number"), F("name")], records=[{"patient_id": 2, "name": "Ana"}, {"patient_id": 1, "name": "Ben"}])
    b = Form("visit", [F("clinic")], parent="patient", records=[{"_record": 1, "_parent": 1, "clinic": "Ana's"}], **LINKED)
    q, _ = again(Project("t", [a, b]), tmp_path / "k.epx")
    key = re.findall('fieldRef="([^"]+)"', (tmp_path / "k.epx").read_text(encoding="utf-8"))[0]
    up = q["visit"].records()[0][key]
    assert [r["name"] for r in q["patient"].records() if r[key] == up] == ["Ana"]


def test_epidata_related_form_with_no_records_still_has_the_key(tmp_path):
    a = Form("A", [F("n")], records=[{"n": "x"}])
    q, _ = again(Project("t", [a, Form("B", [F("d")], parent="A", records=[], **LINKED)]), tmp_path / "k.epx")
    text = (tmp_path / "k.epx").read_text(encoding="utf-8")
    assert all(text.count(f'<Field id="{k}"') == 2 for k in set(re.findall('fieldRef="([^"]+)"', text)))


def test_rec_says_what_it_shortens(tmp_path):
    p = one([F("a", prompt="In the three days before you were ill, did you eat any food prepared outside your own home?"), F("b", "option", [('5"', "Five")]), F("c", "number", lower="1"), F("d", "date", lower="2020-01-01")], [{"a": "x", "b": '5"', "c": 9007199254740993}, {"c": 0.5}])
    q, notes = again(p, tmp_path / "a.rec")
    said = " ".join(notes)
    assert "wording" in said and "Double quotes" in said and "highest and lowest" in said
    assert (tmp_path / "a.rec").read_text().count("9007199254740993.0") == 1


# Survey platforms


def test_cspro_answers_with_any_kind_of_line_break(tmp_path):
    q, _ = again(one([F("a"), F("b")], [{"a": "a\rb", "b": "after"}, {"a": "2", "b": "two"}]), tmp_path / "a.dat")
    assert [(r["A"], r["B"]) for r in q.forms[0].records()] == [("a\nb", "after"), ("2", "two")]


def test_godata_ticks_and_clashing_names(tmp_path):
    p = one([F("s", "choices", [("1", "Fever"), ("2", "Cough")]), F("a.b"), F("a_b"), F("n", "number")], [{"s": "2 1", "a.b": "x", "a_b": "y", "n": float("nan")}])
    p.save(tmp_path / "a.json", "godata")
    asked = json.loads((tmp_path / "a.questions.json").read_text(encoding="utf-8"))["caseInvestigationTemplate"]
    given = json.loads((tmp_path / "a.json").read_text(encoding="utf-8"))[0]["questionnaireAnswers"]
    assert asked[0]["answerType"].endswith("MULTIPLE_ANSWERS") and sorted(given["s"][0]["value"]) == ["1", "2"]
    assert len(given) == 3 and "n" not in given


def test_godata_question_with_the_name_of_a_list(tmp_path):
    (tmp_path / "c.json").write_text(json.dumps([{"id": "1", "firstName": "A", "visualId": "v", "classification": "x", "addresses": [{"city": "Accra"}], "questionnaireAnswers": {"addresses": [{"value": "Home", "date": "2024-01-01T00:00:00.000Z"}]}}]))
    p = epifiles.open(tmp_path / "c.json")
    p.save(tmp_path / "d.json", "godata")
    said = json.loads((tmp_path / "d.json").read_text())[0]
    assert said["addresses"] == [{"city": "Accra"}] and said["questionnaireAnswers"]["addresses"][0]["value"] == "Home"


def test_dhis2_values(tmp_path):
    whole = {"dataSet": "ds1", "completeDate": "2024-02-01", "dataValues": [{"dataElement": "de1", "period": "202401", "orgUnit": "ou1", "value": "1.10"}, {"dataElement": "de2", "period": "202401", "orgUnit": "ou1", "value": "5", "deleted": True}]}
    (tmp_path / "v.json").write_text(json.dumps(whole))
    p = epifiles.open(tmp_path / "v.json")
    p.save(tmp_path / "w.json", "dhis2")
    assert json.loads((tmp_path / "w.json").read_text()) == whole
    notes = " ".join(p.save(tmp_path / "w.csv", "dhis2"))
    assert "marked as deleted" in notes and "completeDate, dataSet" in notes and "de2" not in (tmp_path / "w.csv").read_text()


def test_dhis2_answers_it_accepts(tmp_path):
    p = one([F("n", "number", required=True), F("m", "number"), F("t", "time")], [{"n": 1e-7, "m": float("inf"), "t": time(10, 30)}, {}])
    p.save(tmp_path / "e.json", "dhis2")
    events = json.loads((tmp_path / "e.json").read_text())["events"]
    assert [v["value"] for v in events[0]["dataValues"]] == ["0.0000001", "10:30"]
    assert not any(x["compulsory"] for x in json.loads((tmp_path / "e.metadata.json").read_text())["programStages"][0]["programStageDataElements"])


def test_dhis2_lists_inside_objects_go_back_where_they_were(tmp_path):
    whole = {"trackedEntities": [{"trackedEntity": "a1", "trackedEntityType": "p", "orgUnit": "o", "relationships": [{"relationship": "r", "from": {"trackedEntity": {"trackedEntity": "a1", "attributes": [{"attribute": "at", "value": "v"}]}}}]}]}
    (tmp_path / "t.json").write_text(json.dumps(whole))
    epifiles.open(tmp_path / "t.json").save(tmp_path / "u.json", "dhis2")
    assert json.loads((tmp_path / "u.json").read_text()) == whole


def test_redcap_instrument_without_the_record_id(tmp_path):
    form = epifiles.redcap.RedcapForm("visits", [Field("weight", "", "number", 1, details={"kind": "text", "validation": "number"})])
    form._entries = {("S-9", "e1", 1): (None, {"weight": "60.5"}), ("S-9", "e1", 2): (None, {"weight": "61.5"})}
    p = Project("t", [form])
    p.repeating_events = {"e1"}
    p.save(tmp_path / "p.json")
    epifiles.open(tmp_path / "p.json").save(tmp_path / "a.csv", "redcap")
    rows = list(csv.DictReader((tmp_path / "a.csv").open(encoding="utf-8")))
    assert [(r["record_id"], r["weight"], r["redcap_repeat_instrument"]) for r in rows] == [("S-9", "60.5", ""), ("S-9", "61.5", "")]
    with pytest.raises(FileError, match="no form called nonsense"):
        p.save(tmp_path / "a.csv", "redcap", form="nonsense")


def test_odk_wording_and_names_it_accepts(tmp_path):
    a = Form("a", [F("c", "option", [("1", "Cost ${amt}")])], records=[{"c": "1"}])
    b = Form("data", [F("d")], parent="a", records=[{"_record": 1, "_parent": 1, "d": "x"}], **LINKED)
    b.title = "The ${data}"
    Project("t", [a, b]).save(tmp_path / "a.zip")
    sheets = xlsx.read(tmp_path / "a.form.xlsx")
    assert not any("${" in str(v) for s in sheets.values() for r in s for v in r) and ["begin repeat", "data_2"] in [r[:2] for r in sheets["survey"]]


# Statistics programs, R, dBase, Excel and CSV


def test_one_long_answer_does_not_spoil_the_others(tmp_path):
    q, notes = again(one([F("a"), F("b", "number")], [{"a": "é" * 50_000, "b": 5}, {"a": "short", "b": 6}]), tmp_path / "l.sav")
    assert [len(r["a"]) for r in q.forms[0].records()] == [16_383, 5] and any("cut short" in n for n in notes)


@pytest.mark.parametrize("name", ["a.dta", "a.sav"])
def test_questions_named_after_commands(tmp_path, name):
    rows = again(one([F(n, "number") for n in ("if", "in", "str5", "TO", "ALL")] + [F("ж" * 64)], [{"if": 1, "in": 2, "str5": 3, "TO": 4, "ALL": 5}]), tmp_path / name)[0].forms[0].records()
    assert list(rows[0].values())[1:6] == [1, 2, 3, 4, 5]


@pytest.mark.parametrize("name", ["a.dta", "a.sav", "a.rds", "a.xlsx", "a.dat"])
@pytest.mark.parametrize("choices, answers", [([("1", "Male"), ("2", "Female")], [1, 2]), ([(1, "Male"), (2, "Female")], ["1", "2"]), ([(1, "2"), (3, "x")], [1, 2]), ([(1, "A (3)"), (2, "A"), (3, "A")], [1, 2]), ([(3_000_000_000, "Many")], [3_000_000_000]), ([("notanswered", "None", True)], ["notanswered"])])
def test_lists_and_answers_of_different_types(tmp_path, name, choices, answers):
    q, _ = again(one([F("a", "option", choices)], [{"a": v} for v in answers]), tmp_path / name)
    got = [r[q.forms[0].fields[-1].name] for r in q.forms[0].records()]
    assert len(got) == len(answers) and len({str(v) for v in got}) == len(answers)
    if name != "a.rds":
        assert [str(v) for v in got] == [str(v) for v in answers]


def test_excel_files_that_open_again(tmp_path):
    p = Project("t", [Form("a\x01b", [F("n", "number")], key_columns=["case id"], id_column="case id", records=[{"case id": "x", "n": float("inf")}]), Form("only", [Field("l", "Read this", "label")], records=[], key_columns=[]), one([F("photo", "image")], [{"photo": "a.jpg"}], name="c").forms[0]])
    q, notes = again(p, tmp_path / "a.xlsx")
    assert [len(f.records()) for f in q.forms] == [1, 0, 1] and q.forms[0].id_column == "case id" and q.forms[2].records()[0]["photo"] == "a.jpg"
    assert any("infinite" in n for n in notes)


def test_dbase_long_text_and_small_numbers(tmp_path):
    (tmp_path / "a.fpt").write_bytes(b"\0" * 2000)
    q, _ = again(one([F("t"), F("n", "number"), F("i", "number")], [{"t": "new\ntext", "n": 3e-17, "i": float("inf")}, {"t": "b\nc", "n": 0.25}]), tmp_path / "a.dbf")
    rows = q.forms[0].records()
    assert [r["T"] for r in rows] == ["new\ntext", "b\nc"] and [float(r["N"]) for r in rows] == [3e-17, 0.25] and rows[0]["I"] is None


def test_csv_with_long_answers_and_semicolons(tmp_path):
    q, _ = again(one([F("a;b;c"), F("b")], [{"a;b;c": "é" * 140_000, "b": "x"}]), tmp_path / "a.csv")
    assert len(q.forms[0].records()[0]["a;b;c"]) == 140_000


# The library's own format, and what's said when saving


def test_json_keeps_damaged_text_and_programs(tmp_path):
    p = one([F("a")], [{"a": "a\ud800b"}])
    p.programs = {"Statistics": "READ x"}
    q, _ = again(p, tmp_path / "a.json")
    assert q.forms[0].records()[0]["a"] == "a\ud800b" and q.programs == p.programs


def test_json_dates_mean_the_same_in_every_python(tmp_path):
    (tmp_path / "a.json").write_text('{"epifiles": 1, "forms": [{"name": "a", "fields": [{"name": "d", "type": "date"}, {"name": "t", "type": "datetime"}], "records": [{"d": "20240229", "t": "2024-02-29T10:00:00.5Z"}, {"d": "2024-02-29"}]}]}')
    a, b = epifiles.open(tmp_path / "a.json").forms[0].records()
    assert a["d"] == "20240229" and a["t"].isoformat() == "2024-02-29T10:00:00.500000+00:00" and b["d"] == date(2024, 2, 29)


def test_notes_cover_what_reading_found(tmp_path):
    notes = epifiles.open(DATA / "epiinfo3.mdb").save(tmp_path / "a.xlsx")
    assert any("grids in Epi Info 3" in n for n in notes)
    assert any("check code was left out" in n for n in epifiles.open(DATA / "EColi.prj").save(tmp_path / "e.epx"))


def test_messages_say_what_to_do(tmp_path):
    p = one([F("a")], [{"a": "x"}])
    p.save(tmp_path / "a.sav", "SPSS")
    for path, more, said in ((tmp_path / "a.sav", {"format": "word"}, "no format called word"), (tmp_path / "a.xls", {}, "endings are .json"), (tmp_path / "none" / "a.csv", {}, "no folder")):
        with pytest.raises(FileError, match=said):
            p.save(path, **more)
    with pytest.raises(FileError, match="is a folder"):
        epifiles.open(tmp_path)
    with pytest.raises(FileError, match="no encoding called klingon"):
        epifiles.open(tmp_path / "a.sav", encoding="klingon")
    with pytest.raises(ValueError, match="already has a column"):
        one([F("_record")], [])


def test_command_line_mistakes(tmp_path, capsys, monkeypatch):
    from epifiles.__main__ import main

    source = str(tmp_path / "a.json")
    one([F("s", "option", [("m", "Male")])], [{"s": "m"}]).save(source)
    for wrong in ([source, str(tmp_path / "b.xlsx")], [source, "--format", "spss"]):
        with pytest.raises(SystemExit):
            main(wrong)
    assert "--save" in capsys.readouterr().err and not (tmp_path / "b.xlsx").exists()
    assert main([source, "--save", str(tmp_path / "b.csv"), "--labels"]) == 0 and "Male" in (tmp_path / "b.csv").read_text(encoding="utf-8-sig")
    monkeypatch.setenv("EPIFILES_PASSWORD", "x")
    assert main([source, "--save", str(tmp_path / "b.edp7")]) == 0 and main([str(tmp_path / "b.edp7")]) == 0


def test_a_list_of_r_tables(tmp_path):
    pytest.importorskip("pyreadr")
    a = Form("a", [F("n")], records=[{"n": "x"}])
    assert any("list" in n for n in Project("t", [a, Form("b", [F("n")], records=[])]).save(tmp_path / "m.rds"))
    with pytest.raises(FileError, match="no data frames"):
        epifiles.open(tmp_path / "m.rds")


def test_limits_on_dates(tmp_path):
    p = one([F("d", "date", lower="2020-02-01"), F("e", "date", lower="1/2/2020"), F("n", "number", upper="9")], [{"d": date(2021, 1, 1), "e": date(2021, 1, 1), "n": 3}])
    q, notes = again(p, tmp_path / "a.db")
    assert [(f.lower, f.upper) for f in q.forms[0].fields] == [("01-02-2020", "31-12-9999"), (None, None), ("-999999999999999", "9")] and q.forms[0]["d"].pattern == "DD-MM-YYYY"
    assert [n for n in notes if "highest" in n][0].endswith(": e.")
    q, notes = again(p, tmp_path / "a.csv", "redcap", ".dictionary.csv")
    assert [(f.lower, f.upper) for f in q.forms[0].fields if f.name in "den"] == [("2020-02-01", None), (None, None), (None, "9")]
    assert any("3 questions, such as d in t" in n for n in p.save(tmp_path / "a.dta"))
    own = epifiles.open(DATA / "EColi.prj")
    q, notes = again(own, tmp_path / "e.db")
    assert not any("highest" in n for n in notes) and [(f.lower, f.upper, f.pattern) for f in own.forms[0].fields if f.type == "date"] == [(f.lower, f.upper, f.pattern) for f in q.forms[0].fields if f.type == "date"]


def test_go_data_with_a_list_of_dictionaries(tmp_path):
    (tmp_path / "c.json").write_text(json.dumps([{"id": "1", "firstName": "A", "visualId": "v", "classification": "x", "questionnaireAnswers": {"q": [{"value": "1"}]}}]))
    (tmp_path / "o.json").write_text(json.dumps({"id": "o", "name": "n", "caseInvestigationTemplate": [{"text": "Fever?", "variable": "q", "answerType": "LNG_REFERENCE_DATA_CATEGORY_QUESTION_ANSWER_TYPE_FREE_TEXT"}]}))
    assert epifiles.open(tmp_path / "c.json", dictionary=[tmp_path / "o.json"]).forms[0]["q"].prompt == "Fever?"
    with pytest.raises(FileError, match="only have one dictionary"):
        epifiles.open(DATA / "odk" / "submissions.zip", dictionary=[DATA / "odk" / "form.xlsx"] * 2)


def test_go_data_boxes_nobody_ticked_on_a_later_date(tmp_path):
    (tmp_path / "c.json").write_text(json.dumps([{"id": "1", "firstName": "A", "visualId": "v", "classification": "x", "questionnaireAnswers": {"s": [{"date": "2024-01-01T00:00:00.000Z", "value": ["a", "b"]}, {"date": "2024-01-02T00:00:00.000Z", "value": ["a"]}]}}]))
    rows = epifiles.open(tmp_path / "c.json").forms[1].records()
    assert [[v for k, v in r.items() if "/" in k] for r in rows] == [[True, True], [True, False]]


def test_r_codes_without_labels(tmp_path):
    q, _ = again(one([F("a", "option", [("a", ""), ("b", "")])], [{"a": "a"}, {"a": "b"}]), tmp_path / "a.rds")
    assert [r["a"] for r in q.forms[0].records()] == ["a", "b"]


def test_codes_match_their_answers(tmp_path):
    p = one([F("a", "option", [(1, "One")])], [{"a": 1.0}, {"a": float("nan")}])
    p.save(tmp_path / "g.json", "godata")
    assert json.loads((tmp_path / "g.json").read_text())[0]["questionnaireAnswers"]["a"][0]["value"] == "1"
    assert not any("aren't in its list" in n for n in p.save(tmp_path / "d.json", "dhis2"))
    assert json.loads((tmp_path / "d.json").read_text())["events"][0]["dataValues"][0]["value"] == "1"
    assert again(p, tmp_path / "a.dat")[0].forms[0].records()[0]["A"] == 1


def test_codes_for_missing_answers_without_a_list_do_not_become_one(tmp_path):
    p = one([F("age", "number", [(999, "Not known", True)])], [{"age": 34}, {"age": 999}])
    for name in ("a.sav", "a.rec"):
        q, _ = again(p, tmp_path / name)
        f = q.forms[0].fields[-1]
        assert f.type == "number" and [(c.value, c.missing) for c in q.forms[0].choices(f.name)] == [(999, True)]
    notes = p.save(tmp_path / "a.zip")
    assert "integer" in [r[0] for r in xlsx.read(tmp_path / "a.form.xlsx")["survey"]] and any("ordinary answers now: 999" in n for n in notes)
    assert any("Codes for missing answers are ordinary" in n for n in p.save(tmp_path / "a.db"))


def test_long_numbers_in_epidata_and_go_data(tmp_path):
    p = one([F("n", "number")], [{"n": 12345678901234567}])
    assert again(p, tmp_path / "a.epx")[0].forms[0].records()[0]["n"] == "12345678901234567"
    p.save(tmp_path / "a.json", "godata")
    assert '"12345678901234567"' in (tmp_path / "a.json").read_text()


@pytest.mark.parametrize("name", ["a.sav", "a.xpt", "a.dta"])
def test_types_of_columns_with_no_answers(tmp_path, name):
    kinds = ["date", "datetime", "time"]
    q, _ = again(one([F(k, k) for k in kinds] + [F("n", "number")], [{"n": 1}]), tmp_path / name)
    assert [f.type for f in q.forms[0].fields[:3]] == kinds


def test_sas_says_a_blank_last_record_is_lost(tmp_path):
    assert any("last record is blank" in n for n in one([F("a")], [{"a": "x"}, {}]).save(tmp_path / "a.xpt"))


def test_codes_that_only_look_like_numbers_in_stata(tmp_path):
    assert again(one([F("a", "option", [("--5", "x")])], [{"a": "--5"}]), tmp_path / "a.dta")[0].forms[0].records()[0]["a"] == "--5"


def test_rec_check_file_that_stops_short(tmp_path):
    one([F("a")], [{"a": "x"}]).save(tmp_path / "a.rec")
    (tmp_path / "a.chk").write_text("a\n  LEGAL INCLUDE")
    form = epifiles.open(tmp_path / "a.rec").forms[0]
    form.records()
    assert any("another file" in p for p in form.problems)


def test_dbase_7_whole_numbers(tmp_path):
    import struct

    column = struct.pack("<32scBB13x", b"Count", b"I", 4, 0)
    rows = b"".join(b" " + struct.pack(">I", n + 2**31) for n in (34, -5))
    for version in (0x8C, 4):
        (tmp_path / "a.dbf").write_bytes(struct.pack("<4BIHH", version, 124, 1, 1, 2, 68 + 48 + 1, 5) + bytes(56) + column + b"\r" + rows)
        assert [r["Count"] for r in epifiles.open(tmp_path / "a.dbf").forms[0].records()] == [34, -5]


# From the second review


@pytest.mark.parametrize("name", ["a.sav", "a.dta", "a.xpt"])
def test_long_ids_are_not_rounded_because_of_their_codes(tmp_path, name):
    long = "123456789012345678"
    for field in (F("i", "text", [("9", "9", True)]), F("i", "option", [("9", "Nine"), (long, "Long")])):
        q, _ = again(one([field], [{"i": long}, {"i": "9"}]), tmp_path / name)
        assert [r["i"] for r in q.forms[0].records()] == [long, "9"]


def test_long_ids_still_match_their_children_in_epidata(tmp_path):
    a = Form("A", [F("n", "number")], key_columns=["id"], id_column="id", records=[{"id": 1, "n": 1}, {"id": 2**60, "n": 2}])
    b = Form("B", [F("m", "number")], parent="A", key_columns=["up"], parent_column="up", records=[{"up": 1, "m": 3}])
    q, notes = again(Project("x", [a, b]), tmp_path / "a.epx")
    up, down = q["A"].records(), q["B"].records()
    assert [r["id"] for r in up] == ["1", str(2**60)] and down[0]["id"] == "1" and any("written as text" in n for n in notes)


def test_missing_codes_on_dates(tmp_path):
    from datetime import date

    for rows in ([{"d": date(2020, 2, 1)}, {"d": date(1909, 9, 9)}], [{"d": None}]):
        p = one([F("d", "date", [(date(1909, 9, 9), "", True)]), F("n", "number")], [{**r, "n": 1} for r in rows])
        q, _ = again(p, tmp_path / "a.rec")
        assert q.forms[0]["d"].type == "date" and [(c.value, c.missing) for c in q.forms[0].choices("d")] == [(date(1909, 9, 9), True)]
        for name in ("a.sav", "a.dta", "a.xpt"):
            r, notes = again(q, tmp_path / name)
            assert [x["d"] for x in r.forms[0].records()] == [x["d"] for x in rows] and any("what some of its answers mean" in n for n in notes)
        assert [x["d"] for x in q.forms[0].records(labels=True)] == [x["d"] for x in rows]


def test_text_codes_for_missing_answers_in_cspro_are_mentioned(tmp_path):
    _, notes = again(one([F("a", "option", [("a", "A"), ("x", "Unknown", True)])], [{"a": "a"}]), tmp_path / "a.csdb")
    assert any("can only mark numbers" in n for n in notes)


def test_notes_say_only_what_happened(tmp_path):
    q, notes = again(one([F("age", "number", [(99, "99", True)])], [{"age": 5}]), tmp_path / "a.xlsx")
    assert q.forms[0].choices("age")[0].missing and not any("ordinary" in n for n in notes)
    _, notes = again(one([F("a")], [{"a": "x"}, {}, {}]), tmp_path / "a.xpt")
    assert any("last 2 records are blank" in n for n in notes)


def test_a_question_called_uniquekey_is_not_the_order(tmp_path):
    q, _ = again(one([F("UniqueKey", "number"), F("a")], [{"UniqueKey": 3, "a": "first"}, {"UniqueKey": 1, "a": "second"}]), tmp_path / "a.db")
    assert [r["a"] for r in q.forms[0].records()] == ["first", "second"]


def test_dbase_7_blanks_and_timestamps(tmp_path):
    import struct

    columns = b"".join(struct.pack("<32scBB13x", n, k, w, 0) for n, k, w in ((b"N", b"I", 4), (b"T", b"@", 8), (b"C", b"C", 1)))
    rows = b" " + bytes(4) + struct.pack(">d", 6.3e13) + b"x" + b" " + struct.pack(">I", 2**31) + bytes(8) + b"y"
    (tmp_path / "a.dbf").write_bytes(struct.pack("<4BIHH", 4, 124, 1, 1, 2, 68 + 144 + 1, 14) + bytes(56) + columns + b"\r" + rows)
    f = epifiles.open(tmp_path / "a.dbf").forms[0]
    assert [(r["N"], r["T"], r["C"]) for r in f.records()] == [(None, None, "x"), (0, None, "y")] and any("weren't read: T" in n for n in f.notes + f.problems)


def test_json_leaves_out_links_to_records_that_are_not_there(tmp_path):
    p = epifiles.open(DATA / "EColi.mdb")
    p.save(tmp_path / "a.json")
    data = json.loads((tmp_path / "a.json").read_text(encoding="utf-8"))
    data["forms"][0]["records"].pop(0)
    (tmp_path / "b.json").write_text(json.dumps(data), encoding="utf-8")
    notes = epifiles.open(tmp_path / "b.json").save(tmp_path / "c.json")
    left = json.loads((tmp_path / "c.json").read_text(encoding="utf-8"))["links"]
    assert len(left) < 5 and f"{5 - len(left)} links between records" in notes[0]
