"""Behaviour that could have broken without another test failing. Where possible the files are built by hand or by another library,
so that a mistake made both in writing and in reading still shows."""
import gzip
import json
import re
import sqlite3
import struct
import zipfile
from contextlib import closing
from datetime import date, datetime, time

import pytest

import epifiles
from epifiles import Choice, Field, FileError, Form, PasswordError, Project, cspro, model, xlsx
from epifiles.__main__ import main

YES = [Choice(1, "Yes"), Choice(2, "No")]


def one(kind, values, choices=(), **more):
    return Project("study", [Form("Visits", [Field("q", "Question?", kind, details={"choices": list(choices)} if choices else {}, **more)], records=[{"q": v} for v in values])])


def values(path, name="q", **more):
    return [r[name] for r in epifiles.open(path, **more).forms[0].records()]


def said(notes, text):
    return any(text in n for n in notes)


def put(path, data):
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return path


# dBase


def dbf(path, version, fields, rows, page=0, encrypted=0):
    """fields are (name, type, width, decimals), and a row is all its answers run together."""
    shape = b"".join(struct.pack("<11sc4xBB14x", *f) for f in fields)
    size = 1 + sum(w + (256 * d if c == b"C" else 0) for _, c, w, d in fields)
    head = bytearray(struct.pack("<4BIHH20x", version, 120, 1, 1, len(rows), 33 + len(shape), size))
    head[15], head[29] = encrypted, page
    path.write_bytes(head + shape + b"\r" + b"".join(b" " + r for r in rows) + b"\x1a")
    return path


def test_dbase_iii_long_text(tmp_path):
    path = dbf(tmp_path / "a.dbf", 0x83, [(b"N", b"M", 10, 0)], [b"         1", b" " * 10])
    (tmp_path / "a.dbt").write_bytes(b"\0" * 512 + b"first\r\nsecond\x1a\x1aleft over")
    assert values(path, "N") == ["first\r\nsecond", None]


def test_dbase_iv_long_text(tmp_path):
    path = dbf(tmp_path / "a.dbf", 0x8B, [(b"N", b"M", 10, 0)], [b"         2"])
    head = bytearray(2048)
    struct.pack_into("<H", head, 20, 1024)
    (tmp_path / "a.dbt").write_bytes(head + b"\xff\xff\x08\0" + struct.pack("<I", 8 + 5) + b"helloleft over")
    assert values(path, "N") == ["hello"]


def test_foxpro_long_text(tmp_path):
    path = dbf(tmp_path / "a.dbf", 0x30, [(b"N", b"M", 4, 0)], [struct.pack("<I", 8), struct.pack("<I", 0)])
    head = bytearray(512)
    struct.pack_into(">H", head, 6, 64)
    (tmp_path / "a.fpt").write_bytes(head + struct.pack(">II", 1, 5) + b"h\x82lloleft over")
    assert values(path, "N", encoding="cp850") == ["héllo", None]


def test_encrypted_dbase(tmp_path):
    with pytest.raises(FileError, match="encrypted"):
        epifiles.open(dbf(tmp_path / "a.dbf", 3, [(b"A", b"C", 1, 0)], [b"x"], encrypted=1))


def test_dbase_code_page_file(tmp_path):
    path = dbf(tmp_path / "a.dbf", 3, [(b"A", b"C", 1, 0)], [b"\x82"], page=0x03)
    assert values(path, "A") == ["‚"]
    (tmp_path / "A.CPG").write_text("850")
    assert values(path, "A") == ["é"]
    (tmp_path / "A.CPG").write_text("cp1251")
    assert values(path, "A") == ["\u201a"]
    (tmp_path / "A.CPG").write_text("65001")
    assert values(dbf(path, 3, [(b"A", b"C", 2, 0)], ["é".encode()]), "A") == ["é"]


def test_dbase_text_wider_than_255(tmp_path):
    path = dbf(tmp_path / "a.dbf", 3, [(b"A", b"C", 300 - 256, 1), (b"B", b"C", 1, 0)], [b"x" * 299 + b"yz"])
    assert epifiles.open(path).forms[0].records() == [{"_record": 1, "A": "x" * 299 + "y", "B": "z"}]


def test_dbase_ways_of_saying_nothing(tmp_path):
    path = dbf(tmp_path / "a.dbf", 3, [(b"N", b"N", 4, 0), (b"L", b"L", 1, 0), (b"D", b"D", 8, 0)], [b"****?00000000", b"     " + b" " * 8, b" 1,5n20240229", b"abcdxtomorrow"])
    form = epifiles.open(path).forms[0]
    assert [list(r.values())[1:] for r in form.records()] == [[None] * 3, [None] * 3, [1.5, False, date(2024, 2, 29)], ["abcd", "x", "tomorrow"]]
    assert len(form.problems) == 3 and all("first is in record 4" in p for p in form.problems)


def test_dbase_numbers_that_dont_fit(tmp_path):
    notes = one("number", [10**21, 0.5]).save(tmp_path / "a.dbf")
    assert said(notes, "too long or too small for dBase") and values(tmp_path / "a.dbf", "Q") == [str(10**21), "0.5"]
    assert one("number", [10**19, 5]).save(tmp_path / "a.dbf") == [] and values(tmp_path / "a.dbf", "Q") == [10**19, 5]


def test_dbase_limits(tmp_path):
    with pytest.raises(FileError, match="256 columns"):
        Project("x", [Form("F", [Field(f"q{n}", "", "text") for n in range(256)], records=[{}])]).save(tmp_path / "a.dbf")


def test_dbase_mentions_codes_only_if_there_are_any(tmp_path):
    assert said(one("option", [1], YES).save(tmp_path / "a.dbf"), "what the questions or codes mean") and one("number", [1]).save(tmp_path / "b.dbf") == []


def test_dbase_byte_by_byte(tmp_path):
    Project("x", [Form("F", [Field("n", "", "number"), Field("d", "", "date"), Field("t", "", "text")], records=[{"n": -2.25, "d": date(2024, 2, 29), "t": "é"}, {"n": 10}])]).save(tmp_path / "a.dbf")
    raw = (tmp_path / "a.dbf").read_bytes()
    assert raw[0] == 3 and struct.unpack_from("<IHH", raw, 4) == (2, 33 + 3 * 32, 1 + 5 + 8 + 2)
    assert [(raw[at : at + 11].rstrip(b"\0"), raw[at + 11 : at + 12], raw[at + 16], raw[at + 17]) for at in (32, 64, 96)] == [(b"N", b"N", 5, 2), (b"D", b"D", 8, 0), (b"T", b"C", 2, 0)]
    assert raw[128:] == b"\r" + b" -2.2520240229" + "é".encode() + b" 10.00" + b" " * 10 + b"\x1a"


# Stata, SPSS and SAS


def test_stata_codes_for_no_answer(tmp_path):
    stat, pd = pytest.importorskip("pyreadstat"), pytest.importorskip("pandas")
    stat.write_dta(pd.DataFrame({"a": [1, 2, "a"]}), str(tmp_path / "a.dta"), missing_user_values={"a": ["a"]}, variable_value_labels={"a": {1: "Yes", "a": "Refused"}})
    form = epifiles.open(tmp_path / "a.dta").forms[0]
    assert [r["a"] for r in form.records()] == [1, 2, "a"] and form.choices("a") == [Choice(1, "Yes"), Choice("a", "Refused", True)]


def test_spss_codes_for_no_answer(tmp_path):
    stat, pd = pytest.importorskip("pyreadstat"), pytest.importorskip("pandas")
    frame = pd.DataFrame({"a": [1.0, 8.0, 9.0], "b": [1.0, 5.0, 7.0], "s": ["x", "y", "z"]})
    stat.write_sav(frame, str(tmp_path / "a.sav"), variable_value_labels={"a": {1: "Yes", 8: "Refused", 9: "Unknown"}}, missing_ranges={"a": [{"lo": 8, "hi": 9}], "b": [7], "s": ["z"]})
    form = epifiles.open(tmp_path / "a.sav").forms[0]
    assert form.choices("a") == [Choice(1, "Yes"), Choice(8, "Refused", True), Choice(9, "Unknown", True)]
    assert form.choices("b") == [Choice(7, "7", True)] and form.choices("s") == [Choice("z", "z", True)]
    assert [r["b"] for r in form.records()] == [1, 5, 7]


DAYS = (date(2020, 1, 1) - date(1582, 10, 14)).days * 86400  # as SPSS counts them


def test_spss_ranges_of_codes_for_no_answer(tmp_path):
    stat, pd = pytest.importorskip("pyreadstat"), pytest.importorskip("pandas")
    frame = pd.DataFrame({"age": [30.0, 999.0, 997.0, 45.0, 996.0, 998.0, None], "low": [-5.0, 3.0, -1.0, 4.0, 0.0, 9.0, 99.0], "none": [1.0] * 7, "day": [date(2020, 1, n) for n in range(1, 8)]})
    stat.write_sav(frame, str(tmp_path / "a.sav"), variable_value_labels={"age": {997: "Refused"}}, missing_ranges={"age": [{"lo": 996, "hi": 999}], "low": [{"lo": float("-inf"), "hi": -1}, 99], "none": [{"lo": 7, "hi": 9}], "day": [{"lo": DAYS + 86400, "hi": DAYS + 3 * 86400}]})
    first = epifiles.open(tmp_path / "a.sav")
    notes = first.save(tmp_path / "b.sav")
    assert not said(notes, "more than three codes")
    for form in (first.forms[0], epifiles.open(tmp_path / "b.sav").forms[0]):
        kinds = {f.name: f.type for f in form.fields}
        assert kinds["age"] == "number" and {c.value: c.label for c in form.choices("age") if c.missing} == {996: "996", 997: "Refused", 998: "998", 999: "999"}
        assert {c.value for c in form.choices("low") if c.missing} == {-5, -1, 99}
        assert not form.choices("none") and kinds["day"] == "date"
        days = {c.value for c in form.choices("day") if c.missing}
        assert days == ({date(2020, 1, 2), date(2020, 1, 3), date(2020, 1, 4)} if form is first.forms[0] else set())
    assert said(notes, "day is a date")  # and what its codes mean is left out


def test_a_range_of_codes_leaves_ordinary_answers_alone(tmp_path):
    pytest.importorskip("pyreadstat")
    codes = lambda *n: [Choice(v, str(v), True) for v in n]  # noqa: E731
    for given, answers, lost in (((-9, 96, 97, 98, 99), [5], False), ((1, 2, 3, 99), [5], False), ((1, 3, 5, 7), [4], True)):
        notes = one("number", [*given, *answers], codes(*given)).save(tmp_path / "a.sav")
        found = {c.value for c in epifiles.open(tmp_path / "a.sav").forms[0].choices("q") if c.missing}
        assert not found & set(answers) and said(notes, "more than three codes") is lost and (found == set(given)) is not lost


def test_spss_allows_three_codes_for_no_answer(tmp_path):
    stat = pytest.importorskip("pyreadstat")
    for most, spoken in ((3, False), (4, True)):
        notes = one("option", [1, 2, 1.5, 2.5], [Choice(n, f"Reason {n}", True) for n in range(1, most + 1)]).save(tmp_path / "a.sav")
        assert said(notes, "more than three codes") is spoken
        meta = stat.read_sav(str(tmp_path / "a.sav"), user_missing=True)[1]
        assert [g["lo"] for g in meta.missing_ranges["q"]] == [1, 2, 3] and len(meta.variable_value_labels["q"]) == most


@pytest.mark.parametrize("ending", ["dta", "sav", "xpt"])
def test_whole_numbers_a_statistics_program_would_round(tmp_path, ending):
    pytest.importorskip("pyreadstat")
    assert said(one("number", [None, 2**53 + 1]).save(tmp_path / f"a.{ending}"), "too long for") and values(tmp_path / f"a.{ending}") == [None, str(2**53 + 1)]
    assert not said(one("number", [None, 2**53]).save(tmp_path / f"b.{ending}"), "too long for") and values(tmp_path / f"b.{ending}") == [None, 2**53]


def test_long_questions_in_stata(tmp_path):
    stat = pytest.importorskip("pyreadstat")
    for length, spoken in ((80, False), (81, True)):
        p = one("number", [1])
        p.forms[0]["q"].prompt = "x" * length
        assert said(p.save(tmp_path / "a.dta"), "limit of 80") is spoken
        assert stat.read_dta(str(tmp_path / "a.dta"))[1].column_labels == ["x" * 80]


def test_stata_codes_that_arent_whole_numbers(tmp_path):
    pytest.importorskip("pyreadstat")
    notes = one("option", [1, 1.5], [Choice(1, "One"), Choice(1.5, "More")]).save(tmp_path / "a.dta")
    form = epifiles.open(tmp_path / "a.dta").forms[0]
    assert said(notes, "only say what whole numbers mean") and form.choices("q") == [Choice(1, "One")] and [r["q"] for r in form.records()] == [1, 1.5]


def test_which_sas_format(tmp_path):
    pytest.importorskip("pyreadstat")
    long = one("text", ["x"])
    long.forms[0]["q"].prompt = "x" * 41
    for p, new in ((one("text", ["x" * 200]), False), (one("text", ["x" * 201]), True), (long, True)):
        assert said(p.save(tmp_path / "a.xpt"), "%XPT2LOC") is new
        assert (tmp_path / "a.xpt").read_bytes()[:80].startswith(b"HEADER RECORD*******" + (b"LIBV8" if new else b"LIBRARY"))


def test_sas_mentions_codes_only_if_there_are_any(tmp_path):
    pytest.importorskip("pyreadstat")
    assert said(one("option", [1], YES).save(tmp_path / "a.xpt"), "not what the codes mean") and one("number", [1]).save(tmp_path / "a.xpt") == []


def test_questions_nobody_answered_keep_their_type(tmp_path):
    pytest.importorskip("pyreadstat")
    kinds = ["number", "date", "text"]
    p = Project("x", [Form("F", [Field(k, "", k) for k in kinds], records=[{}])])
    for ending in ("dta", "sav", "xpt"):
        p.save(tmp_path / f"a.{ending}")
        assert [f.type for f in epifiles.open(tmp_path / f"a.{ending}").forms[0].fields] == kinds


def test_a_form_with_no_columns(tmp_path):
    pytest.importorskip("pyreadstat")
    with pytest.raises(FileError, match="no columns"):
        Project("x", [Form("F", [Field("a", "Hello", "label")], records=[{}])]).save(tmp_path / "a.dta")


@pytest.mark.parametrize("ending", ["dta", "sav", "xpt"])
def test_types_and_titles_in_statistics_files(tmp_path, ending):
    pytest.importorskip("pyreadstat")
    kinds = {"number": 1.5, "date": date(2024, 1, 2), "datetime": datetime(2024, 1, 2, 3, 4, 5), "time": time(6, 7, 8), "text": "a"}
    p = Project("x", [Form("F", [Field(k, "", k) for k in kinds], records=[kinds])])
    p.forms[0].title = "A survey"
    p.save(tmp_path / f"a.{ending}")
    form = epifiles.open(tmp_path / f"a.{ending}").forms[0]
    assert {f.name: f.type for f in form.fields} == {k: k for k in kinds} and form.title == "A survey"


@pytest.mark.parametrize("ending", ["dta", "sav"])
def test_codes_with_leading_zeros_stay_text(tmp_path, ending):
    pytest.importorskip("pyreadstat")
    for codes, answers in ((("01", "02"), ["01", "02"]), (("1", "2"), ["1", "02"])):
        one("option", answers, [Choice(c, f"Place {c}") for c in codes]).save(tmp_path / f"a.{ending}")
        assert values(tmp_path / f"a.{ending}") == answers


def test_statistics_files_from_an_old_code_page(tmp_path):
    stat, pd = pytest.importorskip("pyreadstat"), pytest.importorskip("pandas")
    stat.write_xport(pd.DataFrame({"a": ["xx"]}), str(tmp_path / "a.xpt"))
    (tmp_path / "a.xpt").write_bytes((tmp_path / "a.xpt").read_bytes().replace(b"xx" + b" " * 78, b"\xe9\xe8" + b" " * 78))
    assert values(tmp_path / "a.xpt", "a", encoding="cp1252") == ["éè"]


# R


def r_frame(path):
    return next(iter(pytest.importorskip("pyreadr").read_r(str(path)).values()))


def test_r_answers_that_arent_in_the_list(tmp_path):
    one("option", [1, 7, None, 2], YES).save(tmp_path / "a.rds")
    column = r_frame(tmp_path / "a.rds")["q"]
    assert list(column.cat.categories) == ["Yes", "No", "7"] and list(column)[:2] == ["Yes", "7"] and column.isna().tolist() == [False, False, True, False]


def test_r_codes_that_share_a_label(tmp_path):
    one("option", ["a", "b"], [Choice("a", "Other"), Choice("b", "Other")]).save(tmp_path / "a.rds")
    assert list(r_frame(tmp_path / "a.rds")["q"]) == ["Other", "Other (b)"]


def test_r_numbers_too_big_for_its_integers(tmp_path):
    for n in (2**31 - 1, 2**31, -(2**31)):
        one("number", [n, None]).save(tmp_path / "a.rds")
        assert values(tmp_path / "a.rds") == [n, None]


def test_r_mentions_codes_for_missing_answers(tmp_path):
    assert said(one("option", [1], [*YES, Choice(9, "Unknown", True)]).save(tmp_path / "a.rds"), "codes for missing answers") and not said(one("option", [1], YES).save(tmp_path / "a.rds"), "missing answers")


def test_r_saves_the_form_asked_for(tmp_path):
    p = Project("x", [Form("A", [Field("a", "", "number")], records=[{"a": 1}]), Form("B", [Field("b", "", "number")], records=[{"b": 2}])])
    p.save(tmp_path / "b.rds", form="b")
    assert r_frame(tmp_path / "b.rds").to_dict("list") == {"b": [2]}
    with pytest.raises(FileError, match="no form called c"):
        p.save(tmp_path / "c.rds", form="c")


def test_types_of_an_r_data_frame(tmp_path):
    pyreadr, pd = pytest.importorskip("pyreadr"), pytest.importorskip("pandas")
    frame = pd.DataFrame({"n": [1.5, None], "whole": [1, 2], "t": ["a", None], "ok": [True, False], "at": pd.to_datetime(["2024-01-02 03:04:05", None])})
    pyreadr.write_rds(str(tmp_path / "a.rds"), frame)
    form = epifiles.open(tmp_path / "a.rds").forms[0]
    assert [f.type for f in form.fields][:4] == ["number", "number", "text", "yes/no"]
    assert [(r["n"], r["whole"], r["t"], r["ok"]) for r in form.records()] == [(1.5, 1, "a", True), (None, 2, None, False)]
    Project("x", [Form("F", [Field("on", "", "date"), Field("at", "", "datetime"), Field("q", "", "option", details={"choices": YES})], records=[{"on": date(1969, 12, 31), "at": datetime(2024, 1, 2, 3, 4, 5), "q": 2}])]).save(tmp_path / "b.rds")
    form = epifiles.open(tmp_path / "b.rds").forms[0]
    assert (form.name, [f.type for f in form.fields], form.choices("q")) == ("b", ["date", "datetime", "option"], [Choice("Yes", "Yes"), Choice("No", "No")])


def test_r_byte_by_byte(tmp_path):
    p = one("number", [1])
    p.forms[0]["q"].prompt = ""
    p.save(tmp_path / "a.rds")
    word = lambda flags, s: struct.pack(">ii", flags, len(s)) + s  # noqa: E731
    text = lambda s: struct.pack(">ii", 16, 1) + word(0x40009, s)  # noqa: E731
    tag = lambda s: struct.pack(">ii", 0x402, 1) + word(0x40009, s)  # noqa: E731
    want = b"X\n" + struct.pack(">iii", 2, 0x40300, 0x20300) + struct.pack(">ii", 0x313, 1) + struct.pack(">iii", 13, 1, 1) + tag(b"names") + text(b"q") + tag(b"class") + text(b"data.frame") + tag(b"row.names") + struct.pack(">iiii", 13, 2, -(2**31), -1) + struct.pack(">i", 254)
    assert gzip.decompress((tmp_path / "a.rds").read_bytes()) == want


# CSV and Excel


def test_what_type_a_csv_column_is(tmp_path):
    put(tmp_path / "a.csv", "at,when,ok,small,late,code,\n09:30,2024-01-02 03:04,TRUE,.5,25:00,+44,x\n,,false,-2,09:00,1,\n")
    form = epifiles.open(tmp_path / "a.csv").forms[0]
    assert [(f.name, f.type) for f in form.fields] == [("at", "time"), ("when", "datetime"), ("ok", "yes/no"), ("small", "number"), ("late", "text"), ("code", "text"), ("Column 7", "text")]
    assert [list(r.values()) for r in form.records()] == [[1, time(9, 30), datetime(2024, 1, 2, 3, 4), True, 0.5, "25:00", "+44", "x"], [2, None, None, False, -2, "09:00", "1", None]]


def test_csv_files_from_other_places(tmp_path):
    put(tmp_path / "a.csv", 'a;b;a\n1,5;"x;y";2\n')
    assert epifiles.open(tmp_path / "a.csv").forms[0].records() == [{"_record": 1, "a": "1,5", "b": "x;y", "a (2)": 2}]
    (tmp_path / "a.csv").write_bytes("a\nZoë\n".encode("cp1252"))
    assert values(tmp_path / "a.csv", "a") == ["Zoë"]
    for text, why in (("", "empty"), ("a,b\n1,2\n3\n", "1 columns in row 3")):
        with pytest.raises(FileError, match=why):
            epifiles.open(put(tmp_path / "a.csv", text))


def test_tables_that_need_a_dictionary(tmp_path):
    with pytest.raises(FileError, match="data dictionary"):
        epifiles.open(put(tmp_path / "a.csv", "id,redcap_event_name\n1,x\n"))
    epifiles.tables.write_workbook(tmp_path / "a.xlsx", [("Sheet1", [["age", "_uuid"], [3, "x"]])])
    with pytest.raises(FileError, match="KoboToolbox"):
        epifiles.open(tmp_path / "a.xlsx")


def test_record_numbers_already_in_a_table(tmp_path):
    form = epifiles.open(put(tmp_path / "a.csv", "_record,a\n5,x\n7,y\n")).forms[0]
    assert form.records() == [{"_record": 5, "a": "x"}, {"_record": 7, "a": "y"}] and form.id_column == "_record" and [f.name for f in form.fields] == ["a"]
    assert epifiles.open(put(tmp_path / "a.csv", "_record,a\n5,x\n5,y\n")).forms[0].id_column is None


def test_pictures_are_left_out_and_mentioned(tmp_path):
    p = Project("x", [Form("F", [Field("a", "", "number"), Field("photo", "", "image")], records=[{"a": 1, "photo": b"\xff\xd8"}])])
    for ending in ("csv", "xlsx", "dbf"):
        assert said(p.save(tmp_path / f"a.{ending}"), "photo in F holds pictures")
        assert [f.name.lower() for f in epifiles.open(tmp_path / f"a.{ending}").forms[0].fields if f.type != "image"] == ["a"]


def test_text_too_long_for_excel(tmp_path):
    notes = one("text", ["x" * 32_768, "y" * 32_767]).save(tmp_path / "a.xlsx")
    assert said(notes, "1 answers in Visits are longer") and values(tmp_path / "a.xlsx") == ["x" * 32_767, "y" * 32_767]
    assert one("text", ["y" * 32_767]).save(tmp_path / "a.xlsx") == []


def test_excel_sheet_names(tmp_path):
    names = ["a/b" + "x" * 40, "a:b" + "x" * 40, "Forms"]
    Project("x", [Form(n, [Field("a", "", "number")], records=[{"a": i}]) for i, n in enumerate(names)]).save(tmp_path / "a.xlsx")
    sheets = list(xlsx.read(tmp_path / "a.xlsx"))
    assert len({s.lower() for s in sheets}) == 6 and all(len(s) <= 31 and not re.search(r"[\[\]:*?/\\]", s) for s in sheets)
    assert [(f.name, f.records()[0]["a"]) for f in epifiles.open(tmp_path / "a.xlsx").forms] == [(n, i) for i, n in enumerate(names)]


def test_excel_keeps_questions_of_the_same_name_apart(tmp_path):
    p = Project("x", [Form("A", [Field("q", "First?", "option", details={"choices": YES})], records=[{"q": 1}]), Form("B", [Field("q", "Second?", "number")], records=[{"q": 5}])])
    p.save(tmp_path / "a.xlsx")
    a, b = epifiles.open(tmp_path / "a.xlsx").forms
    assert (a.choices("q"), b.choices("q"), a["q"].prompt, b["q"].prompt, len(b.fields)) == (YES, [], "First?", "Second?", 1)


def test_how_excel_shows_dates(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    kinds = {"date": date(1900, 2, 28), "datetime": datetime(1900, 3, 1), "time": time(12), "text": "=1+1"}
    Project("x", [Form("F", [Field(k, "", k) for k in kinds], records=[kinds])]).save(tmp_path / "a.xlsx")
    head, cells = openpyxl.load_workbook(tmp_path / "a.xlsx")["F"].iter_rows(min_col=2)
    assert [c.number_format.replace("\\", "") for c in cells] == ["yyyy-mm-dd", "yyyy-mm-dd hh:mm:ss", "h:mm:ss", "General"]
    assert [c.value for c in cells] == [datetime(1900, 2, 28), datetime(1900, 3, 1), time(12), "=1+1"] and cells[3].data_type != "f" and head[0].font.b and not cells[0].font.b


def test_csv_mentions_codes_only_if_they_are_lost(tmp_path):
    lost = "but not what the questions or codes mean"
    assert said(one("option", [1], YES).save(tmp_path / "a.csv"), lost) and one("option", [1], YES).save(tmp_path / "a.csv", labels=True) == ["CSV files hold the answers but not what the questions mean."]
    one("option", [1, 7], YES).save(tmp_path / "a.csv", labels=True)
    assert values(tmp_path / "a.csv") == ["Yes", "7"]


def test_an_empty_excel_workbook(tmp_path):
    epifiles.tables.write_workbook(tmp_path / "a.xlsx", [("Sheet1", [[None]])])
    with pytest.raises(FileError, match="is empty"):
        epifiles.open(tmp_path / "a.xlsx")


# JSON


def test_json_numbers_that_json_doesnt_have(tmp_path):
    one("number", [float("inf"), float("-inf"), float("nan"), 1.5]).save(tmp_path / "a.json")
    json.loads((tmp_path / "a.json").read_text(), parse_constant=lambda s: pytest.fail(f"{s} isn't JSON"))
    got = values(tmp_path / "a.json")
    assert got[:2] == [float("inf"), float("-inf")] and got[2] != got[2] and got[3] == 1.5


def test_json_keeps_problems_and_what_the_file_said(tmp_path):
    p = one("number", [1])
    p.forms[0].notes = ["Something was odd."]
    p.forms[0]["q"].details = {"code": 7, "tags": ["a", ("b", 2.5)], "raw": b"x", "none": None}
    p.save(tmp_path / "a.json")
    form = epifiles.open(tmp_path / "a.json").forms[0]
    form.records()
    assert form.problems == ["Something was odd."] and form["q"].details == {"code": 7, "tags": ["a", ["b", 2.5]]}


def test_a_json_project_written_by_hand(tmp_path):
    form = {"name": "a", "keys": ["id"], "id": "id", "fields": [{"name": "q", "type": "number"}], "records": [{"id": "x", "q": 1}]}
    p = epifiles.open(put(tmp_path / "mine.json", {"epifiles": 1, "forms": [form]}))
    assert (p.name, p.title, p.forms[0].records(), p.forms[0].id_column) == ("mine", "", [{"id": "x", "q": 1}], "id")
    for version in ("1", None, [1]):
        with pytest.raises(FileError, match="isn't a project saved by this library"):
            epifiles.open(put(tmp_path / "mine.json", {"epifiles": version, "forms": []}))


def test_json_from_a_newer_version(tmp_path):
    with pytest.raises(FileError, match="newer version"):
        epifiles.open(put(tmp_path / "a.json", {"epifiles": 2, "forms": []}))
    with pytest.raises(FileError, match="questions it doesn't describe: b"):
        epifiles.open(put(tmp_path / "a.json", {"epifiles": 1, "forms": [{"name": "a", "fields": [], "records": [{"b": 1}]}]}))


def test_types_in_other_json(tmp_path):
    people = [{"code": "007", "flag": "true", "n": "5", "ok": True, "mixed": 1, "at": "2024-01-02T03:04:05Z", "tags": ["x", "y"], "home": {"town": "Hill"}}, {"code": "8", "mixed": "x", "ok": None, "n": "", "tags": []}, {"mixed": True}]
    p = epifiles.open(put(tmp_path / "people.json", people))
    form = p["people"]
    assert {f.name: f.type for f in form.fields} == {"code": "text", "flag": "text", "n": "text", "ok": "yes/no", "mixed": "text", "at": "datetime", "home.town": "text"}
    assert [r["mixed"] for r in form.records()] == ["1", "x", "true"] and [r["n"] for r in form.records()] == ["5", None, None] and form["home.town"].prompt == "Home town"
    assert p["people_tags"].records() == [{"_record": 1, "_parent": 1, "value": "x"}, {"_record": 2, "_parent": 1, "value": "y"}]


# Go.Data

REF = "LNG_REFERENCE_DATA_CATEGORY_"


@pytest.mark.parametrize("record, name", [
    ({"type": REF + "PERSON_TYPE_CONTACT", "classification": "x"}, "contacts"), ({"type": REF + "PERSON_TYPE_CONTACT_OF_CONTACT", "visualId": "x"}, "contactsOfContacts"), ({"type": REF + "PERSON_TYPE_EVENT", "visualId": "x"}, "events"),
    ({"statusId": "x"}, "followUps"), ({"dateSampleTaken": None, "questionnaireAnswers": {}}, "labResults"), ({"followUp": {"status": "x"}, "riskLevel": "x"}, "contacts"), ({"visualId": "x"}, "cases"),
])
def test_which_go_data_records_these_are(tmp_path, record, name):
    assert [f.name for f in epifiles.open(put(tmp_path / "a.json", [{"outbreakId": "o", **record}])).forms] == [name]


def asking(variable, kind, answers=(), **more):
    return {"text": f"T_{variable}", "variable": variable, "answerType": REF + "QUESTION_ANSWER_TYPE_" + kind, "answers": [{"label": f"L_{a}", "value": a} for a in answers], **more}


def test_go_data_languages(tmp_path):
    outbreak = {"name": "Test", "caseInvestigationTemplate": [asking("ill", "SINGLE_ANSWER", ["yes", "no"], required=True)]}
    words = [{"token": "T_ill", "translation": "Malade ?"}, {"token": "L_yes", "translation": "Oui"}, {"token": "LNG_X", "translation": "Infirmier"}]
    case = put(tmp_path / "a.json", [{"outbreakId": "o", "visualId": "1", "occupation": "LNG_X", "gender": REF + "GENDER_MALE", "questionnaireAnswers": {"ill": [{"value": "yes"}]}}])
    for tokens in (words, {w["token"]: w["translation"] for w in words}):
        form = epifiles.open(case, dictionary=put(tmp_path / "o.json", {**outbreak, "tokens": tokens}))["cases"]
        r = form.records(labels=True)[0]
        assert (form["ill"].prompt, form["ill"].required, r["ill"], r["occupation"], r["gender"]) == ("Malade ?", True, "Oui", "Infirmier", "Male")


def test_go_data_reference_data(tmp_path):
    case = put(tmp_path / "a.json", [{"outbreakId": "o", "visualId": "1", "occupation": "LNG_X"}])
    listed = [{"id": "LNG_X", "categoryId": REF + "OCCUPATION", "value": "Nurse"}, {"id": "LNG_Y", "categoryId": REF + "OCCUPATION", "value": "Teacher"}, {"id": "LNG_Z", "categoryId": REF + "GENDER", "value": "Male"}]
    form = epifiles.open(case, dictionary=put(tmp_path / "r.json", listed))["cases"]
    assert form.choices("occupation") == [Choice("LNG_X", "Nurse"), Choice("LNG_Y", "Teacher")]


def test_go_data_with_two_questionnaires(tmp_path):
    outbreaks = [{"name": n, "caseInvestigationTemplate": [asking("ill", "NUMERIC")]} for n in "ab"]
    with pytest.raises(FileError, match="more than one questionnaire"):
        epifiles.open(put(tmp_path / "a.json", [{"outbreakId": "o", "visualId": "1"}]), dictionary=put(tmp_path / "o.json", outbreaks))


def test_go_data_ticks_given_on_several_dates(tmp_path):
    case = {"outbreakId": "o", "visualId": "1", "questionnaireAnswers": {"signs": [{"date": "2024-01-01T00:00:00.000Z", "value": ["rash"]}, {"date": "2024-01-02T00:00:00.000Z", "value": ["rash", "cough"]}]}}
    p = epifiles.open(put(tmp_path / "a.json", [case]))
    assert [(r["date"], r["value/rash"], bool(r["value/cough"])) for r in p["cases_signs"].records()] == [(date(2024, 1, 1), True, False), (date(2024, 1, 2), True, True)]
    p.save(tmp_path / "b.json", "godata")
    assert json.loads((tmp_path / "b.json").read_text()) == [case]


def test_go_data_keeps_a_contacts_two_questionnaires_apart(tmp_path):
    record = {"outbreakId": "o", "type": REF + "PERSON_TYPE_CONTACT", "visualId": "1", "questionnaireAnswers": {"ill": [{"value": "yes"}]}, "questionnaireAnswersCase": {"ill": [{"value": "no"}]}}
    p = epifiles.open(put(tmp_path / "a.json", [record]))
    assert (p["contacts"].records()[0]["ill"], p["contacts"].records()[0]["questionnaireAnswersCase.ill"]) == ("yes", "no")
    p.save(tmp_path / "b.json", "godata")
    assert json.loads((tmp_path / "b.json").read_text()) == [record]


def test_go_data_says_what_it_leaves_out(tmp_path):
    child = Form("Doses", [Field("n", "", "number")], parent="Visits", key_columns=["_parent"], parent_column="_parent", records=[{"_parent": 1, "n": 1}])
    p = one("number", [1])
    assert not said(p.save(tmp_path / "a.json", "godata"), "left out")
    p.forms.append(child)
    assert said(p.save(tmp_path / "a.json", "godata"), "left out: Doses")
    with pytest.raises(FileError, match="no form called z"):
        p.save(tmp_path / "a.json", "godata", form="z")


def test_go_data_names_that_would_clash(tmp_path):
    notes = Project("x", [Form("F", [Field("a.b", "", "number"), Field("a b", "", "number")], records=[{"a.b": 1, "a b": 2}])]).save(tmp_path / "a.json", "godata")
    given = json.loads((tmp_path / "a.json").read_text(encoding="utf-8"))[0]["questionnaireAnswers"]
    assert sorted(a[0]["value"] for a in given.values()) == [1, 2] and said(notes, "another question has the same name")


def test_a_survey_with_nothing_optional_as_go_data(tmp_path):
    fields = [Field("intro", "Welcome", "label"), Field("ok", "Fine?", "yes/no"), Field("at", "When?", "time"), Field("n", "How many?", "number", required=True)]
    Project("x", [Form("F", fields, records=[{"ok": True, "at": time(9, 30), "n": 1.5}, {}])]).save(tmp_path / "a.json", "godata")
    assert json.loads((tmp_path / "a.json").read_text())[0]["questionnaireAnswers"] == {"ok": [{"value": "true"}], "at": [{"value": "09:30:00"}], "n": [{"value": 1.5}]}
    asked = json.loads((tmp_path / "a.questions.json").read_text())["caseInvestigationTemplate"]
    assert [(q["variable"], q["answerType"].rpartition("TYPE_")[2], q["required"], [a["label"] for a in q["answers"]]) for q in asked] == [
        ("ok", "SINGLE_ANSWER", False, ["Yes", "No"]), ("at", "FREE_TEXT", False, []), ("n", "NUMERIC", True, []), ("intro", "MARKUP", False, [])]


def test_go_data_records_without_a_questionnaire(tmp_path):
    case = {"outbreakId": "o", "visualId": "1"}
    p = epifiles.open(put(tmp_path / "a.json", case))
    assert p["cases"].pages == ["Cases"] and [r["visualId"] for r in p["cases"].records()] == ["1"]
    assert p.save(tmp_path / "b.json", "godata") == [] and sorted(f.name for f in tmp_path.iterdir()) == ["a.json", "b.json"]


# DHIS2


@pytest.mark.parametrize("record, name", [({"event": "E", "programStage": "S"}, "events_S"), ({"enrollment": "E", "trackedEntity": "T", "program": "P"}, "enrollments"), ({"trackedEntity": "T", "trackedEntityType": "Y"}, "trackedEntities"),
                                          ({"relationship": "R", "relationshipType": "Y", "from": {"trackedEntity": {"trackedEntity": "T"}}}, "relationships")])
def test_a_page_of_dhis2_records(tmp_path, record, name):
    p = epifiles.open(put(tmp_path / "a.json", {"page": 1, "instances": [{**record, "orgUnit": "O"}, {**record, "orgUnit": "Q"}]}))
    assert [f.name for f in p.forms] == [name] and [r["orgUnit"] for r in p.forms[0].records()] == ["O", "Q"]


def test_dhis2_questions_inside_programmes(tmp_path):
    meta = {"programs": [{"id": "P", "programStages": [{"id": "S", "name": "Visit", "programStageDataElements": [{"dataElement": {"id": "D"}}]}]}], "dataElements": [{"id": "D", "name": "Ill", "valueType": "TRUE_ONLY"}, {"id": "N", "name": "Count", "code": "event", "valueType": "INTEGER"}]}
    data = {"events": [{"event": "E", "programStage": "S", "orgUnit": "O", "dataValues": [{"dataElement": "N", "value": "x"}]}, {"event": "F", "programStage": "S", "orgUnit": "O", "dataValues": [{"dataElement": "D", "value": "true"}]}]}
    form = epifiles.open(put(tmp_path / "a.json", data), dictionary=put(tmp_path / "m.json", meta))["Visit"]
    assert [(r["event"], r["D"], r["N"]) for r in form.records()] == [("E", None, "x"), ("F", True, None)]  # a question can't take the name event
    assert said(form.problems, "N has 1 answers")


def test_dhis2_events_in_an_older_csv(tmp_path):
    put(tmp_path / "a.csv", "event,status,programStage,eventDate,latitude,followup,dataElement,value\nE,DONE,S,2024-01-02,1.5,true,D,7\nE,DONE,S,2024-01-02,1.5,true,G,x\n,DONE,S,2024-01-03,,false,D,8\n,DONE,S,2024-01-04,,,D,9\n")
    rows = epifiles.open(tmp_path / "a.csv").forms[0].records()
    assert [(r["event"], r["occurredAt"], r["latitude"], r["followUp"], r["D"], r["G"]) for r in rows] == [
        ("E", date(2024, 1, 2), 1.5, True, 7, "x"), (None, date(2024, 1, 3), None, False, 8, None), (None, date(2024, 1, 4), None, None, 9, None)]


def test_dhis2_csv_says_what_it_has_no_column_for(tmp_path):
    p = epifiles.open(put(tmp_path / "a.json", {"events": [{"event": "E", "programStage": "S", "orgUnit": "O", "colour": "red", "notes": [{"value": "x"}], "dataValues": [{"dataElement": "D", "value": "1"}]}]}))
    assert said(p.save(tmp_path / "a.csv", "dhis2"), "left out: colour, notes")
    p = epifiles.open(put(tmp_path / "a.json", {"events": [{"event": "E", "programStage": "S", "orgUnit": "O"}]}))
    assert p.save(tmp_path / "a.csv", "dhis2") == []


def test_dhis2_warnings_about_a_survey(tmp_path):
    p = Project("x", [Form("F", [Field("q", "", "option", details={"choices": YES}), Field("on", "", "date"), Field("n", "", "number")], records=[{"q": 1, "on": date(2024, 1, 2), "n": 4}])])
    notes = p.save(tmp_path / "a.json", "dhis2", org_unit="O", date="ON")
    assert len(notes) == 1 and json.loads((tmp_path / "a.json").read_text())["events"][0]["occurredAt"] == "2024-01-02"
    p.forms[0]._rows[0].update(q=7, on=None)
    notes = p.save(tmp_path / "a.json", "dhis2")
    assert said(notes, "q in F has answers that aren't in its list, and DHIS2 won't accept those records: 7") and said(notes, "which place") and said(notes, "1 records have no date")
    with pytest.raises(FileError, match="no question called n whose answers are dates"):
        p.save(tmp_path / "a.json", "dhis2", date="n")


def test_dhis2_endings(tmp_path):
    for name, why in (("a.txt", "end in .json"), ("a.xml", "Only sets of data values")):
        with pytest.raises(FileError, match=why):
            one("number", [1]).save(tmp_path / name, "dhis2")
        assert not (tmp_path / name).exists()


@pytest.mark.parametrize("kind, text, want", [("TIME", "09:30", time(9, 30)), ("TIME", "25:00", "25:00"), ("DATETIME", "2024-01-02T03:04", datetime(2024, 1, 2, 3, 4)), ("BOOLEAN", "false", False), ("NUMBER", "1.50", 1.5), ("PHONE_NUMBER", "+44", "+44"), ("LONG_TEXT", "007", "007")])
def test_types_of_dhis2_answers(tmp_path, kind, text, want):
    meta = put(tmp_path / "m.json", {"dataElements": [{"id": "D", "name": "Q", "valueType": kind}]})
    form = epifiles.open(put(tmp_path / "a.json", {"events": [{"event": "E", "programStage": "S", "orgUnit": "O", "dataValues": [{"dataElement": "D", "value": text}]}]}), dictionary=meta).forms[0]
    assert form.records()[0]["D"] == want and form["D"].prompt == "Q" and len(form.problems) == (want == "25:00")


def test_dhis2_notes_only_what_was_lost(tmp_path):
    answer = {"dataElement": "D", "value": "1"}
    for more, spoken in (({}, False), ({"storedBy": "someone"}, True)):
        form = epifiles.open(put(tmp_path / "a.json", {"events": [{"event": "E", "programStage": "S", "orgUnit": "O", "dataValues": [{**answer, **more}, answer | {"dataElement": "F"}]}]})).forms[0]
        form.records()
        assert said(form.problems, "Who entered each answer") is spoken
    for more, spoken in (({}, False), ({"created": "2024-01-02"}, True)):
        p = epifiles.open(put(tmp_path / "v.json", {"dataValues": [{**answer, "period": "2024", "orgUnit": "O", **more}]}))
        assert said(p.save(tmp_path / "v.csv", "dhis2"), "left out: created") is spoken


# CSPro

DCF = """[Dictionary]
Version=CSPro 7.0
Label=Survey
Name=D
RecordTypeStart=1
RecordTypeLen=1
[Level]
Label=House
Name=HOUSE
[IdItems]
[Item]
Label=Number
Name=NUMBER
Start=2
Len=2
[Record]
Label=Main
Name=MAIN
RecordTypeValue='1'
"""


def item(name, start, length, *more):
    return "\n".join(["[Item]", f"Label={name}", f"Name={name}", f"Start={start}", f"Len={length}", *more, ""])


def test_cspro_dates_in_each_order(tmp_path):
    shapes = ["DDMMYYYY", "MMDDYYYY", "YYYYMMDD", "YYYYDDMM"]
    put(tmp_path / "a.dcf", DCF + "".join(item(s, 4 + 8 * n, 8, "CaptureType=Date", f"CaptureDateFormat={s}") for n, s in enumerate(shapes)) + item("SHORT", 36, 6, "CaptureType=Date", "CaptureDateFormat=DDMMYY"))
    put(tmp_path / "a.dat", "110" + "23122024" + "12232024" + "20241223" + "20242312" + "231224\n111" + "31022024\n")
    first, second = epifiles.open(tmp_path / "a.dat").forms[0].records()
    assert [first[s] for s in shapes] == [date(2024, 12, 23)] * 4 and first["SHORT"] == 231224 and second["DDMMYYYY"] == 31022024
    epifiles.open(tmp_path / "a.dat").save(tmp_path / "b.dat")
    assert (tmp_path / "b.dat").read_text("utf-8-sig").splitlines()[0] == "110" + "23122024" + "12232024" + "20241223" + "20242312" + "231224"


def test_cspro_answers_that_arent_numbers_are_kept(tmp_path):
    put(tmp_path / "a.dcf", DCF + item("AGE", 4, 3))
    put(tmp_path / "a.dat", "101 12\n102 x \n")
    p = epifiles.open(tmp_path / "a.dat")
    assert values(tmp_path / "a.dat", "AGE") == [12, "x"]
    assert not said(p.save(tmp_path / "b.dat"), "written as text") and values(tmp_path / "b.dat", "AGE") == [12, "x"]


def test_cspro_finds_the_right_dictionary(tmp_path):
    put(tmp_path / "a.dat", "101 12\n")
    (tmp_path / "other.dcf").write_text(DCF + item("AGE", 4, 3), encoding="utf-16")
    put(tmp_path / "entry.wrk.dcf", "rubbish")
    assert values(tmp_path / "a.dat", "AGE") == [12]
    put(tmp_path / "second.dcf", "rubbish")
    with pytest.raises(FileError, match="give its dictionary"):
        epifiles.open(tmp_path / "a.dat")


def test_cspro_files_that_arent_read_are_named(tmp_path):
    put(tmp_path / "a.dcf", DCF + item("AGE", 4, 3))
    put(tmp_path / "a.dat", "101 12\n")
    form = epifiles.open(tmp_path / "a.dat").forms[0]
    form.records()
    assert form.problems == []
    put(tmp_path / "a.dat.csnot", "x")
    form = epifiles.open(tmp_path / "a.dat").forms[0]
    form.records()
    assert len(form.problems) == 1 and "Notes that interviewers wrote are in a.dat.csnot" in form.problems[0]


def test_an_encrypted_cspro_database(tmp_path):
    for name, kind in (("a.csdbe", True), ("a.csdb", False)):
        (tmp_path / name).write_bytes(b"rubbish" * 9)
        with pytest.raises(FileError) as e:
            cspro.read_database(tmp_path / name)
        assert isinstance(e.value, PasswordError) is kind


def test_cspro_files_kept_in_a_database(tmp_path):
    put(tmp_path / "a.dcf", DCF + item("AGE", 4, 3))
    put(tmp_path / "a.dat", "101 12\n")
    epifiles.open(tmp_path / "a.dat").save(tmp_path / "a.csdb")
    thing = lambda name, kind, length: {"name": name, "contentType": kind, "length": length}  # noqa: E731
    d = {"name": "D", "recordType": {"start": 1, "length": 1}, "levels": [{"name": "HOUSE", "ids": {"items": [{**thing("NUMBER", "numeric", 2), "start": 2}]}, "records": [{"name": "MAIN", "recordType": "1", "occurrences": {"maximum": 1}, "items": [thing("AGE", "numeric", 3), thing("PHOTO", "image", 1)]}]}]}
    with closing(sqlite3.connect(tmp_path / "a.csdb")) as c:
        c.execute("ALTER TABLE main ADD COLUMN `photo-signature` TEXT")
        c.execute("UPDATE main SET `photo-signature` = 'abc'")
        c.execute("INSERT INTO `binary-data` VALUES ('abc', ?, 1)", [b"\xff\xd8picture"])
        c.execute("UPDATE meta SET dictionary = ?", [json.dumps(d)])
        c.commit()
    form = epifiles.open(tmp_path / "a.csdb").forms[0]
    assert (form["PHOTO"].type, form.records()[0]["PHOTO"], form.records()[0]["AGE"]) == ("file", b"\xff\xd8picture", 12)


def household(orphan):
    keys = {"key_columns": ["_record", "_parent"], "id_column": "_record", "parent_column": "_parent"}
    return Project("x", [Form("Home", [Field("a", "", "text")], records=[{"a": "h"}]), Form("Person", [Field("b", "", "text")], parent="Home", records=[{"_record": 1, "_parent": 1, "b": "p"}, {"_record": 2, "_parent": 9 if orphan else 1, "b": "q"}], **keys),
                         Form("Dose", [Field("c", "", "text")], parent="Person", records=[{"_record": 1, "_parent": 1, "c": "d"}, {"_record": 2, "_parent": 1, "c": "e"}], **keys)])


@pytest.mark.parametrize("ending", ["dat", "csdb"])
def test_cspro_records_without_a_parent(tmp_path, ending):
    path = tmp_path / f"a.{ending}"
    assert not said(household(False).save(path), "don't belong")
    p = epifiles.open(path)
    assert [f.parent for f in p.forms] == [None, p.forms[0].name, p.forms[1].name] and [[r["_parent"] for r in f.records()] for f in p.forms[1:]] == [[1, 1], [1, 1]]
    assert said(household(True).save(path), "1 records in Person don't belong to any in Home")
    assert len(epifiles.open(path).forms[1].records()) == 1


def test_deleted_cspro_cases_take_everything_with_them(tmp_path):
    household(False).save(tmp_path / "a.csdb")
    with closing(sqlite3.connect(tmp_path / "a.csdb")) as c:
        c.execute("UPDATE cases SET deleted = 1")
        c.commit()
    p = epifiles.open(tmp_path / "a.csdb")
    assert [len(f.records()) for f in p.forms] == [0, 0, 0] and [len(f.records(True)) for f in p.forms] == [1, 2, 2]


def test_cspro_text_limit(tmp_path):
    assert not said(one("text", ["x" * 999]).save(tmp_path / "a.dat"), "999") and len(values(tmp_path / "a.dat", "Q")[0]) == 999
    assert said(one("text", ["x" * 1000]).save(tmp_path / "b.dat"), "limit of 999") and len(values(tmp_path / "b.dat", "Q")[0]) == 999


def test_cspro_decimal_limit(tmp_path):
    assert said(one("number", [1.12345678901]).save(tmp_path / "a.dat"), "rounded to 9 decimal places") and values(tmp_path / "a.dat", "Q") == [1.123456789]
    assert not said(one("number", [1.123456789]).save(tmp_path / "b.dat"), "rounded")


def test_cspro_with_one_kind_of_record(tmp_path):
    notes = Project("x", [Form("F", [Field("a", "A", "number"), Field("b", "B", "text"), Field("d", "D", "date")], records=[{"a": -1.5, "b": "é", "d": date(2024, 2, 29)}, {"a": 10}, {}])]).save(tmp_path / "a.dat")
    assert (tmp_path / "a.dat").read_text("utf-8-sig").splitlines() == ["1-1.5é20240229", "210.0", "3"] and len(notes) == 1
    text = (tmp_path / "a.dcf").read_text("utf-8-sig")
    assert "RecordTypeStart=0\nRecordTypeLen=0\n" in text and "Name=A\nStart=2\nLen=4\nDecimal=1\nDecimalChar=Yes\n" in text and "Name=D\nStart=7\nLen=8\nZeroFill=Yes\nCaptureType=Date\nCaptureDateFormat=YYYYMMDD\n" in text
    assert [list(r.values())[4:] for r in epifiles.open(tmp_path / "a.dat").forms[0].records()] == [[-1.5, "é", date(2024, 2, 29)], [10, None, None], [None] * 3]


def test_cspro_forms_it_has_no_shape_for(tmp_path):
    keys = {"key_columns": ["_record", "_parent"], "id_column": "_record", "parent_column": "_parent"}
    make = lambda name, parent: Form(name, [Field("a", "", "text")], parent=parent, records=[{"_record": 1, "_parent": 1, "a": "x"}], **keys)  # noqa: E731
    top = Form("T", [Field("a", "", "text")], records=[{"a": "x"}])
    for forms, why in (([top, make("A", "T"), make("B", "T"), make("C", "A"), make("D", "B")], "more than one of the forms"), ([top, make("A", "T"), make("B", "A"), make("C", "B"), make("D", "C")], "three deep"), ([top, Form("U", [], records=[])], "has 2")):
        with pytest.raises(FileError, match=why):
            Project("x", forms).save(tmp_path / "a.dat")
    with pytest.raises(FileError, match="no form called z"):
        Project("x", [top]).save(tmp_path / "a.dat", form="z")
    Project("x", [top, Form("U", [Field("b", "", "text")], records=[{"b": "y"}])]).save(tmp_path / "a.dat", form="u")
    assert values(tmp_path / "a.dat", "B") == ["y"]


def test_a_very_wide_cspro_record_is_split(tmp_path):
    fields = [Field(f"q{n}", "", "text") for n in range(40)]
    Project("x", [Form("F", fields, records=[{f.name: f.name[1:] * 450 for f in fields}])]).save(tmp_path / "a.dat")
    lines = (tmp_path / "a.dat").read_text("utf-8-sig").splitlines()
    assert len(lines) == 2 and all(len(x) < 32_000 for x in lines)
    row = epifiles.open(tmp_path / "a.dat").forms[0].records()[0]
    assert all(row[f.name.upper()] == f.name[1:] * 450 for f in fields)


def test_cspro_database_with_a_missing_table(tmp_path):
    one("number", [1]).save(tmp_path / "a.csdb")
    with closing(sqlite3.connect(tmp_path / "a.csdb")) as c:
        c.execute("DROP TABLE visits_rec")
        c.commit()
    form = epifiles.open(tmp_path / "a.csdb").forms[0]
    assert form.records()[0]["Q"] is None and said(form.problems, "no table for VISITS_REC")


# EpiData, Epi Info 6, REDCap and ODK


def test_epz_with_more_than_one_file(tmp_path):
    with zipfile.ZipFile(tmp_path / "a.epz", "w") as z:
        z.writestr("a.epx", "x")
        z.writestr("b.epx", "x")
    with pytest.raises(FileError, match="has 2"):
        epifiles.open(tmp_path / "a.epz")


@pytest.mark.parametrize("ending", ["rec", "epx"])
def test_questions_that_repeat_or_cant_be_changed(tmp_path, ending):
    fields = [Field("a", "A", "number", read_only=True), Field("b", "B", "number", repeat_last=True), Field("c", "C", "number", required=True)]
    Project("x", [Form("F", fields, records=[{"a": 1, "b": 2, "c": 3}])]).save(tmp_path / f"f.{ending}")
    form = epifiles.open(tmp_path / f"f.{ending}").forms[0]
    kept = {f.name: (f.read_only, f.repeat_last, f.required) for f in form.fields if f.name in "abc"}
    assert kept == {"a": (True, False, False), "b": (False, True, False), "c": (False, False, True)}


def test_rec_that_stops_short(tmp_path):
    head = "2 1\r\n_A             1   1  30  40   1   1  78 112 A\r\n#B             1   2  30  40   2   0   2 112 B\r\n"
    (tmp_path / "a.rec").write_bytes((head + "x" * 78 + "!\r\n 1!\r\n" + "y" * 78 + "!\r\n").encode())
    form = epifiles.open(tmp_path / "a.rec").forms[0]
    assert [(r["A"], r["B"]) for r in form.records()] == [("x" * 78, 1)] and said(form.problems, "last record is incomplete")


def test_rec_answers_that_cant_be_read(tmp_path):
    (tmp_path / "a.rec").write_bytes(b"1 1\r\n_A             1   1  30  40   1  18   5 112 A\r\nabcde!\r\n")
    (tmp_path / "a.chk").write_text("a\n comment legal use places\nend\n")
    form = epifiles.open(tmp_path / "a.rec").forms[0]
    assert form.records()[0]["A"] is None and said(form.problems, "Encrypted answers can't be read") and said(form.problems, "a list called places")


@pytest.mark.parametrize("ending", ["rec", "epx"])
def test_awkward_codes_and_labels(tmp_path, ending):
    choices = [Choice("a b", "One, two"), Choice("x,y", "Has spaces"), Choice("n", "")]
    p = one("option", ["x,y", "n"], choices)
    p.forms[0].title = "A title"
    p.save(tmp_path / f"a.{ending}")
    form = epifiles.open(tmp_path / f"a.{ending}").forms[0]
    assert [(c.value, c.label) for c in form.choices("q")] == [("a b", "One, two"), ("x,y", "Has spaces"), ("n", "n")] and [r["q"] for r in form.records()] == ["x,y", "n"]


def test_rec_form_with_nothing_to_answer(tmp_path):
    with pytest.raises(FileError, match="no questions with answers"):
        Project("x", [Form("F", [Field("a", "Hello", "label")], records=[])]).save(tmp_path / "a.rec")
    one("number", [1]).save(tmp_path / "b.rec")
    assert [f.name for f in tmp_path.iterdir()] == ["b.rec"]


def test_rec_notes_spaces(tmp_path):
    assert said(one("text", [" x"]).save(tmp_path / "a.rec"), "start or end with spaces") and one("text", ["x"]).save(tmp_path / "a.rec") == []


def test_rec_limits(tmp_path):
    assert not said(one("number", [123456.123456789]).save(tmp_path / "a.rec"), "was rounded to")
    assert said(one("number", [1234567890.0, 0.123456789]).save(tmp_path / "a.rec"), "rounded to 7 decimal places") and values(tmp_path / "a.rec") == [1234567890, 0.1234568]
    notes = one("option", [1], [Choice(n, f"Reason {n}", True) for n in range(1, 5)]).save(tmp_path / "a.rec")
    assert said(notes, "allows three codes") and [c.missing for c in epifiles.open(tmp_path / "a.rec").forms[0].choices("q")] == [True, True, True, False]


@pytest.mark.parametrize("name, more", [("a.zip", {}), ("a.csv", {"format": "redcap"})])
def test_warnings_when_saving_for_odk_and_redcap(tmp_path, name, more):
    assert not said(one("option", [1], YES).save(tmp_path / name, **more), "missing answer")
    p = one("option", [1], [*YES, Choice(9, "Unknown", True)])
    assert said(p.save(tmp_path / name, **more), "stand for a missing answer")
    p.forms.append(Form("Loose", [Field("n", "", "number")], parent="Visits", key_columns=["_record"], id_column="_record", records=[{"_record": 1, "n": 1}]))
    assert said(p.save(tmp_path / name, form="Visits", **more), "left out: Loose")


# What every format shares


@pytest.mark.parametrize("text, order, years_from, want", [
    ("31/12/2024", "dmy", None, date(2024, 12, 31)), ("12-31-2024", "mdy", None, date(2024, 12, 31)), ("2024.12.31", "ymd", None, date(2024, 12, 31)), ("31/12/24", "dmy", None, None), ("31/12/24", "dmy", 1930, date(2024, 12, 31)),
    ("31/12/30", "dmy", 1930, date(1930, 12, 31)), ("31/12/29", "dmy", 1930, date(2029, 12, 31)), ("31/12/1924", "dmy", 1930, date(1924, 12, 31)), ("31/12/024", "dmy", 1930, None), ("30/02/2024", "dmy", None, None),
    ("12/2024", "dmy", None, None), ("1/2/2024/3", "dmy", None, None),
])
def test_day(text, order, years_from, want):
    assert model.day(text, order, years_from) == want


@pytest.mark.parametrize("text, want", [("9:30", time(9, 30)), ("09.30.05", time(9, 30, 5)), ("24:00", None), ("9", None), ("1:2:3:4", None), ("x:30", None)])
def test_clock(text, want):
    assert model.clock(text) == want


@pytest.mark.parametrize("text, want", [(" 12 ", 12), ("-1.5", -1.5), ("1e3", 1000.0), ("", None), ("1_000", None), ("inf", None), ("nan", None), ("0x1A", None), ("1-2", None), ("١٢", None)])
def test_number(text, want):
    assert model.number(text) == want


def test_xml_that_defines_entities(tmp_path):
    for name in ("a.xml", "a.epx"):
        put(tmp_path / name, '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><ODM>&a;</ODM>')
        with pytest.raises(FileError, match="defines XML entities"):
            epifiles.open(tmp_path / name)


def test_form_names_as_file_names(tmp_path):
    assert [model.safe_name(n) for n in ("../../a", 'a:b*c?"<>|\\', "x\ny", " . ", "Zoë 1")] == ["_.._a", "a_b_c______", "x_y", "form", "Zoë 1"]


def test_long_lists_in_notes_are_shortened(tmp_path):
    for n, end in ((5, "."), (6, "….")):
        notes = one("option", list(range(10, 10 + n)), [Choice(1, "One")]).save(tmp_path / "a.zip")
        assert any(x.endswith("to it: 10, 11, 12, 13, 14" + end) for x in notes)


def test_answers_of_more_than_one_type(tmp_path):
    p = one("text", [1, "a", date(2024, 1, 2), None, True])
    for ending in ("dbf", "dat", "rec"):
        assert said(p.save(tmp_path / f"a.{ending}"), "more than one type")
        assert values(tmp_path / f"a.{ending}", "Q" if ending != "rec" else "q") == ["1", "a", "2024-01-02", None, "True"]


def test_a_form_opened_by_a_button_belongs_to_the_form_with_it(tmp_path):
    p = Project("x", [Form("A", [Field("a", "", "text"), Field("go", "Open", "relate", related_form="B")], records=[{"a": "x"}]), Form("B", [Field("b", "", "text")], records=[{"b": "y"}])])
    p.save(tmp_path / "a.epx")
    assert [(f.name, f.parent) for f in epifiles.open(tmp_path / "a.epx").forms] == [("A", None), ("B", "A")]


def test_files_it_doesnt_know(tmp_path):
    with pytest.raises(FileNotFoundError, match="There's no file"):
        epifiles.open(tmp_path / "missing.csv")
    with pytest.raises(FileError, match="isn't a kind of file"):
        epifiles.open(put(tmp_path / "a.txt", "x"))
    with pytest.raises(FileError, match="so the dictionary can't be used"):
        epifiles.open(put(tmp_path / "a.json", [{"a": 1}]), dictionary=put(tmp_path / "b.json", {}))


def test_command_line_asks_for_the_password_of_a_file(tmp_path, monkeypatch, capsys):
    asked = []
    one("number", [1]).save(tmp_path / "a.edp7", password="secret")
    monkeypatch.setattr("getpass.getpass", lambda text: asked.append(text) or "secret")
    assert main([str(tmp_path / "a.edp7")]) == 0 and asked == ["Password: "] and "Visits: 1 pages" in capsys.readouterr().out


def test_statas_short_decimals(tmp_path):
    np, pd = pytest.importorskip("numpy"), pytest.importorskip("pandas")
    pytest.importorskip("pyreadstat")
    typed = [0.1, 6.2, 33.594, -2.5, 1234567.0]
    pd.DataFrame({"q": np.array(typed, "float32"), "wide": [0.1, 6.199999809265137, 1 / 3, 2.0, 3.0]}).to_stata(tmp_path / "a.dta", write_index=False)
    assert values(tmp_path / "a.dta") == typed and values(tmp_path / "a.dta", "wide")[1:3] == [6.199999809265137, 1 / 3]


def test_excel_errors_are_mentioned(tmp_path):
    one("number", [5, 6, 7]).save(tmp_path / "a.xlsx")
    with zipfile.ZipFile(tmp_path / "a.xlsx") as z:
        parts = {n: z.read(n) for n in z.namelist()}
    cells = '<c r="A1" t="inlineStr"><is><t>q</t></is></c>', '<c r="A2" t="e"><v>#REF!</v></c>', '<c r="A3"><v>6</v></c>', '<c r="A4" t="e"><v>#N/A</v></c>'
    cells = [c + f'<c r="B{n}" t="inlineStr"><is><t>x{n}</t></is></c>' for n, c in enumerate(cells, 1)]
    sheet = '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>' + "".join(f'<row r="{n}">{c}</row>' for n, c in enumerate(cells, 1)) + "</sheetData></worksheet>"
    names = sorted(n for n in parts if "worksheets/" in n and n.endswith(".xml"))
    workbook = re.sub(rb"(<sheet [^>]*>).*?</sheets>", rb"\1</sheets>", parts["xl/workbook.xml"], count=1, flags=re.S)
    with zipfile.ZipFile(tmp_path / "b.xlsx", "w") as z:
        for n, data in parts.items():
            z.writestr(n, sheet if n == names[0] else workbook if n == "xl/workbook.xml" else data)
    form = epifiles.open(tmp_path / "b.xlsx").forms[0]
    assert [r["q"] for r in form.records()] == [None, 6, None] and said(form.notes, "q has 2 cells with an error from Excel")
