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
