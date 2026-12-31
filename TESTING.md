# How epifiles has been tested

For Access, Microsoft's own driver is the reference. This library reads all 2.4 million values in the 30 Access databases in Epi Info's source code the same way. It also agrees on CDC's viral haemorrhagic fever and contact tracing projects, the questionnaires of the [CADAS](https://github.com/chrissoria/CADAS) dementia study, which are public and have no answers in them, and databases made to be awkward, with rows that have moved, text in several alphabets, dates before 1900 and columns added and removed.

On about 80 general Access databases from the [Jackcess](https://github.com/jahlborn/jackcess) and mdbtools projects, the only differences are in dates. The driver shifts dates before October 1582 and rounds half a second down. In both cases this library matches what Access itself shows. `tools/compare_with_access.py` repeats the comparison on any folder.

Data packages are checked against Epi Info 7.2.7.0. Four projects, with about 79,000 answers, were packaged by its code and opened by this library, and packaged by this library and imported by its code. Every answer was the same both ways. Epi Info encrypts packages with the password and two fixed values. Those in the version CDC released differ from those in its published source, and were read from the program. The one sample CDC publishes doesn't open with any password we tried.

Microsoft's current driver can't open Access 97 files, so those are compared with the older Jet engine that comes with Windows. All 58,000 values in 14 files are the same.

The Epi Info 3 reader follows CDC's own code for upgrading projects to Epi Info 7. It opens the eight projects that the World Health Organization publishes for its hand hygiene surveys, but these hold only a few test records. The rest was tested on an invented project.

The `.rec` reader is checked against R's `foreign` package, which gives the same answers apart from text such as `0x1A` that R takes for a number. All 71 `.rec` files that came with Epi Info 6 open without a problem, and the four datasets that Epi Info 7 still includes unchanged match it exactly. The reader also gives the same 189 records as a Stata copy of a published low birth weight study.

EpiData's own sample project reads correctly, but it is in the first version of the format. The layout of later versions was worked out by reading EpiData's published source code, and none of that code was copied. They were tested on files made to match it, not on real ones.

The REDCap reader is checked on the test projects published with [REDCapR](https://github.com/OuhscBbmc/REDCapR), which have both the XML file and REDCap's own CSV export. The answers in the two agree, except in a few projects that were changed between one export and the other. Another 28 projects, mostly REDCap's own test material, open without a problem.

For ODK and KoboToolbox, invented records for about 40 published forms were exported with each program's own code, in four styles. All 26,000 answers in ODK Central's exports read the same as the original submissions. So do the 7,500 in KoboToolbox's, apart from two forms with old features that it handles differently and a few that it doesn't accept. Its typed Excel exports round times to the second and drop the time zone, so export values as text if that matters. The forms themselves were compared with [pyxform](https://github.com/XLSForm/pyxform), which ODK uses.

CSPro's files are checked on the examples that come with it, including its census of Popstan, whose data file is written back byte for byte. DHIS2's are checked on the files its developers test it with. For Go.Data, seven of WHO's published questionnaires were filled in with invented answers, because there are no published records.

Saving is tested by writing every sample in every format, reading it back and comparing the answers. Where another program could check the result, it did:

- `.epx` files fit the schema that the EpiData Association publishes.
- ODK forms are accepted by pyxform.
- `.edp7` packages are imported by Epi Info, as above.
- Stata, SPSS, SAS, R, Excel and dBase files are read the same way by other libraries.

dBase 7's whole numbers are read as its documentation says, and were tested only on a file made to match it.

About 60,000 damaged files, made by changing good ones of nearly every kind at random, either opened or raised this library's own error. The exception was two `.sav` files that crashed pyreadstat.

Projects were also opened in Epi Info 7.2.7.0. Its own code read copies of the 16 sample projects that come with it, and all of the roughly 187,000 answers it gave were the same as in the originals. That leaves out grids and the 15 records in related forms. A project of invented records, with a grid, a photograph, lists of answers and a related form, was looked at on screen. Epi Info also changed a record in it, and added one to an empty copy. In copies of CDC's E. coli project, its check code worked out ages as it does in the original, and Classic Analysis gave the same risk ratio and confidence interval. The dashboard and maps weren't tried.

The tests pass on Python 3.10 to 3.14 on Windows, and on some of those on Mac and Linux. Those for Stata, SPSS, SAS, R and pandas have been run on 3.10, 3.12 and 3.13.

What hasn't been done is to open the results in EpiData, REDCap, CSPro, Go.Data or DHIS2 themselves.

The samples kept with the source are invented, or are teaching data that CDC already publishes. Some of those come from real studies, without names. If you have a file that it reads wrongly, please say so, but don't send anyone patient data.
