"""Compares every value this library reads with what Microsoft's Access driver returns.

Windows only. Needs pyodbc and the driver: python tools/compare_with_access.py FOLDER
"""
import sys
import time
import uuid
from collections import Counter
from decimal import Decimal
from pathlib import Path

import pyodbc

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).parents[1] / "tests"))
from answers import as_the_driver_does  # noqa: E402
from epifiles.access import AccessFile, FileError  # noqa: E402

total, wrong, examples = Counter(), Counter(), {}
not_opened, driver_failed, left_out = [], [], []


def same(v):
    """Differences in Python type that don't change the value."""
    if isinstance(v, uuid.UUID):
        return str(v).upper()
    if isinstance(v, str) and len(v) == 38 and v[0] == "{":
        return v[1:-1].upper()
    if isinstance(v, bytearray):
        return bytes(v)
    if isinstance(v, Decimal):
        return v.normalize()
    if isinstance(v, bool):
        return int(v)
    return v


def note(kind, *example):
    wrong[kind] += 1
    examples.setdefault(kind, example)


def main(folder):
    for path in sorted([*Path(folder).rglob("*.mdb"), *Path(folder).rglob("*.accdb")]):
        started = time.perf_counter()
        try:
            db = AccessFile(path)
        except FileError as e:
            not_opened.append(str(e))
            continue
        cn = pyodbc.connect(f"DRIVER={{Microsoft Access Driver (*.mdb, *.accdb)}};ReadOnly=1;DBQ={path}")
        names = [r.table_name for r in cn.cursor().tables(tableType="TABLE")]
        total["files"] += 1
        if set(names) != set(db.tables):
            note("list of tables", path.name, set(names) ^ set(db.tables))
        for name in names:
            try:
                everything = {c[0] for c in cn.cursor().execute(f"select * from [{name}] where 1 = 0").description}
                columns = [c.name for c in db.columns(name)]
                rows = cn.cursor().execute("select {} from [{}]".format(", ".join(f"[{c}]" for c in columns), name))
                theirs = [tuple(same(v) for v in r) for r in rows.fetchall()]
            except (pyodbc.Error, ValueError, ArithmeticError) as e:
                driver_failed.append(f"{path.name} {name}: {e}")
                continue
            ours_raw = db.rows(name)
            total["tables"] += 1
            total["rows"] += len(theirs)
            total["values"] += len(theirs) * len(columns)
            left_out.extend(f"{path.name} {name}: {c}" for c in db.unsupported(name))
            if everything - set(db.unsupported(name)) != set(columns):
                note("columns", path.name, name)
                continue
            ours = [tuple(same(r[c]) for c in columns) for r in as_the_driver_does(db, name, ours_raw)]
            if len(ours) != len(theirs):
                note("number of rows", path.name, name, len(theirs), len(ours))
            # The driver doesn't promise an order, so rows are matched as whole records
            a, b = Counter(theirs), Counter(ours)
            if a != b:
                missing, extra = list((a - b).elements()), list((b - a).elements())
                wrong["rows that differ"] += len(missing)
                if missing and extra:
                    best = max(extra, key=lambda r: sum(x == y for x, y in zip(r, missing[0])))
                    examples.setdefault(f"row in {path.name} {name}", [(c, x, y) for c, x, y in zip(columns, missing[0], best) if x != y][:3])
        cn.close()
        print(f"{path.name[:40]:42}{len(names):5} tables {time.perf_counter() - started:6.1f}s", flush=True)
    print(dict(total), "\nDifferences:", dict(wrong) or "none")
    for k, v in examples.items():
        print(" ", k, str(v)[:300])
    print("Not opened by this library:", len(not_opened), *not_opened, sep="\n  ")
    print("Columns this library leaves out:", len(left_out), *left_out, sep="\n  ")
    print("Not read by the driver, so not compared:", len(driver_failed), *driver_failed, sep="\n  ")
    return bool(wrong)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
