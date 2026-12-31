"""epifiles PROJECT lists what's in an Epi Info, EpiData, REDCap, ODK or KoboToolbox file. Adding a folder writes its records there as CSV files."""
import argparse
import getpass
import sys

from . import PasswordError, __version__
from . import open as open_file


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="epifiles", description="Reads Epi Info, EpiData, REDCap, ODK and KoboToolbox files. It never changes them.")
    p.add_argument("project", help="a .prj, .mdb, .accdb, .db, .edp7, .rec, .epx, .epz, or REDCap .xml or .csv file, or records from ODK or KoboToolbox")
    p.add_argument("folder", nargs="?", help="where to write a CSV file for each form")
    p.add_argument("--deleted", action="store_true", help="include records marked as deleted")
    p.add_argument("--labels", action="store_true", help="write what coded answers mean instead of the codes")
    p.add_argument("--encoding", help="for old files whose accents come out wrong, such as cp850 for DOS")
    p.add_argument("--years-from", type=int, metavar="YEAR", help="what two-digit years mean in old files: 1930 means they run from 1930 to 2029")
    p.add_argument("--dictionary", metavar="FILE", help="the project's data dictionary, for a CSV file from REDCap, or the form (.xlsx or .xml), for records from ODK or KoboToolbox")
    p.add_argument("--version", action="version", version=__version__)
    a = p.parse_args(argv)
    try:
        try:
            project = open_file(a.project, None, a.encoding, a.years_from, a.dictionary)
        except PasswordError:
            project = open_file(a.project, getpass.getpass("Password: "), a.encoding, a.years_from, a.dictionary)
        for form in project.forms:
            print(f"{form.name}: {len(form.pages)} pages, {sum(f.has_answer for f in form.fields)} questions, {len(form.records(a.deleted))} records")
            for problem in form.problems:
                print(f"  Note: {problem}")
        if a.folder:
            for name, n in project.export(a.folder, a.deleted, a.labels).items():
                print(f"Wrote {name}.csv, {n} rows")
    except (OSError, ValueError) as e:
        print(e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
