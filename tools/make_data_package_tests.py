"""Makes the data packages in tests/data from an invented form. Needs Windows, because .NET does the encryption."""
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

HERE = Path(__file__).parent
DATA = HERE.parent / "tests" / "data"
ticks = lambda *d: str((datetime(*d) - datetime(1, 1, 1)).days * 864_000_000_000 + (datetime(*d) - datetime(1, 1, 1)).seconds * 10_000_000)  # noqa: E731
CASES = [("Name", "Text", 1), ("Age", "Number", 1), ("Born", "Date", 1), ("Woke", "Time", 2), ("Seen", "DateTime", 2), ("Ill", "YesNo", 2), ("Fever", "Checkbox", 2), ("Sex", "LegalValues", 2),
         ("Choice", "Option", 2), ("Photo", "Image", 2), ("Notes", "Multiline", 2), ("UniqueKey", "UniqueKey", 1)]
A, B, C = ("AAAAAAAA-0000-0000-0000-00000000000" + n for n in "123")


def record(key, answers, **more):
    more = "".join(f" {k}={quoteattr(v)}" for k, v in more.items())
    return f'<Record Id="{key}"{more}>' + "".join(f'<Field Name="{k}">{escape(v)}</Field>' for k, v in answers.items()) + "</Record>"


def form(name, pages, fields, body, parent=None):
    more = f' IsRelatedForm="True" ParentForm="{parent}" DescendantLevel="1"' if parent else ' IsRelatedForm="False"'
    return f'<Form Name="{name}" Pages="{pages}"{more}><FieldMetadata>' + "".join(f'<FieldInfo Name="{n}" FieldType="{t}" Page="{p - 1}" />' for n, t, p in fields) + f"</FieldMetadata><Data>{body}</Data></Form>"


PACKAGE = '<DataPackage Version="7.2.6.0" Created="2024-03-01T09:00:00" Name="Invented" Id="99999999-9999-9999-9999-999999999999">' + form("Cases", 2, CASES, "".join([
    record(A, {"Name": " Zoë Ωmega 😀 & <co> ", "Age": "34.5", "Born": ticks(1989, 2, 28), "Woke": ticks(1899, 12, 30, 7, 15), "Seen": ticks(2024, 2, 29, 23, 59, 58), "Ill": "1", "Fever": "True", "Sex": "F",
               "Choice": "0", "Photo": "iVBORw0KGgo=", "Notes": "two\nlines"}, FirstSaveUserId="someone", RecStatus="1"),
    record(B, {"Name": "Gone"}, RecStatus="0"),
    record(C, {"Age": "old", "Ill": "0", "Fever": "False"}, RecStatus="1"),
    f'<Grid Name="Doses" Columns="6" ParentForm="Cases"><GridMetadata><GridFieldInfo Name="Dose" FieldType="Number" /><GridFieldInfo Name="Given" FieldType="Date" /></GridMetadata><GridData>'
    f'<Record Id="G1" FKEY="{A}" UniqueRowId="U1"><GridColumn Name="Dose">2.5</GridColumn><GridColumn Name="Given">{ticks(2024, 1, 2)}</GridColumn></Record>'
    f'<Record Id="G2" FKEY="{A}" UniqueRowId="U2"><GridColumn Name="Dose"></GridColumn><GridColumn Name="Given"></GridColumn></Record></GridData></Grid>'])) + form("Contacts", 1, [("Who", "Text", 1)],
    record("BBBBBBBB-0000-0000-0000-000000000001", {"Who": "bad\x02character"}, Fkey=A, RecStatus="1").replace("\x02", "&#x2;"), "Cases") + "</DataPackage>"


def make(source, out, *more):
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(HERE / "make_data_packages.ps1"), "-Source", str(source), "-Out", str(out), "-Password", "Pässword 1", *more], check=True)


if __name__ == "__main__":
    folder = Path(sys.argv[1])  # for the unencrypted file
    (folder / "package.xml").write_text(PACKAGE, encoding="utf-8")
    make(folder / "package.xml", DATA / "package.edp7")
    make(folder / "package.xml", DATA / "package_old.edp7", "-Old")
    make(DATA / "grids.mdb", DATA / "package_project.edp7", "-Old")
