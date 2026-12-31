"""Saving in the formats that epidemiology programs use, checked by reading the files back and by looking at what's in them."""
import csv
import re
import sqlite3
import zipfile
from contextlib import closing
from datetime import date, datetime, time
from pathlib import Path

import pytest

import epifiles
from epifiles import Choice, Field, FileError, Form, PasswordError, Project, aes, xlsx

DATA = Path(__file__).parent / "data"


def survey(tmp_path):
    fields = [Field("Person", "What's your name?", "text", required=True), Field("Age", "Age", "number", lower="0", upper="120"), Field("Weight", "", "number"), Field("Seen", "", "date"), Field("Clock", "", "time"), Field("Made", "", "datetime"),
              Field("Ill", "Were you ill?", "yes/no"), Field("Sex", "", "option", details={"choices": [Choice("f", "Female"), Choice("m", "Male"), Choice("u", "Not known", True)]}), Field("When", "", "text"), Field("Notes", "", "multiline")]
    rows = [{"Person": "Zoë & <co>", "Age": 34, "Weight": 61.25, "Seen": date(2024, 2, 29), "Clock": time(9, 30), "Made": datetime(2024, 3, 1, 10, 0, 5), "Ill": True, "Sex": "f", "When": 'said "now"', "Notes": "one\ntwo"},
            {"Person": "Amal", "Age": 7, "Ill": False, "Sex": "m"}, {}]
    visits = Form("Visits", [Field("Clinic", "", "text"), Field("Doses", "", "number")], parent="People", key_columns=["_record", "_parent"], id_column="_record", parent_column="_parent",
                  records=[{"_record": 1, "_parent": 2, "Clinic": "North", "Doses": 1}, {"_record": 2, "_parent": 1, "Clinic": "South", "Doses": 2}, {"_record": 3, "_parent": 1, "Clinic": "East", "Doses": None}])
    return Project(tmp_path / "study.json", [Form("People", fields, records=rows), visits])


def same(form, rows, changed=()):
    got = form.records(True)
    assert len(got) == len(rows)
    for a, b in zip(rows, got):
        for k, v in a.items():
            if k not in changed:
                assert b[k] == v, k


def people(tmp_path):
    p = survey(tmp_path)
    return p, [{k: v for k, v in r.items() if k != "_record"} for r in p["People"].records()]


# .rec


def test_rec(tmp_path):
    p, rows = people(tmp_path)
    notes = p.save(tmp_path / "people.rec", form="People")
    form = epifiles.open(tmp_path / "people.rec").forms[0]
    same(form, rows, {"Person", "Clock", "Made", "Notes"})
    first = form.records()[0]
    assert (first["Person"], first["Clock"], first["Made"], first["Notes"]) == ("Zoë & <co>", "09:30:00", "2024-03-01 10:00:05", "one two")
    assert [(c.value, c.label, c.missing) for c in form.choices("Sex")] == [("f", "Female", False), ("m", "Male", False), ("u", "Not known", True)]
    assert form["Person"].required and (form["Age"].lower, form["Age"].upper) == ("0", "120")
    assert form["Person"].prompt.endswith("What's your name?")
    assert any("line breaks" in n and "Notes" in n for n in notes) and any("Made" in n and "text" in n for n in notes)
    raw = (tmp_path / "people.rec").read_bytes()
    lines = raw.decode("cp1252").split("\r\n")
    assert lines[0] == "11 1" and lines[-1] == ""
    assert all(len(line) <= 79 and line[-1] in "!?^" for line in lines[12:-1])


def test_rec_keeps_status_and_replaces_an_old_check_file(tmp_path):
    f = Form("Old", [Field("A", "", "text")], key_columns=["_record", "_status"], id_column="_record", records=[{"_record": 1, "_status": "deleted", "A": "x"}, {"_record": 2, "_status": "verified", "A": "y"}, {"_record": 3, "_status": "normal", "A": "z"}])
    (tmp_path / "old.chk").write_text("LABELBLOCK\nLABEL a\n x Wrong\nEND\nEND\nA\nCOMMENT LEGAL USE a\nEND\n")
    with pytest.raises(FileError, match="already a file called that"):  # it isn't clear whose it is
        Project(tmp_path / "old", [f]).save(tmp_path / "old.rec", deleted=True)
    (tmp_path / "old.rec").write_text("1 1\n#a 1 1 30 1 2 0 0 112 \nx!\n")
    Project(tmp_path / "old", [f]).save(tmp_path / "old.rec", deleted=True)
    form = epifiles.open(tmp_path / "old.rec").forms[0]
    assert [(r["_status"], r["A"]) for r in form.records(True)] == [("deleted", "x"), ("verified", "y"), ("normal", "z")]
    assert form.choices("A") == []


def test_rec_cuts_long_text_and_says_so(tmp_path):
    notes = Project(tmp_path / "x", [Form("X", [Field("A", "", "text"), Field("B", "", "number"), Field("AVeryLongName1", "", "text"), Field("AVeryLongName2", "", "text")], records=[{"A": "x" * 90, "B": -1.5, "AVeryLongName1": "p", "AVeryLongName2": "語"}])]).save(tmp_path / "x.rec")
    r = epifiles.open(tmp_path / "x.rec").forms[0].records()[0]
    assert (r["A"], r["B"], r["AVeryLongN"], r["AVeryLon_2"]) == ("x" * 80, -1.5, "p", "?")
    assert sum(w in n for n in notes for w in ("cut short", "AVeryLon_2", "can't hold")) == 3


# EpiData


@pytest.mark.parametrize("ending", ["epx", "epz"])
def test_epidata(tmp_path, ending):
    p, rows = people(tmp_path)
    p.save(tmp_path / f"study.{ending}")
    q = epifiles.open(tmp_path / f"study.{ending}")
    same(q["People"], rows, {"Made"})
    assert q["People"].records()[0]["Made"] == "2024-03-01 10:00:05"
    assert [(c.value, c.label, c.missing) for c in q["People"].choices("Sex")] == [("f", "Female", False), ("m", "Male", False), ("u", "Not known", True)]
    assert (q["People"]["Age"].lower, q["People"]["Age"].upper, q["People"]["Person"].required) == ("0", "120", True)
    visits = q["Visits"]
    assert visits.parent == "People"
    assert [r["Clinic"] for r in visits.records()] == ["North", "South", "East"]


def test_epidata_leaves_out_what_xml_cannot_hold(tmp_path):
    notes = Project(tmp_path / "x", [Form("X", [Field("A", "", "text")], records=[{"A": "a\x01b\r\n;c=\"d\""}])]).save(tmp_path / "x.epx")
    assert epifiles.open(tmp_path / "x.epx").forms[0].records()[0]["A"] == 'ab\r\n;c="d"'
    assert any("control characters" in n for n in notes)


# Epi Info 7


def test_epi_info_project(tmp_path):
    p, rows = people(tmp_path)
    notes = p.save(tmp_path / "study.prj")
    q = epifiles.open(tmp_path / "study.prj")
    form = q["People"]
    assert form["When_2"].prompt == "" and any("When in People is called When_2" in n for n in notes)  # Epi Info keeps When for itself
    same(form, [{("When_2" if k == "When" else k): v for k, v in r.items()} for r in rows])
    assert [(c.value, c.label) for c in form.choices("Sex")] == [("f", "Female"), ("m", "Male"), ("u", "Not known")]
    assert form["Sex"].type == "comment legal" and form["Notes"].type == "multiline" and form["Person"].required
    assert form.records(labels=True)[0]["Sex"] == "Female"
    ids = [r["GlobalRecordId"] for r in form.records()]
    assert [r["FKEY"] for r in q["Visits"].records()] == [ids[1], ids[0], ids[0]]
    with closing(sqlite3.connect(tmp_path / "study.db")) as c:
        views = dict(c.execute("select Name, IsRelatedView from metaViews"))
        assert views == {"People": 0, "Visits": 1}
        assert c.execute("select count(*) from metaFields where FieldTypeId = 20").fetchone()[0] == 1
        theirs = sqlite3.connect(f"file:{(DATA / 'SampleDB.db').as_posix()}?mode=ro", uri=True)
        for (name,) in c.execute("select name from sqlite_master where name like 'meta%'").fetchall():
            assert c.execute(f"pragma table_info({name})").fetchall() == theirs.execute(f"pragma table_info({name})").fetchall()
        theirs.close()
    text = (tmp_path / "study.prj").read_text(encoding="utf-8")
    assert str(tmp_path) not in text and str(tmp_path).encode() not in (tmp_path / "study.db").read_bytes()


def test_epi_info_connection_string_is_one_epi_info_can_read(tmp_path):
    import base64

    from epifiles import epiinfo7_write

    # What CDC's source makes of this, worked out with .NET's PasswordDeriveBytes
    key = bytes.fromhex("0EFB48390643FD61B3E53519B4732130")
    sealed = epiinfo7_write._seal("Provider=Epi.Data.SQLite.1.0.0.0;Data Source=a.db")
    assert aes.decrypt(base64.b64decode(sealed), key, b"0f8f*d5bd&cb4~9f") == b"Provider=Epi.Data.SQLite.1.0.0.0;Data Source=a.db"
    # A project that Epi Info made keeps the string it has
    project = Project(tmp_path / "a", [Form("A", [Field("B", "", "text")], records=[{"B": "x"}])])
    project.save(tmp_path / "a.prj")
    text = (tmp_path / "a.prj").read_text()
    (tmp_path / "a.prj").write_text(re.sub('connectionString="[^"]*"', 'connectionString="QUJD"', text))
    project.save(tmp_path / "a.prj")
    assert 'connectionString="QUJD"' in (tmp_path / "a.prj").read_text()


def test_epi_info_copy_of_an_epi_info_project(tmp_path):
    p = epifiles.open(DATA / "grids.mdb")
    p.save(tmp_path / "copy.prj", deleted=True)
    q = epifiles.open(tmp_path / "copy.prj")
    for a in p.forms:
        b = q[a.name]
        assert [(f.name, f.prompt, f.type, f.page) for f in a.fields if f.has_answer] == [(f.name, f.prompt, f.type, f.page) for f in b.fields if f.has_answer]
        keep = [f.name for f in a.fields if f.has_answer]
        assert [{k: r[k] for k in ["GlobalRecordId", *keep]} for r in a.records(True)] == [{k: r[k] for k in ["GlobalRecordId", *keep]} for r in b.records(True)]
        for f in a.fields:
            if f.type == "grid":
                drop = lambda rows: [{k: v for k, v in r.items() if k not in ("UniqueRowId", "GlobalRecordId", "RECSTATUS")} for r in rows]  # noqa: E731
                assert drop(a.grid(f.name)) == drop(b.grid(f.name))


def test_epi_info_leaves_the_old_database_alone_if_it_cannot_finish(tmp_path):
    (tmp_path / "a.db").write_bytes(b"precious")
    bad = Form("A", [Field("B", "", "text")], records=[{"B": "x"}])
    bad.records = lambda *a, **k: 1 / 0
    with pytest.raises(ZeroDivisionError):
        Project(tmp_path / "a", [bad]).save(tmp_path / "a.prj")
    assert (tmp_path / "a.db").read_bytes() == b"precious" and len(list(tmp_path.iterdir())) == 1


def test_comment_legal_answers_are_only_the_code():
    form = epifiles.open(DATA / "SampleDB.db")["Surveillance"]
    listed = [f for f in form.fields if f.type == "comment legal"]
    assert listed
    for f in listed:
        assert all("-" not in str(c.value) for c in form.choices(f.name))


def test_data_package(tmp_path):
    p, rows = people(tmp_path)
    with pytest.raises(FileError, match="password"):
        p.save(tmp_path / "study.edp7")
    p.save(tmp_path / "study.edp7", password="pass Ω")
    with pytest.raises(PasswordError):
        epifiles.open(tmp_path / "study.edp7", password="wrong")
    q = epifiles.open(tmp_path / "study.edp7", password="pass Ω")
    same(q["People"], [{("When_2" if k == "When" else k): v for k, v in r.items()} for r in rows])
    ids = [r["GlobalRecordId"] for r in q["People"].records()]
    assert [r["FKEY"] for r in q["Visits"].records()] == [ids[1], ids[0], ids[0]]


def test_encryption_matches_the_standard():
    # From NIST SP 800-38A, F.2.1 and F.2.5
    start, plain = bytes(range(16)), bytes.fromhex("6bc1bee22e409f96e93d7e117393172aae2d8a571e03ac9c9eb76fac45af8e51")
    assert aes.encrypt(plain, bytes.fromhex("2b7e151628aed2a6abf7158809cf4f3c"), start)[:32].hex() == "7649abac8119b246cee98e9b12e9197d5086cb9b507219ee95db113a917678b2"
    key = bytes.fromhex("603deb1015ca71be2b73aef0857d77811f352c073b6108d72d9810a30914dff4")
    assert aes.encrypt(plain, key, start)[:32].hex() == "f58c4c04d6e5f1ba779eabfb5f7bfbd69cfc4e967edb808d679f777bc6702c7d"
    for n in range(33):
        assert aes.decrypt(aes.encrypt(b"x" * n, key, start), key, start) == b"x" * n


# REDCap


def test_redcap(tmp_path):
    p, rows = people(tmp_path)
    notes = p.save(tmp_path / "study.csv", "redcap", form="People")
    q = epifiles.open(tmp_path / "study.csv", dictionary=tmp_path / "study.dictionary.csv")
    same(q["people"], [{k.lower(): v for k, v in r.items()} for r in rows])
    assert [(c.value, c.label) for c in q["people"].choices("sex")] == [("f", "Female"), ("m", "Male"), ("u", "Not known")]
    assert [(r["_record"], r["_instance"], r["clinic"], r["doses"]) for r in q["visits"].records()] == [("2", 1, "North", 1), ("1", 1, "South", 2), ("1", 2, "East", None)]
    assert any("repeating instruments" in n and "visits" in n for n in notes) and any("stand for a missing answer" in n for n in notes)
    with open(tmp_path / "study.dictionary.csv", encoding="utf-8", newline="") as f:
        head, *body = csv.reader(f)
    assert len(head) == 18 and {len(r) for r in body} == {18}
    kinds = {r[0]: (r[3], r[7]) for r in body}
    assert kinds["age"] == ("text", "integer") and kinds["made"] == ("text", "datetime_seconds_ymd") and kinds["notes"] == ("notes", "") and kinds["sex"] == ("radio", "")


def test_redcap_ticks_and_codes(tmp_path):
    f = Form("A", [Field("Signs", "Which?", "choices", details={"choices": [Choice("fever", "Fever"), Choice("dry cough", "Dry | cough")]}), Field("Town__name", "", "codes", details={"choices": [Choice("Zürich", "Zürich")]})],
             records=[{"Signs": "fever", "Town__name": "Zürich"}, {"Signs": "fever other", "Town__name": "Bern"}])
    notes = Project(tmp_path / "x", [f]).save(tmp_path / "x.csv", "redcap")
    rows = epifiles.open(tmp_path / "x.csv", dictionary=tmp_path / "x.dictionary.csv").forms[0].records()
    assert [(r["signs___fever"], r["signs___dry_cough"], r["signs___other"], r["town_name"]) for r in rows] == [(True, False, False, "Z_rich"), (True, False, True, "Bern")]
    assert "dry_cough, Dry / cough" in (tmp_path / "x.dictionary.csv").read_text(encoding="utf-8")
    assert any("Zürich is Z_rich" in n for n in notes) and any("weren't in its list" in n and "Bern" in n for n in notes)


# ODK


def test_odk(tmp_path):
    p, rows = people(tmp_path)
    notes = p.save(tmp_path / "study.zip", form="People")
    q = epifiles.open(tmp_path / "study.zip", dictionary=tmp_path / "study.form.xlsx")
    same(q["People"], [{**r, "Ill": None if r["Ill"] is None else "yes" if r["Ill"] else "no"} for r in rows])
    assert [(c.value, c.label) for c in q["People"].choices("Sex")] == [("f", "Female"), ("m", "Male"), ("u", "Not known")]
    ids = [r["_record"] for r in q["People"].records()]
    assert sorted((ids.index(r["_parent"]), r["Clinic"], r["Doses"]) for r in q["Visits"].records()) == [(0, "East", None), (0, "South", 2), (1, "North", 1)]
    survey_sheet = xlsx.read(tmp_path / "study.form.xlsx")["survey"]
    assert ["begin repeat", "Visits"] == survey_sheet[-4][:2] and survey_sheet[2][4] == ". >= 0 and . <= 120"
    assert any("study.form.xlsx" in n for n in notes)
    assert len(zipfile.ZipFile(tmp_path / "study.zip").namelist()) == 3


def test_odk_copy_keeps_ids_and_zones(tmp_path):
    p = epifiles.open(DATA / "odk" / "submissions.zip", dictionary=DATA / "odk" / "form.xlsx")
    p.save(tmp_path / "again.zip")
    q = epifiles.open(tmp_path / "again.zip", dictionary=tmp_path / "again.form.xlsx")
    assert [f.name for f in p.forms] == [f.name for f in q.forms]
    for a, b in zip(p.forms, q.forms):
        assert [(r["_parent"] or "").split("/")[0] for r in a.records()] == [(r["_parent"] or "").split("/")[0] for r in b.records()]
        for x, y in zip(a.records(), b.records()):
            for f in a.fields:
                if f.has_answer:
                    assert x[f.name] == y[f.name.replace("/", "_")], f.name


def test_odk_with_no_records(tmp_path):
    Project(tmp_path / "x", [Form("A", [Field("B", "", "text")], records=[])]).save(tmp_path / "x.zip")
    assert epifiles.open(tmp_path / "x.zip", dictionary=tmp_path / "x.form.xlsx").forms[0].records() == []


@pytest.mark.parametrize("name, more", [("x.csv", {"format": "redcap"}), ("x.zip", {})])
def test_one_form_at_a_time(tmp_path, name, more):
    p = Project(tmp_path / "x", [Form("A", [Field("B", "", "text")], records=[{"B": "1"}]), Form("C", [Field("D", "", "text")], records=[{"D": "2"}])])
    with pytest.raises(FileError, match="A, C"):
        p.save(tmp_path / name, **more)
    with pytest.raises(FileError, match="no form called Z"):
        p.save(tmp_path / name, form="Z", **more)
    p.save(tmp_path / name, form="C", **more)


def test_records_without_a_parent_are_announced(tmp_path):
    p = survey(tmp_path)
    p["Visits"]._rows[0]["_parent"] = 99
    for name, more in (("x.csv", {"format": "redcap", "form": "People"}), ("x.zip", {"form": "People"}), ("x.prj", {})):
        assert any("1 records of Visits don't belong" in n for n in p.save(tmp_path / name, **more))


def test_a_project_with_no_forms_is_refused(tmp_path):
    for name in ("x.epx", "x.prj", "x.rec", "x.zip", "x.xlsx"):
        with pytest.raises(FileError, match="no forms"):
            Project(tmp_path / "x").save(tmp_path / name)
    assert not list(tmp_path.iterdir())


def test_one_form_of_a_format_that_holds_several(tmp_path):
    p = survey(tmp_path)
    for name in ("x.epx", "x.prj", "x.json", "x.xlsx"):
        p.save(tmp_path / name, form="visits")
        assert [f.name for f in epifiles.open(tmp_path / name).forms] == ["Visits"]
        p.save(tmp_path / name, form="People")  # with the form that belongs to it
        assert [f.name for f in epifiles.open(tmp_path / name).forms] == ["People", "Visits"]
    with pytest.raises(FileError, match="no option called colour"):
        p.save(tmp_path / "x.epx", colour="red")


def test_command_line_asks_for_the_password_of_a_package(tmp_path, monkeypatch, capsys):
    from epifiles.__main__ import main

    survey(tmp_path).save(tmp_path / "study.json")
    monkeypatch.setattr("getpass.getpass", lambda _: "secret")
    assert main([str(tmp_path / "study.json"), "--save", str(tmp_path / "new.edp7")]) == 0
    assert len(epifiles.open(tmp_path / "new.edp7", password="secret").forms) == 2
    assert main([str(tmp_path / "study.json"), "--save", str(tmp_path / "new.epx"), "--form", "Nobody"]) == 1
    assert "has no form called Nobody. It has People, Visits." in capsys.readouterr().err



# Layout and rules that reading the file back doesn't show


def one(tmp_path, fields, rows, **more):
    return Project(tmp_path / "x", [Form("X", fields, records=rows, **more)])


def test_rec_layout(tmp_path):
    p = one(tmp_path, [Field("N", "", "number"), Field("D", "", "number"), Field("T", "", "text"), Field("W", "", "text"), Field("Z", "", "text")], [{"N": 5, "D": 2.25, "T": "€", "W": "w" * 70, "Z": "z"}, {"N": 1234, "D": 10.5, "T": "ok", "W": "", "Z": ""}])
    assert not any("can't hold" in n for n in p.save(tmp_path / "x.rec"))
    lines = (tmp_path / "x.rec").read_bytes().decode("cp1252").split("\r\n")
    assert [line.split()[6:8] for line in lines[1:4]] == [["0", "4"], ["102", "5"], ["1", "2"]]
    assert lines[6] == "   5 2.25€ " + "w" * 67 + "!" and lines[7] == "wwwz!"


def test_epi_info_layout(tmp_path):
    listed = [Choice("1-a", "First"), Choice("2-b", "Second")]
    plain = [Choice("x", "x"), Choice("y", "y")]
    fields = [Field("Clock", "", "time"), Field("Story", "", "text"), Field("Hyphens", "", "option", details={"choices": listed}), Field("One", "", "codes", details={"choices": plain}), Field("Two", "", "codes", details={"choices": plain})]
    p = one(tmp_path, fields, [{"_status": "deleted", "CaseNo": "C-7", "Clock": time(9, 5), "Story": "x" * 300, "Hyphens": "1-a", "One": "x", "Two": "y"}, {"_status": "normal", "CaseNo": "C-7", "Hyphens": "2-b"}], key_columns=["CaseNo", "_status"], id_column="CaseNo")
    notes = p.save(tmp_path / "x.prj", deleted=True)
    form = epifiles.open(tmp_path / "x.prj").forms[0]
    assert [r["CaseNo"] for r in form.records()] == ["C-7"] and [r["CaseNo"] for r in form.records(True)] == ["C-7", "C-7"]  # an ID that isn't Epi Info's kind becomes a question
    assert form["Story"].type == "multiline" and form["Hyphens"].type == "legal values" and any("Hyphens" in n and "hyphen" in n for n in notes)
    assert form["One"].choices_table == form["Two"].choices_table
    with closing(sqlite3.connect(tmp_path / "x.db")) as c:
        assert c.execute("select Clock from X1 where Clock is not null").fetchall() == [("1899-12-30 09:05:00",)]
        assert len(set(c.execute("select GlobalRecordId from X").fetchall())) == 2
    p.save(tmp_path / "x.edp7", password="p")
    from epifiles import datapackage

    ticks = (datetime(1899, 12, 30, 9, 5) - datetime(1, 1, 1)).total_seconds() * 10_000_000
    assert f'<Field Name="Clock">{int(ticks)}</Field>' in package_text(tmp_path / "x.edp7", datapackage)


def package_text(path, datapackage):
    import base64
    import gzip
    import hashlib

    plain = aes.decrypt(path.read_bytes(), hashlib.pbkdf2_hmac("sha1", b"p", datapackage._SALT, datapackage._ROUNDS, 32), datapackage._START)
    return gzip.decompress(base64.b64decode(plain[len(datapackage._MARK) :])[4:]).decode("utf-16-le")


def test_epi_info_forms_whose_tables_would_clash(tmp_path):
    a = Form("Visit", [Field("A", "", "text")], records=[{"A": "1"}])
    b = Form("Visit1", [Field("B", "", "text")], records=[{"B": "2"}])
    Project(tmp_path / "x", [a, b]).save(tmp_path / "x.prj")
    assert sorted(v for f in epifiles.open(tmp_path / "x.prj").forms for r in f.records() for v in r.values() if v in ("1", "2")) == ["1", "2"]


def test_epi_info_related_form_whose_parent_is_unknown(tmp_path):
    child = Form("Child", [Field("A", "", "text")], key_columns=["Up"], id_column=None, parent_column="Up", records=[{"Up": "nobody", "A": "1"}])
    assert not any("belong" in n for n in Project(tmp_path / "x", [child]).save(tmp_path / "x.prj"))
    assert epifiles.open(tmp_path / "x.prj").forms[0].records()[0]["A"] == "1"


def test_epidata_related_forms_share_a_key(tmp_path):
    survey(tmp_path).save(tmp_path / "x.epx")
    text = (tmp_path / "x.epx").read_text(encoding="utf-8")
    assert [re.findall('fieldRef="([^"]+)"', k) for k in re.findall("<KeyFields>.*?</KeyFields>", text)] == [["People_id"], ["People_id"]]
    assert re.search('<Relation id="relation_0" dataFileRef="datafile_id_0"><Relations><Relation id="relation_1" dataFileRef="datafile_id_1">', text)


def test_redcap_grandchildren_say_which_repeat_they_belong_to(tmp_path):
    keys = dict(key_columns=["_record", "_parent"], id_column="_record", parent_column="_parent")
    p = Project(tmp_path / "x", [Form("Home", [Field("A", "", "text")], records=[{"A": "h"}]), Form("Person", [Field("B", "", "text")], parent="Home", records=[{"_record": 1, "_parent": 1, "B": "p"}, {"_record": 2, "_parent": 1, "B": "q"}], **keys),
                                 Form("Dose", [Field("C", "", "text")], parent="Person", records=[{"_record": 1, "_parent": 2, "C": "d"}], **keys)])
    p.save(tmp_path / "x.csv", "redcap")
    q = epifiles.open(tmp_path / "x.csv", dictionary=tmp_path / "x.dictionary.csv")
    assert [(r["dose_belongs_to"], r["c"]) for r in q["dose"].records()] == [(2, "d")]


def test_redcap_copy_of_a_redcap_project(tmp_path):
    (tmp_path / "d.csv").write_text(
        '"Variable / Field Name","Form Name","Section Header","Field Type","Field Label","Choices, Calculations, OR Slider Labels","Field Note","Text Validation Type OR Show Slider Number","Text Validation Min","Text Validation Max",'
        '"Identifier?","Branching Logic (Show field only if...)","Required Field?","Custom Alignment","Question Number (surveys only)","Matrix Group Name","Matrix Ranking?","Field Annotation"\n'
        "id,main,,text,ID,,,,,,,,,,,,,\nsigns,main,Signs,checkbox,Which signs?,\"A-1, Fever | 2, Cough\",,,,,y,[id] = '1',y,LH,,,,@NOTE\nbmi,main,,calc,BMI,[w]/[h],,,,,,,,,,,,\nw,visit,,text,Weight,,,number_comma_decimal,,,,,,,,,,\nd,visit,,text,Seen,,,datetime_dmy,,,,,,,,,,\n", encoding="utf-8")
    (tmp_path / "a.csv").write_text("id,redcap_event_name,redcap_repeat_instrument,redcap_repeat_instance,redcap_data_access_group,signs___a_1,signs___2,bmi,main_complete,w,d,visit_complete\n"
                                    '1,first,,,north,1,0,21.5,2,,,\n1,first,visit,1,north,,,,,"61,5",2024-03-01 10:30,2\n1,later,,1,north,0,1,,2,"62,5",,1\n1,later,,2,north,0,0,3,1,,,0\n', encoding="utf-8")
    p = epifiles.open(tmp_path / "a.csv", dictionary=tmp_path / "d.csv")
    notes = p.save(tmp_path / "b.csv", "redcap")
    assert any("events" in n for n in notes)
    read = lambda name: list(csv.DictReader(open(tmp_path / name, encoding="utf-8", newline="")))  # noqa: E731,SIM115
    assert read("b.dictionary.csv") == read("d.csv")
    before, after = read("a.csv"), read("b.csv")
    assert [r["redcap_repeat_instrument"] for r in after] == ["", "", "", "visit"]
    order = lambda r: (r["redcap_event_name"], r["redcap_repeat_instrument"], r["redcap_repeat_instance"])  # noqa: E731
    boxes = ("signs___a_1", "signs___2")
    assert [{k: v for k, v in r.items() if v and k not in boxes} for r in sorted(before, key=order)] == [{k: v for k, v in r.items() if v and k not in boxes} for r in sorted(after, key=order)] or \
        [{k: v for k, v in r.items() if v not in ("", "0")} for r in sorted(before, key=order)] == [{k: v for k, v in r.items() if v not in ("", "0")} for r in sorted(after, key=order)]


def test_odk_form(tmp_path):
    place = "51.5 -0.1 0 0"
    p = one(tmp_path, [Field("Where", "Where is ${home}?", "location"), Field("Area", "", "location", details={"type": "geoshape"}), Field("Photo", "", "file", details={"type": "image"}), Field("Ill", "", "yes/no", required=True), Field("N", "", "number")],
            [{"Where": place, "Area": f"{place};{place}", "Photo": "a.jpg", "Ill": True, "N": float("inf")}])
    notes = p.save(tmp_path / "x.zip")
    sheet = xlsx.read(tmp_path / "x.form.xlsx")["survey"]
    assert [r[0] for r in sheet[1:]] == ["geopoint", "geoshape", "image", "select_one yes_no", "integer"]
    assert sheet[1][2] == "Where is $ {home}?" and sheet[4][3] == "yes"
    assert any("not the files" in n for n in notes) and any("infinite" in n for n in notes)


def test_codes_that_differ_only_in_case_stay_apart(tmp_path):
    p = one(tmp_path, [Field("A", "", "option", details={"choices": [Choice("m", "Male"), Choice("M", "Married")]})], [{"A": "m"}, {"A": "M"}])
    p.save(tmp_path / "x.zip")
    rows = epifiles.open(tmp_path / "x.zip", dictionary=tmp_path / "x.form.xlsx").forms[0].records(labels=True)
    assert [r["A"] for r in rows] == ["Male", "Married"]
    assert [r[1] for r in xlsx.read(tmp_path / "x.form.xlsx")["choices"][1:]] == ["m", "M_2"]


def test_a_copy_of_an_epi_info_project_keeps_its_order_links_and_pictures(tmp_path):
    before = epifiles.open(DATA / "EColi.mdb")
    before.save(tmp_path / "a.db")
    after = epifiles.open(tmp_path / "a.db")
    a, b = before.forms[0].records(), after.forms[0].records()
    assert [r["UniqueKey"] for r in a] == [r["UniqueKey"] for r in b] == list(range(1, 360))
    assert a == b
    assert after.links == before.links and len(before.links) == 5 and before.links[0]["from_form"] == "FoodHistory"
    assert len(after.table("metaImages")) == len(before.table("metaImages")) == 3
    assert [p["BackgroundId"] for p in after.table("metaPages")] == [p["BackgroundId"] for p in before.table("metaPages")]
    assert [(v["Width"], v["Height"]) for v in after.table("metaViews")] == [(768, 1028)] * 2


def test_links_between_records_go_with_the_project_or_are_mentioned(tmp_path):
    p = epifiles.open(DATA / "EColi.mdb")
    assert not any("Links between" in n for n in p.save(tmp_path / "a.json"))
    assert epifiles.open(tmp_path / "a.json").links == p.links
    epifiles.open(tmp_path / "a.json").save(tmp_path / "b.db")
    assert epifiles.open(tmp_path / "b.db").links == p.links
    assert any("There were 5" in n for n in p.save(tmp_path / "a.xlsx"))


def test_numbers_access_keeps_in_four_bytes():
    values = [r["Latitude"] for r in epifiles.open(DATA / "EColi.mdb").forms[0].records()]
    assert values[0] == 33.587 and all(len(str(v)) < 12 for v in values if v is not None)


def test_long_boxes_get_more_room(tmp_path):
    fields = [Field(f"q{n}", "", "multiline" if n % 2 else "image") for n in range(8)]
    Project("x", [Form("F", fields, records=[{"q1": "a"}])]).save(tmp_path / "a.db")
    boxes = [f.position + (f.page,) for f in epifiles.open(tmp_path / "a.db").forms[0].fields]
    for (_, top, _, height, page), (_, below, _, _, other) in zip(boxes, boxes[1:]):
        assert height > 0.1 and top + height < 1 and (other > page or below > top + height)


def test_forms_without_records_have_no_tables_yet(tmp_path):
    Project("x", [Form("Unused", [Field("a", "", "text")]), Form("Visits", [Field("a", "", "text")], records=[{"a": "x"}])]).save(tmp_path / "a.db")
    p = epifiles.open(tmp_path / "a.db")
    assert [t for t in p.tables if t.startswith(("Unused", "Visits"))] == ["Visits2", "Visits"] and [len(f.records()) for f in p.forms] == [0, 1]


# ---------------------------------------------------------------- forms that belong to each other in EpiData

def _families(p):
    """Who each record of the second form belongs to, and so on down, by what people called them."""
    from epifiles.saving import parents

    out, above = [], parents(p.forms)
    for f in p.forms:
        up = next((x for x in p.forms if x.name == above[f.name]), None)
        if up is not None:
            said = {r[up.id_column]: next((v for k, v in r.items() if k.lower() in ("who", "seen")), None) for r in up.records(True)}
            out.append(sorted((next(v for k, v in r.items() if k.lower() in ("seen", "drug")), said.get(r[f.parent_column])) for r in f.records(True)))
    return out


def _linked(tmp_path, keys=("house",), again=False):
    """Two or three forms, whose keys are one question, or two that only count together."""
    F = lambda n, t="number": Field(n, "", t)  # noqa: E731
    a = Form("People", [F("house"), F("person"), F("who", "text")], records=[{"house": h, "person": n, "who": w} for h, n, w in ([(7, 1, "Ann"), (5, 1, "Bob")] if len(keys) == 1 else [(7, 1, "Ann"), (7, 2, "Bob")])])
    b = Form("Visits", [F("house"), F("person"), F("seen", "text")], records=[{"house": 7, "person": 2 if len(keys) == 2 else 1, "seen": "x"}, {"house": 5 if len(keys) == 1 else 7, "person": 1, "seen": "y"}, {"house": 7, "person": 1, "seen": "z"}])
    Project("p", [a, b]).save(tmp_path / "a.epx")
    text = (tmp_path / "a.epx").read_text(encoding="utf-8")
    text = re.sub(r"<KeyFields>.*?</KeyFields>", "", text).replace("</Sections>", "</Sections><KeyFields>" + "".join(f'<Key fieldRef="{k}"/>' for k in keys) + "</KeyFields>")
    text = re.sub(r"<Relations>.*</Relations>", '<Relations><Relation id="r0" dataFileRef="datafile_id_0"><Relations><Relation id="r1" dataFileRef="datafile_id_1"></Relation></Relations></Relation></Relations>', text)
    (tmp_path / "a.epx").write_text(text, encoding="utf-8")
    return epifiles.open(tmp_path / "a.epx")


@pytest.mark.parametrize("keys", [("house",), ("house", "person")])
def test_epidata_forms_stay_related_in_every_format(tmp_path, keys):
    p = _linked(tmp_path, keys)
    want = [[("x", "Ann"), ("y", "Bob"), ("z", "Ann")]] if len(keys) == 1 else [[("x", "Bob"), ("y", "Ann"), ("z", "Ann")]]
    assert _families(p) == want and p["Visits"].parent_column == ("house" if len(keys) == 1 else "_parent")
    assert all("Nothing says" not in n for f in p.forms for n in f.notes)
    for name in ("b.db", "b.json", "b.xlsx", "b.epx", "b.csdb"):
        p.save(tmp_path / name)
        assert _families(epifiles.open(tmp_path / name)) == want, name
    q = epifiles.open(tmp_path / "b.epx")
    q.save(tmp_path / "c.epx")
    assert [[f.name for f in t.fields] for t in epifiles.open(tmp_path / "c.epx").forms] == [[f.name for f in t.fields] for t in q.forms]
    p.save(tmp_path / "r.csv", "redcap")
    p.save(tmp_path / "o.zip", "odk")
    assert _families(epifiles.open(tmp_path / "o.zip", dictionary=tmp_path / "o.form.xlsx")) == want


def test_epidata_says_when_nothing_links_two_forms(tmp_path):
    p = _linked(tmp_path, ("nothing",))
    p["Visits"].records()
    assert p["Visits"].parent_column is None and any("Nothing says which record of People" in n for n in p["Visits"].problems)
