"""Makes the ODK and KoboToolbox files in tests/data, from invented records, with the programs' own export code.

Needs pyxform, openpyxl, KoboToolbox's formpack, Node, and a copy of getodk/central-backend with its packages installed:
make_odk_tests.py BACKEND
"""
import json
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from formpack import FormPack
from openpyxl import Workbook
from pyxform.xls2xform import convert

HERE = Path(__file__).parent
DATA = HERE.parent / "tests" / "data" / "odk"
LONG = "medicines_given_at_the_time_of_the_visit"
SURVEY = [("type", "name", "label::English", "label::Français", "required", "repeat_count"),
          ("start", "start", None, None, None, None), ("text", "name", "Your name?", "Votre nom ?", "yes", None), ("integer", "age", "Age?", "Âge ?", None, None), ("decimal", "weight", "Weight", "Poids", None, None),
          ("begin group", "health", "Health", "Santé", None, None), ("select_one sex", "sex", "Sex", "Sexe", None, None), ("select_multiple symptoms", "symptoms", "Symptoms", "Symptômes", None, None),
          ("geopoint", "place", "Where?", "Où ?", None, None), ("date", "born", "Born", "Né", None, None), ("time", "woke", "Woke", "Réveil", None, None), ("dateTime", "seen", "Seen", "Vu", None, None),
          ("note", "thanks", "Thank you", "Merci", None, None), ("end group", None, None, None, None, None),
          ("begin group", "home", "Home", "Maison", None, None), ("text", "name", "Village", "Village", None, None),
          ("begin repeat", "people", "People", "Gens", None, None), ("text", "name", "Name", "Nom", None, None), ("select_one sex", "sex", "Sex", "Sexe", None, None),
          ("begin repeat", LONG, "Medicines", "Médicaments", None, None), ("text", "drug", "Drug", "Remède", None, None), ("end repeat", None, None, None, None, None),
          ("end repeat", None, None, None, None, None), ("end group", None, None, None, None, None)]
CHOICES = [("list_name", "name", "label::English", "label::Français"), ("sex", "f", "Female", "Femme"), ("sex", "m", "Male", "Homme"), ("symptoms", 1, "Fever", "Fièvre"), ("symptoms", 2, "Cough", "Toux"), ("symptoms", 99, "Not known", "Inconnu")]
PEOPLE = "home/people"
RECORDS = [
    {"start": "2024-03-01T09:00:00.123+01:00", "name": 'Zoë, "Z" & <co>', "age": "34", "weight": "61.5", "health/sex": "f", "health/symptoms": "2 1", "health/place": "51.5 -0.12 10.0 4.5", "health/born": "1989-02-28",
     "health/woke": "06:30:00.000+01:00", "health/seen": "2024-02-29T23:59:58.000+01:00", "home/name": "=1+1",
     PEOPLE: [{PEOPLE + "/name": "Ann", PEOPLE + "/sex": "f", f"{PEOPLE}/{LONG}": [{f"{PEOPLE}/{LONG}/drug": "aspirin"}, {f"{PEOPLE}/{LONG}/drug": "two\nlines"}]}, {PEOPLE + "/name": "007"}]},
    {"name": "Nobody"},
    {"name": "Bob", "age": "-1", "health/symptoms": "99", PEOPLE: [{PEOPLE + "/sex": "m", f"{PEOPLE}/{LONG}": [{f"{PEOPLE}/{LONG}/drug": "none"}]}]},
]


def nested(record, above=""):
    out = {}
    for path, v in record.items():
        *groups, last = path[len(above) :].split("/")
        at = out
        for g in groups:
            at = at.setdefault(g, {})
        at[last] = [nested(x, path + "/") for x in v] if isinstance(v, list) else v
    return out


def xml(d):
    write = lambda k, v: f"<{k}>{xml(v) if isinstance(v, dict) else escape(v)}</{k}>"  # noqa: E731
    return "".join("".join(write(k, x) for x in v) if isinstance(v, list) else write(k, v) for k, v in d.items())


if __name__ == "__main__":
    DATA.mkdir(exist_ok=True)
    book = Workbook()
    for title, rows in (("survey", SURVEY), ("choices", CHOICES), ("settings", [("form_title", "form_id"), ("Household visit", "visit")])):
        sheet = book.create_sheet(title)
        for r in rows:
            sheet.append(r)
    book.remove(book["Sheet"])
    book.save(DATA / "form.xlsx")
    (DATA / "form.xml").write_text(convert(xlsform=DATA / "form.xlsx", validate=False).xform, encoding="utf-8", newline="\n")

    folder = Path(tempfile.mkdtemp())
    files = []
    for i, r in enumerate(RECORDS, 1):
        files.append(folder / f"{i}.xml")
        files[-1].write_text(f'<data xmlns:orx="http://openrosa.org/xforms" id="visit" version="1">{xml(nested(r))}<meta><instanceID>uuid:{i}</instanceID></meta></data>', encoding="utf-8", newline="\n")
    with zipfile.ZipFile(DATA / "submissions.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            z.write(f, f"instances/{f.name}")
    for name, split, paths in (("central", "0", "1"), ("central_split_no_groups", "1", "0")):
        subprocess.run(["node", str(HERE / "central_export.js"), sys.argv[1], str(DATA / "form.xml"), str(DATA / f"{name}.zip"), split, paths, *map(str, files)], check=True)

    head, *rows = SURVEY
    survey = [{k: v for k, v in zip(("type", "name", "label"), r) if v} for r in rows]
    choices = [dict(zip(("list_name", "name", "label"), map(str, r))) for r in CHOICES[1:]]
    pack = FormPack([{"version": "1", "content": {"survey": survey, "choices": choices}}], title="Household visit")
    data = [{**r, "__version__": "1", "_id": 100 + i, "_uuid": str(i), "_submission_time": f"2024-03-01T10:00:0{i}"} for i, r in enumerate(RECORDS, 1)]
    more = dict(versions=["1"], force_index=True, copy_fields=("_id", "_uuid", "_submission_time"))
    pack.export(**more).to_xlsx(str(DATA / "kobo.xlsx"), json.loads(json.dumps(data)))
    pack.export(**more, group_sep="-", hierarchy_in_labels=True, multiple_select="details", xls_types_as_text=False).to_xlsx(str(DATA / "kobo_groups.xlsx"), json.loads(json.dumps(data)))
    pack.export(**more, lang=None).to_xlsx(str(DATA / "kobo_labels.xlsx"), json.loads(json.dumps(data)))
    flat = FormPack([{"version": "1", "content": {"survey": survey[:12], "choices": choices}}], title="Household visit")
    lines = flat.export(**more).to_csv([{k: v for k, v in r.items() if not k.startswith("home")} for r in data])
    (DATA / "kobo.csv").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="")
