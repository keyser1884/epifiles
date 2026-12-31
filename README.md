# epifiles

Reads Epi Info 7 projects in Python, without Epi Info, Access or Windows. It gives you the forms, the records and the check code. It never changes the files.

CDC [stopped supporting](https://www.cdc.gov/epiinfo/index.html) Epi Info in September 2025. This is for getting data out of it, and it has no connection with CDC.

## Use

```python
import epifiles

project = epifiles.Project("EColi.prj")    # or the .mdb or .db file itself
form = project["FoodHistory"]

form.records()            # a list of dictionaries, one per record
form.to_frame()           # the same as a pandas table
form.to_csv("food.csv")   # the same as a file for Excel

form.fields               # name, question, type, limits, position and so on
form.choices("Sex")       # what a drop-down list offers
form.grid("Medications")  # the rows of a grid
form.check_code
```

Or, without writing any Python:

```
epifiles EColi.prj             lists the forms
epifiles EColi.prj my_folder   writes a CSV file for each one
```

- Records marked as deleted are left out unless you ask for them with `deleted=True`.
- In a related form, `FKEY` is the `GlobalRecordId` of the record it belongs to.
- After `records()`, `form.problems` lists anything odd, such as answers with no record. Check it.
- A checkbox that was never touched is stored as unticked, so the two can't be told apart.

`epifiles.AccessFile` reads any Access database, not just Epi Info's. It leaves out calculated columns, attachments and lists of multiple values, which Epi Info doesn't use, and `unsupported(table)` names any it left out.

## What it reads

| | |
|---|---|
| Projects in Access (`.mdb`, `.accdb`), Access 2000 and later | Yes |
| Projects in SQLite (`.db`) | Yes |
| Access files with a password | Yes, if you have the password |
| Access 97 and earlier, and files encrypted by Access 2007 or later | No |
| Projects on SQL Server, MySQL or PostgreSQL | No |
| Encrypted data packages (`.edp7`) and files from the mobile apps | Not yet |
| Epi Info 6 and earlier (`.rec`) | Not yet |
| Dashboards and maps (`.cvs7`, `.map7`) | No |

## Testing

Microsoft's Access driver is the reference. This library reads all 2.4 million values in the 30 Access databases in Epi Info's source code the same way. It also agrees on CDC's viral haemorrhagic fever and contact tracing projects, a large project from a dementia study, and databases made to be awkward, with rows that have moved, text in several alphabets, dates before 1900 and columns added and removed.

On about 80 general Access databases from the [Jackcess](https://github.com/jahlborn/jackcess) and mdbtools projects, the only differences are in dates. The driver shifts dates before October 1582 and rounds half a second down. In both cases this library matches what Access itself shows. `tools/compare_with_access.py` repeats the comparison on any folder.

None of these hold records from real use. If you have an old project that it reads wrongly, please say so, but don't send anyone patient data.

AI tools were used in writing and testing this.

## Licence

Apache 2.0. The notes on the Access format published by the [mdbtools](https://github.com/mdbtools/mdbtools) project were the guide to it.
