"""epifiles FILE lists what's in a file. Adding a folder writes its records there as CSV files, and --save writes the whole project in another format."""
import argparse
import getpass
import sys

from . import PasswordError, __version__
from . import open as open_file
from .saving import FORMATS


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="epifiles", description="Reads the files that epidemiologists keep surveys and case records in, and converts them. It never changes the file it reads.")
    p.add_argument("project", help="the file to read")
    p.add_argument("folder", nargs="?", help="where to write a CSV file for each form")
    p.add_argument("--save", metavar="FILE", help="write the project to this file, in the format its ending says: " + ", ".join(e for _, endings in FORMATS.values() for e in endings))
    p.add_argument("--format", choices=list(FORMATS), help="the format to save in, if the file's ending doesn't say. REDCap's, Go.Data's and DHIS2's need it, because they end in .csv or .json")
    p.add_argument("--form", help="which form to save, for formats that only hold one")
    p.add_argument("--deleted", action="store_true", help="include records marked as deleted")
    p.add_argument("--labels", action="store_true", help="write what coded answers mean instead of the codes")
    p.add_argument("--encoding", help="for old files whose accents come out wrong, such as cp850 for DOS")
    p.add_argument("--years-from", type=int, metavar="YEAR", help="what two-digit years mean in old files: 1930 means they run from 1930 to 2029")
    p.add_argument("--dictionary", metavar="FILE", help="the project's data dictionary, for a CSV file from REDCap, or the form (.xlsx or .xml), for records from ODK or KoboToolbox, the dictionary (.dcf) for CSPro, the metadata (.json) for DHIS2, or the outbreak (.json) for Go.Data")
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
        if a.save:
            more = {"form": a.form} if a.form else {}
            if a.format == "edp7" or a.format is None and a.save.lower().endswith(".edp7"):
                more["password"] = getpass.getpass("Password for the new package: ")
            for note in project.save(a.save, a.format, deleted=a.deleted, **more):
                print(f"  Note: {note}")
            print(f"Saved {a.save}")
    except (OSError, ValueError) as e:
        print(e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
