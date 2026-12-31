"""Go.Data, the World Health Organization's outbreak tool: the cases, contacts, events, follow-ups, laboratory results and
relationships it exports as JSON. The outbreak's own questionnaire can be given as a dictionary, which explains the answers."""
from __future__ import annotations

import re
from datetime import date, datetime
from pathlib import Path

from .model import Choice, Field, FileError, Form, Project
from .nested import Sheet, as_json, below, gather, load, save_json, spread, words
from .saving import as_text, code_text, coded, columns, exact, finite, named, only_order, parents

_REF = "LNG_REFERENCE_DATA_"
_ANSWER = _REF + "CATEGORY_QUESTION_ANSWER_TYPE_"
_KINDS = {"FREE_TEXT": "text", "NUMERIC": "number", "DATE_TIME": "date", "SINGLE_ANSWER": "option", "MULTIPLE_ANSWERS": "ticks", "FILE_UPLOAD": "text", "MARKUP": "label"}
_PERSONS = {"CASE": "cases", "CONTACT": "contacts", "CONTACT_OF_CONTACT": "contactsOfContacts", "EVENT": "events"}
_NAMES = [*_PERSONS.values(), "followUps", "labResults", "relationships"]
_TEMPLATES = {"cases": "caseInvestigationTemplate", "contacts": "contactInvestigationTemplate", "events": "eventInvestigationTemplate", "followUps": "contactFollowUpTemplate", "labResults": "labResultsTemplate"}
_ANSWERS = {"questionnaireAnswers", "questionnaireAnswersContact", "questionnaireAnswersCase"}
_DATES = """dob dateOfReporting dateOfOnset dateOfInfection dateOfOutcome dateOfBurial dateBecomeCase dateBecomeContact dateBecomeContactOfContact dateInvestigationCompleted dateOfLastContact
date endDate dateSampleTaken dateSampleDelivered dateTesting dateOfResult contactDate dateOfFirstContact followUp.originalStartDate followUp.startDate followUp.endDate addresses[].date vaccinesReceived[].date
dateRanges[].startDate dateRanges[].endDate address.date""".split()
_MARKS = {"classification", "gender", "outcomeId", "dateOfReporting", "questionnaireAnswers", "dateOfOnset", "riskLevel", "statusId", "sampleType", "persons", "visualId"}


def is_godata(data) -> bool:
    if isinstance(data, dict) and any(isinstance(data.get(n), list) for n in _NAMES):
        data = next(data[n] for n in _NAMES if isinstance(data.get(n), list))
    first = data[0] if isinstance(data, list) and data else data
    return isinstance(first, dict) and ("outbreakId" in first or "questionnaireAnswers" in first or str(first.get("type", "")).startswith(_REF)) and bool(_MARKS & first.keys())


def is_outbreak(data) -> bool:
    return isinstance(data, dict) and any(isinstance(data.get(t), list) for t in _TEMPLATES.values()) or isinstance(data, dict) and "outbreakTemplates" in data


def _collection(record: dict) -> str:
    person = str(record.get("type", "")).partition("CATEGORY_PERSON_TYPE_")[2]
    if person in _PERSONS:
        return _PERSONS[person]
    if "persons" in record:
        return "relationships"
    if {"sampleType", "dateSampleTaken", "labName", "sampleIdentifier"} & record.keys():
        return "labResults"
    if "statusId" in record or "personId" in record:
        return "followUps"
    return "contacts" if "followUp" in record and "classification" not in record else "cases"


class _Words:
    """What Go.Data's codes mean. Every label in it is a code such as LNG_REFERENCE_DATA_CATEGORY_GENDER_MALE, translated elsewhere."""

    def __init__(self):
        self.said: dict[str, str] = {}

    def add(self, data):
        if not isinstance(data, dict):
            return
        for token, v in (data.get("translations") or {}).items():
            self.said[token] = v.get("english_us") or next((x for x in v.values() if isinstance(x, str) and x), "") if isinstance(v, dict) else str(v)
        tokens = data.get("tokens") or {}
        for token, v in tokens.items() if isinstance(tokens, dict) else ((t.get("token"), t) for t in tokens if isinstance(t, dict)):
            self.said[token] = v.get("translation", "") if isinstance(v, dict) else str(v)

    def __call__(self, token, category: str = "") -> str:
        s = str(token)
        if self.said.get(s):
            return self.said[s]
        if not s.startswith("LNG_"):
            return s
        s = s.removeprefix(category + "_") if category and s != category else s.rpartition("_CATEGORY_")[2]
        return words(s.lower())


_CATEGORIES = {
    "classification": "CASE_CLASSIFICATION", "gender": "GENDER", "outcomeId": "OUTCOME", "riskLevel": "RISK_LEVEL", "occupation": "OCCUPATION", "pregnancyStatus": "PREGNANCY_STATUS", "investigationStatus": "INVESTIGATION_STATUS",
    "type": "PERSON_TYPE", "documents[].type": "DOCUMENT_TYPE", "addresses[].typeId": "ADDRESS_TYPE", "address.typeId": "ADDRESS_TYPE", "vaccinesReceived[].vaccine": "VACCINE", "vaccinesReceived[].status": "VACCINE_STATUS",
    "dateRanges[].typeId": "PERSON_DATE_TYPE", "dateRanges[].centerName": "CENTRE_NAME", "sampleType": "TYPE_OF_SAMPLE", "testType": "TYPE_OF_LAB_TEST", "result": "LAB_TEST_RESULT", "status": "LAB_TEST_RESULT_STATUS",
    "labName": "LAB_NAME", "testedFor": "DISEASE", "certaintyLevelId": "CERTAINTY_LEVEL", "exposureTypeId": "EXPOSURE_TYPE", "exposureFrequencyId": "EXPOSURE_FREQUENCY", "exposureDurationId": "EXPOSURE_DURATION",
    "socialRelationshipTypeId": "CONTEXT_OF_TRANSMISSION", "eventCategory": "EVENT_CATEGORY", "persons[].type": "PERSON_TYPE",
}
_CATEGORIES = {k: _REF + "CATEGORY_" + v for k, v in _CATEGORIES.items()} | {"statusId": _REF + "CONTACT_DAILY_FOLLOW_UP_STATUS_TYPE", "followUp.status": _REF + "CONTACT_FINAL_FOLLOW_UP_STATUS_TYPE"}


def _questions(template, say: _Words, asked: dict, under: str = ""):
    """A questionnaire's questions in order, each followed by the ones that depend on its answers."""
    for q in template or []:
        name = str(q["variable"])
        kind = _KINDS.get(str(q.get("answerType", "")).removeprefix(_ANSWER), "text")
        answers = q.get("answers") or []
        if name not in asked:
            asked[name] = {"prompt": say(q.get("text", name)), "kind": kind, "many": bool(q.get("multiAnswer")), "required": bool(q.get("required")), "choices": [Choice(a["value"], say(a.get("label", a["value"]))) for a in answers], "category": q.get("category") or "", "under": under}
        for a in answers:
            _questions(a.get("additionalQuestions"), say, asked, f"{name}={a['value']}")


def _explain(paths) -> tuple[_Words, dict, dict, str]:
    """What the files given as a dictionary say: words, questionnaires, reference data, and the outbreak's name."""
    say, templates, reference, title = _Words(), {}, {}, ""
    files = [(Path(p), load(p)) for p in paths]
    for _, data in files:
        say.add(data)
    for path, data in files:
        try:
            outbreaks = data.get("outbreakTemplates") or [data] if isinstance(data, dict) else data if isinstance(data, list) else []
            outbreaks = list(outbreaks.values()) if isinstance(outbreaks, dict) else outbreaks
            for o in outbreaks:
                if any(isinstance(o.get(t), list) for t in _TEMPLATES.values()):
                    if templates:
                        raise FileError(f"{path.name} has more than one questionnaire. Give the one for this outbreak.")
                    templates, title = {k: o.get(t) or [] for k, t in _TEMPLATES.items()}, o.get("name") or ""
            values = data.get("referenceData") if isinstance(data, dict) else data
            for r in values if isinstance(values, list) else []:
                if "categoryId" in r:
                    reference.setdefault(r["categoryId"], []).append(Choice(r["id"], say(r.get("value", r["id"]), r["categoryId"])))
        except (KeyError, TypeError, AttributeError):
            raise FileError(f"{path.name} is damaged, or it isn't an outbreak, reference data or a language from Go.Data.") from None
    return say, templates, reference, title


def _answers(stored) -> list[dict]:
    """The answers to one question. A question can be answered again on another date, and older versions stored the bare answer."""
    if isinstance(stored, list) and stored and all(isinstance(a, dict) for a in stored):
        return stored
    return [] if stored is None or stored == [] else [{"value": stored}]


def read(path: Path, data, dictionary=None) -> Project:
    files = [] if dictionary is None else list(dictionary) if isinstance(dictionary, (list, tuple)) else [dictionary]
    say, templates, reference, title = _explain(files)
    project = Project(path)
    project.format, project.title = "Go.Data", title
    if isinstance(data, dict) and data and not any(isinstance(data.get(n), list) for n in _NAMES):
        data = [data]  # one record on its own
    lists = {n: data[n] for n in _NAMES if isinstance(data.get(n), list)} if isinstance(data, dict) else {}
    if isinstance(data, list):
        for r in data:
            if not isinstance(r, dict):
                raise FileError(f"{path.name} is damaged, or it isn't from Go.Data.")
            lists.setdefault(_collection(r), []).append(r)
    if not lists:
        lists = {k: [] for k, t in templates.items() if t}
    sheets: dict[str, Sheet] = {}
    try:
        for name, records in lists.items():
            _collect(sheets, name, records, say, templates.get(name), reference)
    except (KeyError, TypeError, AttributeError, RecursionError):
        raise FileError(f"{path.name} is damaged, or it isn't from Go.Data.") from None
    project.forms = [s.form() for s in sheets.values()]
    return project


def _collect(sheets, name, records, say, template, reference):
    sheet = sheets[name] = Sheet(name, words(name), pages=[words(name), "Questionnaire"])
    kinds = {k: ("date", ()) for k in _DATES}
    kinds.update({k: ("option", reference.get(c, [])) for k, c in _CATEGORIES.items()})
    rows = []
    for r in records:
        row = sheet.add()
        rows.append(row)
        spread(sheets, sheet, row, r, "", _ANSWERS, kinds)
    asked: dict[str, dict] = {}
    _questions(template, say, asked)
    stored = {}  # which list of answers and which question: that question's answers in each record
    for kept in sorted(_ANSWERS, key=lambda k: k != "questionnaireAnswers"):
        if kept == "questionnaireAnswers":
            stored.update({(kept, q): {} for q in asked})
        for n, r in enumerate(records):
            for q, a in (r.get(kept) or {}).items():
                stored.setdefault((kept, q), {})[n] = _answers(a)
    for (kept, q), by_row in stored.items():
        about = (asked if kept == "questionnaireAnswers" else {}).get(q) or {"prompt": q, "kind": "", "many": False, "required": False, "choices": [], "category": "", "under": ""}
        label = q if q not in sheet.fields and kept == "questionnaireAnswers" else f"{kept}.{q}"
        details = {"answers": kept, "variable": q, **{k: about[k] for k in ("category", "under") if about[k]}}
        if not about["kind"] and all(a.get("value") in ([], None) for answers in by_row.values() for a in answers):
            sheet.notes.append(f"{q} was asked, but nobody chose any of its answers and the file doesn't say what they were.")
            continue
        ticks = about["kind"] == "ticks" or any(isinstance(a.get("value"), list) for answers in by_row.values() for a in answers)
        if about["many"] or any(len(answers) > 1 or a.get("date") for answers in by_row.values() for a in answers):
            label = label if f"{name}_{label}" not in sheets else f"{kept}.{q}"
            again = sheets[f"{name}_{label}"] = Sheet(f"{name}_{label}", about["prompt"], sheet)
            again.ask("date", "Date", "date", **details)
            _question(again, "value", 1, about, details, [a for answers in by_row.values() for a in answers], ticks)
            for n, answers in by_row.items():
                for a in answers:
                    row = again.add(rows[n])
                    row["date"] = a.get("date")
                    _fill(row, "value", a.get("value"), ticks, again)
            continue
        _question(sheet, label, 2, about, details, [a for answers in by_row.values() for a in answers], ticks)
        for n, answers in by_row.items():
            if answers:
                _fill(rows[n], label, answers[0].get("value"), ticks, sheet)
    for s in sheets.values():
        for f in s.fields.values():
            if f.type == "option" and not f.details.get("choices"):
                inside = f"{s.path}[].{f.name}" if s.path else f.name
                f.details["choices"] = [Choice(v, say(v, _CATEGORIES.get(inside, ""))) for v in dict.fromkeys(r.get(f.name) for r in s.rows) if v]
    if len(sheet.fields) and not any(f.page == 2 for f in sheet.fields.values()):
        sheet.pages = sheet.pages[:1]


def _question(sheet: Sheet, name: str, page: int, about: dict, details: dict, answers: list[dict], ticks: bool):
    if not ticks:
        f = sheet.ask(name, about["prompt"], about["kind"], about["choices"], page, **details)
        f.required = about["required"]
        return
    known = {c.value: c.label for c in about["choices"]}
    for a in answers:
        v = a.get("value")
        known.update({x: str(x) for x in (v if isinstance(v, list) else [] if v is None else [v]) if x not in known})
    for value, label in known.items():
        sheet.ask(f"{name}/{value}", f"{about['prompt']}: {label}", "checkbox", (), page, **details, answer=value, answer_label=label)


def _fill(row: dict, name: str, v, ticks: bool, sheet: Sheet | None = None):
    if not ticks:
        row[name] = v
    elif v is not None:
        chosen = v if isinstance(v, list) else [v]
        for column in (sheet.fields if sheet else [f"{name}/{x}" for x in chosen]):
            if column.startswith(name + "/"):
                row[column] = column[len(name) + 1 :] in [str(x) for x in chosen]


# ---------------------------------------------------------------- writing

def _written(f: Field, v):
    if isinstance(v, date) and not isinstance(v, datetime):
        return f"{v}T00:00:00.000Z"
    return as_json(v)


def _stored(kids: dict[str, list], form: Form, row: dict) -> dict:
    """The answers to an outbreak's own questions, which Go.Data keeps apart."""
    out: dict = {}

    def put(fields, r):
        given: dict = {}
        for f in fields:
            d, v = f.details, r.get(f.name)
            if "variable" not in d or v is None:
                continue
            key = (d.get("answers", "questionnaireAnswers"), d["variable"])
            if "answer" in d:
                given.setdefault(key, [])
                if v:
                    given[key].append(d["answer"])
            else:
                given[key] = _written(f, v)
        return given

    for (kept, q), v in put(form.fields, row).items():
        out.setdefault(kept, {})[q] = [{"value": v}]
    for t, by in kids.get(form.name, ()):
        if t.fields and "variable" in t.fields[0].details:
            d = t.fields[0].details
            answers = [{**({"date": _written(t.fields[0], r["date"])} if r.get("date") else {}), "value": next(iter(put(t.fields[1:], r).values()), None)} for r in by.get(row["_record"], ())]
            if answers:
                out.setdefault(d.get("answers", "questionnaireAnswers"), {})[d["variable"]] = answers
    return out


def _template(fields: list[Field], many: set) -> list[dict]:
    """Fields as Go.Data's questionnaire. Ticks go back to being one question."""
    names = {v: k for k, v in _KINDS.items() if k != "FILE_UPLOAD"} | {"yes/no": "SINGLE_ANSWER", "checkbox": "MULTIPLE_ANSWERS", "datetime": "FREE_TEXT", "time": "FREE_TEXT"}
    made: dict[str, dict] = {}
    under: dict[str, str] = {}
    for f in fields:
        q = f.details["variable"]
        if q not in made:
            prompt = f.prompt.removesuffix(f": {f.details['answer_label']}") if "answer_label" in f.details else f.prompt
            made[q] = {"text": prompt or q, "variable": q, "category": f.details.get("category") or _REF + "CATEGORY_QUESTION_CATEGORY_CLINICAL", "required": f.required, "order": len(made) + 1, "inactive": False, "multiAnswer": q in many,
                       "answerType": _ANSWER + names.get(f.type, "FREE_TEXT"), "answersDisplay": "LNG_OUTBREAK_QUESTIONNAIRE_ANSWERS_DISPLAY_ORIENTATION_VERTICAL", "answers": []}
            under[q] = f.details.get("under", "")
        choices = [Choice(f.details["answer"], f.details.get("answer_label", ""))] if "answer" in f.details else f.details.get("choices") or []
        for c in choices:
            made[q]["answers"].append({"label": c.label, "value": c.value, "alert": False, "order": len(made[q]["answers"]) + 1, "additionalQuestions": []})
    top = []
    for q, item in made.items():
        parent, _, value = under[q].partition("=")
        answer = next((a for a in made[parent]["answers"] if str(a["value"]) == value), None) if parent in made else None
        (top if answer is None else answer["additionalQuestions"]).append(item)
    return top


def write_godata(project, path, form: str | None = None, deleted: bool = False) -> list[str]:
    """Writes one kind of record as Go.Data imports it, and the questionnaire beside it, in a file whose name ends in .questions.json."""
    path = Path(path)
    tables = project.tables_to_save(deleted)
    mains = [t for t in tables if parents(tables)[t.name] is None]
    if form is not None:
        mains = [named(project, form, tables)]
    if len(mains) != 1:
        raise FileError(f"Go.Data imports one kind of record at a time, and {project.name} has {len(mains)}. Say which one to write: {', '.join(t.name for t in mains)}.")
    main, notes = mains[0], []
    if project.format != "Go.Data":
        main = _as_cases(main, tables, notes)
        tables = [main]
    apart = {t.name for t in tables if t.fields and "variable" in t.fields[0].details} | {f.name for f in main.fields if "variable" in f.details}
    kids = below(tables)
    out = [{**gather(kids, main, r, _written, apart), **_stored(kids, main, r)} for r in main._rows]
    questions = [f for f in main.fields if "variable" in f.details and f.details.get("answers", "questionnaireAnswers") == "questionnaireAnswers"]
    many = [t for t in tables if t.parent == main.name and t.fields and "variable" in t.fields[0].details]
    questions += [f for t in many for f in t.fields[1:]]
    save_json(path, out)
    if questions:
        beside = path.with_name(path.stem + ".questions.json")
        save_json(beside, {"name": getattr(project, "title", "") or project.name, _TEMPLATES.get(main.name, "caseInvestigationTemplate"): _template(questions, {t.fields[0].details["variable"] for t in many})})
        notes.append(f"The questions are in {beside.name}. The outbreak in Go.Data needs the same ones before it can take the answers.")
    return notes


def _as_cases(form: Form, tables: list[Form], notes: list[str]) -> Form:
    """Any other survey as cases, with all its questions in the outbreak's questionnaire."""
    above, left = parents(tables), [form.name]
    for _ in tables:
        left += [t.name for t in tables if above[t.name] in left and t.name not in left]
    left = left[1:]
    if left:
        notes.append(f"Go.Data has nowhere to put forms that belong to a case, so these were left out: {', '.join(left)}.")
    rows = [{"_record": n} for n in range(1, len(form._rows) + 1)]
    fields, taken = [], {"_record"}
    for c in exact(finite(columns(form, notes, form._rows), form, notes), form, notes, "Go.Data"):
        if c.name == "_record" and only_order(form, "_record"):
            continue
        name = base = re.sub(r"[.$\s]", "_", c.name)
        while name in taken:
            name = f"{base}_{len(taken)}"
        taken.add(name)
        if name != base:
            notes.append(f"{c.name} in {form.name} is called {name}, because another question has the same name in Go.Data.")
        now, choices = None, []
        if c.choices:
            listed, now = coded(c, form, r"\s\S", "Go.Data", notes, many=c.field.type == "choices")
            choices = [Choice(a, b) for a, b in listed]
        if c.choices and c.field.type == "choices":
            for x in choices:
                fields.append(Field(f"{name}/{x.value}", f"{c.field.prompt}: {x.label}", "checkbox", 1, required=c.field.required, details={"variable": name, "answer": x.value, "answer_label": x.label}))
            for row, v in zip(rows, c.values):
                ticked = None if v is None else {now[s] for s in code_text(v).split()}
                row.update({f"{name}/{x.value}": None if v is None else x.value in ticked for x in choices})
            continue
        kind = "option" if choices else {"yes/no": "option", "time": "text", "datetime": "text"}.get(c.kind, c.kind)
        if c.kind == "yes/no" and not choices:
            choices = [Choice("true", "Yes"), Choice("false", "No")]
        f = Field(name, c.field.prompt, kind, 1, required=c.field.required, details={"variable": name, "choices": choices})
        fields.append(f)
        for row, v in zip(rows, c.values):
            row[name] = now[code_text(v)] if now and v is not None else v if v is None or kind in ("number", "date") else str(v).lower() if isinstance(v, bool) else as_text(v)
    fields.extend(_label(f) for f in form.fields if f.type == "label")
    notes.append("Every answer was put in the questionnaire. Go.Data also needs a name, a classification and a date of reporting for each case, which its import screen lets you choose or fill in.")
    return Form("cases", fields, records=rows, key_columns=["_record"], id_column="_record")


def _label(f: Field) -> Field:
    return Field(f.name, f.prompt, "label", 1, details={"variable": f.name})
