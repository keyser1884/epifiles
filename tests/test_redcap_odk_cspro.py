"""Behaviour of the REDCap, ODK and CSPro modules that no other test would notice breaking. Files are checked by what's in them, not by reading them back."""
import csv
import re
import sqlite3
import zipfile
from contextlib import closing
from datetime import date, datetime, time, timedelta, timezone

import pytest

import epifiles
from test_redcap import xml
from epifiles import Choice, Field, Form, Project, xlsx
from epifiles.tables import write_workbook


def F(name, kind="text", choices=(), **more):  # noqa: N802
    details = {**more.pop("details", {}), **({"choices": [Choice(*c) for c in choices]} if choices else {})}
    return Field(name, more.pop("prompt", ""), kind, 1, details=details, **more)


def project(fields, rows, *others):
    return Project("p", [Form("t", fields, records=rows), *others])


def child(name, parent, fields, rows):
    return Form(name, fields, parent=parent, records=rows, key_columns=["_record", "_parent"], id_column="_record", parent_column="_parent")


def table(path):
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


# ---------------------------------------------------------------- REDCap

HEADINGS = ("Variable / Field Name,Form Name,Section Header,Field Type,Field Label,Choices,Field Note,Text Validation Type,Text Validation Min,Text Validation Max,Identifier?,"
            "Branching Logic,Required Field?,Custom Alignment,Question Number,Matrix Group Name,Matrix Ranking?,Field Annotation").split(",")


def redcap(folder, questions, data):
    """questions are (name, form, type, choices, validation)."""
    with open(folder / "d.csv", "w", encoding="utf-8", newline="") as f:
        csv.writer(f).writerows([HEADINGS, *([name, form, "", kind, name.upper(), choices, "", validation, *[""] * 10] for name, form, kind, choices, validation in questions)])
    (folder / "a.csv").write_text(data, encoding="utf-8")
    return epifiles.open(folder / "a.csv", dictionary=folder / "d.csv")


def test_redcap_keeps_seconds_its_validation_has_no_place_for(tmp_path):
    p = redcap(tmp_path, [("id", "a", "text", "", ""), ("seen", "a", "text", "", "datetime_ymd")], "id,seen,a_complete\n1,2024-01-02 03:04:05,2\n2,2024-01-02 03:04,2\n")
    p.save(tmp_path / "b.csv", "redcap")
    assert [r["seen"] for r in table(tmp_path / "b.csv")] == ["2024-01-02 03:04:05", "2024-01-02 03:04"]


def test_redcap_says_what_changed_in_a_copy_of_its_own_project(tmp_path):
    p = redcap(tmp_path, [("id", "a", "text", "", ""), ("town", "a", "sql", "select 1", "")], "id,redcap_event_name,town,a_complete\n1,first,5,2\n")
    notes = p.save(tmp_path / "b.csv", "redcap")
    assert any("town got its answers from a query" in n for n in notes) and any("project has events" in n for n in notes)
    form = epifiles.redcap.RedcapForm("a", [F("id", details={"kind": "text"}), F("n", "option", [("1", "One")], details={"kind": "radio"})], missing=[("NK", "Not known")])
    form._entries = {("1", None, None): (None, {"id": "1", "n": "NK"})}
    assert any("codes for missing answers" in n for n in Project("p", [form]).save(tmp_path / "c.csv", "redcap"))


def test_redcap_older_names_for_number_types(tmp_path):
    """Its XML has int and float where the data dictionary only accepts integer and number."""
    form = epifiles.redcap.RedcapForm("a", [F("id", details={"kind": "text"}), *(F(v, "number", details={"kind": "text", "validation": v}) for v in ("int", "float"))])
    form._entries = {("1", None, None): (None, {"id": "1", "int": "2", "float": "3.5"})}
    Project("p", [form]).save(tmp_path / "a.csv", "redcap")
    assert [r["Text Validation Type OR Show Slider Number"] for r in table(tmp_path / "a.dictionary.csv")] == ["", "integer", "number"]


def test_redcap_boxes_whose_codes_had_to_change(tmp_path):
    project([F("s", "choices", [("dry cough", "Dry cough"), ("-1", "None")])], [{"s": "-1"}, {"s": None}]).save(tmp_path / "a.csv", "redcap")
    rows = table(tmp_path / "a.csv")
    assert [(r["s____1"]) for r in rows] == ["1", "0"]


def test_redcap_says_parts_of_a_second_are_lost(tmp_path):
    notes = project([F("at", "time")], [{"at": time(1, 2, 3, 500000)}]).save(tmp_path / "a.csv", "redcap")
    assert table(tmp_path / "a.csv")[0]["at"] == "01:02:03" and any("at in t has parts of a second" in n for n in notes)


def test_redcap_calculations_can_give_text(tmp_path):
    p = redcap(tmp_path, [("id", "a", "text", "", ""), ("due", "a", "calc", "x", "")], "id,due,a_complete\n1,2024-01-02,2\n2,4.5,2\n")
    assert [r["due"] for r in p["a"].records()] == ["2024-01-02", 4.5] and p["a"].problems == []


# ---------------------------------------------------------------- ODK

def form(path, survey, choices=(), **more):
    write_workbook(path, [("survey", [["type", "name", "label", *more.get("heads", ())], *survey]), ("choices", [["list_name", "name", "label"], *choices]), *more.get("sheets", ()), ("settings", [["form_id", "default_language"], ["v", more.get("language")]])])
    return path


def submission(path, n=0):
    with zipfile.ZipFile(path) as z:
        return z.read(sorted(z.namelist())[n]).decode("utf-8")


def test_odk_submissions_word_for_word(tmp_path):
    zone = timezone(timedelta(hours=5, minutes=30))
    fields = [F("a"), F("n", "number"), F("d", "date"), F("t", "time"), F("w", "datetime"), F("s", "choices", [("a b", "Two words"), ("c", "C")]), F("one", "option", [("x y", "X")]), F("y", "yes/no")]
    rows = [{"a": "1 < 2 & 'b'", "n": 1e-07, "d": date(2024, 2, 29), "t": time(9, 5, tzinfo=zone), "w": datetime(2024, 1, 2, 3, 4, tzinfo=zone), "s": "c", "one": "x y", "y": False}]
    notes = project(fields, rows).save(tmp_path / "a.zip")
    body = re.search(r"<data [^>]*>(.*)<meta>", submission(tmp_path / "a.zip"), re.S)[1]
    assert body == "<a>1 &lt; 2 &amp; 'b'</a><n>0.0000001</n><d>2024-02-29</d><t>09:05:00+05:30</t><w>2024-01-02T03:04:00+05:30</w><s>c</s><one>x_y</one><y>no</y>"
    assert xlsx.read(tmp_path / "a.form.xlsx")["choices"][1:] == [["list_0_5", "a_b", "Two words"], ["list_0_5", "c", "C"], ["list_0_6", "x_y", "X"], ["yes_no", "yes", "Yes"], ["yes_no", "no", "No"]]
    assert any("x y is x_y" in n for n in notes)
    assert [r[0] for r in xlsx.read(tmp_path / "a.form.xlsx")["survey"][1:]] == ["text", "decimal", "date", "time", "dateTime", "select_multiple list_0_5", "select_one list_0_6", "select_one yes_no"]


def test_odk_says_what_it_leaves_out(tmp_path):
    notes = project([F("a", details={"path": "group/a"}), F("p", "file", details={"type": "audio"})], [{"a": "x\x01y", "p": "a.mp3"}], child("kid", "t", [F("b")], [{"_record": 1, "_parent": 7, "b": "lost"}])).save(tmp_path / "a.zip")
    for said in ("a in t has control characters", "names of files, but not the files", "groups that questions were in", "1 records of kid don't belong"):
        assert any(said in n for n in notes), said
    assert "<a>xy</a>" in submission(tmp_path / "a.zip")


def test_odk_central_numbers_groups_that_share_a_name(tmp_path):
    """Both groups ask the same thing, so only the numbers tell their tables apart."""
    f = form(tmp_path / "f.xlsx", [["text", "n", ""], *(r for g in ("east", "west") for r in (["begin group", g, ""], ["begin repeat", "kid", ""], ["text", "x", ""], ["end repeat"], ["end group"]))])
    with zipfile.ZipFile(tmp_path / "a.zip", "w") as z:
        z.writestr("v.csv", "n,KEY\na,uuid:1\n")
        z.writestr("v-kid~2.csv", "x,PARENT_KEY,KEY\nWes,uuid:1,k2\n")
        z.writestr("v-kid~1.csv", "x,PARENT_KEY,KEY\nEsther,uuid:1,k1\n")
    p = epifiles.open(tmp_path / "a.zip", dictionary=f)
    assert [(x.details["path"], r["x"]) for t in p.forms[1:] for x in t.fields for r in t.records()] == [("east/kid/x", "Esther"), ("west/kid/x", "Wes")]


def test_odk_central_says_what_it_couldnt_read(tmp_path):
    f = form(tmp_path / "f.xlsx", [["text", "n", ""]])
    with zipfile.ZipFile(tmp_path / "a.zip", "w") as z:
        z.writestr("v.csv", "n,KEY,Status\n,uuid:1,not decrypted\nx,uuid:2,\n")
        z.writestr("v-other.csv", "x,PARENT_KEY,KEY\nX,uuid:1,k\n")
    t = epifiles.open(tmp_path / "a.zip", dictionary=f).forms[0]
    t.records()
    assert any(n.startswith("1 records are encrypted") for n in t.problems) and any("doesn't describe, other, which was left out" in n for n in t.problems)


def test_odk_a_read_only_question_can_have_an_answer(tmp_path):
    f = form(tmp_path / "f.xlsx", [["note", "total", "Total"], ["text", "n", ""]])
    (tmp_path / "v.csv").write_text("total,n,KEY\n12,a,uuid:1\n", encoding="utf-8")
    assert epifiles.open(tmp_path / "v.csv", dictionary=f).forms[0].records()[0]["total"] == "12"


def test_xlsform_questions_that_odk_adds(tmp_path):
    f = form(tmp_path / "f.xlsx", [["select_one town or_other", "town", "", None], ["begin repeat", "kid", "", "1 + 2"], ["text", "x", "", None], ["end repeat"]], [["town", "a", "A"]], heads=["repeat_count"])
    (tmp_path / "v.csv").write_text("town,town_other,kid_count,KEY\nother,Bern,3,uuid:1\n", encoding="utf-8")
    t = epifiles.open(tmp_path / "v.csv", dictionary=f).forms[0]
    assert [t.records()[0][k] for k in ("town", "town_other", "kid_count")] == ["other", "Bern", "3"] and t.problems == []


def test_xlsform_language_and_lists_kept_elsewhere(tmp_path):
    f = tmp_path / "f.xlsx"
    write_workbook(f, [("survey", [["type", "name", "label::English (en)", "label::Français (fr)"], ["select_one_external town", "town", "Town", "Ville"]]),
                       ("external_choices", [["list_name", "name", "label"], ["town", "b", "Bern"]]), ("settings", [["form_id", "default_language"], ["v", "Français (fr)"]])])
    t = epifiles.odk.read_form(f).forms[0]
    assert t["town"].prompt == "Ville" and t.choices("town") == [Choice("b", "Bern")]


def test_kobotoolbox_boxes_that_are_true_or_false(tmp_path):
    f = form(tmp_path / "f.xlsx", [["select_multiple s", "s", ""]], [["s", "1", "One"], ["s", "2", "Two"]])
    write_workbook(tmp_path / "k.xlsx", [("v", [["s/1", "s/2", "_index"], [False, True, 1]])])
    assert epifiles.open(tmp_path / "k.xlsx", dictionary=f).forms[0].records()[0]["s"] == "2"


# ---------------------------------------------------------------- CSPro

DCF = "[Dictionary]\nVersion=CSPro 7.0\nLabel=D\nName=D\nRecordTypeStart=1\nRecordTypeLen=1\nPositions=Relative\nZeroFill=No\nDecimalChar=Yes\n\n[Level]\nLabel=L\nName=L\n\n[IdItems]\n\n[Item]\nLabel=ID\nName=ID\nStart=2\nLen=2\n"


def record(name, kind, *more):
    return "\n".join(["", "[Record]", f"Label={name}", f"Name={name}", f"RecordTypeValue='{kind}'", *more, ""])


def item(name, start, length, *more):
    return "\n".join(["", "[Item]", f"Label={name}", f"Name={name}", f"Start={start}", f"Len={length}", *more, ""])


def cspro(folder, dictionary, data):
    (folder / "a.dcf").write_text(DCF + dictionary, encoding="utf-8")
    (folder / "a.dat").write_text(data, encoding="utf-8", newline="")
    return epifiles.open(folder / "a.dat")


def section(path, name):
    """What a dictionary says of one record or item."""
    return next(s for s in path.read_text("utf-8-sig").split("\n\n") if f"\nName={name}\n" in s + "\n").split("\n")


def query(path, sql):
    with closing(sqlite3.connect(path)) as db:
        out = db.execute(sql).fetchall()
        db.commit()
    return out


def test_cspro_dictionary_makes_room_for_more_records_than_before(tmp_path):
    p = cspro(tmp_path, record("R", "1") + item("A", 4, 1) + record("KID", "2", "Required=No", "MaxRecords=2") + item("B", 4, 1), "1 15\r\n2 11\r\n2 12\r\n2 13\r\n")
    p.save(tmp_path / "b.dat")
    said = section(tmp_path / "b.dcf", "KID")
    assert "MaxRecords=3" in said and "Required=No" in said and "RecordLen=4" in said and "Required=No" not in section(tmp_path / "b.dcf", "R")


def test_cspro_dictionary_of_another_survey(tmp_path):
    notes = project([F("day", "date"), F("old", "date"), F("ok", "yes/no"), F("code", "option", [(1, "One | 1"), (8, "Refused", True), (9, "Unknown", True)]), F("at", "time")],
                    [{"day": date(2024, 2, 29), "old": date(987, 1, 2), "ok": False, "code": 9, "at": time(1, 2)}, {}]).save(tmp_path / "a.dat")
    dcf = tmp_path / "a.dcf"
    assert (tmp_path / "a.dat").read_text("utf-8-sig").splitlines()[0] == "1202402290987010209" + "01:02:00"
    assert {"Len=8", "ZeroFill=Yes", "CaptureType=Date", "CaptureDateFormat=YYYYMMDD"} <= set(section(dcf, "OLD"))
    assert section(dcf, "OK_VS1")[-2:] == ["Value=1;Yes", "Value=0;No"]
    assert section(dcf, "CODE_VS1")[-4:] == ["Value=1;One / 1", "Value=8;Refused", "Name=MISSING", "Value=9;Unknown"]
    assert any("at in t is written as text" in n for n in notes)


def test_cspro_codes_and_dates(tmp_path):
    codes = "\n[ValueSet]\nLabel=D\nName=D_VS1\nValue=11111111;Didn't say\nName=REFUSED\n"
    p = cspro(tmp_path, record("R", "1") + item("DAY", 4, 8, "CaptureType=Date", "CaptureDateFormat=DDMMYYYY") + codes, "1 111111111\r\n1 229022024\r\n")
    assert [r["DAY"] for r in p.forms[0].records()] == [11111111, date(2024, 2, 29)] and p.forms[0].choices("DAY") == [Choice(11111111, "Didn't say", True)]
    p.save(tmp_path / "b.dat")
    assert (tmp_path / "b.dat").read_text("utf-8-sig") == "1 111111111\n1 229022024\n"


def test_cspro_database_row_by_row(tmp_path):
    p = cspro(tmp_path, record("R", "1") + item("A", 4, 1) + record("KID", "2", "MaxRecords=9") + item("B", 4, 1), "1 15\r\n2 17\r\n2 18\r\n1125\r\n")
    p.save(tmp_path / "a.csdb")
    db = tmp_path / "a.csdb"
    assert query(db, "SELECT key, file_order, deleted, verified FROM cases ORDER BY file_order") == [(" 1", 1, 0, 0), ("12", 2, 0, 0)]
    assert query(db, "SELECT `level-1-id`, occ, b FROM kid ORDER BY `kid-id`") == [(1, 1, 7), (1, 2, 8)]
    query(db, "UPDATE kid SET occ = 3 - occ")  # occ says what order they're in, and not where the rows are
    query(db, "UPDATE cases SET verified = 1 WHERE file_order = 2")
    q = epifiles.open(db)
    assert [r["B"] for r in q["KID"].records()] == [8, 7] and [r["_status"] for r in q["L"].records()] == ["normal", "verified"]
    q.save(tmp_path / "b.csdb")
    assert query(tmp_path / "b.csdb", "SELECT verified FROM cases ORDER BY file_order") == [(0,), (1,)]


def test_cspro_database_numbers_the_levels_below(tmp_path):
    p = project([F("a")], [{"a": "x"}, {"a": "y"}], child("home", "t", [F("b")], [{"_record": n, "_parent": up, "b": str(n)} for n, up in ((1, 1), (2, 1), (3, 2))]), child("kid", "home", [F("c")], [{"_record": 1, "_parent": 2, "c": "z"}]))
    p.save(tmp_path / "a.csdb")
    assert query(tmp_path / "a.csdb", "SELECT `level-1-id`, occ FROM `level-2` ORDER BY `level-2-id`") == [(1, 1), (1, 2), (2, 1)]
    assert query(tmp_path / "a.csdb", "SELECT `level-2-id`, c FROM kid_rec") == [(2, "z")]


# ---------------------------------------------------------------- answers that used to go missing or change without a word

VISITS = [("id", "person", "text", "", ""), ("name", "person", "text", "", ""), ("dose", "visit", "text", "", "integer")]


def test_redcap_refuses_two_rows_it_cannot_tell_apart(tmp_path):
    for data in ("id,name,person_complete,dose,visit_complete\n1,Ann,2,5,2\n1,,,6,2\n", "id,redcap_repeat_instrument,redcap_repeat_instance,dose,visit_complete\n1,Visit,1,6,2\n"):
        with pytest.raises(epifiles.FileError, match="tell them apart|doesn't describe: Visit"):
            redcap(tmp_path, VISITS, data)
    p = redcap(tmp_path, VISITS, "id,name,person_complete,dose,visit_complete\n1,Ann,2,,\n1,,,6,2\n")
    assert [r["name"] for r in p["person"].records()] == ["Ann"] and [r["dose"] for r in p["visit"].records()] == [6]


def test_redcap_keeps_a_record_with_no_answers(tmp_path):
    p = redcap(tmp_path, VISITS, "id,redcap_event_name,redcap_data_access_group,name,person_complete,dose,visit_complete\n1,a,north,,0,,0\n2,a,,Bob,2,,0\n")
    assert [(r["_record"], r["_group"], r["name"]) for r in p["person"].records()] == [("2", None, "Bob"), ("1", "north", None)]


def test_redcap_keeps_zeros_at_the_start_of_ids(tmp_path):
    p = redcap(tmp_path, [("id", "a", "text", "", "integer"), ("n", "a", "text", "", "number")], "id,n,a_complete\n007,1.50,2\n12,3,2\n")
    assert [(r["id"], r["n"]) for r in p["a"].records()] == [("007", 1.5), ("12", 3)]
    p.save(tmp_path / "b.csv", "redcap")
    assert [r["id"] for r in table(tmp_path / "b.csv")] == ["007", "12"] and "record_id" not in table(tmp_path / "b.csv")[0]


def test_redcap_reports_answers_off_the_list_and_files(tmp_path):
    p = redcap(tmp_path, [("id", "a", "text", "", ""), ("sex", "a", "radio", "1, Male | 2, Female", ""), ("scan", "a", "file", "", "signature")], "id,sex,scan,a_complete\n1,Male,s.png,2\n2,2,,2\n")
    assert [r["sex"] for r in p["a"].records()] == ["Male", "2"] and any("sex has 1 answers that aren't in its list" in n for n in p["a"].problems)
    assert any("scan in a has the names of files" in n for n in p.save(tmp_path / "b.csv", "redcap"))
    assert [r[7] for r in csv.reader(open(tmp_path / "b.dictionary.csv", encoding="utf-8")) if r[0] == "scan"] == ["signature"]


def test_redcap_does_not_take_an_unanswered_question_for_the_id(tmp_path):
    p = redcap(tmp_path, [("id", "a", "text", "", ""), ("s", "visit", "text", "", "date_ymd"), ("w", "visit", "text", "", "integer")], "id,a_complete,s,w,visit_complete\n1,2,,60,2\n")
    p.save(tmp_path / "b.csv", "redcap", form="visit")
    assert table(tmp_path / "b.csv")[0] == {"record_id": "1", "s": "", "w": "60", "visit_complete": "2"}


def test_redcap_xml_mentions_answers_it_does_not_describe(tmp_path):
    text = xml(tmp_path).read_text(encoding="utf-8")
    at = text.index("<ItemData ", text.index("<ClinicalData"))
    (tmp_path / "a.xml").write_text(text[:at] + '<ItemData ItemOID="lost" Value="here"/>' + text[at:], encoding="utf-8")
    assert any("doesn't describe" in n and "lost" in n for f in epifiles.open(tmp_path / "a.xml").forms for n in f.notes)


def odk_form(path, survey):
    write_workbook(path, [("survey", [["type", "name", "label"], *survey]), ("choices", []), ("settings", [["form_id"], ["f"]])])


def test_odk_a_group_and_a_question_with_the_same_spelling(tmp_path):
    odk_form(tmp_path / "f.xlsx", [["begin group", "hh", "H"], ["integer", "size", "S"], ["end group", None, None], ["integer", "hh_size", "T"]])
    for head, row in (("hh_size,size,KEY", "9,2,uuid:1"), ("hh_size,hh_size,KEY", "2,9,uuid:1"), ("hh-size,hh_size,KEY", "2,9,uuid:1")):
        (tmp_path / "a.csv").write_text(f"{head}\n{row}\n", encoding="utf-8")
        r = epifiles.open(tmp_path / "a.csv", dictionary=tmp_path / "f.xlsx").forms[0].records()[0]
        assert (r["size"], r["hh_size"]) == (2, 9), head


def test_odk_accuracy_is_not_taken_for_altitude(tmp_path):
    odk_form(tmp_path / "f.xlsx", [["geopoint", "p", "P"]])
    (tmp_path / "a.csv").write_text("p-Latitude,p-Longitude,p-Altitude,p-Accuracy,KEY\n1.5,2.5,,5,uuid:1\n1.5,2.5,,,uuid:2\n", encoding="utf-8")
    f = epifiles.open(tmp_path / "a.csv", dictionary=tmp_path / "f.xlsx").forms[0]
    assert [r["p"] for r in f.records()] == ["1.5 2.5 0 5", "1.5 2.5"] and any("p has 1 places" in n for n in f.notes)


def test_odk_files_from_any_kind_of_form_are_mentioned(tmp_path):
    notes = project([F("pic", "file", details={"type": "binary", "media": "image/*"})], [{"pic": "a.jpg"}]).save(tmp_path / "a.zip", "odk")
    assert any("names of files" in n for n in notes) and xlsx.read(tmp_path / "a.form.xlsx")["survey"][1][0] == "image"


def survey(folder, status=("deleted", "normal"), ids=(1, 1)):
    main = project([F("hh", "number"), F("roof", "number")], [{"hh": i, "roof": n} for n, i in enumerate(ids, 1)])
    main.save(folder / "a.csdb")
    with closing(sqlite3.connect(folder / "a.csdb")) as db:
        text = db.execute("SELECT dictionary FROM meta").fetchone()[0]
        for n, s in enumerate(status, 1):
            db.execute("UPDATE cases SET deleted=?, verified=?, partial_save_mode=?, partial_save_field_name=? WHERE file_order=?", [s == "deleted", s == "partial", "modify" if s == "partial" else None, "ROOF" if s == "partial" else None, n])
        db.commit()
    return text


def test_cspro_status_is_kept_or_mentioned(tmp_path):
    survey(tmp_path, ("partial", "deleted"))
    p = epifiles.open(tmp_path / "a.csdb")
    assert any("2 questionnaires were deleted" in n for n in p.save(tmp_path / "b.dat", deleted=True))
    p.save(tmp_path / "b.csdb", deleted=True)
    with closing(sqlite3.connect(tmp_path / "b.csdb")) as db:
        assert db.execute("SELECT deleted, verified, partial_save_mode, partial_save_field_name FROM cases ORDER BY file_order").fetchall() == [(0, 1, "modify", "ROOF"), (1, 0, None, None)]


def test_cspro_text_refuses_neighbours_with_the_same_id(tmp_path):
    survey(tmp_path)
    p = epifiles.open(tmp_path / "a.csdb")
    main = next(f for f in p.forms if f.parent is None)
    number = next(f for f in main.fields if f.details["cspro"]["id"])
    for r in main._rows:
        r[number.name] = 1
    with pytest.raises(epifiles.FileError, match="run them together"):
        p.save(tmp_path / "b.dat", deleted=True)
    assert not (tmp_path / "b.dat").exists() and p.save(tmp_path / "b.dat") and p.save(tmp_path / "b.csdb", deleted=True) is not None


def test_cspro_notes_keep_their_place(tmp_path):
    survey(tmp_path, ())
    with closing(sqlite3.connect(tmp_path / "a.csdb")) as db:
        db.execute("INSERT INTO notes SELECT id, 'ROOF', 'x', 2, 1, 3, 'Not sure', 'me', 5 FROM cases LIMIT 1")
        db.commit()
    epifiles.open(tmp_path / "a.csdb").save(tmp_path / "b.csdb")
    with closing(sqlite3.connect(tmp_path / "b.csdb")) as db:
        assert db.execute("SELECT field_name, level_key, record_occurrence, item_occurrence, subitem_occurrence, content, modified_time FROM notes").fetchall() == [("ROOF", "x", 2, 1, 3, "Not sure", 5)]


def test_cspro_yes_and_no_keep_their_wording(tmp_path):
    for codes in ([("1", "Ja"), ("0", "Nee")], [(True, "Ja"), (False, "Nee")]):
        project([F("a", "yes/no", codes)], [{"a": True}]).save(tmp_path / "a.dat")
        text = (tmp_path / "a.dcf").read_text(encoding="utf-8-sig")
        assert "Value=1;Ja" in text and "Value=0;Nee" in text
        (tmp_path / "a.dat").unlink(), (tmp_path / "a.dcf").unlink()


def test_cspro_leaves_out_control_characters_and_says_so(tmp_path):
    notes = project([F("a", prompt="x" * 300)], [{"a": "b\x00c"}]).save(tmp_path / "a.dat")
    assert [r["A"] for r in epifiles.open(tmp_path / "a.dat").forms[0].records()] == ["bc"]
    assert any("control characters" in n for n in notes) and any("255 characters" in n for n in notes)
