"""Reads the files epidemiologists keep surveys and case records in. Open anything with epifiles.open(path)."""
from __future__ import annotations

import codecs
from pathlib import Path

from . import cspro, datapackage, dbase, dhis2, epidata, epiinfo3, epiinfo7, godata, native, nested, odk, rdata, rec, redcap, stats, tables
from .access import AccessFile
from .model import Background, Choice, Field, FileError, Form, PasswordError, Project

__version__ = "0.1.0"
__all__ = ["AccessFile", "Background", "Choice", "Field", "FileError", "Form", "PasswordError", "Project"]  # not open, which would hide Python's own


def open(path, password: str | None = None, encoding: str | None = None, years_from: int | None = None, dictionary=None) -> Project:
    """Opens a file in any supported format.

    encoding is for old files whose accents come out wrong. years_from is for old files whose dates have two-digit
    years: 1930 means they run from 1930 to 2029. dictionary is a second file that says what the first one means:
    REDCap's data dictionary for a CSV file from REDCap, the form (.xlsx or .xml) for records from ODK or
    KoboToolbox, the dictionary (.dcf) for a text file from CSPro, if it
    isn't next to it under the same name, or the metadata (.json) for data from DHIS2. For Go.Data it's the outbreak, its
    reference data or a language, or a list of those files.
    """
    path = Path(path)
    if path.is_dir():
        raise FileError(f"{path} is a folder. Give one of the files in it.")
    if encoding is not None:
        try:
            codecs.lookup(encoding)
        except LookupError:
            raise FileError(f"There's no encoding called {encoding}. Common ones are utf-8, cp1252 and cp850.") from None
    if not path.is_file():
        raise FileNotFoundError(f"There's no file at {path}.")
    try:
        return _open(path, password, encoding, years_from, dictionary)
    except (FileError, OSError):
        raise
    except Exception as e:  # damaged files can go wrong anywhere
        raise FileError(f"{path.name} couldn't be opened. It's damaged, or it holds something this library doesn't know.") from e


def _open(path: Path, password, encoding, years_from, dictionary) -> Project:
    if isinstance(dictionary, (list, tuple)) and path.suffix.lower() != ".json":
        if len(dictionary) > 1:
            raise FileError(f"{path.name} can only have one dictionary. Only Go.Data's files can have more.")
        dictionary = dictionary[0] if dictionary else None
    kind = path.suffix.lower()
    if kind == ".dcf" or kind == ".dat" or isinstance(dictionary, (str, Path)) and cspro.is_dictionary(dictionary):
        return cspro.read(path, dictionary, encoding)
    if cspro.is_database(path):
        return cspro.read_database(path)
    if kind == ".json":
        return _json(path, dictionary)
    if kind == ".csv" and dhis2.csv_kind(_first_line(path)):
        return dhis2.read_csv(path, dictionary, encoding)
    if kind == ".xml" and b"dataValueSet" in path.read_bytes()[:4096]:
        return dhis2.read_values_xml(path, dictionary)
    if dictionary is not None and kind in (".csv", ".zip", ".xlsx", ".xml"):
        if kind == ".csv" and Path(dictionary).suffix.lower() == ".csv":
            return redcap.read_csv(path, dictionary, encoding)
        return odk.read(path, dictionary, encoding)
    if kind == ".zip":
        raise FileError(f"{path.name} doesn't say what its columns mean. Give the form as well if it came from ODK or KoboToolbox.")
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
    raise FileError(f"{path.name} isn't a kind of file this library knows. It reads .json, .csv, .xlsx, .dbf, .dta, .sav, .por, .sas7bdat, .xpt, .rds, .rdata, .prj, .mdb, .accdb, .db, .edp7, .rec, .epx, .epz, .csdb, .dat and .dcf files, DHIS2's .json, .csv and .xml, Go.Data's .json, REDCap's .xml, REDCap's .csv with its data dictionary, and .zip, .xlsx, .csv and .xml files from ODK or KoboToolbox with their form.")


def _json(path: Path, dictionary) -> Project:
    data = nested.load(path)
    if isinstance(data, dict) and "epifiles" in data:
        return native.from_dict(data, path)
    if dhis2.is_dhis2(data):
        return dhis2.read(path, data, dictionary)
    if dhis2.is_metadata(data):
        return dhis2.read(path, {"events": []}, path)  # the questions, without any answers
    if godata.is_outbreak(data):
        return godata.read(path, [], path)
    if godata.is_godata(data) or data == [] and dictionary is not None:
        return godata.read(path, data, dictionary)
    if dictionary is not None:
        raise FileError(f"{path.name} isn't from DHIS2 or Go.Data, so the dictionary can't be used with it.")
    project = Project(path)
    project.format, project.forms = "JSON", nested.read_other(path, data)
    return project


def _first_line(path: Path) -> list[str]:
    with path.open("rb") as f:
        line = f.readline(65536)
    return [h.strip(' "') for h in line.decode("utf-8-sig", "replace").strip().replace(";", ",").split(",")]
