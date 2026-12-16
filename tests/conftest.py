"""Helpers for all tests."""

import sys
from contextlib import contextmanager
from tempfile import TemporaryDirectory

import pytest


@contextmanager
def socket_dir():
    """A short path for a unix socket. The limit for such a path is about 100 characters."""
    if sys.platform == "win32":
        pytest.skip("this test needs a unix socket")
    with TemporaryDirectory(dir="/tmp") as path:
        yield path


@pytest.fixture(autouse=True)
def screen_is_open(monkeypatch):
    """The microphone ignores everything while the real screen is locked. The tests must also run then."""
    from skyclaude import sky

    monkeypatch.setattr(sky.Listener, "locked", staticmethod(lambda: False))
