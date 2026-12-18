"""The nightly job runs through the `ce` command, so the CLI must always load and
every command must at least parse. (A syntax error here once cost a night's run.)"""

import subprocess
import sys

import pytest

from competitive_edge.cli import build_parser, main

COMMANDS = ["init-db", "account", "watch-range", "watch-labelled", "labels", "track", "import-csv", "retailers",
            "robots-check", "run", "products", "export", "history", "failures", "digest", "operator",
            "check-site", "web"]


@pytest.mark.parametrize("command", COMMANDS)
def test_every_command_has_help(command, capsys):
    with pytest.raises(SystemExit) as exit_:
        build_parser().parse_args([command, "--help"])
    assert exit_.value.code == 0


def test_the_installed_command_starts():
    out = subprocess.run([sys.executable, "-m", "competitive_edge.cli", "--help"], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert "nightly" in out.stdout or "run" in out.stdout


def test_account_create_prints_an_invite_link(tmp_path, capsys):
    db = f"sqlite:///{tmp_path / 'c.db'}"
    assert main(["--db", db, "account", "create", "Acme", "--admin", "owner@acme.example"]) == 0
    out = capsys.readouterr().out
    assert "Invite link for owner@acme.example (admin)" in out and "/invite/" in out
