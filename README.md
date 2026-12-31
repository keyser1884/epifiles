# epifiles

Reads the files epidemiologists keep surveys and case records in, whichever program made them. Every format opens the same way and gives you the questions as well as the answers. It never changes the files.

It has no connection with CDC, the EpiData Association or the makers of the other programs.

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
```

- Records marked as deleted are left out unless you ask for them with `deleted=True`.
- After `records()`, `form.problems` lists anything odd, such as an answer that doesn't fit its type. Check it.
- Codes that stand for no answer, such as 9 for unknown, are left in the records. `choices` says which they are, if the file does.
- Old files often have two-digit years. They are left as text unless you say what they mean: `epifiles.open("old.rec", years_from=1930)` puts them between 1930 and 2029.
- A CSV file from REDCap needs the project's data dictionary to make sense of it: `epifiles.open("data.csv", dictionary="dictionary.csv")`. The XML file is the better choice if you can get it, because it also lists the project's codes for missing answers.
- In REDCap projects each instrument is a form. Its records say which event and repeat they are.
- Records from ODK or KoboToolbox need the form they were collected on, as `.xlsx` or `.xml`: `epifiles.open("visits.zip", dictionary="visits.xlsx")`. A group that repeats is a form of its own, and `_parent` is the `_record` it belongs to.
- Export from KoboToolbox with XML values and headers, not labels, and include the names of the groups. If two questions share a name, KoboToolbox exports only one of them.
- Epi Info 7 stores a checkbox that was never touched as unticked, so the two can't be told apart.

`epifiles.AccessFile` reads any Access database, not just Epi Info's. It leaves out calculated columns, attachments and lists of multiple values, which Epi Info doesn't use, and `unsupported(table)` names any it left out.

## What it reads

| Program | Files | |
|---|---|---|
| Epi Info 7 | `.prj` with `.mdb`, `.accdb` or `.db` | Yes, but not projects on a database server |
| | Files from the mobile apps | Not yet |
| | `.edp7` data packages | Yes, with the password, unless the sender changed Epi Info's encryption settings. They have each question's name and type, but not its wording |
| Epi Info 3 and 2000 | `.mdb` | Yes, but not grids |
| Epi Info 6 and earlier | `.rec`, with its `.chk` | Yes, but not encrypted answers |
| EpiData 3 and earlier | `.rec`, with its `.chk` | The same |
| EpiData Manager and EntryClient | `.epx`, `.epz` | Yes, but not encrypted projects |
| REDCap | The project's `.xml` file, saved with its records | Yes. Uploaded files are named but not extracted |
| | `.csv` export of the raw data, with the data dictionary | Yes |
| ODK Central | `.zip` export or its `.csv` files, with the form | Yes. Encrypted submissions are counted but not read |
| | Submissions in `.xml`, or a `.zip` of them, with the form | The same |
| KoboToolbox | `.xlsx` or `.csv` export, with the form | Yes, but not matrix questions, whose columns are read as text |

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

None of the samples hold records from real use. If you have a file that it reads wrongly, please say so, but don't send anyone patient data.

AI tools were used in writing and testing this.

## Licence

Apache 2.0. The notes on the Access format published by the [mdbtools](https://github.com/mdbtools/mdbtools) project were the guide to it.
