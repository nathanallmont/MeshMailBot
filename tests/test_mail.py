"""The file of waiting messages (AC5 to AC10)."""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

import pytest

from meshmailbot import mail as mail_module
from meshmailbot.mail import DAY_S, HOUR_S, KEEP_S, Mail, Message, RefusedError

A, B, C = "a1" * 32, "b2" * 32, "c3" * 32
START = 1_800_000_000.0


class Clock:
    now = START

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def mail(tmp_path: Path, clock: Clock) -> Mail:
    return Mail(tmp_path, clock)


def leave(mail: Mail, sender: str = A, to: str = B, text: str = "hello") -> Message:
    return mail.keep(sender, "Ann", to, "Bob", text)


def test_ac9_mail_survives_a_restart_in_a_private_file(mail: Mail, tmp_path: Path) -> None:
    message = leave(mail)
    mail.refuse(C)
    again = Mail(tmp_path).box()
    assert again.messages == [message] and again.refusing == [C]
    assert (message.sender, message.to, message.text, message.at) == (A, B, "hello", START)
    if os.name == "posix":
        assert (tmp_path / "mail.json").stat().st_mode & 0o777 == 0o600


def test_ac6_delivered_is_gone_from_the_disk_and_told_once(mail: Mail, tmp_path: Path) -> None:
    message = leave(mail, text="secret")
    assert mail.delivered(message.id) == message
    assert mail.delivered(message.id) is None
    assert not any(b"secret" in file.read_bytes() for file in tmp_path.iterdir())
    (notice,) = mail.box().notices
    assert (notice.to, notice.about, notice.delivered) == (A, B, True)
    mail.told(notice.id)
    assert mail.box().notices == []


def test_ac5_when_a_message_is_tried(mail: Mail, clock: Clock) -> None:
    leave(mail)
    tries = []
    while clock.now < START + KEEP_S:
        if mail.box().messages[0].due(clock.now):
            tries.append(round((clock.now - START) / HOUR_S, 1))
            mail.tried(B)
        clock.now += HOUR_S / 4
    assert tries == [0, 1, 6, 24, 48, 72, 96, 120, 144]


def test_times_missed_while_off_are_one_try(mail: Mail, clock: Clock) -> None:
    leave(mail)
    mail.tried(B)
    clock.now += 3 * DAY_S
    assert mail.box().messages[0].due(clock.now)
    mail.tried(B)
    assert not mail.box().messages[0].due(clock.now + 1)


def test_ac7_after_seven_days_it_goes_and_its_sender_is_told(mail: Mail, clock: Clock) -> None:
    leave(mail)
    clock.now += KEEP_S - 1
    mail.expire()
    assert len(mail.box().messages) == 1
    clock.now += 1
    mail.expire()
    box = mail.box()
    assert box.messages == [] and [n.delivered for n in box.notices] == [False]


def test_nothing_expires_early_when_the_clock_is_set_back(mail: Mail, clock: Clock) -> None:
    leave(mail)
    clock.now -= 30 * DAY_S
    mail.expire()
    assert len(mail.box().messages) == 1


def test_the_age_is_put_right_with_the_clock(mail: Mail, clock: Clock) -> None:
    first, second = leave(mail), leave(mail)
    mail.tried(B)
    mail.shift([second.id], 9 * DAY_S)
    box = mail.box()
    assert [m.at - START for m in box.messages] == [0, 9 * DAY_S]
    assert [(m.tried or 0) - START for m in box.messages] == [0, 9 * DAY_S]
    assert first.id != second.id


def test_ac8_the_limits(mail: Mail, monkeypatch: pytest.MonkeyPatch) -> None:
    def refused(sender: str, to: str) -> str:
        with pytest.raises(RefusedError) as why:
            leave(mail, sender, to)
        return str(why.value)

    for _ in range(5):
        leave(mail, A, B)
    assert refused(A, C) == "sender"
    for _ in range(5):
        leave(mail, C, B)
    assert refused("d4" * 32, B) == "person"
    monkeypatch.setattr(mail_module, "MAX_ALL", 10)
    assert refused("d4" * 32, "e5" * 32) == "all"
    assert len(mail.box().messages) == 10


def test_ac10_no_mail_and_yes_mail(mail: Mail) -> None:
    leave(mail, A, B)
    other = leave(mail, A, C)
    mail.refuse(B)
    mail.refuse(B)
    box = mail.box()
    assert box.messages == [other] and box.refusing == [B]
    assert [(n.to, n.delivered) for n in box.notices] == [(A, False)]
    with pytest.raises(RefusedError, match="refusing"):
        leave(mail, A, B)
    mail.accept(B)
    leave(mail, A, B)


def test_cancel_and_remove(mail: Mail) -> None:
    first, second, other = leave(mail), leave(mail, A, C), leave(mail, C, B)
    assert mail.cancel(A) == [first, second]
    assert mail.cancel(A) == []
    assert mail.box().messages == [other]
    assert mail.remove(other.id) and not mail.remove(other.id)
    assert mail.box().messages == [] and mail.box().notices == []


@pytest.mark.parametrize(
    "damage",
    [
        *[b"{", b"[]", b"\xff\xfe", b"", b'{"next_id": 1}'],
        b'{"next_id": 1, "messages": [{}], "notices": [], "refusing": []}',
        b'{"next_id": 1, "messages": [], "notices": [], "refusing": [5]}',
        b'{"next_id": "1", "messages": [], "notices": [], "refusing": []}',
        b'{"next_id": 1, "messages": [], "refusing": [], "notices": '
        b'[{"id": 1, "to": 5, "about": "", "about_name": "", "delivered": true}]}',
    ],
)
def test_a_damaged_file_is_kept_aside(
    mail: Mail, tmp_path: Path, damage: bytes, caplog: pytest.LogCaptureFixture
) -> None:
    (tmp_path / "mail.json").write_bytes(damage)
    assert mail.box().messages == []
    leave(mail)
    assert len(mail.box().messages) == 1
    aside = list(tmp_path.glob("mail.json.damaged-*"))
    assert [file.read_bytes() for file in aside] == [damage]
    assert "damaged" in caplog.text


def test_a_file_that_cannot_be_read_is_not_taken_for_damaged(mail: Mail, tmp_path: Path) -> None:
    (tmp_path / "mail.json").mkdir()
    with pytest.raises(OSError):
        mail.box()
    assert (tmp_path / "mail.json").is_dir()


def test_a_disk_that_is_full_loses_nothing(
    mail: Mail, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    message = leave(mail)

    def full(*_: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("os.fsync", full)
    with pytest.raises(OSError):
        leave(mail)
    assert mail.box().messages == [message]


def test_the_bot_and_the_command_never_lose_each_others_change(tmp_path: Path) -> None:
    def add(name: str) -> None:
        for n in range(5):
            Mail(tmp_path).keep(name * 64, name, f"{name}{n}" * 32, "x", "hi")

    threads = [threading.Thread(target=add, args=(name,)) for name in "abcd"]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    messages = Mail(tmp_path).box().messages
    assert len(messages) == len({message.id for message in messages}) == 20
    assert json.loads((tmp_path / "mail.json").read_bytes())["next_id"] == 21
