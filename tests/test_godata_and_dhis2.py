"""Go.Data and DHIS2. Every person and place here is invented."""
import json
from datetime import date, datetime, timezone

import pytest

import epifiles
from epifiles import Choice, Field, FileError, Form, Project

REF = "LNG_REFERENCE_DATA_CATEGORY_"
KIND = REF + "QUESTION_ANSWER_TYPE_"


def question(variable, kind, answers=(), many=False, **more):
    return {"text": f"TEXT_{variable}", "variable": variable, "category": REF + "QUESTION_CATEGORY_CLINICAL", "required": False, "order": 1, "inactive": False, "multiAnswer": many, "answerType": KIND + kind,
            "answers": [{"label": f"LABEL_{a}", "value": a, "alert": False, "order": 1, "additionalQuestions": more.get(a, [])} for a in answers]}


OUTBREAK = {
    "name": "Invented outbreak",
    "caseInvestigationTemplate": [
        question("fever", "SINGLE_ANSWER", ["yes", "no"], yes=[question("degrees", "NUMERIC")]), question("signs", "MULTIPLE_ANSWERS", ["rash", "cough", "other"]),
        question("visited", "DATE_TIME"), question("test", "FREE_TEXT", many=True), question("thanks", "MARKUP"),
    ],
    "translations": {"TEXT_fever": {"english_us": "Any fever?"}, "LABEL_yes": {"english_us": "Yes"}, "LABEL_rash": {"english_us": "A rash"}},
}
CASES = [
    {
        "id": "c-1", "outbreakId": "o-1", "type": REF + "PERSON_TYPE_CASE", "visualId": "CA-0001", "firstName": "Ama", "gender": REF + "GENDER_FEMALE", "classification": REF + "CASE_CLASSIFICATION_CONFIRMED",
        "dateOfReporting": "2024-03-01T00:00:00.000Z", "createdAt": "2024-03-01T09:30:05.120Z", "wasContact": False, "age": {"years": 31, "months": 0},
        "addresses": [{"typeId": REF + "ADDRESS_TYPE_USUAL_PLACE_OF_RESIDENCE", "city": "Harbour", "geoLocation": {"lat": 1.5, "lng": -2.25}}, {"city": "Hill"}], "outbreaks": ["x", "y"],
        "questionnaireAnswers": {"fever": [{"value": "yes"}], "degrees": [{"value": 38.5}], "signs": [{"value": ["rash", "other"]}], "visited": [{"value": "2024-02-27T00:00:00.000Z"}], "test": [{"date": "2024-03-01T00:00:00.000Z", "value": "negative"}, {"date": "2024-03-04T00:00:00.000Z", "value": "positive"}]},
    },
    {"id": "c-2", "outbreakId": "o-1", "type": REF + "PERSON_TYPE_CASE", "visualId": "CA-0002", "firstName": "Kofi", "classification": REF + "CASE_CLASSIFICATION_SUSPECT", "dateOfReporting": "2024-03-02T00:00:00.000Z", "questionnaireAnswers": {"signs": [{"value": []}]}},
]


def put(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def rows(project):
    return {f.name: f.records(True) for f in project.forms}


def test_go_data_cases(tmp_path):
    p = epifiles.open(put(tmp_path / "cases.json", CASES), dictionary=put(tmp_path / "outbreak.json", OUTBREAK))
    cases = p["cases"]
    a, b = cases.records()
    assert (p.format, p.title, a["age.years"], a["dateOfReporting"], a["wasContact"], a["fever"], a["degrees"], a["visited"]) == ("Go.Data", "Invented outbreak", 31, date(2024, 3, 1), False, "yes", 38.5, datetime(2024, 2, 27).date())
    assert a["createdAt"] == datetime(2024, 3, 1, 9, 30, 5, 120000, timezone.utc)
    assert (a["signs/rash"], a["signs/cough"], b["signs/rash"], b["fever"]) == (True, False, False, None)
    assert cases["fever"].prompt == "Any fever?" and cases["signs/rash"].prompt.endswith("A rash") and cases["thanks"].type == "label"
    assert cases.records(labels=True)[0]["gender"] == "Female" and cases.records(labels=True)[0]["fever"] == "Yes"
    assert [f.name for f in cases.fields if f.name in ("fever", "degrees", "visited")] == ["fever", "degrees", "visited"]
    assert [(r["_parent"], r["date"], r["value"]) for r in p["cases_test"].records()] == [(1, date(2024, 3, 1), "negative"), (1, date(2024, 3, 4), "positive")]
    assert [(r["_parent"], r["city"], r["geoLocation.lat"]) for r in p["cases_addresses"].records()] == [(1, "Harbour", 1.5), (1, "Hill", None)]


def test_go_data_comes_back_the_same(tmp_path):
    p = epifiles.open(put(tmp_path / "cases.json", CASES), dictionary=put(tmp_path / "outbreak.json", OUTBREAK))
    p.save(tmp_path / "again.json", "godata")
    assert json.loads((tmp_path / "again.json").read_text(encoding="utf-8")) == CASES
    again = epifiles.open(tmp_path / "again.json", dictionary=tmp_path / "again.questions.json")
    assert rows(again) == rows(p) and [f.prompt for f in again["cases"].fields] == [f.prompt for f in p["cases"].fields]
    asked = json.loads((tmp_path / "again.questions.json").read_text(encoding="utf-8"))["caseInvestigationTemplate"]
    assert [q["variable"] for q in asked] == ["fever", "signs", "visited", "thanks", "test"]
    assert asked[0]["answers"][0]["additionalQuestions"][0]["variable"] == "degrees" and asked[4]["multiAnswer"] is True
    assert [a["value"] for a in asked[1]["answers"]] == ["rash", "cough", "other"]


def test_go_data_without_its_questionnaire(tmp_path):
    p = epifiles.open(put(tmp_path / "cases.json", CASES))
    assert p["cases"].records()[0]["signs/rash"] is True and p["cases"].records()[0]["degrees"] == 38.5
    p.save(tmp_path / "again.json", "godata")
    assert json.loads((tmp_path / "again.json").read_text(encoding="utf-8")) == CASES
    timed = [{**CASES[1], "dateOfReporting": "2024-03-02T07:00:00.000Z", "questionnaireAnswers": {"none": [{"value": []}]}}]
    p = epifiles.open(put(tmp_path / "timed.json", timed))
    assert p["cases"].records()[0]["dateOfReporting"].hour == 7 and "nobody chose" in p["cases"].problems[0]


def test_go_data_other_records(tmp_path):
    links = [{"id": "r", "outbreakId": "o-1", "persons": [{"id": "c-1", "type": REF + "PERSON_TYPE_CASE", "source": True}, {"id": "t", "type": REF + "PERSON_TYPE_CONTACT", "target": True}], "contactDate": "2024-03-01T00:00:00.000Z", "certaintyLevelId": REF + "CERTAINTY_LEVEL_1_LOW"}]
    p = epifiles.open(put(tmp_path / "links.json", links))
    assert [f.name for f in p.forms] == ["relationships", "relationships_persons"] and p["relationships_persons"].records(labels=True)[1]["type"] == "Contact"
    results = [{"outbreakId": "o-1", "personId": "c-1", "sampleType": REF + "TYPE_OF_SAMPLE_BLOOD", "dateSampleTaken": "2024-03-01T00:00:00.000Z", "questionnaireAnswers": {}}]
    assert epifiles.open(put(tmp_path / "lab.json", results)).forms[0].name == "labResults"
    p = epifiles.open(put(tmp_path / "both.json", {"cases": CASES, "relationships": links}))
    with pytest.raises(FileError, match="one kind of record at a time"):
        p.save(tmp_path / "x.json", "godata")
    p.save(tmp_path / "x.json", "godata", form="relationships")
    assert json.loads((tmp_path / "x.json").read_text(encoding="utf-8")) == links


SURVEY = [
    {"Sex": "f", "Age": 34, "Seen": date(2024, 5, 1), "Ill": True, "Notes": "Said: \"fine\", then left"}, {"Sex": "m", "Age": None, "Seen": None, "Ill": False, "Notes": None},
]


def survey():
    fields = [Field("Sex", "Sex?", "option", details={"choices": [Choice("f", "Female"), Choice("m", "Male")]}), Field("Age", "How old?", "number"), Field("Seen", "Date seen", "date"), Field("Ill", "Ill?", "yes/no"), Field("Notes", "", "text")]
    return Project("survey.json", [Form("Visits", fields, records=[dict(r) for r in SURVEY])])


def test_a_survey_as_go_data(tmp_path):
    notes = survey().save(tmp_path / "s.json", "godata")
    assert any("date of reporting" in n for n in notes)
    p = epifiles.open(tmp_path / "s.json", dictionary=tmp_path / "s.questions.json")
    a, b = p["cases"].records()
    assert (a["Sex"], a["Age"], a["Seen"], a["Ill"], a["Notes"], b["Ill"], b["Seen"]) == ("f", 34, date(2024, 5, 1), "true", SURVEY[0]["Notes"], "false", None)
    assert p["cases"].records(labels=True)[1]["Ill"] == "No" and p["cases"]["Age"].prompt == "How old?"


META = {
    "programs": [{"id": "PROGRAM0001", "name": "Follow-up", "programStages": [{"id": "STAGE000001"}]}],
    "programStages": [{"id": "STAGE000001", "name": "Visit", "program": {"id": "PROGRAM0001"}, "programStageDataElements": [{"sortOrder": 2, "dataElement": {"id": "ELEMENT0002"}}, {"sortOrder": 1, "compulsory": True, "dataElement": {"id": "ELEMENT0001"}}]}],
    "dataElements": [{"id": "ELEMENT0001", "name": "Weight in kg", "code": "WEIGHT", "valueType": "NUMBER"}, {"id": "ELEMENT0002", "name": "Test result", "formName": "Result?", "code": "RESULT", "valueType": "TEXT", "optionSet": {"id": "SET00000001"}}],
    "optionSets": [{"id": "SET00000001", "options": [{"id": "OPTION00001"}, {"id": "OPTION00002"}]}],
    "options": [{"id": "OPTION00001", "code": "NEG", "name": "Negative", "sortOrder": 2}, {"id": "OPTION00002", "code": "POS", "name": "Positive", "sortOrder": 1}],
    "trackedEntityAttributes": [{"id": "ATTRIBUTE01", "name": "First name", "valueType": "TEXT"}],
    "organisationUnits": [{"id": "PLACE000001", "name": "Harbour clinic"}],
}
EVENT = {"event": "EVENT000001", "program": "PROGRAM0001", "programStage": "STAGE000001", "orgUnit": "PLACE000001", "status": "ACTIVE", "occurredAt": "2024-04-02T00:00:00.000", "dataValues": [{"dataElement": "ELEMENT0001", "value": "61.5"}, {"dataElement": "ELEMENT0002", "value": "POS"}]}
TRACKER = {
    "trackedEntities": [
        {
            "trackedEntity": "PERSON00001", "trackedEntityType": "TYPE0000001", "orgUnit": "PLACE000001", "geometry": {"type": "Point", "coordinates": [-2.5, 1.0]}, "attributes": [{"attribute": "ATTRIBUTE01", "value": "007"}],
            "enrollments": [{"enrollment": "ENROL000001", "program": "PROGRAM0001", "orgUnit": "PLACE000001", "enrolledAt": "2024-04-01T00:00:00.000", "notes": [{"note": "NOTE0000001", "value": "Moved"}], "events": [EVENT, {**EVENT, "event": "EVENT000002", "dataValues": [{"dataElement": "ELEMENT0001", "value": "60"}]}]}],
        },
        {"trackedEntity": "PERSON00002", "trackedEntityType": "TYPE0000001", "orgUnit": "PLACE000001"},
    ]
}


def test_dhis2_tracker(tmp_path):
    p = epifiles.open(put(tmp_path / "t.json", TRACKER), dictionary=put(tmp_path / "m.json", META))
    assert [(f.name, f.parent) for f in p.forms] == [("trackedEntities", None), ("enrollments", "trackedEntities"), ("enrollments_notes", "enrollments"), ("Visit", "enrollments")]
    a, b = p["Visit"].records()
    assert (a["_parent"], a["WEIGHT"], a["RESULT"], a["occurredAt"], b["WEIGHT"], b["RESULT"]) == (1, 61.5, "POS", date(2024, 4, 2), 60, None)
    assert p["Visit"].records(labels=True)[0]["RESULT"] == "Positive" and p["Visit"].records(labels=True)[0]["orgUnit"] == "Harbour clinic"
    assert [c.label for c in p["Visit"].choices("RESULT")] == ["Positive", "Negative"] and p["Visit"]["RESULT"].prompt == "Result?" and p["Visit"]["WEIGHT"].required
    assert p["trackedEntities"].records()[0]["ATTRIBUTE01"] == "007"  # it has no code, and it's text
    assert p.save(tmp_path / "again.json", "dhis2") == []
    assert json.loads((tmp_path / "again.json").read_text(encoding="utf-8")) == TRACKER
    plain = epifiles.open(tmp_path / "t.json")
    assert plain["trackedEntities"].records()[0]["ATTRIBUTE01"] == "007" and plain["events_STAGE000001"].records()[0]["ELEMENT0001"] == 61.5
    with pytest.raises(FileError, match="only hold events"):
        p.save(tmp_path / "t.csv", "dhis2")


def test_dhis2_old_and_flat_arrangements(tmp_path):
    old = {"trackedEntityInstances": [{"trackedEntityInstance": "PERSON00001", "orgUnit": "PLACE000001", "created": "2024-04-01T10:00:00.000", "enrollments": [{"enrollment": "ENROL000001", "trackedEntityInstance": "PERSON00001", "program": "PROGRAM0001", "enrollmentDate": "2024-04-01T00:00:00.000", "incidentDate": "2024-03-30T00:00:00.000", "events": [{"event": "EVENT000001", "programStage": "STAGE000001", "eventDate": "2024-04-02T00:00:00.000", "dueDate": "2024-04-03T00:00:00.000", "dataValues": [{"dataElement": "ELEMENT0001", "value": "5", "storedBy": "someone"}]}]}]}]}
    p = epifiles.open(put(tmp_path / "old.json", old))
    e, v = p["enrollments"].records()[0], p["events_STAGE000001"]
    assert (e["enrolledAt"], e["occurredAt"], v.records()[0]["scheduledAt"], v.records()[0]["_parent"]) == (date(2024, 4, 1), date(2024, 3, 30), date(2024, 4, 3), 1)
    assert "Who entered each answer" in v.problems[0]
    flat = {"trackedEntities": [{"trackedEntity": "PERSON00001", "orgUnit": "PLACE000001"}], "enrollments": [{"enrollment": "ENROL000001", "trackedEntity": "PERSON00001", "orgUnit": "PLACE000001"}], "events": [{**EVENT, "enrollment": "ENROL000001"}, {**EVENT, "event": "EVENT000002"}]}
    p = epifiles.open(put(tmp_path / "flat.json", flat))
    assert [(f.name, f.parent, len(f.records())) for f in p.forms] == [("trackedEntities", None, 1), ("enrollments", "trackedEntities", 1), ("events_STAGE000001", "enrollments", 1), ("events_STAGE000001_", None, 1)]
    assert epifiles.open(put(tmp_path / "one.json", TRACKER["trackedEntities"][0]))["trackedEntities"].records()[0]["trackedEntity"] == "PERSON00001"
    assert len(epifiles.open(put(tmp_path / "page.json", {"page": 1, "instances": [EVENT]})).forms[0].records()) == 1


def test_dhis2_events_as_csv(tmp_path):
    p = epifiles.open(put(tmp_path / "e.json", {"events": [EVENT, {**EVENT, "event": "EVENT000002", "dataValues": []}]}), dictionary=put(tmp_path / "m.json", META))
    p.save(tmp_path / "e.csv", "dhis2")
    again = epifiles.open(tmp_path / "e.csv", dictionary=tmp_path / "m.json")
    assert rows(again) == rows(p) and len(p.forms[0].records()) == 2


VALUES = [{"dataElement": "ELEMENT0001", "period": "202401", "orgUnit": "PLACE000001", "categoryOptionCombo": "COMBO000001", "value": "0012", "storedBy": "someone", "lastUpdated": "2024-02-01T08:15:00.000Z", "comment": "late, \"again\"", "followup": True}, {"dataElement": "ELEMENT0002", "period": "2024W3", "orgUnit": "PLACE000001", "value": "é & <3", "followup": False}]


@pytest.mark.parametrize("ending", ["json", "csv", "xml"])
def test_dhis2_data_values(tmp_path, ending):
    p = epifiles.open(put(tmp_path / "v.json", {"dataValues": VALUES}))
    a, b = p["dataValues"].records()
    assert (a["period"], a["value"], a["followup"], a["lastUpdated"], b["value"]) == ("202401", "0012", True, datetime(2024, 2, 1, 8, 15, tzinfo=timezone.utc), "é & <3")
    assert p.save(tmp_path / f"w.{ending}", "dhis2") == []
    assert rows(epifiles.open(tmp_path / f"w.{ending}")) == rows(p)
    named = epifiles.open(tmp_path / f"w.{ending}", dictionary=put(tmp_path / "m.json", META))
    assert named["dataValues"].records(labels=True)[0]["dataElement"] == "Weight in kg"


def test_dhis2_values_that_share_a_period(tmp_path):
    p = epifiles.open(put(tmp_path / "v.json", {"dataSet": "SET", "period": "202402", "orgUnit": "PLACE000001", "dataValues": [{"dataElement": "ELEMENT0001", "value": "1"}]}))
    assert (p.forms[0].records()[0]["period"], p.forms[0].records()[0]["orgUnit"]) == ("202402", "PLACE000001")


def test_a_survey_as_dhis2(tmp_path):
    notes = survey().save(tmp_path / "s.json", "dhis2", org_unit="PLACE000001", date="Seen")
    assert any("Import that into DHIS2 first" in n for n in notes) and any(n.startswith("1 records have no date") for n in notes)
    p = epifiles.open(tmp_path / "s.json", dictionary=tmp_path / "s.metadata.json")
    a, b = p["Visits"].records()
    assert {k: a[k] for k in SURVEY[0]} == SURVEY[0] and {k: b[k] for k in SURVEY[1]} == SURVEY[1]
    assert (a["orgUnit"], a["occurredAt"], b["occurredAt"]) == ("PLACE000001", date(2024, 5, 1), None)
    assert [(p["Visits"][f.name].prompt, p["Visits"][f.name].type) for f in survey().forms[0].fields[:4]] == [("Sex?", "option"), ("How old?", "number"), ("Date seen", "date"), ("Ill?", "yes/no")]
    meta = json.loads((tmp_path / "s.metadata.json").read_text(encoding="utf-8"))
    ids = [x["id"] for k in meta for x in meta[k]]
    assert len(ids) == len(set(ids)) and all(len(i) == 11 and i[0].isalpha() and i.isalnum() for i in ids)
    with pytest.raises(FileError, match="no question called Nothing"):
        survey().save(tmp_path / "s.json", "dhis2", date="Nothing")


def test_other_json(tmp_path):
    p = epifiles.open(put(tmp_path / "people.json", [{"name": "Ama", "age": 3, "pets": [{"kind": "cat"}, {"kind": "dog"}]}, {"name": "Kofi", "born": "2020-01-02"}]))
    assert (p.format, p["people"].records()[1]["born"], [r["kind"] for r in p["people_pets"].records()]) == ("JSON", date(2020, 1, 2), ["cat", "dog"])
    for data in ({}, [], [1, 2], "x", {"a": 1}, None):
        with pytest.raises(FileError):
            epifiles.open(put(tmp_path / "bad.json", data))


@pytest.mark.parametrize("data", [
    {"trackedEntities": [1]}, {"trackedEntities": {"a": 1}, "trackedEntity": 3}, {"dataValues": [3]}, {"dataValues": 5}, {"events": [{"program": "x", "dataValues": 4}]}, {"events": [{"program": "x", "dataValues": [{"value": 1}]}]},
    [{"outbreakId": "o", "visualId": "v", "questionnaireAnswers": 7}], [{"outbreakId": "o", "visualId": "v"}, 4], {"cases": [{"outbreakId": "o", "visualId": "v"}, "x"]},
])
def test_damaged_files(tmp_path, data):
    with pytest.raises(FileError):
        epifiles.open(put(tmp_path / "bad.json", data))


def test_the_wrong_dictionary(tmp_path):
    for data, name in ((CASES, "Go.Data"), (TRACKER, "DHIS2")):
        with pytest.raises(FileError, match="isn't"):
            epifiles.open(put(tmp_path / "d.json", data), dictionary=put(tmp_path / "m.json", [1, 2] if name == "DHIS2" else {"referenceData": [{"categoryId": "x"}]}))


def test_questions_without_answers(tmp_path):
    p = epifiles.open(put(tmp_path / "m.json", META))
    assert (p.format, [f.name for f in p.forms], p["Visit"]["RESULT"].type, p["Visit"].records()) == ("DHIS2", ["Visit"], "option", [])
    assert [f.name for f in epifiles.open(put(tmp_path / "e.json", {"events": []}), dictionary=tmp_path / "m.json").forms] == ["Visit"]
    p = epifiles.open(put(tmp_path / "o.json", OUTBREAK))
    assert (p.format, [f.name for f in p.forms], p["cases"]["degrees"].type, p["cases"].records()) == ("Go.Data", ["cases", "cases_test"], "number", [])
    assert "signs/cough" in [f.name for f in epifiles.open(put(tmp_path / "e.json", []), dictionary=tmp_path / "o.json")["cases"].fields]
