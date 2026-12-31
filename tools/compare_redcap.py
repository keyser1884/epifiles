"""Compares REDCap XML files with REDCap's own CSV export of the same projects.

python tools/compare_redcap.py FOLDER, where each NAME__project.xml has a NAME__data.csv and a NAME__dictionary.csv. The test
projects published with REDCapR come in this form.
"""
import csv
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
import epifiles  # noqa: E402


def stored(form, field_types):
    """Each answer as it was stored, by record, event, repeat and question. Empty answers and unticked boxes are left out."""
    return {(*key, name): v for key, (_, answers) in form._entries.items() for name, v in answers.items() if v and not (field_types.get(name) == "checkbox" and v == "0")}


def main(folder):
    bad = 0
    for xml in sorted(Path(folder).glob("*__project.xml")):
        name = xml.name.removesuffix("__project.xml")
        project, data = epifiles.open(xml), xml.with_name(name + "__data.csv")
        types = {f.name: f.type for form in project.forms for f in form.fields}
        ours = {}
        for form in project.forms:
            form.records()
            ours |= stored(form, types)
        said = [p for form in project.forms for p in form.problems]
        # First against the CSV directly, then against this library's own reading of the CSV
        theirs, rows = {}, list(csv.DictReader(open(data, encoding="utf-8-sig", newline=""))) if data.exists() else []
        key = project.forms[0].fields[0].name
        for r in rows:
            where = (r[key], r.get("redcap_event_name") or None, int(r.get("redcap_repeat_instance") or 0) or None)
            theirs |= {(*where, k): "" if v is None else v for k, v in r.items() if v and k in types and not (types[k] == "checkbox" and v == "0")}
        a0 = ours
        skip = lambda k: k[3] == key or types.get(k[3]) in ("file", "label") or k[3] == "redcap_data_access_group" or k[3].endswith("_complete") and (a0.get(k) or "0") == (theirs.get(k) or "0")  # noqa: E731
        flat = lambda v: " ".join(v.split())  # an export can be set to lose its line breaks  # noqa: E731
        a = {k: flat(v) for k, v in ours.items() if not skip(k)}
        b = {k: flat(v) for k, v in theirs.items() if not skip(k)}
        differ = [(k, a.get(k), b.get(k)) for k in a.keys() | b.keys() if a.get(k) != b.get(k)]
        by_csv = "no dictionary"
        dictionary = xml.with_name(name + "__dictionary.csv")
        if dictionary.exists() and data.exists():
            other = epifiles.open(data, dictionary=dictionary)
            tidy = lambda rows: [{k: flat(v) if isinstance(v, str) else v for k, v in r.items()} for r in rows]  # noqa: E731
            same = [(x.name, tidy(x.records()) == tidy([{**r, **{f.name: "[document]" for f in x.fields if f.type == "file" and r[f.name]}} for r in y.records()])) for x, y in zip(other.forms, project.forms)]
            by_csv = "same records from the CSV reader" if all(s for _, s in same) and len(other.forms) == len(project.forms) else f"CSV reader differs in {[n for n, s in same if not s]}"
        print(f"{name}: {len(rows)} CSV rows, {len(b)} answers, {len(differ)} differ; {by_csv}", *said[:3], *differ[:3], sep="\n    ")
        bad += len(differ)
    return bad


if __name__ == "__main__":
    main(sys.argv[1])
