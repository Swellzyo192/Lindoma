import pytest


def test_twitchio_import():
    import twitchio

    assert twitchio.__version__ is not None


def test_pytchat_import():
    import pytchat

    assert pytchat.__version__ is not None


def test_obsws_import():
    # obsws-python ships in the optional [obs] extra; verify it only when
    # the extra is installed (CI runs plain `pip install -e .`).
    pytest.importorskip(
        "obsws_python",
        reason="obsws-python is an optional [obs] extra dependency",
    )
    import obsws_python as obs

    assert obs.__version__ is not None
