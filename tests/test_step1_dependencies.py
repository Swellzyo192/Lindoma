import pytest


def test_twitchio_import():
    import twitchio
    assert twitchio.__version__ is not None


def test_pytchat_import():
    import pytchat
    assert pytchat.__version__ is not None


def test_obsws_import():
    import obsws_python as obs
    assert obs.__version__ is not None
