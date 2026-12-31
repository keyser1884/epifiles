"""Compares every value this library reads from Access 97 files with what Windows' own Jet engine returns.

Windows only: python tools/compare_access_97.py FOLDER
"""
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
from answers import plain  # noqa: E402
from epifiles.access import AccessFile  # noqa: E402

POWERSHELL = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "SysWOW64/WindowsPowerShell/v1.0/powershell.exe"
KINDS = {"text": str, "date": datetime.fromisoformat, "bytes": base64.b64decode, "float": float, "decimal": Decimal, "guid": uuid.UUID, "bool": lambda v: v != "0", "int": int}


def jet(path) -> dict[str, list[dict]]:
    """Every table, read by Jet from a copy of the file."""
    with tempfile.TemporaryDirectory() as folder:
        copy, out = Path(folder) / "copy.mdb", Path(folder) / "out.json"
        shutil.copyfile(path, copy)
        r = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", Path(__file__).with_name("read_access_97.ps1"), copy, out], capture_output=True, text=True)
        if r.stderr or not out.exists():
            raise RuntimeError(r.stderr.strip() or "Jet gave no answer")
        tables = {}
        for line in out.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            if row[0] == "table" and len(row) == 3 and isinstance(row[2], list):
                names, rows = row[2], tables.setdefault(row[1], [])
            else:
                rows.append({n: _value(v) for n, v in zip(names, row)})
        return tables


def _value(v):
    if not v:
        return None
    kind, _, text = v.partition(" ")
    return KINDS[kind](text)


def is_access_97(path) -> bool:
    with open(path, "rb") as f:
        start = f.read(21)
    return start[4:19] == b"Standard Jet DB" and start[20] == 0


def main(folder):
    paths = [p for p in sorted(Path(folder).rglob("*")) if p.suffix.lower() in (".mdb", ".mda", ".mde") and is_access_97(p)]
    values = different = 0
    with ThreadPoolExecutor(4) as pool:
        for path, theirs in zip(paths, pool.map(lambda p: _try(jet, p), paths)):
            if isinstance(theirs, Exception):
                print(f"{path.name}: not read by Jet, so not compared: {str(theirs)[:150]}")
                continue
            db, wrong = AccessFile(path), []
            if set(theirs) != set(db.tables):
                wrong.append(f"list of tables: {set(theirs) ^ set(db.tables)}")
            for name, rows in theirs.items():
                a, b = (Counter(repr([(k, plain(r[k])) for k in sorted(r)]) for r in x) for x in (rows, db.rows(name)))
                values += sum(map(len, rows))
                if a != b:
                    wrong.append(f"{name}: {sum((a - b).values())} rows, such as\n      Jet  {next(iter(a - b), '')[:300]}\n      ours {next(iter(b - a), '')[:300]}")
            different += bool(wrong)
            print(f"{path.name}: {len(theirs)} tables, {sum(map(len, theirs.values()))} rows, {'the same' if not wrong else ''}", *wrong, sep="\n    " if wrong else "")
    print(f"{len(paths)} files, {values} values, {different} files with differences")
    return different


def _try(f, *a):
    try:
        return f(*a)
    except Exception as e:  # noqa: BLE001
        return e


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
