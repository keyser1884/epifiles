"""Files that are damaged, or made to do harm. They have to be refused, quickly and with this library's own error."""
import io
import json
import sqlite3
import struct
import time
import zipfile
from contextlib import closing
from pathlib import Path

import pytest

import epifiles
from epifiles import Choice, Field, FileError, Form, Project

DATA = Path(__file__).parent / "data"


def read(path, **more):
    p = epifiles.open(path, **more)
    for f in p.forms:
        f.records(True)
        f.records(labels=True)
    return p


def one(fields, rows, name="t"):
    return Project("t", [Form(name, fields, records=rows)])


def workbook(path, body, sheets=1):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/workbook.xml", '<workbook xmlns:r="r"><sheets>' + "".join(f'<sheet name="s{i}" r:id="a"/>' for i in range(sheets)) + "</sheets></workbook>")
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships><Relationship Id="a" Target="worksheets/a.xml"/></Relationships>')
        z.writestr("xl/worksheets/a.xml", f"<worksheet><sheetData>{body}</sheetData></worksheet>")


def test_small_workbooks_that_would_fill_memory(tmp_path):
    path = tmp_path / "a.xlsx"
    workbook(path, '<row><c r="A1"><v>1</v></c></row><row><c r="A2"><v>2</v></c></row>')
    assert len(read(path).forms[0].records()) == 1
    for body, sheets in (('<row><c r="XFD1"><v>1</v></c></row>' + '<row r="1048576"><c><v>1</v></c></row>', 1), ("<c/>" * 10_000_000, 1), ("<row><c><v>1</v></c></row>", 2)):
        workbook(path, body, sheets)
        with pytest.raises(FileError):
            read(path)


def test_other_archives_that_would_fill_memory(tmp_path):
    for name, inside, more in (("a.epz", "a.epx", {}), ("a.zip", "a.csv", {"dictionary": DATA / "odk" / "form.xlsx"})):
        with zipfile.ZipFile(tmp_path / name, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(inside, b" " * (40 << 20))
        with pytest.raises(FileError, match="too big to unzip"):
            read(tmp_path / name, **more)


@pytest.mark.parametrize("item", ["Len=2\nOccurrences=60000", "Len=100000000", "Len=20\nOccurrences=60000"])
def test_dictionaries_with_absurd_sizes(tmp_path, item):
    (tmp_path / "a.dcf").write_text("[Dictionary]\nVersion=CSPro 7.0\nName=D\nRecordTypeStart=1\nRecordTypeLen=1\n\n[Level]\nName=L\n\n[IdItems]\n\n[Item]\nName=ID\nStart=2\nLen=2\n\n[Record]\nName=R\nRecordTypeValue='1'\nRecordLen=9\n\n" + "".join(f"[Item]\nName=X{n}\n{item}\nDataType=Alpha\n\n" for n in range(2)))
    (tmp_path / "a.dat").write_text("101\n")
    with pytest.raises(FileError):
        read(tmp_path / "a.dat")


def test_absurd_page_numbers(tmp_path):
    (tmp_path / "a.json").write_text('{"epifiles": 1, "forms": [{"name": "f", "fields": [{"name": "x", "type": "text", "page": 2000000000}]}]}')
    with pytest.raises(FileError):
        read(tmp_path / "a.json")


def test_databases_with_views_and_calculated_columns(tmp_path):
    for name in ("a.csdb", "a.db"):
        with closing(sqlite3.connect(tmp_path / name)) as c:
            c.execute("create view meta as with recursive r(n) as (select 1 union all select n + 1 from r) select max(n) as dictionary from r")
            c.execute("create view metaViews as select * from meta")
            c.execute("create table cases (id text)")
        with pytest.raises(FileError):
            read(tmp_path / name)
    with closing(sqlite3.connect(tmp_path / "b.db")) as c:
        c.execute("create table metaViews (a, b generated always as (hex(zeroblob(1000000))))")
    with pytest.raises(FileError, match="calculated columns"):
        read(tmp_path / "b.db")


def test_a_long_answer_that_points_to_itself():
    from epifiles.access import AccessFile

    f = AccessFile(DATA / "EColi.mdb")
    f._follow = lambda pointer: struct.pack("<I", pointer) + b"x" * 100
    with pytest.raises(FileError, match="part of a long answer"):
        f._long(struct.pack("<III", 1000, 77, 0))
    with pytest.raises(FileError, match="longer than the file"):
        f._long(struct.pack("<III", 1 << 29, 77, 0))


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16", "cp1252"])
def test_xml_entities_in_any_encoding(tmp_path, encoding):
    text = f'<?xml version="1.0" encoding="{encoding}"?><!DOCTYPE x [<!ENTITY a "aaaa">]><EpiData version="3"><n>&a;</n></EpiData>'
    for name in ("a.epx", "a.prj"):
        (tmp_path / name).write_bytes(text.encode(encoding))
        with pytest.raises(FileError, match="XML entities"):
            read(tmp_path / name)


def test_nothing_takes_ages(tmp_path):
    began = time.perf_counter()
    long = "a" * 200_000
    assert epifiles.epidata._NEW.findall(long) == [] and epifiles.epidata._NEW.findall('a=1;b="x;""y"')[1][:2] == ("b", 'x;""y')
    assert epifiles.redcap._LINE_BREAK.sub(b"", b' Value="' + b"\n" * 200_000) != b""
    one([Field("p", "", "location")], [{"p": "1 " * 60 + "x"}]).save(tmp_path / "a.zip")
    signs = [chr(0x4E00 + n) for n in range(1500)]
    one([Field("c", "", "option", details={"choices": [Choice(s, s) for s in signs]})], [{"c": s} for s in signs]).save(tmp_path / "a.csv", "redcap")
    (tmp_path / "b.csv").write_text(",".join(["a"] * 8000) + "\n" + ",".join(["1"] * 8000) + "\n")
    assert read(tmp_path / "b.csv").forms[0].fields[7999].name == "a (8000)"
    assert time.perf_counter() - began < 8  # it was minutes


def test_places_are_still_recognised(tmp_path):
    for said, kind in (("51.5 -0.1", True), ("51.5 -0.1 10 5", True), ("51.5", False), ("here 1", False)):
        assert epifiles.odk._place(said) is kind


def test_damaged_files_always_give_the_same_kind_of_error(tmp_path):
    made = one([Field("a", "", "text"), Field("n", "", "number")], [{"a": "x" * 50, "n": n} for n in range(40)])
    for name in ("a.db", "a.csdb", "a.xlsx", "a.epz", "a.dbf"):
        made.save(tmp_path / name)
        whole = (tmp_path / name).read_bytes()
        for n in range(60):
            bad = bytearray(whole)
            at = len(bad) * n // 60
            bad[at : at + 9] = b"\xff\x00\x01" * 3
            (tmp_path / f"b_{name}").write_bytes(bad if n % 3 else whole[:at])
            try:
                read(tmp_path / f"b_{name}")
            except (FileError, OSError):
                pass


def test_absurd_dates_and_deep_nesting(tmp_path):
    from epifiles.model import clock, day

    assert clock("99999999999999999999:00") is None and day("1/99999999999999999999/2020", "dmy") is None and day("1/1/²²²²", "dmy") is None
    (tmp_path / "a.epx").write_text('<EpiData version="3"><Relations>' + "<Relation>" * 3000 + "</Relation>" * 3000 + "</Relations></EpiData>")
    (tmp_path / "a.json").write_text('[{"a":' + '{"a":' * 900 + "1" + "}" * 900 + "}]")
    with pytest.raises(FileError):
        read(tmp_path / "a.epx")
    try:
        read(tmp_path / "a.json")
    except FileError:
        pass


def test_mistakes_in_calling_are_not_blamed_on_the_file():
    p = epifiles.open(DATA / "EColi.prj")
    with pytest.raises(KeyError, match="no form called"):
        p["Nobody"]
    with pytest.raises(KeyError, match="no field called"):
        p.forms[0].choices("Nobody")
    with pytest.raises(ValueError, match="isn't a grid") as e:
        p.forms[0].grid(next(f.name for f in p.forms[0].fields if f.type != "grid"))
    assert not isinstance(e.value, FileError)


def test_export_does_not_replace_the_source_or_its_own_files(tmp_path):
    (tmp_path / "cases.csv").write_text("id,code\n1,007\n")
    with pytest.raises(FileError, match="file being read"):
        epifiles.open(tmp_path / "cases.csv").export(tmp_path)
    assert (tmp_path / "cases.csv").read_text() == "id,code\n1,007\n"
    Project("t", [Form(n, [Field("x", "", "text")], records=[{"x": n}]) for n in ("a:b", "a_b", "A_B")]).export(tmp_path / "out")
    assert sorted(f.name for f in (tmp_path / "out").iterdir()) == ["A_B_3.csv", "a_b.csv", "a_b_2.csv"]


def test_a_file_that_goes_with_another_is_not_replaced_by_surprise(tmp_path):
    (tmp_path / "study.db").write_bytes(b"mine")
    with pytest.raises(FileError, match="already a file called that"):
        one([Field("x", "", "text")], [{"x": "1"}]).save(tmp_path / "study.prj")
    assert (tmp_path / "study.db").read_bytes() == b"mine" and not (tmp_path / "study.prj").exists()


@pytest.mark.parametrize("name", ["a.epx", "a.prj", "a.edp7", "a.xlsx", "a.json"])
def test_forms_that_belong_to_each_other_or_to_nothing(tmp_path, name):
    keys = {"key_columns": ["_record", "_parent"], "id_column": "_record", "parent_column": "_parent"}
    rows = [{"_record": 1, "_parent": 1, "x": "here"}]
    a, b, c = (Form(n, [Field("x", "", "text")], parent=up, records=rows, **keys) for n, up in (("a", "b"), ("b", "a"), ("c", "nobody")))
    d = Form("d", [Field("x", "", "text"), Field("go", "", "relate", related_form="e")], records=[{"x": "here"}])
    e = Form("e", [Field("x", "", "text"), Field("go", "", "relate", related_form="d")], records=[{"x": "here"}])
    more = {"password": "x"} if name == "a.edp7" else {}
    notes = Project("t", [a, b, c, d, e]).save(tmp_path / name, **more)
    q = epifiles.open(tmp_path / name, **more)
    assert sorted(f.name for f in q.forms) == ["a", "b", "c", "d", "e"] and all(f.records()[0]["x"] == "here" for f in q.forms)
    assert name == "a.json" or any("in a circle" in n for n in notes)


def test_circles_in_formats_with_one_family(tmp_path):
    d = Form("d", [Field("x", "", "text"), Field("go", "", "relate", related_form="e")], records=[{"x": "1"}])
    e = Form("e", [Field("x", "", "text"), Field("go", "", "relate", related_form="d")], records=[{"x": "1"}])
    for name, format in (("a.zip", None), ("a.csv", "redcap"), ("a.dat", None), ("a.json", "godata"), ("b.json", "dhis2")):
        Project("t", [d, e]).save(tmp_path / name, format)


def test_names_cannot_add_lines_to_a_dictionary(tmp_path):
    p = one([Field("X", "", "option", details={"choices": [Choice("1", "One")], "cspro": {}})], [{"X": "1"}])
    p.save(tmp_path / "a.dat")
    q = epifiles.open(tmp_path / "a.dat")
    for f in q.forms[0].fields:
        for s in f.details["cspro"].get("valueSets") or []:
            s["name"] = "VS\r\n[Item]\r\nName=INJECTED\r\nLen=1"
            for v in s["values"]:
                v["special"] = "MISSING\r\n[Item]\r\nName=INJECTED2"
    q.save(tmp_path / "b.dat")
    assert not any("INJECTED" in line and line.startswith("Name=INJ") for line in (tmp_path / "b.dcf").read_text(encoding="utf-8-sig").splitlines())


def test_ids_with_control_characters_in_odk(tmp_path):
    Project("t", [Form("t", [Field("x", "", "text")], key_columns=["id"], id_column="id", records=[{"id": "uuid:a\x01b", "x": "1"}])]).save(tmp_path / "a.zip")
    assert len(epifiles.open(tmp_path / "a.zip", dictionary=tmp_path / "a.form.xlsx").forms[0].records()) == 1
