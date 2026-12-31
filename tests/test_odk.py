"""The files were exported by ODK Central's and KoboToolbox's own code from invented records. tools/make_odk_tests.py made them."""
import zipfile
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import pytest

import epifiles
from epifiles import odk, xlsx
from epifiles.__main__ import main

DATA = Path(__file__).parent / "data" / "odk"
MEDICINES = "medicines_given_at_the_time_of_the_visit"
HOUR = timezone(timedelta(hours=1))
FIRST = {"start": datetime(2024, 3, 1, 9, 0, 0, 123000, HOUR), "name": 'Zoë, "Z" & <co>', "age": 34, "weight": 61.5, "sex": "f", "symptoms": "2 1", "place": "51.5 -0.12 10.0 4.5", "born": date(1989, 2, 28),
         "woke": time(6, 30, tzinfo=HOUR), "seen": datetime(2024, 2, 29, 23, 59, 58, tzinfo=HOUR), "home/name": "=1+1"}


def opened(name, form="form.xlsx"):
    return epifiles.open(DATA / name, dictionary=DATA / form)


def answers(form, names):
    return [[r[n] for n in names] for r in form.records()]


@pytest.mark.parametrize("form", ["form.xlsx", "form.xml"])
@pytest.mark.parametrize("name", ["submissions.zip", "central.zip", "central_split_no_groups.zip"])
def test_odk(name, form):
    p = opened(name, form)
    assert [(f.name, f.parent) for f in p.forms] == [("visit", None), ("people", "visit"), (MEDICINES, "people")] and p.title == "Household visit"
    visits, people, medicines = (f.records() for f in p.forms)
    assert [f.problems for f in p.forms] == [[], [], []]
    assert {k: visits[0][k] for k in FIRST} == FIRST
    assert [(r["_record"], r["_parent"], r["name"], r["age"], r["symptoms"]) for r in visits[1:]] == [("uuid:2", None, "Nobody", None, None), ("uuid:3", None, "Bob", -1, "99")]
    assert [(r["_record"], r["_parent"], r["name"], r["sex"]) for r in people] == [
        ("uuid:1/home/people[1]", "uuid:1", "Ann", "f"), ("uuid:1/home/people[2]", "uuid:1", "007", None), ("uuid:3/home/people[1]", "uuid:3", None, "m")]
    assert [(r["_parent"], r["drug"]) for r in medicines] == [("uuid:1/home/people[1]", "aspirin"), ("uuid:1/home/people[1]", "two\nlines"), ("uuid:3/home/people[1]", "none")]
    if name != "submissions.zip":
        assert visits[2]["SubmissionDate"] == datetime(2024, 1, 1, 0, 0, 2, tzinfo=timezone.utc) and visits[0]["SubmitterName"] == 'Someone, "A"' and visits[0]["Edits"] == 0


@pytest.mark.parametrize("form", ["form.xlsx", "form.xml"])
def test_the_questions(form):
    f = opened("central.zip", form)["visit"]
    assert [(q.name, q.type) for q in f.fields[:13]] == [("start", "datetime"), ("name", "text"), ("age", "number"), ("weight", "number"), ("sex", "option"), ("symptoms", "choices"), ("place", "location"), ("born", "date"),
                                                         ("woke", "time"), ("seen", "datetime"), ("thanks", "label"), ("home/name", "text"), ("SubmissionDate", "datetime")]
    assert f["name"].required and not f["age"].required
    assert f["sex"].prompt == "Sex" and f["sex"].details["path"] == "health/sex"
    assert f.choices("symptoms") == [epifiles.Choice("1", "Fever"), epifiles.Choice("2", "Cough"), epifiles.Choice("99", "Not known")]
    r = f.records(labels=True)
    assert (r[0]["sex"], r[0]["symptoms"], r[2]["symptoms"], r[1]["symptoms"]) == ("Female", "Cough; Fever", "Not known", None)


def test_kobotoolbox():
    p = opened("kobo.xlsx")
    visit, people, medicines = p.forms
    rows = visit.records()
    same = [n for n in FIRST if n not in ("name", "home/name")]
    assert {k: rows[0][k] for k in same} == {k: FIRST[k] for k in same}
    # KoboToolbox leaves out one of two questions with the same name, so whose answers these are isn't known
    assert rows[0]["name"] is None and rows[0]["home/name"] is None and rows[0]["name (column 2)"] == "=1+1"
    assert len(visit.problems) == 2 and "more than one question called name" in visit.problems[0]
    assert [r["_id"] for r in rows] == [101, 102, 103]
    assert answers(people, ["_record", "_parent", "name", "sex"]) == [[1, 1, "Ann", "f"], [2, 1, "007", None], [3, 3, None, "m"]]
    assert answers(medicines, ["_parent", "drug"]) == [[1, "aspirin"], [1, "two\nlines"], [3, "none"]]
    assert people.problems == medicines.problems == []


def test_kobotoolbox_with_groups_and_separate_choices():
    p = opened("kobo_groups.xlsx")
    rows = p["visit"].records()
    assert rows[0]["home/name"] == "=1+1" and rows[0]["place"].split()[:2] == ["51.5", "-0.12"] and rows[0]["sex"] == "f"
    assert [r["symptoms"] for r in rows] == ["1 2", None, "99"] and rows[0]["born"] == date(1989, 2, 28) and rows[0]["age"] == 34
    assert p["visit"].problems == ["Household visit has no column for name."]
    assert [r["name"] for r in p["people"].records()] == ["Ann", "007", None]


def test_kobotoolbox_csv():
    p = opened("kobo.csv")
    rows = p["visit"].records()
    assert rows[0]["seen"] == FIRST["seen"] and rows[0]["symptoms"] == "2 1" and rows[2]["_id"] == 103
    assert rows[0]["_submission_time"] == datetime(2024, 3, 1, 10, 0, 1)


def test_labels_are_refused():
    with pytest.raises(epifiles.FileError, match="wording"):
        opened("kobo_labels.xlsx")


def test_export_and_command_line(tmp_path, capsys):
    assert main([str(DATA / "central.zip"), str(tmp_path), "--dictionary", str(DATA / "form.xml"), "--labels"]) == 0
    assert "people: 1 pages, 2 questions, 3 records" in capsys.readouterr().out
    assert "Cough; Fever" in (tmp_path / "visit.csv").read_text(encoding="utf-8-sig")


def test_an_unzipped_export(tmp_path):
    with zipfile.ZipFile(DATA / "central.zip") as z:
        z.extractall(tmp_path)
    p = epifiles.open(tmp_path / "visit.csv", dictionary=DATA / "form.xml")
    assert [len(f.records()) for f in p.forms] == [3, 3, 3]
    (tmp_path / "visit-people.csv").unlink()
    p = epifiles.open(tmp_path / "visit.csv", dictionary=DATA / "form.xml")
    assert p["people"].records() == [] and "no table for this group" in p["people"].problems[0]


def test_split_choices_with_groups(tmp_path):
    (tmp_path / "visit.csv").write_text("health-symptoms,health-symptoms/1,health-symptoms/5,KEY\n1 5,1,1,uuid:1\n", encoding="utf-8")
    visit = epifiles.open(tmp_path / "visit.csv", dictionary=DATA / "form.xml")["visit"]
    assert visit.records()[0]["symptoms"] == "1 5"
    assert not any("doesn't describe" in p for p in visit.problems) and any(p.startswith("symptoms has 1") for p in visit.problems)


def submission(tmp_path, body, root='data id="visit"'):
    p = tmp_path / "one.xml"
    p.write_text(f"<{root}>{body}</{root.split()[0]}>", encoding="utf-8")
    return epifiles.open(p, dictionary=DATA / "form.xml")


def test_odd_submissions(tmp_path):
    visit = submission(tmp_path, "<age>old</age><health><sex>x</sex><born>2024-01-02T00:00:00.000+03:00</born><thanks>said</thanks></health><extra><this>1</this></extra>")["visit"]
    r = visit.records()[0]
    assert (r["_record"], r["age"], r["sex"], r["born"], r["thanks"]) == ("1", "old", "x", date(2024, 1, 2), "said")
    assert [("extra/this" in p, p.startswith("age has 1"), p.startswith("sex has 1")) for p in visit.problems] == [(True, False, False), (False, True, False), (False, False, True)]
    with zipfile.ZipFile(tmp_path / "twice.zip", "w") as z:
        for name in ("a.xml", "b.xml"):
            z.writestr(name, '<data id="visit"><age>1</age><meta><instanceID>uuid:1</instanceID></meta></data>')
    twice = epifiles.open(tmp_path / "twice.zip", dictionary=DATA / "form.xml")["visit"]
    assert len(twice.records()) == 1 and "More than one submission" in twice.problems[0]
    locked = submission(tmp_path, "<base64EncryptedKey>abc</base64EncryptedKey><meta><instanceID>uuid:9</instanceID></meta>")["visit"]
    assert locked.records()[0]["_record"] == "uuid:9" and "encrypted" in locked.problems[0]
    with pytest.raises(epifiles.FileError, match="collected on a form called other"):
        submission(tmp_path, "<age>1</age>", 'data id="other"')


def test_what_cant_be_opened(tmp_path):
    for name in ("central.zip", "kobo.xlsx", "kobo.csv"):
        with pytest.raises(epifiles.FileError, match="doesn't say what its columns mean"):
            epifiles.open(DATA / name)
    bad = tmp_path / "bad.zip"
    for content in (b"", b"PK\3\4rubbish", (DATA / "central.zip").read_bytes()[:-30]):
        bad.write_bytes(content)
        with pytest.raises(epifiles.FileError):
            epifiles.open(bad, dictionary=DATA / "form.xml")
        bad.with_suffix(".xlsx").write_bytes(content)
        with pytest.raises(epifiles.FileError):
            xlsx.read(bad.with_suffix(".xlsx"))
    for form in (DATA / "kobo.xlsx", DATA / "central.zip"):
        with pytest.raises(epifiles.FileError):
            odk.read_form(form)


def workbook(path, sheet, styles="", shared="", properties=""):
    space = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    kind = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook {space} xmlns:r="{kind}">{properties}<sheets><sheet name="A" sheetId="1" r:id="r1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", f'<Relationships xmlns="x"><Relationship Id="r1" Type="{kind}/worksheet" Target="/xl/worksheets/s.xml"/></Relationships>')
        z.writestr("xl/worksheets/s.xml", f"<worksheet {space}><sheetData>{sheet}</sheetData></worksheet>")
        z.writestr("xl/styles.xml", f"<styleSheet {space}>{styles}</styleSheet>")
        z.writestr("xl/sharedStrings.xml", f"<sst {space}>{shared}</sst>")
    return path


def test_excel_cells(tmp_path):
    styles = '<numFmts><numFmt numFmtId="170" formatCode="[Red]yyyy\\-mm"/><numFmt numFmtId="171" formatCode="[Red]0.0&quot; days&quot;"/></numFmts><cellXfs><xf numFmtId="0"/><xf numFmtId="14"/><xf numFmtId="170"/><xf numFmtId="171"/></cellXfs>'
    shared = "<si><r><t>rich </t></r><r><t>text</t></r><rPh><t>no</t></rPh></si><si><t>a_x000A_b</t></si>"
    sheet = ('<row r="2"><c r="B2" t="s"><v>0</v></c><c r="C2" t="s"><v>1</v></c><c r="AA2" t="b"><v>1</v></c></row>'
             '<row r="3"><c r="A3" s="1"><v>45351.5</v></c><c r="B3" s="2"><v>1</v></c><c r="C3" s="3"><v>3</v></c><c r="D3" s="1"><v>0.25</v></c><c r="E3" t="e"><v>#N/A</v></c><c r="F3" t="inlineStr"><is><t>in</t></is></c>'
             '<c r="G3" t="str"><f>1+1</f><v>2</v></c><c r="H3"><v>1.50</v></c><c r="I3"/></row>')
    p = workbook(tmp_path / "a.xlsx", sheet, styles, shared)
    rows = xlsx.read(p)["A"]
    assert rows[0] == [] and rows[1] == [None, "rich text", "a\nb", *[None] * 23, True]
    assert rows[2] == [datetime(2024, 2, 29, 12), datetime(1900, 1, 1), 3, time(6), None, "in", "2", 1.5]
    assert xlsx.read(p, formulas=True)["A"][2][6] == "=1+1"
    old_mac = workbook(tmp_path / "b.xlsx", '<row><c s="1"><v>1</v></c></row>', styles, properties='<workbookPr date1904="1"/>')
    assert xlsx.read(old_mac)["A"] == [[datetime(1904, 1, 2)]]
    for cell in ('<c r="ZZZZ1"><v>1</v></c>', '<c t="s"><v>9</v></c>', "<c><v>x</v></c>"):
        with pytest.raises(epifiles.FileError):
            xlsx.read(workbook(tmp_path / "c.xlsx", f"<row>{cell}</row>"))
