"""Smoke tests for the CLI interface. Unit tests never call the API."""

import pytest

from logcat_digest import __version__
from logcat_digest.cli import build_parser, main


def test_version(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_defaults():
    args = build_parser().parse_args([])
    assert args.input == "-"
    assert args.level == "W"
    assert args.dry_run is False
