"""The .rec files of Epi Info 6 and earlier and of EpiData 3 and earlier, with their .chk files.

The first line of a .rec file says how many items the form has, and each has a line giving its name, type, width and
question. Then come the records: all the answers run together, cut into lines of 78 characters that end in a mark.
"""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from pathlib import Path

from .model import Choice, Field, FileError, Form, Project, clock, day, decode, number
from .saving import Column, as_text, code_text, columns, digits, finite, limits, one_table, rename, without_numbering

LINE = 78
TYPES = {0: "number", 1: "text", 2: "date", 3: "uppercase", 4: "checkbox", 5: "yes/no", 6: "number", 7: "phone", 8: "time", 9: "phone", 10: "date", 11: "date", 12: "number", 13: "text", 14: "text",
         15: "label", 16: "date", 17: "text", 18: "encrypted", 19: "date", 20: "date"}
_ORDER = {2: "mdy", 10: "mdy", 11: "dmy", 16: "dmy", 19: "ymd", 20: "ymd"}
_STATUS = {"?": "deleted", "^": "verified"}


class RecForm(Form):
    def __init__(self, name, fields, records, check, notes, encoding):
        super().__init__(name, fields, check_code=check)
        self._records, self._notes, self._encoding = records, notes, encoding
        self._width = sum(f.max_length for f in fields if f.has_answer)

    def _read(self, deleted):
        self.problems = list(self._notes)
        lines_each = max(1, -(-self._width // LINE))
        lines, out, foreign = self._records, [], False
        if len(lines) % lines_each:
            self.problems.append(f"The last record is incomplete. Each has {lines_each} lines, and there are {len(lines)} lines in all.")
        odd = {}
        for n in range(len(lines) // lines_each):
            part = lines[n * lines_each : (n + 1) * lines_each]
            row = b"".join(p[:LINE].ljust(LINE) for p in part[:-1]) + part[-1]
            status = _STATUS.get(chr(row[self._width]) if len(row) > self._width else "", "normal")
            if status == "deleted" and not deleted:
                continue
            record, at = {"_record": n + 1, "_status": status}, 0
            for f in self.fields:
                if not f.has_answer:
                    continue
                raw = row[at : at + f.max_length]
                at += f.max_length
                foreign = foreign or not raw.isascii()
                record[f.name], understood = _answer(f, decode(raw, self._encoding).strip())
                if not understood:
                    odd.setdefault(f.name, []).append(n + 1)
            out.append(record)
        for name, where in odd.items():
            self.problems.append(f"{name} has {len(where)} answers that don't fit its type, left as text. The first is in record {where[0]}.")
        if foreign and not self._encoding:
            self.problems.append("Some text has accents or another alphabet, and the file doesn't say how it was stored. If it looks wrong, open the file with an encoding, such as cp850 for DOS.")
        return out


def _answer(f: Field, s: str):
    if not s:
        return None, True
    if f.type == "number":
        v = number(s)
        if v is not None and f.details["decimals"]:
            v = float(v)
    elif f.type == "date":
        v = day(s, f.details["order"], f.details["years_from"])
    elif f.type == "time":
        v = clock(s)
    elif f.type in ("yes/no", "checkbox"):
        v = {"Y": True, "N": False}.get(s.upper())
    elif f.type == "encrypted":
        return None, True
    else:
        return s, True
    return (s, False) if v is None else (v, True)


def read(path, encoding: str | None = None, years_from: int | None = None) -> Project:
    path = Path(path)
    lines = [line.rstrip(b"\r") for line in path.read_bytes().split(b"\x1a")[0].split(b"\n")]
    first = decode(lines[0], encoding)
    count = re.match(r"\s*(\d+)(\s|$)", first)
    if not count or not int(count[1]) or len(lines) <= int(count[1]):
        raise FileError(f"{path.name} isn't an Epi Info 6 or EpiData .rec file.")
    count, notes = int(count[1]), []
    fields = [_field(decode(line, encoding), path) for line in lines[1 : count + 1]]
    height = max((f.details["y"] for f in fields), default=1) or 1
    for f in fields:
        f.position = (min(f.details["x"] / 80, 1.0), f.details["y"] / height, None, None)
        f.details["years_from"] = years_from
    if any(f.type == "encrypted" for f in fields):
        notes.append("Encrypted answers can't be read, and are given as None: " + ", ".join(f.name for f in fields if f.type == "encrypted"))
    short = [f.name for f in fields if f.type == "date" and f.max_length < (10 if years_from is None else 8)]
    if short:
        notes.append("Dates without a full year are left as text: " + ", ".join(short) + (". Open the file with years_from, such as 1930, to say what two-digit years mean." if any(f.max_length == 8 for f in fields if f.name in short) else ""))
        for f in fields:
            f.type = "text" if f.name in short else f.type
    check = next((p for p in path.parent.iterdir() if p.stem.lower() == path.stem.lower() and p.suffix.lower() == ".chk"), None)
    commands = decode(check.read_bytes(), encoding) if check else ""
    notes += read_checks(commands, fields)
    form = RecForm(path.stem, fields, [line for line in lines[count + 1 :] if line], commands, notes, encoding)
    title = re.search(r"filelabel:\s*(.*)", first, re.I)
    form.title = title[1].strip() if title else ""
    project = Project(path, [form])
    project.format = "Epi Info 6 or EpiData"
    return project


def _field(line: str, path) -> Field:
    """Real files line these up in columns, but some programs only put spaces between them."""
    try:
        name, numbers = line[1:11].strip(), [int(line[i : i + 4]) for i in range(12, 44, 4)]
        entry = line[:1]
        if " " in name:
            raise ValueError
    except ValueError:
        parts = line.split(None, 9)
        try:
            entry, name, numbers = parts[0][:1], parts[0], [int(x) for x in parts[1:9]]
            if entry in "#_":
                name = name[1:]
            if len(numbers) < 8:
                raise ValueError
        except (ValueError, IndexError):
            raise FileError(f"{path.name} isn't an Epi Info 6 or EpiData .rec file, or its list of questions is damaged.") from None
    _, _, _, x, y, code, width, _ = numbers
    if width < 0 or (code < 100 and code not in TYPES):
        raise FileError(f"{path.name} has a question of an unknown type: {name}.")
    prompt = line[45:].strip()
    if prompt.lower().split(" ")[0] == name.lower():  # EpiData puts the name in front of the question
        prompt = prompt[len(name) :].strip()
    kind = "number" if code >= 100 else TYPES[code]
    if not width:
        x, y, kind = numbers[0], numbers[1], "label"
    return Field(name=name, prompt=prompt, type=kind, page=1, max_length=width, details={"x": x, "y": y, "code": code, "decimals": max(0, code - 100), "order": _ORDER.get(code)})


def _words(line: str) -> list[str]:
    return [quoted if quoted or not plain else plain for quoted, plain in re.findall(r'"([^"]*)"|([^\s,"]+)', line)]


def read_checks(text: str, fields: list[Field]) -> list[str]:
    """Reads the parts of a .chk file that say what answers are allowed and what they mean, and returns any problems."""
    lines = [s for s in (line.strip() for line in text.splitlines()) if s and not s.startswith("*")]
    by_name, sets, uses, legal_uses, problems = {f.name.lower(): f for f in fields}, {}, [], [], []
    i = 0

    def until_end():
        nonlocal i
        got = []
        while i < len(lines) and lines[i].upper() != "END":
            got.append(lines[i])
            i += 1
        i += 1
        return got

    def labels(entries):
        out = []
        for e in entries:
            w = _words(e)
            if len(w) > 1:
                out.append((w[0], " ".join(w[1:])))
        return out

    while i < len(lines):
        line, up = lines[i], lines[i].upper()
        i += 1
        if up == "LABELBLOCK":
            while i < len(lines) and lines[i].upper() != "END":
                w = _words(lines[i])
                i += 1
                if w and w[0].upper() == "LABEL" and len(w) > 1:
                    sets[w[1].lower()] = labels(until_end())
            i += 1
        elif line.lower() in by_name:
            f = by_name[line.lower()]
            while i < len(lines) and lines[i].upper() != "END":
                w, up = _words(lines[i]), lines[i].upper()
                i += 1
                command = w[0].upper() if w else ""
                if command == "RANGE" and len(w) >= 3:
                    f.lower, f.upper = (None if x.upper() in ("-INFINITY", "INFINITY") else x for x in w[1:3])
                elif command == "MUSTENTER":
                    f.required = True
                elif command == "NOENTER":
                    f.read_only = True
                elif command == "REPEAT":
                    f.repeat_last = True
                elif command == "MISSINGVALUE":
                    f.details["missing"] = [x for x in w[1:]]
                elif command == "LEGAL" and len(w) >= 3 and w[1].upper() == "USE":
                    legal_uses.append((f, w[2].lower()))
                elif command == "LEGAL":
                    values = w[1:]
                    while (not values or values[-1].upper() != "END") and i < len(lines):
                        values += _words(lines[i])
                        i += 1
                    if values and values[0].upper() == "INCLUDE":
                        problems.append(f"The answers allowed for {f.name} are in another file, {values[1] if len(values) > 1 else 'not named'}, which wasn't read.")
                    else:
                        f.details["legal"] = [v for v in values if v.upper() != "END"]
                elif up.startswith("COMMENT LEGAL"):
                    w = [x for x in w[2:] if x.upper() != "SHOW"]
                    if not w:
                        f.details["labels"] = labels(until_end())
                    elif w[-1].lower().endswith(".rec"):
                        problems.append(f"What {f.name}'s answers mean is in another file, {w[-1]}, which wasn't read.")
                    else:
                        uses.append((f, w[-1].lower()))
                elif command in ("BEFORE", "AFTER", "JUMPS"):
                    until_end()
            i += 1
        elif up.startswith(("BEFORE ", "AFTER ")):
            until_end()
    for f, name in uses:
        found = sets.get(name) or (by_name[name].details.get("labels") if name in by_name else None)
        if found is None:
            problems.append(f"{f.name}'s answers are explained by a list called {name}, which isn't in the .chk file.")
        else:
            f.details["labels"] = found
    for f, name in legal_uses:
        if name in by_name and "legal" in by_name[name].details:
            f.details["legal"] = by_name[name].details["legal"]
    for f in fields:
        missing = {_plain(f, m) for m in f.details.get("missing", ())}
        entries = f.details.get("labels") or ([(v, v) for v in f.details.get("legal", ())] if f.lower is None and f.upper is None else [])
        known = {_plain(f, v) for v, _ in entries}
        entries = [*entries, *((m, as_text(_plain(f, m))) for m in f.details.get("missing", ()) if _plain(f, m) not in known)]
        if entries and f.has_answer:
            f.details["choices"] = [Choice(_plain(f, v), label, _plain(f, v) in missing) for v, label in entries]
    return problems


def _plain(f: Field, v: str):
    return _answer(f, v)[0] if f.type != "label" else v


# ---------------------------------------------------------------- writing

_WIDEST = 80  # the most characters an answer can have


def write_rec(project, path, form: str | None = None, deleted: bool = False) -> list[str]:
    """One form as a .rec file, with a .chk file beside it for what its answers mean. The text is stored as Windows stores it."""
    path, notes = Path(path), []
    t = without_numbering(one_table(project, path, form, deleted), project)
    marks = [{"deleted": "?", "verified": "^"}.get(r.get("_status"), "!") for r in t._rows]
    if "_status" in t.key_columns:
        t.key_columns = [k for k in t.key_columns if k != "_status" and (k != "_record" or any(x.parent == t.name for x in project.forms))]
    cols = finite(columns(t, notes, gaps=True), t, notes)
    limits(cols, t, notes, "a .rec file")
    by_name = {c.name: c for c in cols}
    kept = [by_name.get(f.name) or Column(f.name, f, "label", [], []) for f in [c.field for c in cols if c.name in t.key_columns] + t.fields if f.name in by_name or f.type in ("label", "group") and f.prompt]
    names = rename(kept, 10, notes, "Epi Info 6 and EpiData")
    lines, checks, sets, texts, lost, cut = [], [], [], [], set(), []

    def plain(s: str, what: str) -> str:
        out = re.sub(r"\r\n|[\x00-\x1f]", " ", s).encode("cp1252", "replace").decode("cp1252")
        if out != s:
            lost.add(what)
        return out

    for y, (c, name) in enumerate(zip(kept, names), 1):
        code, width, said = _layout(c, t, plain, notes)
        prompt = " ".join(plain(c.field.prompt or "", c.name).split())
        label = f"{name:<10} {prompt}" if width else prompt
        if len(label) > _WIDEST:
            label = label[:_WIDEST]
            cut.append(name)
        lines.append(f"{'#' if code in (0, 6) or code > 100 else '_' if width else ' '}{name:<10} {1:>4}{y:>4}{30:>4}{len(label) + 2:>4}{y:>4}{code:>4}{width:>4}{112:>4} {label}")
        if not width:
            continue
        texts.append((said, width, code in (0, 6) or code > 100))
        block = []
        only_gaps = all(x.missing for x in c.choices) and c.field.type not in ("option", "codes")
        if c.choices and c.kind in ("number", "text"):
            quote = lambda s: '"' + plain(s, c.name).replace('"', "'") + '"' if re.search(r'[\s,"]', s) or not s else plain(s, c.name)  # noqa: E731
            if not only_gaps:
                sets.append(f"  LABEL {name}_set")
                sets += [f"    {quote(code_text(x.value))}  {quote(x.label or code_text(x.value))}" for x in c.choices]
                sets.append("  END")
                block.append(f"  COMMENT LEGAL USE {name}_set")
            elif any(x.label and x.label != code_text(x.value) for x in c.choices):
                notes.append(f"What the codes for missing answers to {c.name} mean was left out, because a .chk file can only say so for a full list.")
            missing = [code_text(x.value) for x in c.choices if x.missing]
            if missing:
                block.append("  MISSINGVALUE " + " ".join(quote(m) for m in missing[:3]))
                if len(missing) > 3:
                    notes.append(f"EpiData allows three codes for missing answers, and {c.name} has {len(missing)}. The others are ordinary answers now.")
        elif c.choices and c.kind == "date":
            days = [x.value for x in c.choices if x.missing and isinstance(x.value, date)][:3]
            if days:
                block.append("  MISSINGVALUE " + " ".join(_layout(Column(c.name, c.field, "date", days, []), t, plain, [])[2]))
            if len(days) < len(c.choices):
                notes.append(f"What some answers to {c.name} mean was left out, because a .chk file can only say that three dates stand for a missing answer.")
        if c.kind == "number" and any(number(x or "") is not None for x in (c.field.lower, c.field.upper)):
            block.append("  RANGE " + " ".join(x if number(x or "") is not None else end for x, end in ((c.field.lower, "-INFINITY"), (c.field.upper, "INFINITY"))))
        if c.field.required:
            block.append("  MUSTENTER")
        if c.field.read_only:
            block.append("  NOENTER")
        if c.field.repeat_last:
            block.append("  REPEAT")
        if block:
            checks += [name, *block, "END", ""]
    if not texts:
        raise FileError(f"{t.name} has no questions with answers, so there's nothing to put in a .rec file.")
    title = plain(t.title or getattr(project, "title", "") or "", "title")
    out = [f"{len(lines)} 1" + (f" Filelabel: {' '.join(title.split())}" if title else ""), *lines]
    for n, mark in enumerate(marks):
        row = "".join(said[n].rjust(width) if right else said[n].ljust(width) for said, width, right in texts)
        parts = [row[i : i + LINE] for i in range(0, len(row), LINE)]
        out += [*(p + "!" for p in parts[:-1]), parts[-1] + mark]
    if lost - {"title"}:
        notes.append(f"These have line breaks or letters that a .rec file can't hold, which were replaced: {', '.join(sorted(lost - {'title'}))}.")
    if cut:
        notes.append(f"The wording of these is longer than the {_WIDEST} characters a .rec file allows, and was cut short: {', '.join(cut)}.")
    if any('"' in code_text(x.value) + (x.label or "") for c in kept for x in c.choices):
        notes.append("Double quotes in lists of answers are single ones now, because a .chk file can't hold them.")
    path.write_bytes("".join(line + "\r\n" for line in out).encode("cp1252", "replace"))
    check = path.with_suffix(".chk")
    if sets or checks or check.exists():
        text = ["* Written with " + path.name, "", *(["LABELBLOCK", *sets, "END", ""] if sets else []), *checks]
        check.write_bytes("".join(line + "\r\n" for line in text).encode("cp1252", "replace"))
        notes.append(f"What the answers mean is in {check.name}, which has to stay beside {path.name}.")
    return notes


def _layout(c: Column, form: Form, plain, notes: list[str]) -> tuple[int, int, list[str]]:
    """The code for a question's type, how wide its answers are, and the answers as text."""
    if c.kind == "label":
        return 0, 0, []
    if c.kind == "number":
        said = [digits(v) if v is not None else "" for v in c.values]
        places = max((len(s.rstrip("0").partition(".")[2]) for s in said if "." in s), default=0)
        whole = max((len(s.partition(".")[0]) for s in said), default=1)
        room = max(0, min(places, 18 - whole - 1))
        if whole > 18:
            notes.append(f"{c.name} in {form.name} has numbers too long for a .rec file, so it was written as text.")
        else:
            if room < places:
                notes.append(f"{c.name} in {form.name} was rounded to {room} decimal places, because a number can only have 18 characters in a .rec file.")
            if room or any(isinstance(v, float) for v in c.values):
                room = max(room, 1) if whole < 17 else room
                said = [f"{Decimal(repr(v)):.{room}f}" if v is not None else "" for v in c.values]
            width = max([len(s) for s in said] + [len(code_text(x.value)) for x in c.choices if isinstance(x.value, (int, float))] + [1])
            return 100 + room if room else 0 if width <= 4 else 6, width, said
    elif c.kind == "date":
        code = c.field.details.get("code") if c.field.details.get("code") in _ORDER else 11
        shape = {"mdy": "{m:02}/{d:02}/{y:04}", "ymd": "{y:04}/{m:02}/{d:02}"}.get(_ORDER[code], "{d:02}/{m:02}/{y:04}")
        return code, 10, [shape.format(y=v.year, m=v.month, d=v.day) if v else "" for v in c.values]
    elif c.kind == "yes/no":
        return 5, 1, ["" if v is None else "Y" if v else "N" for v in c.values]
    elif c.kind in ("time", "datetime"):
        notes.append(f"{c.name} in {form.name} was written as text, because a .rec file has no type for it.")
    said = [plain(as_text(v), c.name) for v in c.values]
    long = [n for n, s in enumerate(said) if len(s) > _WIDEST]
    if long:
        notes.append(f"{len(long)} answers to {c.name} in {form.name} are longer than the {_WIDEST} characters a .rec file allows, and were cut short.")
    if any(s != s.strip() for s in said):
        notes.append(f"Some answers to {c.name} in {form.name} start or end with spaces, which a .rec file doesn't keep.")
    width = max([len(s) for s in said] + [len(code_text(x.value)) for x in c.choices] + [1])
    return 1, min(width, _WIDEST), [s[:_WIDEST] for s in said]
