"""The command on the system (AC12)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from meshmailbot.mail import Mail

A, B = "a1" * 32, "b2" * 32


def command(folder: Path, *words: str) -> subprocess.CompletedProcess[str]:
    source = str(Path(__file__).parent.parent / "src")
    env = {**os.environ, "MESHMAILBOT_DATA": str(folder), "PYTHONPATH": source}
    env.pop("MESHMAILBOT_TOKEN_FILE", None)
    env.pop("CREDENTIALS_DIRECTORY", None)
    code = "from meshmailbot.cli import main; raise SystemExit(main())"
    return subprocess.run(
        [sys.executable, "-c", code, *words],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def test_ac12_list_says_for_whom_but_never_what_and_remove_takes_one(tmp_path: Path) -> None:
    mail = Mail(tmp_path, lambda: 1_800_000_000.0)
    first = mail.keep(A, "Ann", B, "Bob ⚡", "secret")
    mail.keep(A, "Ann", B, "Bob ⚡", "secret")
    said = command(tmp_path, "list").stdout
    assert "for Bob ⚡ (b2b2b2b2)" in said and "since 2027-01-" in said
    assert "2 messages waiting" in said
    assert "secret" not in said and "Ann" not in said
    assert command(tmp_path, "remove", str(first.id)).stdout == "removed\n"
    assert "1 message waiting" in command(tmp_path, "list").stdout
    again = command(tmp_path, "remove", str(first.id))
    assert again.returncode == 1 and "nothing was removed" in again.stderr


def test_what_is_wrong_is_said_plainly(tmp_path: Path) -> None:
    no_token = command(tmp_path, "run")
    assert no_token.returncode == 1 and "no token" in no_token.stderr
    no_folder = command(tmp_path / "none", "list")
    assert no_folder.returncode == 1 and "Traceback" not in no_folder.stderr
