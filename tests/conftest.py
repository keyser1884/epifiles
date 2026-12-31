"""Skips the tests that need a library that isn't installed, such as pyreadstat for Stata's files."""
import pytest


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item):
    try:
        return (yield)
    except ImportError as e:
        if e.name in ("pandas", "pyreadstat", "pyreadr"):
            pytest.skip(f"needs {e.name}")
        raise
    except ValueError as e:
        if "Install it with: pip install" in str(e):
            pytest.skip(str(e))
        raise
