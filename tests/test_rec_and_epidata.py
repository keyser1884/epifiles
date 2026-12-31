import datetime
import random
import zipfile

import pytest

import epifiles
from epifiles import Choice

D = datetime.date


def rec(folder, items, records, first="", name="survey", encoding="cp1252"):
    """Writes a .rec file the way EpiData does. items are (name, type, width, question); a record ends in its mark."""
    lines = [f"{len(items)} 1 {first}"]
    for i, (n, code, width, prompt) in enumerate(items, 1):
        lines.append(f"{'#' if width else '_'}{n:<10} {1:4}{i:4}{30:4}{40:4}{i:4}{code:4}{width:4}{112:4} {prompt}")
    total = sum(w for _, _, w, _ in items)
    for *answers, mark in records:
        row = "".join(f"{a:<{w}}" for a, w in zip(answers, [w for _, _, w, _ in items if w], strict=True))
        assert len(row) == total
        cut = [row[i : i + 78] for i in range(0, total, 78)]
        lines += [c + "!" for c in cut[:-1]] + [cut[-1] + mark]
    path = folder / f"{name}.rec"
    path.write_bytes("\r\n".join([*lines, ""]).encode(encoding) + b"\x1a")
    return path


ITEMS = [("TITLE", 0, 0, "Cholera survey"), ("ID", 12, 4, "ID  Number"), ("SEX", 0, 1, "SEX Sex"), ("ILL", 5, 1, "Ill?"), ("ONSET", 11, 10, "Onset"), ("SEEN", 2, 10, "Seen"), ("BORN", 19, 10, "Born"), ("DAY", 2, 5, "Day"),
         ("AT", 8, 5, "Time"), ("TEMP", 101, 5, "Temperature"), ("NAME", 1, 30, "Name"), ("NOTES", 1, 80, "Notes"), ("LAST", 0, 2, "Last")]


def test_rec(tmp_path):
    path = rec(tmp_path, ITEMS, [
        ("1", "1", "Y", "31/12/2025", "12/31/2025", "1970/02/03", "12/31", "09:30", "38", "Ana", "x" * 80, "7", "!"),
        ("2", "2", "N", "", "", "", "", "", "", "José", "", "", "!"),
        ("3", "", "", "", "", "", "", "", "", "", "", "", "?"),
        ("4", "9", "Q", "31/02/2025", "", "", "", "", "3x.5", "", "", "8", "^"),
    ], "VLAB Filelabel: Cholera")
    p = epifiles.open(path)
    form = p.forms[0]
    assert (p.format, form.name, form.title, len(form.fields)) == ("Epi Info 6 or EpiData", "survey", "Cholera", 13)
    assert form["TITLE"].type == "label" and form["SEX"].prompt == "Sex" and form["ILL"].prompt == "Ill?"
    r = form.records()
    assert [(x["_record"], x["_status"]) for x in r] == [(1, "normal"), (2, "normal"), (4, "verified")]
    assert [x["_record"] for x in form.records(deleted=True)] == [1, 2, 3, 4]
    assert list(r[0].values())[2:] == [1, 1, True, D(2025, 12, 31), D(2025, 12, 31), D(1970, 2, 3), "12/31", datetime.time(9, 30), 38.0, "Ana", "x" * 80, 7]
    assert isinstance(r[0]["TEMP"], float)
    assert list(r[1].values())[2:] == [2, 2, False, None, None, None, None, None, None, "José", None, None]
    # An answer that doesn't fit is kept as it is, and mentioned
    assert (r[2]["ILL"], r[2]["ONSET"], r[2]["TEMP"], r[2]["LAST"]) == ("Q", "31/02/2025", "3x.5", 8)
    form.records()
    notes = " ".join(form.problems)
    assert all(x in notes for x in ("full year", "DAY", "ILL has 1", "ONSET has 1", "TEMP has 1", "cp850")) and "SEX" not in notes


def test_rec_encoding(tmp_path):
    path = rec(tmp_path, [("NAME", 1, 10, "Name")], [("José", "!")], encoding="cp850")
    assert epifiles.open(path).forms[0].records()[0]["NAME"] != "José"
    form = epifiles.open(path, encoding="cp850").forms[0]
    assert form.records()[0]["NAME"] == "José" and not form.problems


CHECKS = """* A comment with END in it
BEFORE FILE
  LET x = 1
END
LABELBLOCK
  LABEL sexes
    1  Male
    2  "Female, or other"
    9  Unknown
  END
  LABEL unused
    1 One
  END
END
sex
  COMMENT LEGAL USE sexes SHOW
  MISSINGVALUE 9
  MUSTENTER
  AFTER ENTRY
    IF sex = 1 THEN
      HIDE last
    ENDIF
  END
END
last
  RANGE 1 8
  LEGAL 88, 99 END
  NOENTER
  REPEAT
END
temp
  LEGAL
    37.0
    38.5
  END
END
id
  COMMENT LEGAL villages.rec
END
"""


def test_chk(tmp_path):
    path = rec(tmp_path, ITEMS, [("1", "2", "Y", "", "", "", "", "", "37", "", "", "7", "!"), ("2", "9", "Y", "", "", "", "", "", "", "", "", "", "!")])
    (tmp_path / "SURVEY.CHK").write_bytes(CHECKS.replace("\n", "\r\n").encode())
    form = epifiles.open(path).forms[0]
    assert form.choices("sex") == [Choice(1, "Male"), Choice(2, "Female, or other"), Choice(9, "Unknown", missing=True)]
    assert form["SEX"].required and not form["LAST"].required
    last = form["LAST"]
    assert (last.lower, last.upper, last.details["legal"], last.read_only, last.repeat_last) == ("1", "8", ["88", "99"], True, True)
    assert form.choices("LAST") == [] and [c.value for c in form.choices("TEMP")] == [37.0, 38.5]
    assert [r["SEX"] for r in form.records(labels=True)] == ["Female, or other", "Unknown"]
    assert [r["SEX"] for r in form.records()] == [2, 9]
    assert any("villages.rec" in p for p in form.problems)
    assert "HIDE last" in form.check_code


def test_bad_rec(tmp_path):
    for i, text in enumerate(["", "hello\n", "0 1\nA", "5 1\n#A", "1 1\nnonsense\n1!", "1 1\n#A             1   1  30  40   1  77   3 112 A\n"]):
        (tmp_path / f"{i}.rec").write_text(text)
        with pytest.raises(epifiles.FileError):
            epifiles.open(tmp_path / f"{i}.rec")


FIELDS = """<Sections><Section id="MAIN" top="0" left="0" width="0" height="0"><Fields>
<Field id="ID" top="10" left="5" type="ftAutoInc" length="4" decimals="0" entryMode="emDefault"><Question><Text xml:lang="en">Number</Text></Question></Field>
<Field id="SEX" top="20" left="5" type="ftInteger" length="1" decimals="0" entryMode="emMustEnter" valueLabelRef="sexes"><Question><Text xml:lang="en">Sex</Text></Question></Field>
<Field id="TEMP" top="30" left="5" type="ftFloat" length="4" decimals="1" entryMode="emDefault"><Ranges><Range start="35" end="42"/></Ranges><Question><Text xml:lang="en">Temperature</Text></Question></Field>
<Field id="ONSET" top="40" left="5" type="ftDMYDate" length="10" decimals="0" entryMode="emDefault"/>
<Field id="SEEN" top="50" left="5" type="ftMDYAuto" length="10" decimals="0" entryMode="emDefault"/>
<Field id="AT" top="60" left="5" type="ftTime" length="8" decimals="0" entryMode="emDefault"/>
<Field id="ILL" top="70" left="5" type="ftBoolean" length="1" decimals="0" entryMode="emDefault"/>
<Field id="NOTES" top="80" left="5" type="ftMemo" length="200" decimals="0" entryMode="emDefault"/>
</Fields><Headings><Heading id="H1" top="0" left="5"><Caption><Text xml:lang="en">Cholera</Text></Caption></Heading></Headings></Section></Sections>"""


def epx(version, records, marks='dateSeparator="/" timeSeparator=":" decimalSeparator=","', attributes="", relations="", extra=""):
    labels = '<ValueLabel order="1" value="1"><Label xml:lang="en">Male</Label></ValueLabel><ValueLabel order="2" value="9" missing="true"><Label xml:lang="en">Unknown</Label></ValueLabel>'
    if version < 3:
        labels = f"<Internal>{labels}</Internal>"
    rows = "".join(f'<Record status="{s}">{r}</Record>' for s, r in records)
    return (f'<?xml version="1.0" encoding="utf-8"?>\n<EpiData xmlns="http://www.epidata.dk/XML/2.1" version="{version}" xml:lang="en" {marks if version >= 4 else ""} {attributes}>'
            f'{"" if version >= 4 else f"<Settings {marks}/>"}<StudyInfo><Title><Text xml:lang="en">Study</Text></Title></StudyInfo>'
            f'<ValueLabelSets><ValueLabelSet id="sexes" type="ftInteger">{labels}</ValueLabelSet></ValueLabelSets>'
            f'<DataFiles><DataFile id="datafile_id_0">{FIELDS}<Records>{rows}</Records></DataFile>{extra}</DataFiles>{relations}</EpiData>').encode()


OLD = [("rsNormal", "ID=1,SEX=1,TEMP=38\\,5,ONSET=31/12/2025,SEEN=12/31/2025,AT=09:30:00,ILL=Y,NOTES=rice\\, and = water"), ("rsVerified", "ID=2,SEX=9"), ("rsDeleted", "ID=3")]
NEW = [("rsNormal", 'ID=1;SEX=1;TEMP=38,5;ONSET=31/12/2025;SEEN=12/31/2025;AT=09:30:00;ILL=Y;NOTES="rice, and = water"'), ("rsVerified", "ID=2;SEX=9"), ("rsDeleted", "ID=3")]


@pytest.mark.parametrize("version, records", [(1, OLD), (2, OLD), (3, NEW), (4, NEW), (7, NEW)])
@pytest.mark.parametrize("zipped", [False, True])
def test_epidata(tmp_path, version, records, zipped):
    path = tmp_path / ("study.epz" if zipped else "study.epx")
    if zipped:
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("study.epx", epx(version, records))
    else:
        path.write_bytes(epx(version, records))
    p = epifiles.open(path)
    form = p["study"]
    assert (p.format, p.title, [f.name for f in form.fields][:3]) == ("EpiData", "Study", ["H1", "ID", "SEX"])
    assert form["SEX"].required and form["SEX"].prompt == "Sex" and (form["TEMP"].lower, form["TEMP"].upper) == ("35", "42")
    assert form.choices("SEX") == [Choice(1, "Male"), Choice(9, "Unknown", missing=True)]
    r = form.records()
    assert list(r[0].values()) == [1, "normal", 1, 1, 38.5, D(2025, 12, 31), D(2025, 12, 31), datetime.time(9, 30), True, "rice, and = water"]
    assert list(r[1].values()) == [2, "verified", 2, 9, *[None] * 6]
    assert len(form.records(deleted=True)) == 3 and not form.problems


def test_epidata_text_with_awkward_marks(tmp_path):
    (tmp_path / "a.epx").write_bytes(epx(5, [("rsNormal", 'NOTES="say ""hi""; ID=9 &amp; &lt;b&gt;";ID=1'), ("rsNormal", 'NOTES="";ID=2'), ("rsNormal", "ID=x;ZZ=1")]))
    form = epifiles.open(tmp_path / "a.epx").forms[0]
    assert [(r["ID"], r["NOTES"]) for r in form.records()] == [(1, 'say "hi"; ID=9 & <b>'), (2, None), ("x", None)]
    assert len(form.problems) == 2


def test_epidata_related_forms(tmp_path):
    second = f'<DataFile id="visits"><Caption><Text xml:lang="en">Visits</Text></Caption>{FIELDS}<Records><Record status="rsNormal">ID=1</Record></Records></DataFile>'
    tree = '<DataFileRelations><DataFileRelation dataFileRef="datafile_id_0"><DataFileRelations><DataFileRelation dataFileRef="visits"/></DataFileRelations></DataFileRelation></DataFileRelations>'
    (tmp_path / "a.epx").write_bytes(epx(4, NEW, relations=tree, extra=second))
    first, visits = epifiles.open(tmp_path / "a.epx").forms
    assert not first.is_related and visits.is_related and (visits.name, visits.parent) == ("Visits", first.name)


def test_epidata_refuses(tmp_path):
    for i, (data, why) in enumerate([
        (epx(2, OLD, attributes='Password="abc="'), "encrypted"), (epx(6, NEW).replace(b"<DataFiles>", b"<Crypto/><DataFiles>"), "encrypted"), (b"<EpiData", "damaged"), (b"<Other/>", "isn't an EpiData"),
        (b'<!DOCTYPE x [<!ENTITY a "aa">]><EpiData version="1"/>', "entities"), (epx(4, NEW).replace(b"ftMemo", b"ftNew"), "unknown type"), (b"PK\x03\x04 broken", "unzipped"),
    ]):
        (tmp_path / f"{i}.epx").write_bytes(data)
        with pytest.raises(epifiles.FileError, match=why):
            epifiles.open(tmp_path / f"{i}.epx")


def test_a_form_name_cannot_choose_where_it_is_written(tmp_path):
    evil = f'<DataFile id="b"><Caption><Text xml:lang="en">../../evil</Text></Caption>{FIELDS}<Records/></DataFile>'
    (tmp_path / "a.epx").write_bytes(epx(4, NEW, extra=evil))
    epifiles.open(tmp_path / "a.epx").export(tmp_path / "deep" / "out")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.epx", "deep"] and len(list((tmp_path / "deep" / "out").iterdir())) == 2


def test_damage_fails_cleanly(tmp_path):
    good = {"rec": rec(tmp_path, ITEMS, [("1", "1", "Y", "", "", "", "", "", "", "", "", "", "!")]).read_bytes(), "epx": epx(4, NEW)}
    (tmp_path / "bad.chk").write_text(CHECKS[: len(CHECKS) // 2])
    r = random.Random(5)
    for kind, data in good.items():
        for _ in range(300):
            bad = bytearray(data)
            for _ in range(r.choice([1, 5, 40])):
                bad[r.randrange(len(bad))] = r.randrange(256)
            if r.random() < 0.3:
                del bad[r.randrange(len(bad)) :]
            (tmp_path / f"bad.{kind}").write_bytes(bad)
            try:
                for form in epifiles.open(tmp_path / f"bad.{kind}").forms:
                    form.records(deleted=True)
            except epifiles.FileError:
                pass


def test_rec_with_lines_that_are_all_blank(tmp_path):
    """Epi Info doesn't always end a line with a mark, so a stretch of unanswered questions can be a line of spaces."""
    path = rec(tmp_path, [("A", 1, 78, ""), ("B", 0, 3, "")], [("x", "1", "!"), ("", "2", "!"), ("y", "3", "!")])
    path.write_bytes(path.read_bytes().replace(b"!\r\n", b"\r\n") + b"left over from an old, longer file\r\n" * 2)
    form = epifiles.open(path).forms[0]
    assert [(r["A"], r["B"]) for r in form.records()] == [("x", 1), (None, 2), ("y", 3)] and not form.problems


def test_rec_short_year_in_a_wide_date(tmp_path):
    form = epifiles.open(rec(tmp_path, [("D", 11, 10, "")], [("31/12/68", "!"), ("31/12/1968", "!")])).forms[0]
    assert [r["D"] for r in form.records()] == ["31/12/68", D(1968, 12, 31)]


def test_labels_leave_other_codes_alone(tmp_path):
    path = rec(tmp_path, [("SEX", 0, 1, ""), ("AGE", 0, 2, "")], [("1", "20", "!"), ("7", "30", "!")])
    (tmp_path / "survey.chk").write_text("sex\n BEFORE ENTRY\n  MUSTENTER\n END\n COMMENT LEGAL\n  1 Male\n END\nEND\nage\n RANGE 1 99\nEND\n")
    form = epifiles.open(path).forms[0]
    assert [r["SEX"] for r in form.records(labels=True)] == ["Male", 7]
    assert not form["SEX"].required and form["AGE"].upper == "99"


def test_two_digit_years(tmp_path):
    path = rec(tmp_path, [("BORN", 2, 8, ""), ("SEEN", 11, 8, ""), ("DAY", 2, 5, ""), ("WIDE", 11, 10, "")], [("12/31/30", "31/12/29", "12/31", "01/02/99", "!"), ("02/29/00", "", "", "01/02/1899", "!")])
    form = epifiles.open(path).forms[0]
    assert form.records()[0]["BORN"] == "12/31/30" and "years_from" in form.problems[0]
    form = epifiles.open(path, years_from=1930).forms[0]
    assert [list(r.values())[2:] for r in form.records()] == [[D(1930, 12, 31), D(2029, 12, 31), "12/31", D(1999, 2, 1)], [D(2000, 2, 29), None, None, D(1899, 2, 1)]]
    assert form.problems == ["Dates without a full year are left as text: DAY"]


def test_chk_in_epi_info_6s_style(tmp_path):
    path = rec(tmp_path, [("ILL", 1, 1, ""), ("WELL", 1, 1, ""), ("PLACE", 1, 5, "")], [("Y", "N", "x", "!")])
    (tmp_path / "survey.chk").write_text("*** made by hand\n\nill\n  Comment Legal\n    Y YES\n    N NO, not ill\n  END\nEND\nWELL\n  Comment Legal USE ILL\n  key\n  end \nPlace\nlegal\n include places.txt\nend\nend")
    form = epifiles.open(path).forms[0]
    assert form.choices("ILL") == form.choices("WELL") == [Choice("Y", "YES"), Choice("N", "NO not ill")]
    form.records()
    assert form.choices("PLACE") == [] and "places.txt" in form.problems[0]
