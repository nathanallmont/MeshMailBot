"""The bot: direct messages in from banshee-v; answers, and mail for whoever can be reached, out."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from typing import Any

import aiohttp

from meshmailbot import commands
from meshmailbot.commands import Cancel, Help, NoMail, To, Unknown, YesMail
from meshmailbot.mail import MAX_FROM_ONE, Box, Mail, Message, Notice, RefusedError

log = logging.getLogger(__name__)

TOPICS = ["messages", "delivered", "adverts"]
EVERY_S = 10.0  # One reply to a sender in this time (AC11).
MAX_SENDERS = 50  # With replies waiting for airtime; more are not listened to.
MAX_REPLIES = 5  # Waiting for one sender.
MAX_GUESSES = 3  # Replies an hour to a sender whose messages are no command: it may be a bot too.
HOUR_S = 3600.0
CONFIRM_S = 60.0  # How long a person's node has to confirm a message before another is sent.
GAP_S = 300.0  # Between timed tries for one person, however many messages are left for them.
EXPIRE_EVERY_S = 60.0
CLOCK_JUMP_S = 60.0
MAX_IDS = 64  # Confirmations remembered; banshee-v waits for as many.
RETRY_S = 1.0  # The first wait before connecting again; it doubles up to RETRY_MOST_S.
RETRY_MOST_S = 60.0
LEAST_WAIT_S = 1.0
BUSY_WAIT_S = 5.0
CHECK_S = 1.0  # How often to look for something due.
ASK_LIMIT = aiohttp.ClientTimeout(total=90)  # A send is answered once it is on the air.
CHAT, BULK = "chat", "bulk"


class TurnedAwayError(Exception):
    """banshee-v is there but will not have this bot; trying again would not help."""


def _refusal(status: int) -> str | None:
    if status in (401, 403):
        return "banshee-v refused the token"
    if status in (404, 410):
        return "this banshee-v does not serve version 1 of the app interface"
    return None


class Bot:
    def __init__(
        self,
        url: str,
        token: str,
        mail: Mail,
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], float] = time.time,
    ) -> None:
        self._url = url.rstrip("/")
        self._headers = {"Authorization": f"Bearer {token}"}
        self._mail = mail
        self._clock, self._wall = clock, wall
        self._offset = wall() - clock()
        self._wake = asyncio.Event()
        # Answers.
        self._replies: dict[str, deque[str]] = {}  # By sender, oldest first.
        self._replied: dict[str, float] = {}
        self._guesses: dict[str, deque[float]] = {}
        self._handled: deque[tuple[str, Any, str]] = deque(maxlen=100)
        self._paused = {CHAT: 0.0, BULK: 0.0}  # Until when, once airtime was refused.
        # Deliveries.
        self._kept: set[int] = set()  # Messages kept since the start, so by this clock.
        self._seen: set[str] = set()  # Nodes just heard.
        self._seen_try: dict[str, float] = {}
        self._now: set[str] = set()  # People to try without waiting for a set time.
        self._trying: dict[str, float] = {}  # Until when a confirmation is waited for.
        self._hold: dict[str, float] = {}  # No timed try before this.
        self._ids: OrderedDict[str, int] = OrderedDict()  # banshee-v's id to the message's.
        self._early: deque[str] = deque(maxlen=MAX_IDS)  # Confirmed before the send returned.
        # Done, and still to be written down: a disk that is full must not send them again.
        self._confirmed: set[int] = set()
        self._told: set[int] = set()
        self._expire_at = 0.0

    async def run(self) -> None:
        """Until cancelled; TurnedAwayError if banshee-v will not have it."""
        async with aiohttp.ClientSession(headers=self._headers, timeout=ASK_LIMIT) as http:
            tasks = [
                asyncio.create_task(self._listen(http)),
                asyncio.create_task(self._work(http)),
            ]
            try:
                await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in tasks:
                    if task.done():
                        task.result()
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

    # What comes in.

    async def _listen(self, http: aiohttp.ClientSession) -> None:
        wait, told = RETRY_S, False
        while True:
            began = time.monotonic()
            try:
                async with http.ws_connect(f"{self._url}/v1/events", heartbeat=30) as events:
                    await events.send_json({"subscribe": TOPICS})
                    async for event in events:
                        if event.type != aiohttp.WSMsgType.TEXT:
                            continue
                        if await self._take(http, event.data):
                            log.info("connected to banshee-v")
                            told = False
            except aiohttp.WSServerHandshakeError as err:
                if why := _refusal(err.status):
                    raise TurnedAwayError(why) from None
            except (aiohttp.ClientError, OSError, TimeoutError):
                pass
            if not told:
                log.warning("no connection to banshee-v; trying until there is one")
                told = True
            if time.monotonic() - began > RETRY_MOST_S:
                wait = RETRY_S
            await asyncio.sleep(wait)
            wait = min(wait * 2, RETRY_MOST_S)

    async def _take(self, http: aiohttp.ClientSession, data: str) -> bool:
        """True for banshee-v's answer to the subscription."""
        try:
            event = json.loads(data)
        except ValueError:
            return False
        if not isinstance(event, dict):
            return False
        kind, sender, text = event.get("type"), event.get("from"), event.get("text")
        if kind == "error":
            raise TurnedAwayError("this banshee-v is too old: it cannot say what was delivered")
        if kind == "delivered" and isinstance(event.get("id"), str):
            self._on_delivered(event["id"])
        elif kind == "advert" and isinstance(sender, str):
            self._seen.add(sender)
        elif kind == "message" and isinstance(sender, str) and isinstance(text, str):
            this = (sender, event.get("time"), text)
            if this not in self._handled:  # A phone that heard no confirmation sends it again.
                self._handled.append(this)
                self._seen.add(sender)
                await self._heard(http, sender, str(event.get("name") or ""), text)
        self._wake.set()
        return kind == "subscribed"

    async def _heard(self, http: aiohttp.ClientSession, sender: str, name: str, text: str) -> None:
        command = commands.read(text)
        waiting = self._replies.get(sender, ())
        # These are always done, and answered, whatever the limit.
        if isinstance(command, Cancel | NoMail | YesMail):
            answer = self._at_once(command, sender)
            if answer not in waiting:
                self._answer(sender, answer)
            return
        if not waiting and len(self._replies) >= MAX_SENDERS:
            return
        if isinstance(command, To):  # Never dropped unheard, as its sender would think it kept.
            if len(waiting) < MAX_REPLIES:
                self._answer(sender, await self._leave(http, sender, name, command.rest))
            return
        if waiting or self._due_in(sender) > 0:
            return
        if isinstance(command, Unknown) and not self._may_guess(sender):
            return
        if isinstance(command, Help | Unknown):
            self._answer(sender, commands.HELP)
        elif self._has_mail(sender):
            self._now.add(sender)
        else:
            self._answer(sender, commands.NO_MAIL)

    def _answer(self, sender: str, text: str) -> None:
        self._replies.setdefault(sender, deque()).append(text)

    def _at_once(self, command: Cancel | NoMail | YesMail, sender: str) -> str:
        try:
            if isinstance(command, NoMail):
                self._mail.refuse(sender)
                return commands.REFUSED
            if isinstance(command, YesMail):
                self._mail.accept(sender)
                return commands.TAKEN
            gone = self._mail.cancel(sender)
        except OSError as err:
            return self._trouble(err)
        if not gone:
            return commands.NOTHING_TO_CANCEL
        return commands.cancelled(len(gone), any(message.tried is not None for message in gone))

    async def _leave(self, http: aiohttp.ClientSession, sender: str, name: str, rest: str) -> str:
        """AC3, AC4, AC8."""
        try:
            async with http.get(f"{self._url}/v1/contacts") as answer:
                answer.raise_for_status()
                nodes: list[dict[str, str]] = (await answer.json())["contacts"]
        except (aiohttp.ClientError, OSError, TimeoutError):
            return commands.TROUBLE
        found = commands.find(rest, nodes)
        others = tuple(node for node in found.nodes if node[0] != sender)
        if not others:
            return commands.SELF if found.nodes else commands.not_found(found.asked)
        if len(others) > 1:
            return commands.several(commands.Found(found.asked, found.message, others))
        if len(found.message.encode()) > commands.MAX_MAIL_BYTES:
            return commands.too_long(found.message)
        ((to, to_name),) = others
        try:
            message = self._mail.keep(sender, commands.cut(name), to, to_name, found.message)
        except RefusedError as why:
            return {
                "refusing": commands.cannot_be_left(to, to_name),
                "person": commands.their_box_is_full(to, to_name),
                "sender": commands.you_have_enough(MAX_FROM_ONE),
            }.get(str(why), commands.FULL)
        except OSError as err:
            return self._trouble(err)
        self._kept.add(message.id)
        return commands.kept(to, to_name)

    def _has_mail(self, person: str) -> bool:
        try:
            return any(message.to == person for message in self._mail.box().messages)
        except OSError as err:
            self._trouble(err)
            return False

    @staticmethod
    def _trouble(err: OSError) -> str:
        log.error("the mail file could not be used: %s", err.strerror or type(err).__name__)
        return commands.TROUBLE

    def _due_in(self, sender: str) -> float:
        now = self._clock()
        self._replied = {who: at for who, at in self._replied.items() if now - at < EVERY_S}
        return self._replied[sender] + EVERY_S - now if sender in self._replied else 0.0

    def _may_guess(self, sender: str) -> bool:
        now = self._clock()
        self._guesses = {w: t for w, t in self._guesses.items() if now - t[-1] < HOUR_S}
        times = self._guesses.setdefault(sender, deque(maxlen=MAX_GUESSES))
        if len(times) == MAX_GUESSES and now - times[0] < HOUR_S:
            return False
        times.append(now)
        return True

    def _on_delivered(self, given: str) -> None:
        number = self._ids.pop(given, None)
        if number is None:
            self._early.append(given)
        else:
            self._confirmed.add(number)

    # What goes out: one send at a time, answers first.

    async def _work(self, http: aiohttp.ClientSession) -> None:
        while True:
            self._wake.clear()
            try:
                if await self._one(http):
                    continue
            except (aiohttp.ClientError, TimeoutError, ValueError):
                self._pause(None, CHAT, BULK)
            except OSError as err:
                self._trouble(err)
                await asyncio.sleep(BUSY_WAIT_S)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), CHECK_S)

    def _pause(self, wait_s: float | None, *classes: str) -> None:
        wait = max(LEAST_WAIT_S, float(wait_s)) if wait_s else BUSY_WAIT_S
        for name in classes:
            self._paused[name] = self._clock() + wait

    async def _one(self, http: aiohttp.ClientSession) -> bool:
        """Do the next thing that is due; False if there is none."""
        now = self._clock()
        if now >= self._paused[CHAT]:
            for sender in self._replies:
                if self._due_in(sender) <= 0:
                    await self._reply(http, sender)
                    return True
        self._write_down()
        box = self._mail.box()
        if now >= self._paused[CHAT]:
            for notice in box.notices:
                if notice.id not in self._told and self._due_in(notice.to) <= 0:
                    await self._tell(http, notice)
                    return True
        if now >= self._paused[BULK]:
            message = self._next(box)
            if message is not None:
                await self._deliver(http, message)
                return True
        return False

    def _write_down(self) -> None:
        now = self._clock()
        offset = self._wall() - now
        if abs(offset - self._offset) > CLOCK_JUMP_S:  # A system without a clock learnt the time.
            self._mail.shift(self._kept, offset - self._offset)
            self._offset = offset
        for number in list(self._confirmed):
            message = self._mail.delivered(number)
            self._confirmed.discard(number)
            if message is not None:  # They are there: whatever else waits for them can follow.
                self._trying.pop(message.to, None)
                self._hold.pop(message.to, None)
                self._now.add(message.to)
        for notice in list(self._told):
            self._mail.told(notice)
            self._told.discard(notice)
        if now >= self._expire_at:
            self._mail.expire()
            self._expire_at = now + EXPIRE_EVERY_S

    async def _reply(self, http: aiohttp.ClientSession, sender: str) -> None:
        texts = self._replies[sender]
        if await self._say(http, sender, texts[0]):
            texts.popleft()
            if not texts:
                del self._replies[sender]

    async def _tell(self, http: aiohttp.ClientSession, notice: Notice) -> None:
        words = commands.delivered if notice.delivered else commands.given_up
        if await self._say(http, notice.to, words(notice.about, notice.about_name)):
            self._told.add(notice.id)

    async def _say(self, http: aiohttp.ClientSession, to: str, text: str) -> bool:
        """True when done with: sent, or it never can be."""
        status, _ = await self._post(http, {"to": to, "text": text}, CHAT)
        if status == 200:
            self._replied[to] = self._clock()
        elif status is None:
            return False
        else:
            # Not the reason banshee-v gives: it is about a person's message.
            log.warning("a reply could not be sent (%d) and was dropped", status)
        return True

    def _next(self, box: Box) -> Message | None:
        """AC5: the oldest message for someone who is due a try."""
        now, wall = self._clock(), self._wall()
        waiting: dict[str, list[Message]] = {}
        for message in box.messages:
            if message.id not in self._confirmed:
                waiting.setdefault(message.to, []).append(message)
        self._seen_try = {who: at for who, at in self._seen_try.items() if now - at < HOUR_S}
        for person in self._seen & waiting.keys():
            if person not in self._seen_try:
                self._seen_try[person] = now
                self._now.add(person)
        self._seen.clear()
        self._now &= waiting.keys()
        for of_whom in (self._trying, self._hold):
            for person in [who for who, until in of_whom.items() if until <= now]:
                del of_whom[person]
        for person, messages in waiting.items():
            if person in self._trying:
                continue
            timed = person not in self._hold and any(message.due(wall) for message in messages)
            if person in self._now or timed:
                return messages[0]
        return None

    async def _deliver(self, http: aiohttp.ClientSession, message: Message) -> None:
        text = commands.letter(message.sender, message.sender_name, message.at, message.text)
        status, answer = await self._post(http, {"to": message.to, "text": text}, BULK)
        if status is None:
            return  # No airtime: it was not a try.
        now = self._clock()
        self._now.discard(message.to)
        self._hold[message.to] = now + GAP_S
        if status == 200:
            held = answer.get("result") == "held"  # It may go up to a minute later.
            self._trying[message.to] = now + CONFIRM_S * (2 if held else 1)
            given = str(answer.get("id"))
            if given in self._early:
                self._confirmed.add(message.id)
            else:
                self._ids[given] = message.id
                while len(self._ids) > MAX_IDS:
                    self._ids.popitem(last=False)
        else:
            log.warning("a message could not be sent (%d); it is kept for the next try", status)
        try:
            self._mail.tried(message.to)
        except OSError:
            self._hold[message.to] = now + HOUR_S  # Or it would go every few minutes.
            raise

    async def _post(
        self, http: aiohttp.ClientSession, body: dict[str, str], name: str
    ) -> tuple[int | None, dict[str, Any]]:
        """The status and answer; None for the status when it must wait for airtime."""
        async with http.post(f"{self._url}/v1/messages", json={**body, "class": name}) as answer:
            status = answer.status
            if status in (401, 403, 410):
                raise TurnedAwayError(_refusal(status))
            if status == 500:
                self._pause(None, name)
                return None, {}
            said: dict[str, Any] = await answer.json() if status in (200, 429, 503) else {}
            if status in (429, 503):
                self._pause(said.get("wait_s"), name)
                return None, {}
            return status, said
