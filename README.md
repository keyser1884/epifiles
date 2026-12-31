# epifiles

Reads the files epidemiologists keep surveys and case records in, whichever program made them, and saves them in the format another program needs. Every format opens the same way and gives you the questions as well as the answers. It never changes the file it reads.

It has no connection with CDC, the EpiData Association, WHO or the makers of the other programs.

It needs Python 3.10 or later and nothing else, except for two groups of formats:

- `pip install epifiles[stats]` for Stata, SPSS and SAS
- `pip install epifiles[r]` for R

## Use

```python
import epifiles

project = epifiles.open("EColi.prj")
form = project["FoodHistory"]       # or project.forms[0]

form.records()                      # a list of dictionaries, one per record
form.to_frame(labels=True)          # a pandas table, with codes replaced by what they mean
form.to_csv("food.csv")             # a file for Excel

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

No format holds everything that another one does. `save` returns a list of notes saying what was lost or changed, such as a question whose name was too long. Read them before relying on the copy. Saving replaces a file of the same name.

You can also save records that didn't come from a file:

```python
from epifiles import Choice, Field, Form, Project

sex = Field("sex", "Sex of the patient", "option", details={"choices": [Choice("f", "Female"), Choice("m", "Male")]})
form = Form("cases", [Field("age", "Age in years", "number"), sex], records=[{"age": 34, "sex": "f"}])
Project("cases", [form]).save("cases.sav")
```

### JSON

The library's own format is the only one that keeps everything: every question, limit, list of answers, related form and picture. It's plain JSON, meant to be easy for other programs to use:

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

Dates, times and pictures are written as `{"date": "2024-02-29"}` where the type of the question doesn't already say what they are. A file with only `name`, `fields` and `records` can be opened too.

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
- Epi Info 7 stores a checkbox that was never touched as unticked, so the two can't be told apart.

`epifiles.AccessFile` reads any Access database, not just Epi Info's. It leaves out calculated columns, attachments and lists of multiple values, which Epi Info doesn't use, and `unsupported(table)` names any it left out.

## What it reads and saves

| Program | Files | Reads | Saves |
|---|---|---|---|
| Epi Info 7 | `.prj` with `.mdb`, `.accdb` or `.db` | Yes, but not projects on a database server | As a `.prj` with a `.db` |
| | Files from the mobile apps | Not yet | No |
| | `.edp7` data packages | Yes, with the password, unless the sender changed Epi Info's encryption settings. They have each question's name and type, but not its wording | Yes, with a password |
| Epi Info 3 and 2000 | `.mdb` | Yes, but not grids | No |
| Epi Info 6 and earlier | `.rec`, with its `.chk` | Yes, but not encrypted answers | `.rec` and `.chk`, one form at a time |
| EpiData 3 and earlier | `.rec`, with its `.chk` | The same | The same |
| EpiData Manager and EntryClient | `.epx`, `.epz` | Yes, but not encrypted projects | Yes |
| REDCap | The project's `.xml` file, saved with its records | Yes. Uploaded files are named but not extracted | No |
| | `.csv` export of the raw data, with the data dictionary | Yes | Yes, as `redcap` |
| ODK Central | `.zip` export or its `.csv` files, with the form | Yes. Encrypted submissions are counted but not read | No |
| | Submissions in `.xml`, or a `.zip` of them, with the form | The same | A `.zip`, with the form as `.xlsx` |
| KoboToolbox | `.xlsx` or `.csv` export, with the form | Yes, but not matrix questions, whose columns are read as text | As for ODK |
| CSPro | `.csdb`, or `.dat` with its `.dcf` | Yes | Yes |
| Go.Data | `.json` exports | Yes, but not encrypted ones | Yes, as `godata` |
| DHIS2 | `.json` and `.csv` exports of tracker, events and data values, and data values in `.xml` | Yes | Yes, as `dhis2` |
| Stata | `.dta` | Yes | Yes |
| SPSS | `.sav`, `.zsav`, `.por` | Yes | `.sav`, `.zsav` |
| SAS | `.xpt`, `.sas7bdat` | Yes | `.xpt` |
| R | `.rds`, `.rdata` | Data frames only | `.rds` |
| Excel | `.xlsx` | Yes | Yes |
| Others | `.csv`, `.dbf`, `.json` | Yes | Yes |

Access files from Access 97 onwards are read. Those with a password open if you have the password, but those encrypted by Access 2007 or later don't.

## Testing

For Access, Microsoft's own driver is the reference. This library reads all 2.4 million values in the 30 Access databases in Epi Info's source code the same way. It also agrees on CDC's viral haemorrhagic fever and contact tracing projects, a large project from a dementia study, and databases made to be awkward, with rows that have moved, text in several alphabets, dates before 1900 and columns added and removed.

On about 80 general Access databases from the [Jackcess](https://github.com/jahlborn/jackcess) and mdbtools projects, the only differences are in dates. The driver shifts dates before October 1582 and rounds half a second down. In both cases this library matches what Access itself shows. `tools/compare_with_access.py` repeats the comparison on any folder.

The data package reader follows CDC's source code. It was tested on packages of invented records, encrypted with the same .NET classes that Epi Info uses, not on real ones. The one sample CDC publishes doesn't open with any password we could find.

Microsoft's current driver can't open Access 97 files, so those are compared with the older Jet engine that comes with Windows. All 58,000 values in 14 files are the same.

The Epi Info 3 reader follows CDC's own code for upgrading projects to Epi Info 7. It opens the eight projects that the World Health Organization publishes for its hand hygiene surveys, but these hold only a few test records. The rest was tested on an invented project.

The `.rec` reader is checked against R's `foreign` package, which gives the same answers apart from text such as `0x1A` that R takes for a number. All 71 `.rec` files that came with Epi Info 6 open without a problem, and the four datasets that Epi Info 7 still includes unchanged match it exactly. The reader also gives the same 189 records as a Stata copy of a published low birth weight study.

EpiData's own sample project reads correctly, but it is in the first version of the format. Later versions were written from EpiData's source code and tested on files made to match it, not on real ones.

The REDCap reader is checked on the test projects published with [REDCapR](https://github.com/OuhscBbmc/REDCapR), which have both the XML file and REDCap's own CSV export. The answers in the two agree, except in a few projects that were changed between one export and the other. Another 28 projects, mostly REDCap's own test material, open without a problem.

For ODK and KoboToolbox, invented records for about 40 published forms were exported with each program's own code, in four styles. All 26,000 answers in ODK Central's exports read the same as the original submissions. So do the 7,500 in KoboToolbox's, apart from two forms with old features that it handles differently and a few that it doesn't accept. Its typed Excel exports round times to the second and drop the time zone, so export values as text if that matters. The forms themselves were compared with [pyxform](https://github.com/XLSForm/pyxform), which ODK uses.

CSPro's files are checked on the examples that come with it, including its census of Popstan, whose data file is written back byte for byte. DHIS2's are checked on the files its developers test it with. For Go.Data, seven of WHO's published questionnaires were filled in with invented answers, because there are no published records.

Saving is tested by writing every sample in every format, reading it back and comparing the answers. Where another program could check the result, it did:

- `.epx` files fit the schema that the EpiData Association publishes.
- ODK forms are accepted by pyxform.
- `.edp7` packages are opened by the .NET classes that Epi Info uses.
- Stata, SPSS, SAS, R, Excel and dBase files are read the same way by other libraries.

What hasn't been done is to open the results in Epi Info, EpiData, REDCap, CSPro, Go.Data or DHIS2 themselves, so check the first one you make. Epi Info 7 is the likeliest to object. A `.prj` file has an encrypted line, written here with the key in CDC's published source, and some of their released versions use another. If yours won't open the project, create an empty one of the same name in Epi Info, choosing SQLite, and save over it. The line that Epi Info wrote is then kept.

None of the samples hold records from real use. If you have a file that it reads wrongly, please say so, but don't send anyone patient data.

AI tools were used in writing and testing this.

## Licence

Apache 2.0. The notes on the Access format published by the [mdbtools](https://github.com/mdbtools/mdbtools) project were the guide to it.
