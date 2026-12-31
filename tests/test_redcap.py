"""An invented REDCap project, written the way REDCap writes its XML and its CSV export."""
import csv
import random
import re
from datetime import date, datetime, time
from xml.sax.saxutils import quoteattr

import pytest

import epifiles
from epifiles import Choice
from epifiles.__main__ import main

HEADINGS = ("Variable / Field Name,Form Name,Section Header,Field Type,Field Label,Choices,Field Note,Text Validation Type,Text Validation Min,Text Validation Max,Identifier?,"
            "Branching Logic,Required Field?,Custom Alignment,Question Number,Matrix Group Name,Matrix Ranking?,Field Annotation").split(",")
SEX = [("1", "Male"), ("2", "Female, or so")]
DRUGS = [("a", "Aspirin"), ("B-2", "Other")]
QUESTIONS = [  # form, name, kind, question, choices, validation, lower, upper, required
    ("person", "id", "text", "ID", [], "", "", "", ""),
    ("person", "born", "text", "Born", [], "date_dmy", "1900-01-01", "2020-12-31", "y"),
    ("person", "sex", "radio", "Sex", SEX, "", "", "", ""),
    ("person", "address", "notes", "Address", [], "", "", "", ""),
    ("person", "drugs", "checkbox", "Drugs", DRUGS, "", "", "", ""),
    ("person", "smoker", "yesno", "Smoker", [], "", "", "", ""),
    ("visit", "seen", "text", "Seen", [], "datetime_seconds_ymd", "", "", ""),
    ("visit", "at", "text", "At", [], "time", "", "", ""),
    ("visit", "weight", "text", "Weight", [], "number_1dp_comma_decimal", "2", "300", ""),
    ("visit", "count", "text", "Count", [], "integer", "", "", ""),
    ("visit", "bmi", "calc", "BMI", [], "", "", "", ""),
    ("visit", "scan", "file", "Scan", [], "", "", "", ""),
    ("visit", "thanks", "descriptive", "Thank you", [], "", "", "", ""),
]
A = {"id": "A", "born": "1980-02-29", "sex": "2", "address": '1 "High" St\nTown', "drugs___a": "1", "smoker": "0", "person_complete": "2"}
B = {"id": "B", "sex": "NK", "born": "REF", "person_complete": "0"}
VISITS = {1: {"seen": "2024-01-02 03:04:05", "at": "09:30", "weight": "70,5", "count": "3", "bmi": "21.5", "scan": "s.png", "visit_complete": "1"}, 2: {"count": "lots", "weight": "71", "visit_complete": "2"}}


def columns(form):
    out = []
    for f, name, kind, _, choices, *_ in QUESTIONS:
        if f == form:
            out += [f"{name}___{re.sub('[^a-z0-9]', '_', c.lower())}" for c, _ in choices] if kind == "checkbox" else [name] if kind != "descriptive" else []
    return [*out, f"{form}_complete"]


def item(name, value):
    return f'<ItemDataBase64Binary ItemOID="{name}" redcap:DocName="{value}" redcap:MimeType="image/png"><![CDATA[AAAA]]></ItemDataBase64Binary>' if name == "scan" else (
        f'<ItemData ItemOID="{name}" Value="' + quoteattr(value, {'"': "&quot;"})[1:-1].replace("&#10;", "\n") + '"/>')


def form_data(form, n, answers):
    return f'<FormData FormOID="Form.{form}" FormRepeatKey="{n}"><ItemGroupData ItemGroupOID="{form}.x" ItemGroupRepeatKey="1">' + "".join(item(k, v) for k, v in answers.items()) + "</ItemGroupData></FormData>"


def xml(tmp_path, events=False, clinical=None, repeats='<redcap:RepeatingInstrument redcap:UniqueEventName="{}" redcap:RepeatInstrument="visit"/>', source="REDCap"):
    defs, lists, order = [], [], {"person": [], "visit": []}
    for form, name, kind, question, choices, validation, low, high, required in QUESTIONS + [(f, f"{f}_complete", "select", "Complete?", [("0", "Incomplete"), ("1", "Unverified"), ("2", "Complete")], "", "", "", "") for f in order]:
        for code, _ in choices if kind == "checkbox" else [("", "")]:
            oid = f"{name}___{re.sub('[^a-z0-9]', '_', code.lower())}" if code else name
            order[form].append(oid)
            coded = [("1", "Checked"), ("0", "Unchecked")] if code else [("1", "Yes"), ("0", "No")] if kind == "yesno" else choices
            limits = "".join(f'<RangeCheck Comparator="{c}" SoftHard="Soft"><CheckValue>{v}</CheckValue></RangeCheck>' for c, v in (("GE", low), ("LE", high)) if v)
            defs.append(f'<ItemDef OID="{oid}" Name="{oid}" DataType="text" Length="9" redcap:Variable="{name}" redcap:FieldType="{ {"notes": "textarea"}.get(kind, kind)}" redcap:TextValidationType="{validation}"'
                        f'{" redcap:RequiredField=" + chr(34) + "y" + chr(34) if required else ""}><Question><TranslatedText>{question}</TranslatedText></Question>' + (f'<CodeListRef CodeListOID="{oid}.c"/>' if coded else "") + limits + "</ItemDef>")
            if coded:
                every = f' redcap:CheckboxChoices="{" | ".join(", ".join(c) for c in choices)}"' if code else ""
                lists.append(f'<CodeList OID="{oid}.c" Name="{oid}" DataType="text"{every}>' + "".join(f'<CodeListItem CodedValue="{c}"><Decode><TranslatedText>{t}</TranslatedText></Decode></CodeListItem>' for c, t in coded) + "</CodeList>")
    event = "start_arm_1" if events else "event_1_arm_1"
    if clinical is None:
        inside = {"A": form_data("person", 1, {**A, "redcap_data_access_group": "north"}) + "".join(form_data("visit", n, v) for n, v in VISITS.items()), "B": form_data("person", 1, B)}
        wrap = (lambda s: f'<StudyEventData StudyEventOID="E1" StudyEventRepeatKey="1" redcap:UniqueEventName="{event}">{s}</StudyEventData>') if events else (lambda s: s)
        clinical = "".join(f'<SubjectData SubjectKey="{k}" redcap:RecordIdField="id">{wrap(v)}</SubjectData>' for k, v in inside.items())
    study_events = "".join(f'<StudyEventDef OID="E{n}" Name="{e}" redcap:UniqueEventName="{e}"/>' for n, e in enumerate(["start_arm_1", "end_arm_1"], 1)) if events else ""
    path = tmp_path / "Study.REDCap.xml"
    path.write_text(f'''<?xml version="1.0" encoding="UTF-8" ?>
<ODM xmlns="http://www.cdisc.org/ns/odm/v1.3" xmlns:redcap="https://projectredcap.org" SourceSystem="{source}" SourceSystemVersion="14.7.3"><Study OID="P">
<GlobalVariables><StudyName>A study</StudyName><redcap:MissingDataCodes>NK, Not known\nREF, Refused</redcap:MissingDataCodes>
<redcap:RepeatingInstrumentsAndEvents><redcap:RepeatingInstruments>{repeats.format(event)}</redcap:RepeatingInstruments></redcap:RepeatingInstrumentsAndEvents></GlobalVariables>
<MetaDataVersion OID="M" Name="A study" redcap:RecordIdField="id">{study_events}''' + "".join(
        f'<FormDef OID="Form.{f}" Name="{f.title()}" Repeating="No" redcap:FormName="{f}"><ItemGroupRef ItemGroupOID="{f}.x" Mandatory="No"/></FormDef>' for f in order) + "".join(
        f'<ItemGroupDef OID="{f}.x" Name="x" Repeating="No">' + "".join(f'<ItemRef ItemOID="{i}" Mandatory="No"/>' for i in ids) + "</ItemGroupDef>" for f, ids in order.items()) + "".join(defs + lists) +
        f'</MetaDataVersion></Study><ClinicalData StudyOID="P" MetaDataVersionOID="M">{clinical}</ClinicalData></ODM>', encoding="utf-8", newline="\n")
    return path


def exported(tmp_path, events=False):
    """The same project as a CSV export with its data dictionary."""
    with open(tmp_path / "dictionary.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(HEADINGS)
        for form, name, kind, question, choices, validation, low, high, required in QUESTIONS:
            w.writerow([name, form, "", kind, question, " | ".join(", ".join(c) for c in choices), "", validation, low, high, "", "", required, "", "", "", "", ""])
    ours, visit = columns("person")[1:], columns("visit")
    with open(tmp_path / "data.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["id", *(["redcap_event_name"] if events else []), "redcap_repeat_instrument", "redcap_repeat_instance", "redcap_data_access_group", *ours, *visit])
        event = ["start_arm_1"] if events else []
        for a, group in ((A, "north"), (B, "")):
            w.writerow([a["id"], *event, "", "", group, *(a.get(c, "0" if "___" in c else "") for c in ours), *("" for _ in visit)])
            if a is A:
                for n, v in VISITS.items():
                    w.writerow(["A", *event, "visit", n, group, *("" for _ in ours), *(v.get(c, "") for c in visit)])
        if events:
            w.writerow(["A", "end_arm_1", "", "", "north", *("0" if "___" in c else "" for c in ours), *("" for _ in visit)])
    return tmp_path / "data.csv"


def both(tmp_path, events):
    return epifiles.open(xml(tmp_path, events)), epifiles.open(exported(tmp_path, events), dictionary=tmp_path / "dictionary.csv")


@pytest.mark.parametrize("events", [False, True])
@pytest.mark.parametrize("which", [0, 1])
def test_records(tmp_path, events, which):
    person, visit = both(tmp_path, events)[which].forms
    event = "start_arm_1" if events else None
    assert person.records() == [
        {"_record": "A", "_event": event, "_instance": None, "_group": "north", "id": "A", "born": date(1980, 2, 29), "sex": "2", "address": '1 "High" St\nTown', "drugs___a": True, "drugs___b_2": False, "smoker": False,
         "person_complete": "2"},
        {"_record": "B", "_event": event, "_instance": None, "_group": None, "id": "B", "born": "REF", "sex": "NK", "address": None, "drugs___a": False, "drugs___b_2": False, "smoker": None, "person_complete": "0"}]
    # Only the XML file lists the project's codes for missing answers
    assert person.problems == (["born has 1 answers that don't fit its type, left as text. The first is in record B.", "sex has 1 answers that aren't in its list. The first is in record B."] if which else [])
    assert visit.records() == [
        {"_record": "A", "_event": event, "_instance": 1, "_group": "north", "seen": datetime(2024, 1, 2, 3, 4, 5), "at": time(9, 30), "weight": 70.5, "count": 3, "bmi": 21.5, "scan": "s.png", "visit_complete": "1"},
        {"_record": "A", "_event": event, "_instance": 2, "_group": "north", "seen": None, "at": None, "weight": 71, "count": "lots", "bmi": None, "scan": None, "visit_complete": "2"}]
    assert visit.problems == ["count has 1 answers that don't fit its type, left as text. The first is in record A."]


@pytest.mark.parametrize("which", [0, 1])
def test_fields(tmp_path, which):
    project = both(tmp_path, False)[which]
    person, visit = project.forms
    assert project.format == "REDCap" and (person.name, visit.name) == ("person", "visit")
    assert [(f.name, f.type) for f in person.fields] == [("id", "text"), ("born", "date"), ("sex", "option"), ("address", "multiline"), ("drugs___a", "checkbox"), ("drugs___b_2", "checkbox"), ("smoker", "yes/no"),
                                                        ("person_complete", "codes")]
    assert [f.type for f in visit.fields] == ["datetime", "time", "number", "number", "number", "file", "label", "codes"]
    assert (person["born"].lower, person["born"].upper, person["born"].required, person["sex"].required) == ("1900-01-01", "2020-12-31", True, False)
    assert [person[n].prompt for n in ("drugs___a", "drugs___b_2")] == ["Drugs: Aspirin", "Drugs: Other"]
    assert person.choices("sex")[:2] == [Choice("1", "Male"), Choice("2", "Female, or so")]
    assert person.choices("smoker") == []


def test_missing_codes_and_labels(tmp_path):
    person = epifiles.open(xml(tmp_path)).forms[0]
    assert person.choices("sex")[2:] == [Choice("NK", "Not known", True), Choice("REF", "Refused", True)]
    assert [(r["sex"], r["person_complete"]) for r in person.records(labels=True)] == [("Female, or so", "Complete"), ("Not known", "Incomplete")]


def test_two_answers_for_one_place_are_refused(tmp_path):
    with pytest.raises(epifiles.FileError, match="two sets of answers for visit in record A"):
        epifiles.open(xml(tmp_path, repeats=""))


def test_repeating_event(tmp_path):
    visits = "".join(f'<StudyEventData StudyEventOID="E1" StudyEventRepeatKey="{n}" redcap:UniqueEventName="start_arm_1">{form_data("person", 1, B)}</StudyEventData>' for n in (1, 2))
    path = xml(tmp_path, True, f'<SubjectData SubjectKey="B">{visits}</SubjectData>', '<redcap:RepeatingEvent redcap:UniqueEventName="{}"/>')
    assert [r["_instance"] for r in epifiles.open(path).forms[0].records()] == [1, 2]


def test_survey_columns(tmp_path):
    exported(tmp_path)
    (tmp_path / "data.csv").write_text("id,redcap_survey_identifier,person_timestamp,sex,visit_timestamp,other\n1,x,2024-01-02 03:04:05,1,[not completed],?\n", encoding="utf-8")
    person, visit = epifiles.open(tmp_path / "data.csv", dictionary=tmp_path / "dictionary.csv").forms
    r = person.records()[0]
    assert (r["redcap_survey_identifier"], r["person_timestamp"], r["sex"]) == ("x", datetime(2024, 1, 2, 3, 4, 5), "1")
    assert person.problems == ["data.csv has columns that dictionary.csv doesn't describe, which were left out: other"]
    assert visit.records()[0]["visit_timestamp"] is None and visit.problems == []


def test_a_form_that_was_never_opened_has_no_record(tmp_path):
    """REDCap's export gives it a status of 0."""
    exported(tmp_path)
    (tmp_path / "data.csv").write_text("id,sex,drugs___a,person_complete,count,visit_complete\n1,,0,0,,0\n2,,0,0,,1\n", encoding="utf-8")
    person, visit = epifiles.open(tmp_path / "data.csv", dictionary=tmp_path / "dictionary.csv").forms
    assert ([r["_record"] for r in person.records()], [r["_record"] for r in visit.records()]) == (["1", "2"], ["2"])


def test_refusals(tmp_path):
    data = exported(tmp_path)
    with pytest.raises(epifiles.FileError, match="data dictionary"):
        epifiles.open(data)
    with pytest.raises(epifiles.FileError, match="isn't a REDCap data dictionary"):
        epifiles.open(data, dictionary=data)
    (tmp_path / "labels.csv").write_text("Record ID,Sex\n1,Male\n")
    with pytest.raises(epifiles.FileError, match="doesn't match"):
        epifiles.open(tmp_path / "labels.csv", dictionary=tmp_path / "dictionary.csv")
    (tmp_path / "ragged.csv").write_text("id,sex\n1\n")
    with pytest.raises(epifiles.FileError, match="row 2"):
        epifiles.open(tmp_path / "ragged.csv", dictionary=tmp_path / "dictionary.csv")
    with pytest.raises(epifiles.FileError, match="didn't come from REDCap"):
        epifiles.open(xml(tmp_path, source="Another program"))


def test_command(tmp_path, capsys):
    assert main([str(exported(tmp_path)), str(tmp_path / "out"), "--dictionary", str(tmp_path / "dictionary.csv")]) == 0
    assert "Wrote visit.csv, 2 rows" in capsys.readouterr().out


def test_damage_fails_cleanly(tmp_path):
    good, r = xml(tmp_path, True).read_bytes(), random.Random(5)
    for _ in range(150):
        bad = bytearray(good)
        for _ in range(3):
            bad[r.randrange(len(bad))] = r.choice(b' "<>=aE1/')
        (tmp_path / "bad.xml").write_bytes(bad)
        try:
            for form in epifiles.open(tmp_path / "bad.xml").forms:
                form.records()
        except epifiles.FileError:
            pass
