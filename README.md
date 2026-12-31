# epifiles

Reads the files epidemiologists keep surveys and case records in, whichever program made them, and saves them in the format another program needs. Every format opens the same way and gives you the answers, and the questions too if the file has them. It never changes the file it reads.

It has no connection with CDC, the EpiData Association, WHO or the makers of the other programs.

It needs Python 3.10 or later. `pip install epifiles` is enough for most formats. A few things need more:

- `pip install epifiles[stats]` for Stata, SPSS and SAS
- `pip install epifiles[r]` to read R files. Saving them needs nothing extra
- `pip install epifiles[pandas]` for `to_frame`

## Use

```python
import epifiles

project = epifiles.open("EColi.prj")
form = project["FoodHistory"]       # or project.forms[0]

form.records()                      # a list of dictionaries, one per record
form.to_frame(labels=True)          # a pandas table, with codes replaced by what they mean
form.to_csv("food.csv")             # the answers, without the wording of the questions

form.fields                         # name, question, type, limits, position and so on
form.choices("Sex")                 # the answers allowed and what they mean
form.check_code
```

Or, without writing any Python:

```
epifiles EColi.prj             lists the forms
epifiles EColi.prj my_folder   writes a CSV file for each one
epifiles EColi.prj --save EColi.json
```

## Saving

```python
notes = project.save("EColi.json")                     # the format comes from the ending
project.save("food.sav", form="FoodHistory")           # some formats only hold one form
project.save("food.csv", "redcap", form="FoodHistory") # some endings need the format's name
project.save("EColi.edp7", password="...")
```

No format holds everything that another one does. `save` returns a list of notes saying what was lost or changed, such as a question whose name was too long. Read them before relying on the copy.

Saving replaces a file of the same name, along with the ones that go with it: the `.db` beside a `.prj`, the `.chk` beside a `.rec`, the `.dcf` beside a `.dat` and the `.dbt` beside a `.dbf`. It refuses to replace the file the project was read from, unless that's JSON. It also refuses if a companion file is there but the main one isn't. If saving fails, the old file is still there.

`deleted=True` includes records marked as deleted, and `labels=True` writes what codes mean instead of the codes in a CSV file. For DHIS2, `org_unit` is the ID of the place the records belong to and `date` is the question with the date of each.

On the command line, passwords are asked for, or taken from the environment variable `EPIFILES_PASSWORD`.

Epi Info 7.2.7.0 opens and edits the projects this makes. Nothing has been opened in EpiData, REDCap, CSPro, Go.Data or DHIS2 themselves, so check the first one you make. [TESTING.md](TESTING.md) says what has been checked. Other versions of Epi Info 7 may refuse a project. A `.prj` file has an encrypted line, written here with the key in CDC's published source, and some of their released versions use another. If yours won't open the project, create an empty one of the same name in Epi Info, choosing SQLite, and save over it. The line that Epi Info wrote is then kept.

Data packages (`.edp7`) are different. They only work with copies of Epi Info built from CDC's published source. The version CDC released encrypts them with values it hasn't published, so it can't open the ones made here, and this library can't open the ones it makes. Send the project instead.

You can also save records that didn't come from a file:

```python
from epifiles import Choice, Field, Form, Project

sex = Field("sex", "Sex of the patient", "option", details={"choices": [Choice("f", "Female"), Choice("m", "Male")]})
form = Form("cases", [Field("age", "Age in years", "number"), sex], records=[{"age": 34, "sex": "f"}])
Project("cases", [form]).save("cases.sav")
```

### JSON

The library's own format is the only one that keeps everything the library reads: every question, limit, list of answers, related form, check code, picture in an answer, and link between records. Records marked as deleted are only kept with `deleted=True`. It's plain JSON, meant to be easy for other programs to use:

```json
{
  "epifiles": 1,
  "forms": [
    {
      "name": "cases",
      "fields": [{"name": "age", "prompt": "Age in years", "type": "number"}],
      "records": [{"_record": 1, "age": 34}]
    }
  ]
}
```

Dates, times and pictures are written as `{"date": "2024-02-29"}` where the type of the question doesn't already say what they are. Dates have to be written as `2024-02-29`, times as `14:30` or `14:30:00`, and the two together as `2024-02-29T14:30:00`, with a time zone if there is one. Anything else is kept as text. A file with only `name`, `fields` and `records` can be opened too.

## Notes on particular formats

- Records marked as deleted are left out unless you ask for them with `deleted=True`.
- After `records()`, `form.problems` lists anything odd, such as an answer that doesn't fit its type. Check it.
- Codes that stand for no answer, such as 9 for unknown, are left in the records. `choices` says which they are, if the file does.
- Old files often have two-digit years. They are left as text unless you say what they mean: `epifiles.open("old.rec", years_from=1930)` puts them between 1930 and 2029.
- A CSV file from REDCap needs the project's data dictionary to make sense of it: `epifiles.open("data.csv", dictionary="dictionary.csv")`. The XML file is the better choice if you can get it, because it also lists the project's codes for missing answers.
- In REDCap projects each instrument is a form. Its records say which event and repeat they are.
- Records from ODK or KoboToolbox need the form they were collected on, as `.xlsx` or `.xml`: `epifiles.open("visits.zip", dictionary="visits.xlsx")`. A group that repeats is a form of its own, and `_parent` is the `_record` it belongs to.
- Export from KoboToolbox with XML values and headers, not labels, and include the names of the groups. If two questions share a name, KoboToolbox exports only one of them.
- CSPro's text files need their dictionary: `epifiles.open("census.dat", dictionary="census.dcf")`. Its `.csdb` files have it inside.
- Go.Data's cases, contacts and so on can be opened with the outbreak they belong to, which says what the questionnaire's questions are: `epifiles.open("cases.json", dictionary="outbreak.json")`. DHIS2's exports can be opened with the metadata, for the same reason. Without them you get the answers and the codes, but not the wording.
- Damaged files raise `epifiles.FileError`. The exception is Stata, SPSS and SAS, which are read with [pyreadstat](https://github.com/Roche/pyreadstat): a few damaged `.sav` files crash it, and Python with it. Don't open those from people you don't trust in a program that has to stay running.
- A CSV file is written as the answers are. Excel treats one that starts with `=` as a formula, so save as `.xlsx` if you don't know where the answers came from.
- Epi Info 7 stores a checkbox that was never touched as unticked, so the two can't be told apart.

`epifiles.AccessFile` reads any Access database, not just Epi Info's. It leaves out calculated columns, attachments and lists of multiple values, which Epi Info doesn't use, and `unsupported(table)` names any it left out.

## What it reads and saves

| Program | Files | Reads | Saves |
|---|---|---|---|
| Epi Info 7 | `.prj` with `.mdb`, `.accdb` or `.db`, or any of those alone | Yes, but not projects on a database server | As a `.prj` with a `.db` |
| | Files from the mobile apps | Not yet | No |
| | `.edp7` data packages | Only those made by a copy of Epi Info built from the published source, with the password. Not those from CDC's release (see above). They have each question's name and type, but not its wording | Yes, with a password |
| Epi Info 3 and 2000 | `.mdb` | Yes, but not grids | No |
| Epi Info 6 and earlier | `.rec`, with its `.chk` | Yes, but not encrypted answers | `.rec` and `.chk`, one form at a time |
| EpiData 3 and earlier | `.rec`, with its `.chk` | Yes, but not encrypted answers | `.rec` and `.chk`, one form at a time |
| EpiData Manager and EntryClient | `.epx`, `.epz` | Yes, but not encrypted projects | Yes |
| REDCap | The project's `.xml` file, saved with its records | Yes. Uploaded files are named but not extracted | No |
| | `.csv` export of the raw data, with the data dictionary | Yes | Yes, as `redcap` |
| ODK Central | `.zip` export or its `.csv` files, with the form | Yes. Encrypted submissions are counted but not read | No |
| | Submissions in `.xml`, or a `.zip` of them, with the form | Yes, but not encrypted ones | A `.zip`, with the form as `.xlsx` |
| KoboToolbox | `.xlsx` or `.csv` export, with the form | Yes, but not matrix questions, whose columns are read as text | As ODK's `.zip` |
| CSPro | `.csdb`, or `.dat` with its `.dcf` | Yes | Yes |
| Go.Data | `.json` exports | Yes, but not encrypted ones | Yes, as `godata` |
| DHIS2 | `.json` and `.csv` exports of tracker, events and data values, and data values in `.xml` | Yes | Yes, as `dhis2` |
| Stata | `.dta` | Yes | Yes |
| SPSS | `.sav`, `.zsav`, `.por` | Yes | `.sav`, `.zsav` |
| SAS | `.xpt`, `.sas7bdat` | Yes | `.xpt` |
| R | `.rds`, `.rdata`, `.rda` | Data frames only, not lists of them | `.rds` |
| Excel | `.xlsx` | Yes | Yes |
| Others | `.csv`, `.dbf`, `.json` | Yes | Yes |

Access files from Access 97 onwards are read. Those with a password open if you have the password, but those encrypted by Access 2007 or later don't.

## Testing

Each format is checked against the program that made it, or another that reads it, wherever one was available. [TESTING.md](TESTING.md) says how, and which formats have only been tried on invented files. None of the samples hold records from real use. If you have a file that it reads wrongly, please say so, but don't send anyone patient data.

AI tools were used in writing and testing this.

## Licence

Apache 2.0. The tables in new Epi Info 7 projects, the key they are written with and some of the test data come from CDC's [Epi Info Community Edition](https://github.com/Epi-Info/Epi-Info-Community-Edition), under the same licence. The notes on the Access format published by the [mdbtools](https://github.com/mdbtools/mdbtools) project were the guide to it.
