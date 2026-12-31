"""The size of a form's pages and what's behind them."""
from pathlib import Path

import pytest

import epifiles
from epifiles import Background, Field, FileError, Form, Project

DATA = Path(__file__).parent / "data"


def looks(p):
    return [(f.name, f.page_size, f.backgrounds) for f in p.forms]


def test_epi_info(tmp_path):
    p = epifiles.open(DATA / "EColi.prj")
    assert p.forms[0].page_size == (768, 1028)
    assert p.forms[0].backgrounds[0].picture.startswith(b"\x89PNG") and p.forms[0].backgrounds[0].layout == ""
    p.save(tmp_path / "a.json")
    kept = epifiles.open(tmp_path / "a.json")
    assert looks(kept) == looks(p)
    kept.save(tmp_path / "b.prj")
    assert looks(epifiles.open(tmp_path / "b.prj")) == looks(p)
    p.save(tmp_path / "c.prj")
    assert looks(epifiles.open(tmp_path / "c.prj")) == looks(p)


def test_landscape_and_colour(tmp_path):
    f = Form("Survey", [Field("a", "", "text", 1), Field("b", "", "text", 2)], ["One", "Two"], records=[{"a": "x"}])
    f.page_size, f.backgrounds = (1016, 780), [None, Background(b"picture", "tile", "#ffffea")]
    for name in ("a.json", "a.prj"):
        Project("made", [f]).save(tmp_path / name)
        got = epifiles.open(tmp_path / name).forms[0]
        assert got.page_size == (1016, 780) and got.backgrounds == f.backgrounds


@pytest.mark.parametrize("more", ['"page_size": [1]', '"page_size": ["a", 2]', '"backgrounds": [{"picture": 4}]', '"backgrounds": [{"colour": "red; x"}]'])
def test_damaged(tmp_path, more):
    (tmp_path / "a.json").write_text('{"epifiles": 1, "forms": [{"name": "A", "fields": [{"name": "x"}], "records": [], %s}]}' % more)
    with pytest.raises(FileError):
        epifiles.open(tmp_path / "a.json")
