"""The packages were encrypted by .NET, which Epi Info uses. tools/make_data_package_tests.py made them."""
import gzip
from datetime import date, datetime, time
from pathlib import Path

import pytest

import epifiles
from epifiles import aes, datapackage

DATA = Path(__file__).parent / "data"
PASSWORD = "Pässword 1"
A, C = "aaaaaaaa-0000-0000-0000-000000000001", "aaaaaaaa-0000-0000-0000-000000000003"


@pytest.mark.parametrize("size, coded", [(16, "69c4e0d86a7b0430d8cdb78070b4c55a"), (24, "dda97ca4864cdfe06eaf70a0ec0d7191"), (32, "8ea2b7ca516745bfeafc49904b496089")])
def test_aes_matches_the_examples_in_the_standard(size, coded):
    # The examples are single blocks with no padding, so the starting value is chosen to turn the answer into padding
    plain = bytes.fromhex("00112233445566778899aabbccddeeff")
    assert aes.decrypt(bytes.fromhex(coded), bytes(range(size)), bytes(b ^ 16 for b in plain)) == b""
    with pytest.raises(ValueError):
        aes.decrypt(bytes.fromhex(coded), bytes(range(size)), bytes(16))
    with pytest.raises(ValueError):  # it says there are two bytes of padding, but only one is right
        aes.decrypt(bytes.fromhex(coded), bytes(range(size)), bytes(b ^ c for b, c in zip(plain, bytes(14) + b"\1\2")))
    for bad in (b"", bytes(15)):
        with pytest.raises(ValueError):
            aes.decrypt(bad, bytes(size), bytes(16))


@pytest.mark.parametrize("name", ["package", "package_old"])
def test_a_package(name):
    p = epifiles.open(DATA / f"{name}.edp7", PASSWORD)
    form = p["Cases"]
    first, last = form.records()
    assert first == {"GlobalRecordId": A, "FKEY": None, "RecStatus": 1, "Name": " Zoë Ωmega 😀 & <co> ", "Age": 34.5, "Born": date(1989, 2, 28), "Woke": time(7, 15), "Seen": datetime(2024, 2, 29, 23, 59, 58),
                     "Ill": True, "Fever": True, "Sex": "F", "Choice": 0, "Photo": b"\x89PNG\r\n\x1a\n", "Notes": "two\nlines"}
    assert (last["GlobalRecordId"], last["Age"], last["Ill"], last["Fever"], last["Name"]) == (C, "old", False, False, None)
    assert len(form.problems) == 1 and form.problems[0].startswith("Age has 1 answers") and C in form.problems[0]
    assert [r["Name"] for r in form.records(deleted=True)][1] == "Gone"
    assert [(f.name, f.type, f.page) for f in form.fields][3:5] == [("Woke", "time", 2), ("Seen", "datetime", 2)]
    assert "UniqueKey" not in [f.name for f in form.fields] and len(form.pages) == 2
    assert form.grid("Doses") == [{"FKEY": A, "Dose": 2.5, "Given": date(2024, 1, 2)}, {"FKEY": A, "Dose": None, "Given": None}]
    contacts = p["Contacts"]
    assert contacts.parent == "Cases" and contacts.is_related and not form.is_related
    assert contacts.records()[0]["FKEY"] == A and contacts.records()[0]["Who"] == "badcharacter"


def test_a_package_exports(tmp_path):
    assert epifiles.open(DATA / "package.edp7", PASSWORD).export(tmp_path) == {"Cases": 2, "Cases_Doses": 2, "Contacts": 1}
    assert "Photo" not in (tmp_path / "Cases.csv").read_text(encoding="utf-8-sig")


def test_a_package_holding_a_whole_project():
    packed, plain = epifiles.open(DATA / "package_project.edp7", PASSWORD), epifiles.open(DATA / "grids.mdb")
    assert len(plain.forms) > 1
    for form in plain.forms:
        assert packed[form.name].records(deleted=True) == form.records(deleted=True)


def test_a_package_that_was_changed_is_noticed():
    whole = gzip.compress(b"some text")
    assert datapackage._unzip(whole, Path("x")) == datapackage._unzip(whole[:-1], Path("x")) == b"some text"
    with pytest.raises(epifiles.FileError):
        datapackage._unzip(whole[:-8] + bytes(8), Path("x"))


def test_passwords_and_damage(tmp_path):
    whole = (DATA / "package.edp7").read_bytes()
    for password in (None, "", "password 1"):
        with pytest.raises(epifiles.PasswordError):
            epifiles.open(DATA / "package.edp7", password)
    p = tmp_path / "p.edp7"
    for name in ("package", "package_old"):
        whole = (DATA / f"{name}.edp7").read_bytes()
        middle = len(whole) // 32 * 16
        for bad in (b"", whole[:-16], whole[:-1], whole[:middle] + bytes(16) + whole[middle + 16 :]):
            p.write_bytes(bad)
            with pytest.raises(epifiles.FileError):
                epifiles.open(p, PASSWORD)


def test_package_made_by_epi_info_itself():
    """Made from invented records by the code of Epi Info 7.2.7.0, which doesn't use the values in the published source."""
    p = epifiles.open(DATA / "package_released.edp7", PASSWORD)
    cases, contacts = p["Cases"].records(), p["Contacts"].records()
    assert [r["FullName"] for r in cases] == ["Zoë Ågren", "Test Person Two", "No answers"] and [r["Age"] for r in cases] == [34, 5.5, None]
    assert (p["Cases"]["FullName"].page, p["Cases"]["Sex"].page) == (1, 2)
    assert [r["FKEY"] for r in contacts] == [cases[0]["GlobalRecordId"]] * 2 + [cases[1]["GlobalRecordId"]]
    assert sorted(g["Drug"] for g in p["Cases"].grid("Doses")) == ["Amoxicillin", "Fluids", "Zinc"]
    with pytest.raises(epifiles.PasswordError):
        epifiles.open(DATA / "package_released.edp7", "wrong")


def test_forms_without_records_stay_out_of_a_package(tmp_path):
    from epifiles import Field, Form, Project

    f = [Field("a", "", "text")]
    notes = Project("x", [Form("Used", f, records=[{"a": "x"}]), Form("Unused", f)]).save(tmp_path / "a.edp7", password="p")
    assert [x.name for x in epifiles.open(tmp_path / "a.edp7", "p").forms] == ["Used"] and any("left out: Unused" in n for n in notes)
