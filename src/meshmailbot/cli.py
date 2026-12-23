"""meshmailbot run (the service); meshmailbot list and meshmailbot remove NUMBER, for the owner."""

from __future__ import annotations

import argparse
import asyncio
import io
import logging
import os
import sys
import time
from pathlib import Path

from meshmailbot.bot import Bot, TurnedAwayError
from meshmailbot.mail import Mail

DATA = "/var/lib/meshmailbot"
URL = "http://127.0.0.1:5010"


def main() -> int:
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")  # A name can be in any alphabet.
    parser = argparse.ArgumentParser(prog="meshmailbot")
    does = parser.add_subparsers(dest="does", required=True)
    does.add_parser("run", help="run the bot (the service does this)")
    does.add_parser("list", help="how many messages wait, for whom and since when")
    removing = does.add_parser("remove", help="remove one waiting message")
    removing.add_argument("number", type=int, help="its number, as list shows it")
    args = parser.parse_args()
    data = Path(os.environ.get("MESHMAILBOT_DATA", DATA))
    try:
        _be_owner_of(data)
        mail = Mail(data)
        if args.does == "run":
            return _run(mail)
        if args.does == "list":
            return _list(mail)
        return _remove(mail, args.number)
    except OSError as err:
        hint = " (use sudo)" if isinstance(err, PermissionError) else ""
        what = f"{err.strerror}: {err.filename}" if err.filename else str(err)
        print(f"meshmailbot: {what}{hint}", file=sys.stderr)
        return 1


def _be_owner_of(folder: Path) -> None:
    """Under sudo, act as the bot's own user, so the files stay its own."""
    owner = folder.stat()
    if sys.platform != "win32" and os.geteuid() == 0 and owner.st_uid != 0:
        os.setgroups([])
        os.setgid(owner.st_gid)
        os.setuid(owner.st_uid)


def _token() -> str:
    given = os.environ.get("CREDENTIALS_DIRECTORY")  # From systemd's LoadCredential.
    file = Path(given) / "token" if given else os.environ.get("MESHMAILBOT_TOKEN_FILE")
    if not file:
        raise FileNotFoundError("no token: set MESHMAILBOT_TOKEN_FILE to the file that holds it")
    return Path(file).read_text("utf-8").strip()


def _run(mail: Mail) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    bot = Bot(os.environ.get("MESHMAILBOT_URL", URL), _token(), mail)
    try:
        asyncio.run(bot.run())
    except TurnedAwayError as err:
        print(f"meshmailbot: {err}", file=sys.stderr)
    except KeyboardInterrupt:
        return 0
    return 1


def _list(mail: Mail) -> int:
    messages = mail.box().messages
    for message in messages:
        since = time.strftime("%Y-%m-%d %H:%M", time.localtime(message.at))
        print(f"{message.id:>4}  since {since}  for {message.to_name} ({message.to[:8]})")
    print(f"{len(messages)} {'message' if len(messages) == 1 else 'messages'} waiting")
    return 0


def _remove(mail: Mail, number: int) -> int:
    if not mail.remove(number):
        print("meshmailbot: no such message; nothing was removed", file=sys.stderr)
        return 1
    print("removed")
    return 0
