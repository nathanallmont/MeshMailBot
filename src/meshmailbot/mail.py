"""The messages waiting, in one file: deleted as soon as they are delivered, cancelled or old."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import sys
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

HOUR_S = 3600.0
DAY_S = 24 * HOUR_S
KEEP_S = 7 * DAY_S  # AC7.
TRY_AT_S = (0.0, HOUR_S, 6 * HOUR_S, *(day * DAY_S for day in range(1, 7)))  # AC5.
MAX_FROM_ONE = 5  # AC8.
MAX_FOR_ONE = 10
MAX_ALL = 200


@dataclass
class Message:
    id: int
    sender: str  # Keys, with the names the nodes had at the time.
    sender_name: str
    to: str
    to_name: str
    text: str
    at: float
    tried: float | None = None

    def due(self, now: float) -> bool:
        """Has one of its times come since it was last tried?"""
        times = [self.at + after for after in TRY_AT_S]
        if self.tried is None:
            return now >= times[0]
        return any(self.tried < at <= now for at in times)


@dataclass
class Notice:
    """The one line a sender gets about a message that is gone."""

    id: int
    to: str
    about: str
    about_name: str
    delivered: bool


@dataclass
class Box:
    next_id: int = 1
    messages: list[Message] = field(default_factory=list)
    notices: list[Notice] = field(default_factory=list)
    refusing: list[str] = field(default_factory=list)

    def tell(self, message: Message, delivered: bool) -> None:
        self.notices.append(
            Notice(self.new_id(), message.sender, message.to, message.to_name, delivered)
        )

    def new_id(self) -> int:
        self.next_id += 1
        return self.next_id - 1

    def drop(self, gone: Iterable[Message]) -> None:
        ids = {message.id for message in gone}
        self.messages = [message for message in self.messages if message.id not in ids]


class RefusedError(Exception):
    """A message that was not kept: "refusing", "sender", "person" or "all"."""


class Mail:
    """Read afresh each time, as the command on the system may have changed it."""

    def __init__(self, folder: Path, wall: Callable[[], float] = time.time) -> None:
        self._folder = folder
        self._file = folder / "mail.json"
        self._wall = wall

    def box(self) -> Box:
        with _locked(self._folder):
            return self._read()

    def keep(self, sender: str, sender_name: str, to: str, to_name: str, text: str) -> Message:
        """AC3 and AC8; RefusedError says why not."""
        with self._changing() as box:
            if to in box.refusing:
                raise RefusedError("refusing")
            if sum(m.sender == sender for m in box.messages) >= MAX_FROM_ONE:
                raise RefusedError("sender")
            if sum(m.to == to for m in box.messages) >= MAX_FOR_ONE:
                raise RefusedError("person")
            if len(box.messages) >= MAX_ALL:
                raise RefusedError("all")
            at = self._wall()
            message = Message(box.new_id(), sender, sender_name, to, to_name, text, at)
            box.messages.append(message)
            return message

    def tried(self, to: str) -> None:
        """One try is for all a person's mail: the rest follows if the first is confirmed."""
        with self._changing() as box:
            for message in box.messages:
                if message.to == to:
                    message.tried = self._wall()

    def delivered(self, number: int) -> Message | None:
        """AC6: deleted, and its sender is to be told."""
        with self._changing() as box:
            message = next((m for m in box.messages if m.id == number), None)
            if message is not None:
                box.drop([message])
                box.tell(message, delivered=True)
            return message

    def told(self, notice: int) -> None:
        with self._changing() as box:
            box.notices = [n for n in box.notices if n.id != notice]

    def cancel(self, sender: str) -> list[Message]:
        with self._changing() as box:
            gone = [message for message in box.messages if message.sender == sender]
            box.drop(gone)
            return gone

    def refuse(self, person: str) -> None:
        """AC10: what waits for them goes, and no more is taken. Senders hear only that theirs
        could not be delivered."""
        with self._changing() as box:
            if person not in box.refusing:
                box.refusing.append(person)
            gone = [message for message in box.messages if message.to == person]
            box.drop(gone)
            for message in gone:
                box.tell(message, delivered=False)

    def accept(self, person: str) -> None:
        with self._changing() as box:
            box.refusing = [key for key in box.refusing if key != person]

    def expire(self) -> None:
        """AC7."""
        now = self._wall()
        with self._changing() as box:
            old = [message for message in box.messages if now - message.at >= KEEP_S]
            box.drop(old)
            for message in old:
                box.tell(message, delivered=False)

    def shift(self, numbers: Iterable[int], by: float) -> None:
        """The clock was put right after these were kept: so is their age."""
        numbers = set(numbers)
        with self._changing() as box:
            for message in box.messages:
                if message.id in numbers:
                    message.at += by
                    if message.tried is not None:
                        message.tried += by

    def remove(self, number: int) -> bool:
        """AC12: by the owner, and nobody is told."""
        with self._changing() as box:
            gone = [message for message in box.messages if message.id == number]
            box.drop(gone)
            return bool(gone)

    @contextlib.contextmanager
    def _changing(self) -> Iterator[Box]:
        """Written if it changed, whole or not at all; an error changes nothing."""
        with _locked(self._folder):
            box = self._read()
            before = asdict(box)
            yield box
            after = asdict(box)
            if after != before:
                _write(self._file, after)

    def _read(self) -> Box:
        try:
            raw = self._file.read_bytes()
        except FileNotFoundError:
            return Box()
        try:
            return _box(json.loads(raw))
        except (ValueError, KeyError, TypeError, RecursionError):
            aside = self._file.with_name(f"{self._file.name}.damaged-{time.time_ns()}")
            os.replace(self._file, aside)
            log.error("the mail file is damaged; kept as %s, starting empty", aside.name)
            return Box()


def _box(raw: Any) -> Box:
    box = Box(
        raw["next_id"],
        [Message(**message) for message in raw["messages"]],
        [Notice(**notice) for notice in raw["notices"]],
        raw["refusing"],
    )
    kinds: dict[str, type | tuple[type, ...]] = {
        **dict.fromkeys(("sender", "sender_name", "to", "to_name", "text"), str),
        **dict.fromkeys(("about", "about_name"), str),
        **{"id": int, "at": (int, float), "tried": (int, float, type(None)), "delivered": bool},
    }
    entries: list[Message | Notice] = [*box.messages, *box.notices]
    for entry in entries:
        if not all(isinstance(value, kinds[name]) for name, value in asdict(entry).items()):
            raise ValueError("not a box of mail")
    if not isinstance(box.next_id, int) or not all(isinstance(key, str) for key in box.refusing):
        raise ValueError("not a box of mail")
    return box


def _write(file: Path, content: Any) -> None:
    """Whole or not at all, readable by this user only."""
    new = file.with_name(f"{file.name}.new")
    with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as out:
        out.write(json.dumps(content, ensure_ascii=False, indent=1).encode())
        out.flush()
        os.fsync(out.fileno())
    os.replace(new, file)


@contextlib.contextmanager
def _locked(folder: Path) -> Iterator[None]:
    """One change at a time: the bot and the command on the system share the file."""
    with open(os.open(folder / "lock", os.O_RDWR | os.O_CREAT, 0o600), "r+b") as lock:
        if sys.platform == "win32":
            import msvcrt

            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX)  # Let go when the file closes.
            yield
