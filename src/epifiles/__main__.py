"""epifiles PROJECT lists what's in an Epi Info 7 project. Adding a folder writes its records there as CSV files."""
import argparse
import getpass
import sys

from . import PasswordError, Project, __version__


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="epifiles", description="Reads Epi Info 7 projects. It never changes them.")
    p.add_argument("project", help="the .prj file, or the .mdb, .accdb or .db database")
    p.add_argument("folder", nargs="?", help="where to write a CSV file for each form")
    p.add_argument("--deleted", action="store_true", help="include records marked as deleted")
    p.add_argument("--version", action="version", version=__version__)
    a = p.parse_args(argv)
    try:
        try:
            project = Project(a.project)
        except PasswordError:
            project = Project(a.project, getpass.getpass("Password: "))
        for form in project.forms:
            print(f"{form.name}: {len(form.pages)} pages, {sum(f.has_answer for f in form.fields)} questions, {len(form.records(a.deleted))} records")
            for problem in form.problems:
                print(f"  Note: {problem}")
        if a.folder:
            for name, n in project.export(a.folder, a.deleted).items():
                print(f"Wrote {name}.csv, {n} rows")
    except (OSError, ValueError) as e:
        print(e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
