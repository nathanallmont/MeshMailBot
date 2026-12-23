"""The bot against a stand-in for banshee-v (AC2 to AC8, AC10, AC11)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest

from fake_banshee import TOKEN, FakeBanshee
from meshmailbot import bot as bot_module
from meshmailbot import commands
from meshmailbot.bot import Bot, TurnedAwayError
from meshmailbot.commands import HELP, NO_MAIL
from meshmailbot.mail import DAY_S, HOUR_S, Mail

ANN, BOB, CAT = "a1" * 32, "b2" * 32, "c3" * 32
START = 1_800_000_000.0


class World:
    def __init__(self, tmp_path: Path) -> None:
        self.banshee = FakeBanshee()
        self.banshee.contacts = [
            {"key": ANN, "name": "Ann"},
            {"key": BOB, "name": "Bob ⚡"},
            {"key": CAT, "name": "Cat"},
        ]
        self.now = 1000.0
        self.wrong_by = 0.0  # How far the system's clock is off.
        self.folder = tmp_path
        self.mail = Mail(tmp_path, self.wall)
        self.bot: Bot = None  # type: ignore[assignment]
        self.task: asyncio.Task[None] = None  # type: ignore[assignment]
        self.said = 0

    def wall(self) -> float:
        return START + self.now + self.wrong_by

    async def start(self) -> None:
        self.bot = Bot(self.banshee.url, TOKEN, self.mail, lambda: self.now, self.wall)
        before = self.banshee.connections
        self.task = asyncio.create_task(self.bot.run())
        await until(lambda: self.banshee.connections > before)

    async def stop(self) -> None:
        assert not self.task.done(), self.task
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)

    async def hear(self, sender: str, text: str) -> None:
        self.said += 1  # Each at its own time, or it is the same message again.
        await self.banshee.hear(sender, text, time=self.said)

    async def say(self, sender: str, text: str) -> str:
        """Send one message and return the bot's answer to it."""
        await self.settled()
        before = len(self.to(sender))
        self.now += 11
        await self.hear(sender, text)
        await until(lambda: len(self.to(sender)) > before)
        return self.to(sender)[before]

    def to(self, person: str) -> list[str]:
        return [message["text"] for message in self.banshee.sent if message["to"] == person]

    def waiting(self) -> list[str]:
        return [message.text for message in self.mail.box().messages]

    async def settled(self) -> None:
        """The bot has taken in the answer to its last send, before the clock is moved."""
        await asyncio.sleep(0.05)

    async def later(self, seconds: float) -> None:
        await self.settled()
        self.now += seconds
        await self.quiet()

    async def quiet(self) -> None:
        await asyncio.sleep(0.15)


async def until(true: Callable[[], Any], tries: int = 300) -> None:
    for _ in range(tries):
        if true():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("it did not happen")


def run(tmp_path: Path, body: Callable[[World], Awaitable[None]]) -> None:
    async def main() -> None:
        w = World(tmp_path)
        await w.banshee.start()
        await w.start()
        await body(w)
        await w.stop()
        await w.banshee.stop()

    asyncio.run(main())


@pytest.fixture(autouse=True)
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bot_module, "RETRY_S", 0.02)
    monkeypatch.setattr(bot_module, "CHECK_S", 0.01)
    monkeypatch.setattr(bot_module, "BUSY_WAIT_S", 0.05)


def test_ac3_ac5_ac6_a_message_is_kept_tried_at_once_and_its_sender_told(tmp_path: Path) -> None:
    async def body(w: World) -> None:
        w.banshee.reachable = {BOB}
        assert await w.say(ANN, "to bob: running late") == commands.kept(BOB, "Bob ⚡")
        await until(lambda: w.to(BOB))
        (letter,) = w.to(BOB)
        assert letter.startswith("Ann, ") and letter.endswith(": running late")
        await until(lambda: w.waiting() == [])
        await w.quiet()
        assert len(w.to(ANN)) == 1  # Not within 10 seconds of the last.
        await w.later(10)
        assert w.to(ANN)[1:] == ["Delivered to Bob ⚡"]
        assert w.mail.box().notices == []
        classes = {(m["to"], m["class"]) for m in w.banshee.sent}
        assert classes == {(ANN, "chat"), (BOB, "bulk")}

    run(tmp_path, body)


def test_ac5_someone_away_is_tried_at_set_times_only(tmp_path: Path) -> None:
    async def body(w: World) -> None:
        await w.say(ANN, "to bob: hi")
        await until(lambda: len(w.to(BOB)) == 1)
        await w.later(HOUR_S - 60)
        assert len(w.to(BOB)) == 1
        await w.later(120)
        assert len(w.to(BOB)) == 2
        await w.later(4 * HOUR_S)
        assert len(w.to(BOB)) == 2
        await w.later(HOUR_S)
        assert len(w.to(BOB)) == 3
        assert w.waiting() == ["hi"] and len(w.to(ANN)) == 1

    run(tmp_path, body)


def test_ac5_being_heard_is_a_try_at_most_once_an_hour(tmp_path: Path) -> None:
    async def body(w: World) -> None:
        await w.say(ANN, "to bob: hi")
        await until(lambda: len(w.to(BOB)) == 1)
        await w.banshee.advert(CAT)
        await w.later(70)
        assert len(w.to(BOB)) == 1
        await w.banshee.advert(BOB)
        await until(lambda: len(w.to(BOB)) == 2)
        await w.later(600)
        await w.banshee.advert(BOB)
        await w.quiet()
        assert len(w.to(BOB)) == 2
        await w.later(HOUR_S)  # Its own time has come; then he is heard once more.
        assert len(w.to(BOB)) == 3
        await w.later(70)
        await w.banshee.advert(BOB)
        await until(lambda: len(w.to(BOB)) == 4)

    run(tmp_path, body)


def test_ac5_the_second_goes_only_when_the_first_is_confirmed(tmp_path: Path) -> None:
    async def body(w: World) -> None:
        for text in ("one", "two", "three"):
            await w.say(ANN, f"to bob: {text}")
        await w.quiet()
        assert len(w.to(BOB)) == 1 and w.waiting() == ["one", "two", "three"]
        await w.later(70)
        w.banshee.reachable = {BOB}
        await w.hear(BOB, "mail")
        await until(lambda: w.waiting() == [])
        assert [text[-3:] for text in w.to(BOB)] == ["one", "one", "two", "ree"]
        for _ in range(3):
            await w.later(10)
        assert w.to(ANN)[3:] == ["Delivered to Bob ⚡"] * 3

    run(tmp_path, body)


def test_mail_with_nothing_waiting(tmp_path: Path) -> None:
    async def body(w: World) -> None:
        assert await w.say(CAT, "mail") == NO_MAIL

    run(tmp_path, body)


def test_asking_for_mail_twice_does_not_send_it_twice(tmp_path: Path) -> None:
    async def body(w: World) -> None:
        await w.say(ANN, "to bob: hi")
        await until(lambda: w.to(BOB))
        for _ in range(3):
            await w.later(11)
            await w.hear(BOB, "mail")
        await w.quiet()
        assert len(w.to(BOB)) == 1  # Its confirmation may still come.
        await w.later(30)
        assert len(w.to(BOB)) == 2

    run(tmp_path, body)


def test_many_messages_for_someone_away_do_not_fill_the_air(tmp_path: Path) -> None:
    async def body(w: World) -> None:
        for n in range(8):  # Leaving and cancelling is no way round it either.
            await w.say(ANN, f"to bob: {n}")
            await w.say(ANN, "cancel")
        await w.quiet()
        assert len(w.to(BOB)) == 1

    run(tmp_path, body)


def test_a_confirmation_may_come_before_the_answer_or_late(tmp_path: Path) -> None:
    async def body(w: World) -> None:
        w.banshee.reachable, w.banshee.early = {BOB}, True
        await w.say(ANN, "to bob: early")
        await until(lambda: w.waiting() == [])
        w.banshee.reachable = set()
        await w.say(ANN, "to cat: late")
        await until(lambda: w.to(CAT))
        await w.later(600)
        number = next(m["id"] for m in w.banshee.sent if m["to"] == CAT)
        await w.banshee.confirm("ffffffff", CAT)  # Not one of ours.
        await w.quiet()
        assert w.waiting() == ["late"]
        await w.banshee.confirm(number, CAT)
        await until(lambda: w.waiting() == [])

    run(tmp_path, body)


def test_ac3_who_it_is_for_must_be_clear(tmp_path: Path) -> None:
    async def body(w: World) -> None:
        w.banshee.contacts.append({"key": "d4" * 32, "name": "BOB"})
        assert await w.say(ANN, "to dave: hi") == commands.not_found("dave")
        answer = await w.say(ANN, "to bob: hi")
        assert "b2b2" in answer and "d4d4" in answer
        assert await w.say(ANN, "to ann: hi") == commands.SELF
        assert w.waiting() == []
        assert await w.say(ANN, "to b2b2: hi") == commands.kept(BOB, "Bob ⚡")
        w.banshee.contacts.append({"key": "e5" * 32, "name": "Ann"})
        assert await w.say(ANN, "to ann: hi") == commands.kept("e5" * 32, "Ann")

    run(tmp_path, body)


def test_ac4_a_long_message_is_refused_and_not_cut(tmp_path: Path) -> None:
    async def body(w: World) -> None:
        assert "Too long by 1:" in await w.say(ANN, "to bob: " + "x" * 111)
        assert w.waiting() == []
        assert "Kept" in await w.say(ANN, "to bob: " + "x" * 110)

    run(tmp_path, body)


def test_ac8_too_many_are_refused_with_the_reason(tmp_path: Path) -> None:
    async def body(w: World) -> None:
        for n in range(5):
            assert "Kept" in await w.say(ANN, f"to bob: {n}")
        assert "5 messages" in await w.say(ANN, "to cat: hi")
        for n in range(5):
            assert "Kept" in await w.say(CAT, f"to bob: {n}")
        w.banshee.contacts.append({"key": "d4" * 32, "name": "Dan"})
        assert await w.say("d4" * 32, "to bob: hi") == commands.their_box_is_full(BOB, "Bob ⚡")

    run(tmp_path, body)


def test_ac7_an_old_message_goes_and_its_sender_is_told_once(tmp_path: Path) -> None:
    async def body(w: World) -> None:
        await w.say(ANN, "to bob: hi")
        await until(lambda: w.to(BOB))
        await w.later(7 * DAY_S)
        await until(lambda: len(w.to(ANN)) == 2)
        assert w.to(ANN)[1] == commands.given_up(BOB, "Bob ⚡") and w.waiting() == []
        await w.later(DAY_S)
        assert len(w.to(ANN)) == 2 and len(w.to(BOB)) == 1

    run(tmp_path, body)


def test_ac10_no_mail_and_yes_mail(tmp_path: Path) -> None:
    async def body(w: World) -> None:
        await w.say(ANN, "to bob: hi")
        assert await w.say(BOB, "no mail") == commands.REFUSED
        await until(lambda: commands.given_up(BOB, "Bob ⚡") in w.to(ANN))
        assert await w.say(ANN, "to bob: hi") == commands.cannot_be_left(BOB, "Bob ⚡")
        assert await w.say(BOB, "yes mail") == commands.TAKEN
        assert "Kept" in await w.say(ANN, "to bob: hi")

    run(tmp_path, body)


def test_cancel(tmp_path: Path) -> None:
    async def body(w: World) -> None:
        assert await w.say(ANN, "cancel") == commands.NOTHING_TO_CANCEL
        w.banshee.refuse["bulk"] = (429, {"wait_s": 1000})
        await w.say(ANN, "to bob: hi")
        assert await w.say(ANN, "cancel") == commands.cancelled(1, False)
        w.banshee.refuse.clear()
        await w.later(1000)
        await w.say(ANN, "to bob: hi")
        await until(lambda: w.to(BOB))
        await w.quiet()
        assert await w.say(ANN, "cancel") == commands.cancelled(1, True)
        await w.banshee.confirm(next(m["id"] for m in w.banshee.sent if m["to"] == BOB), BOB)
        await w.later(DAY_S)
        assert len(w.to(ANN)) == 5 and len(w.to(BOB)) == 1

    run(tmp_path, body)


def test_ac11_a_burst_gets_one_reply_but_no_message_is_lost_unsaid(tmp_path: Path) -> None:
    async def body(w: World) -> None:
        for _ in range(20):
            await w.hear(CAT, "help")
        await until(lambda: w.to(CAT))
        await w.later(9)
        assert w.to(CAT) == [HELP]
        await w.hear(ANN, "to bob: one")
        await w.hear(ANN, "to cat: two")
        await until(lambda: w.waiting() == ["one", "two"])
        await w.quiet()
        assert len(w.to(ANN)) == 1
        await w.later(10)
        assert len(w.to(ANN)) == 2
        await w.hear(ANN, "help")
        await w.hear(ANN, "cancel")  # Always done, and answered when its turn comes.
        await until(lambda: w.waiting() == [])
        await w.later(10)
        assert w.to(ANN)[2:] == [commands.cancelled(2, True)]

    run(tmp_path, body)


def test_the_same_message_sent_again_by_a_phone_is_kept_once(tmp_path: Path) -> None:
    async def body(w: World) -> None:
        for _ in range(3):
            await w.banshee.hear(ANN, "to bob: hi", time=5)
        await w.later(30)
        assert w.waiting() == ["hi"] and len(w.to(ANN)) == 1
        await w.banshee.hear(ANN, "to bob: hi", time=6)  # Said twice on purpose.
        await until(lambda: w.waiting() == ["hi", "hi"])

    run(tmp_path, body)


def test_ac11_two_bots_do_not_talk_for_ever(tmp_path: Path) -> None:
    async def body(w: World) -> None:
        for _ in range(3):
            assert await w.say(ANN, "Sorry, I did not understand") == HELP
        await w.later(60)
        await w.hear(ANN, "Sorry, I did not understand")
        await w.quiet()
        assert len(w.to(ANN)) == 3
        assert await w.say(ANN, "help") == HELP
        await w.later(HOUR_S)
        assert await w.say(ANN, "Sorry, I did not understand") == HELP

    run(tmp_path, body)


def test_ac11_a_refused_send_waits_and_is_not_a_try(tmp_path: Path) -> None:
    async def body(w: World) -> None:
        refused = {"result": "refused", "reason": "over_budget", "wait_s": 30}
        w.banshee.refuse["bulk"] = (429, refused)
        assert "Kept" in await w.say(ANN, "to bob: hi")
        await w.quiet()
        assert await w.say(CAT, "help") == HELP  # Answers are not held up by deliveries.
        assert w.mail.box().messages[0].tried is None
        w.banshee.refuse.clear()
        await w.quiet()
        assert w.to(BOB) == []
        await w.later(31)
        assert len(w.to(BOB)) == 1
        w.banshee.answers = [(429, {"wait_s": None}), (503, refused), (500, {})]
        await w.hear(CAT, "help")
        for _ in range(4):
            await w.later(31)
        assert w.to(CAT) == [HELP, HELP] and w.banshee.answers == []

    run(tmp_path, body)


@pytest.mark.parametrize("status", [400, 404, 409, 413])
def test_what_can_never_go_does_not_hold_up_the_rest(tmp_path: Path, status: int) -> None:
    async def body(w: World) -> None:
        w.banshee.answers = [(status, {"error": "no such contact"})]
        await w.hear(CAT, "help")
        assert await w.say(ANN, "help") == HELP
        await w.say(ANN, "to cat: x")
        await until(lambda: w.to(CAT))
        w.banshee.answers = [(200, {"result": "sent"}), (status, {"error": "no such contact"})]
        await w.say(ANN, "to bob: hi")
        await until(lambda: not w.banshee.answers)
        await w.later(600)
        assert w.to(BOB) == [] and "hi" in w.waiting()
        await w.later(HOUR_S)
        assert len(w.to(BOB)) == 1

    run(tmp_path, body)


def test_ac9_a_restart_loses_no_mail_and_no_news(tmp_path: Path) -> None:
    async def body(w: World) -> None:
        await w.say(ANN, "to bob: one")
        await until(lambda: w.mail.box().messages[0].tried)
        w.banshee.reachable = {CAT}
        await w.say(ANN, "to cat: two")
        await until(lambda: w.mail.box().notices)
        await w.stop()
        await w.later(30)
        await w.start()
        await until(lambda: "Delivered to Cat" in w.to(ANN))
        assert w.waiting() == ["one"] and len(w.to(BOB)) == 1  # Not tried again for that.
        w.banshee.reachable = {BOB}
        await w.later(HOUR_S)
        await until(lambda: w.waiting() == [])

    run(tmp_path, body)


def test_a_clock_put_right_later_does_not_age_a_new_message(tmp_path: Path) -> None:
    """A system with no clock of its own starts in the past until the network tells it."""

    async def body(w: World) -> None:
        await w.stop()
        w.wrong_by = -30 * DAY_S
        await w.start()
        await w.say(ANN, "to bob: hi")
        await until(lambda: w.mail.box().messages[0].tried)
        w.wrong_by = 0
        await w.later(61)
        assert w.waiting() == ["hi"] and len(w.to(BOB)) == 1
        assert abs(w.mail.box().messages[0].at - w.wall()) < 200

    run(tmp_path, body)


def test_a_disk_that_is_full_does_not_send_over_and_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def body(w: World) -> None:
        await w.say(ANN, "to bob: hi")
        await until(lambda: w.to(BOB))
        await w.quiet()

        def full(*_: Any) -> None:
            raise OSError("disk full")

        with monkeypatch.context() as patch:
            patch.setattr("meshmailbot.mail._write", full)
            assert await w.say(CAT, "to ann: x") == commands.TROUBLE
            assert await w.say(CAT, "no mail") == commands.TROUBLE
            await w.later(HOUR_S)
            for _ in range(5):
                await w.later(400)
            assert len(w.to(BOB)) == 2
            w.banshee.reachable = {BOB}
            await w.banshee.advert(BOB)
            await until(lambda: len(w.to(BOB)) == 3)
            for _ in range(3):  # Confirmed, though it cannot be written down yet.
                await w.later(HOUR_S)
        await w.later(1)
        await until(lambda: w.waiting() == [] and "Delivered to Bob ⚡" in w.to(ANN))
        assert len(w.to(BOB)) == 3

    run(tmp_path, body)


def test_ac2_it_reconnects_when_banshee_v_restarts(tmp_path: Path) -> None:
    async def body(w: World) -> None:
        assert w.banshee.asked == [{"subscribe": ["messages", "delivered", "adverts"]}]
        await w.banshee.stop()
        await w.quiet()
        await w.banshee.start()
        await until(lambda: w.banshee.connections == 2)
        w.now += 60
        assert await w.say(ANN, "help") == HELP

    run(tmp_path, body)


def test_odd_events_are_ignored(tmp_path: Path) -> None:
    async def body(w: World) -> None:
        assert w.banshee.ws is not None
        await w.banshee.hear(ANN, "help", type="channel")
        for odd in (
            *("[]", "nonsense", '{"type": "message"}', '{"type": "message", "from": 5}'),
            *('{"type": "advert"}', '{"type": "delivered"}', '{"type": "delivered", "id": 5}'),
        ):
            await w.banshee.ws.send_str(odd)
        await w.quiet()
        assert w.banshee.sent == []
        assert await w.say(ANN, "help") == HELP

    run(tmp_path, body)


@pytest.mark.parametrize(
    ("token", "old", "why"), [("wrong", False, "token"), (TOKEN, True, "too old")]
)
def test_it_stops_with_the_reason(tmp_path: Path, token: str, old: bool, why: str) -> None:
    async def main() -> None:
        banshee = FakeBanshee()
        banshee.old = old
        await banshee.start()
        with pytest.raises(TurnedAwayError, match=why):
            await asyncio.wait_for(Bot(banshee.url, token, Mail(tmp_path)).run(), 5)
        await banshee.stop()

    asyncio.run(main())


def test_ac9_no_name_key_or_message_reaches_the_log(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    async def body(w: World) -> None:
        w.banshee.contacts[1]["name"] = "Pelican"
        await w.say(ANN, "to pelican: secret")
        await until(lambda: w.to(BOB))
        w.banshee.answers = [(404, {"error": "no such contact"})]
        await w.hear(CAT, "secret")
        await w.quiet()

    with caplog.at_level(logging.DEBUG, logger="meshmailbot"):
        run(tmp_path, body)
    assert "connected" in caplog.text
    for private in ("elican", "secret", "Ann", ANN[:8], BOB[:8], CAT[:8], TOKEN):
        assert private not in caplog.text
