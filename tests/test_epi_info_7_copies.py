"""What copies have to keep, or say, so that Epi Info 7 treats them as it does the original. Each of these was seen in Epi Info 7.2.7.0."""
import sqlite3
from contextlib import closing
from datetime import date

import epifiles
from epifiles import Choice, Field, Form, Project


def F(name, kind="text", choices=(), **more):  # noqa: N802
    return Field(name, more.pop("prompt", ""), kind, 1, details={"choices": [Choice(*c) for c in choices]} if choices else {}, **more)


def ask(path, sql, *values):
    with closing(sqlite3.connect(path)) as db:
        out = db.execute(sql, values).fetchall()
        db.commit()
        return out


def declared(path, table):
    return {r[1]: r[2] for r in ask(path, f"pragma table_info([{table}])")}


def saved(folder, fields, rows, *others):
    notes = Project("p", [Form("Cases", fields, records=rows), *others]).save(folder / "a.db")
    return folder / "a.db", notes


def test_yes_or_no_is_declared_so_that_analysis_knows_it(tmp_path):
    path, _ = saved(tmp_path, [F("ill", "yes/no")], [{"ill": True}])
    assert declared(path, "Cases1")["ill"] == "tinyint"


def test_long_answers_have_a_column_with_room(tmp_path):
    child = Form("Tests", [F("why", "text", [("x" * 300, "x" * 300)])], parent="Cases", records=[{"_parent": 1, "why": "x" * 300}], key_columns=["_parent"], parent_column="_parent")
    path, _ = saved(tmp_path, [F("a", "text", [("y" * 300, "y" * 300)]), F("b")], [{"a": "y" * 300, "b": "z"}], child)
    assert declared(path, "Cases1")["a"] == "TEXT" and declared(path, "Cases1")["b"] == "text(255)" and declared(path, "Tests2")["why"] == "TEXT" and declared(path, "codea")["a"] == "TEXT"


def test_limits_that_epi_info_would_misread(tmp_path):
    path, notes = saved(tmp_path, [F("a", "number", lower="[age_min]", upper="9"), F("b", "number", lower="18"), F("c", "number", lower="1", upper="2")], [{"a": 1, "b": 2, "c": 1}])
    assert ask(path, "select Lower, Upper from metaFields where Name in ('a', 'b', 'c') order by Name") == [("-999999999999999", "9"), ("18", "999999999999999"), ("1", "2")]
    assert any("limits" in n or "lowest answers" in n and n.endswith(": a.") for n in notes)


def test_answers_that_epi_info_would_change_when_a_record_is_saved(tmp_path):
    path, notes = saved(tmp_path, [F("tel", "phone"), F("tel2", "phone"), F("card", "number"), F("x", "number")], [{"tel": "+44 20 7946 0000 ext 5", "tel2": "555-1234", "card": 4111111111111111, "x": 0.12345678901234567}])
    assert ask(path, "select Name, FieldTypeId from metaFields where Name in ('tel', 'tel2', 'card') order by Name") == [("card", 1), ("tel", 1), ("tel2", 6)]
    assert any("more than 15 digits" in n and n.endswith(": x.") for n in notes)


def test_buttons_and_lists_keep_their_settings(tmp_path):
    child = Form("Visits", [F("n", "number")], parent="Cases", records=[{"_record": 1, "_parent": 1, "n": 1}], key_columns=["_record", "_parent"], id_column="_record", parent_column="_parent")
    path, _ = saved(tmp_path, [F("s", "text", [("b", "b"), ("a", "a")])], [{"s": "a"}], child)
    assert ask(path, "select ShouldReturnToParent from metaFields where FieldTypeId = 20") == [(0,)]
    ask(path, "update metaFields set ShouldReturnToParent = 1 where FieldTypeId = 20")
    ask(path, "update metaFields set Sort = 1 where Name = 's'")
    epifiles.open(path).save(tmp_path / "b.db")
    assert ask(tmp_path / "b.db", "select ShouldReturnToParent from metaFields where FieldTypeId = 20") == [(1,)] and ask(tmp_path / "b.db", "select Sort from metaFields where Name = 's'") == [(1,)]


def own(folder, answers=(1, None)):
    """A project as Epi Info has it: an option question, a group without a title, and a name that starts with a digit."""
    path, _ = saved(folder, [F("often", "number"), F("2nd"), F("Grp1", "label", prompt="x")], [{"often": a, "2nd": "z"} for a in answers])
    ask(path, "update metaFields set FieldTypeId = 12, List = 'Always,Sometimes||10:20' where Name = 'often'")
    name = next(r[0] for r in ask(path, "select Name from metaFields where Name like '%nd'"))
    ask(path, "update metaFields set Name = '2nd' where Name = ?", name)
    ask(path, f"alter table Cases1 rename column [{name}] to [2nd]")
    ask(path, "update metaFields set FieldTypeId = 21, PromptText = '' where Name = 'Grp1'")
    ask(path, "update Cases set FirstSaveLogonName = 'someone', LastSaveTime = '2024-01-02 03:04:05'")
    ask(path, "create table Extra (a)")
    return path


def test_copies_of_epi_infos_own_projects(tmp_path):
    p = epifiles.open(own(tmp_path))
    assert [r["often"] for r in p["Cases"].records(labels=True)] == ["Sometimes", None]
    notes = p.save(tmp_path / "b.db")
    assert any("Extra" in n and "belong to a form" in n for n in notes) and not any("Who saved" in n for n in notes)
    assert ask(tmp_path / "b.db", "select Name, FieldTypeId from metaFields where PageId is not null order by Name") == [("2nd", 1), ("Grp1", 21), ("often", 12)]
    assert ask(tmp_path / "b.db", "select FirstSaveLogonName, LastSaveTime from Cases") == [("someone", "2024-01-02 03:04:05")] * 2
    assert [r["often"] for r in epifiles.open(tmp_path / "b.db")["Cases"].records()] == [1, None]
    assert any("Who saved" in n for n in p.save(tmp_path / "b.json"))


def test_an_option_nobody_has_answered_stays_one(tmp_path):
    epifiles.open(own(tmp_path, (None,))).save(tmp_path / "b.db")
    assert ask(tmp_path / "b.db", "select FieldTypeId, List from metaFields where Name = 'often'") == [(12, "Always,Sometimes||10:20")]


def test_grids_keep_their_lists_and_columns(tmp_path):
    grid = Form("Cases_g", [F("result", "text", [("p", "p"), ("n", "n")], prompt="Result?", required=True), F("n", "number", lower="1", upper="5"), F("on", "date")], parent="Cases", records=[{"FKEY": 1, "result": "p", "n": 2, "on": date(2024, 1, 2)}],
                key_columns=["FKEY"], parent_column="FKEY")
    g = F("g", "grid", related_form="Cases_g")
    path, _ = saved(tmp_path, [F("a"), g], [{"a": "x"}], grid)
    ask(path, "update metaGridColumns set Width = 222, Sort = 1 where Name = 'result'")
    epifiles.open(path).save(tmp_path / "b.db")
    for at in (path, tmp_path / "b.db"):
        (kind, text, must, table, column, width), = ask(at, "select FieldTypeId, Text, IsRequired, SourceTableName, TextColumnName, Width from metaGridColumns where Name = 'result'")
        assert (kind, text, must) == (17, "Result?", 1) and [r[0] for r in ask(at, f"select [{column}] from [{table}]")] == ["p", "n"] and width == 222
        assert ask(at, "select Lower, Upper from metaGridColumns where Name = 'n'") == [("1", "5")]
    assert epifiles.open(tmp_path / "b.db")["Cases"].grid("g")[0]["result"] == "p"
