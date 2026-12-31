"""Reads the files epidemiologists keep surveys and case records in. Open anything with epifiles.open(path)."""
from __future__ import annotations

from pathlib import Path

from . import cspro, datapackage, dbase, epidata, epiinfo3, epiinfo7, native, odk, rdata, rec, redcap, stats, tables
from .access import AccessFile
from .model import Choice, Field, FileError, Form, PasswordError, Project

__version__ = "0.1.0"
__all__ = ["AccessFile", "Choice", "Field", "FileError", "Form", "PasswordError", "Project", "open"]


def open(path, password: str | None = None, encoding: str | None = None, years_from: int | None = None, dictionary=None) -> Project:
    """Opens a file in any supported format.

    encoding is for old files whose accents come out wrong. years_from is for old files whose dates have two-digit
    years: 1930 means they run from 1930 to 2029. dictionary is a second file that says what the first one means:
    REDCap's data dictionary for a CSV file from REDCap, the form (.xlsx or .xml) for records from ODK or
    KoboToolbox, or the dictionary (.dcf) for a text file from CSPro, if it isn't next to it under the same name.
    """
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"There's no file at {path}.")
    kind = path.suffix.lower()
    if kind == ".dcf" or kind == ".dat" or dictionary is not None and cspro.is_dictionary(dictionary):
        return cspro.read(path, dictionary, encoding)
    if cspro.is_database(path):
        return cspro.read_database(path)
    if dictionary is not None and kind in (".csv", ".zip", ".xlsx", ".xml"):
        if kind == ".csv" and Path(dictionary).suffix.lower() == ".csv":
            return redcap.read_csv(path, dictionary, encoding)
        return odk.read(path, dictionary, encoding)
    if kind == ".zip":
        raise FileError(f"{path.name} doesn't say what its columns mean. Give the form as well if it came from ODK or KoboToolbox.")
    if kind == ".json":
        return native.read(path)
    if kind == ".csv":
        return tables.read_csv(path, encoding)
    if kind == ".xlsx":
        return tables.read_xlsx(path)
    if kind == ".dbf":
        return dbase.read(path, encoding)
    if kind in stats._READERS:
        return stats.read(path, encoding)
    if kind in (".rds", ".rdata", ".rda"):
        return rdata.read(path)
    if kind == ".xml":
        return redcap.read(path)
    if kind == ".rec":
        return rec.read(path, encoding, years_from)
    if kind in (".epx", ".epz"):
        return epidata.read(path)
    if kind == ".edp7":
        return datapackage.read(path, password)
    if kind == ".mdb":
        db = epiinfo7.open_database(path, password)
        return epiinfo3.Project(path, db) if epiinfo3.is_project(db) else epiinfo7.Project(path, db=db)
    if kind in (".prj", ".accdb", ".db", ".sqlite"):
        return epiinfo7.Project(path, password)
    raise FileError(f"{path.name} isn't a kind of file this library knows. It reads .json, .csv, .xlsx, .dbf, .dta, .sav, .por, .sas7bdat, .xpt, .rds, .rdata, .prj, .mdb, .accdb, .db, .edp7, .rec, .epx, .epz, .csdb, .dat and .dcf files, REDCap's .xml, REDCap's .csv with its data dictionary, and .zip, .xlsx, .csv and .xml files from ODK or KoboToolbox with their form.")
