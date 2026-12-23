"""What people can send by direct message, and the words that go back."""

from __future__ import annotations

import re
import time
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

MAX_TEXT_BYTES = 160  # MeshCore's limit on a message.
MAX_MAIL_BYTES = 110  # What is left of it beside the sender's node name and the time (AC4).
MAX_NAME_BYTES = 32  # MeshCore's limit on a node name.
KEY_DIGITS = 4  # Of a key, to tell two nodes of one name apart.

HELP = (
    "📬 I keep messages for people who are away. Send:\n"
    "✏ to <node name>: <message>\n"
    "📥 mail\n"
    "❌ cancel\n"
    "🚫 no mail\n"
    "👀 Whoever runs me could read them"
)
NO_MAIL = "No mail for you"
SELF = "That's you! Nothing was kept."
REFUSED = "Done. Nobody can leave you mail. Send 'yes mail' to change that."
TAKEN = "Done. People can leave you mail."
NOTHING_TO_CANCEL = "You have no messages waiting."
TROUBLE = "That did not work. Please try again later."


@dataclass(frozen=True)
class To:
    rest: str  # "<node name>: <message>"; a node's name can hold a colon too.


@dataclass(frozen=True)
class Mail:
    pass


@dataclass(frozen=True)
class Cancel:
    pass


@dataclass(frozen=True)
class NoMail:
    pass


@dataclass(frozen=True)
class YesMail:
    pass


@dataclass(frozen=True)
class Help:
    pass


@dataclass(frozen=True)
class Unknown:
    pass


Command = To | Mail | Cancel | NoMail | YesMail | Help | Unknown
PLAIN: dict[str, Command] = {
    "mail": Mail(),
    "cancel": Cancel(),
    "no mail": NoMail(),
    "yes mail": YesMail(),
    "help": Help(),
}


def read(text: str) -> Command:
    """The command in a message, in any letter case and spacing."""
    words = clean(text)
    plain = " ".join(re.sub(r"\W", " ", words.casefold()).split())
    if plain in PLAIN:
        return PLAIN[plain]
    first, _, rest = words.partition(" ")
    name, colon, message = rest.partition(":")
    if first.casefold() == "to" and name.strip() and colon and message.strip():
        return To(rest)
    return Unknown()


def clean(text: str) -> str:
    """On one line and without hidden direction marks, so that one message cannot look like two
    or be shown backwards."""
    kept = (c for c in text if c.isspace() or unicodedata.category(c) != "Cc")
    return " ".join(re.sub("[\u202a-\u202e\u2066-\u2069]", "", "".join(kept)).split())


def cut(name: str) -> str:
    """A node's name, for showing: MeshCore's length at most, on one line."""
    return clean(name).encode()[:MAX_NAME_BYTES].decode(errors="ignore")


def _alike(node: str) -> str:
    """A node name without letter case, emoji, symbols and spaces, unless it is only those."""
    folded = unicodedata.normalize("NFKC", node).casefold()
    return "".join(c for c in folded if unicodedata.category(c)[0] in "LMN") or folded.strip()


@dataclass(frozen=True)
class Found:
    """Who a message is for, as written, and the nodes that could be."""

    asked: str
    message: str
    nodes: tuple[tuple[str, str], ...]  # Key and name.


def find(rest: str, nodes: Iterable[Mapping[str, str]]) -> Found:
    """The first colon that ends a name we know; else the first there is."""
    known = [(node["key"], cut(node["name"])) for node in nodes]
    colons = [n for n, character in enumerate(rest) if character == ":"]
    first = None
    for colon in colons:
        asked, message = rest[:colon].strip(), rest[colon + 1 :].strip()
        if not asked or not message:
            continue
        found = Found(asked, message, _matching(asked, known))
        if found.nodes:
            return found
        first = first or found
    return first or Found(rest, "", ())


def _matching(asked: str, known: list[tuple[str, str]]) -> tuple[tuple[str, str], ...]:
    """By name, or by the start of a key; both, so that nobody can take another's digits as a
    name and get their mail."""
    alike, digits = _alike(asked), asked.lower()
    by_key = re.fullmatch(rf"[0-9a-f]{{{KEY_DIGITS},64}}", digits) is not None
    return tuple(
        sorted(
            (key, name)
            for key, name in known
            if _alike(name) == alike or (by_key and key.startswith(digits))
        )
    )


def called(key: str, name: str) -> str:
    return name or key[:8]


def kept(key: str, name: str) -> str:
    return (
        f"Kept for {called(key, name)} ({key[:KEY_DIGITS]}). "
        "I'll deliver it when I can reach them, and give up after 7 days."
    )


def not_found(asked: str) -> str:
    return f"I haven't heard a node called {cut(asked)}. Nothing was kept."


def several(found: Found) -> str:
    """Which one? As many digits as tell them apart."""
    keys = [key for key, _ in found.nodes]
    digits = next(
        n for n in range(KEY_DIGITS, 65) if n == 64 or len({k[:n] for k in keys}) == len(keys)
    )
    start = f"There are {len(keys)} called {cut(found.asked)}. Nothing was kept. Send again to one:"
    text = start
    for key in keys:
        if len(f"{text} {key[:digits]}".encode()) > MAX_TEXT_BYTES:
            break
        text += f" {key[:digits]}"
    return text


def too_long(message: str) -> str:
    over = len(message.encode()) - MAX_MAIL_BYTES
    return f"Too long by {over}: at most {MAX_MAIL_BYTES} letters (emoji count as 4 or more)."


def cannot_be_left(key: str, name: str) -> str:
    return f"Mail can't be left for {called(key, name)}. Nothing was kept."


def their_box_is_full(key: str, name: str) -> str:
    return f"{called(key, name)} has too much mail waiting already. Nothing was kept."


def you_have_enough(most: int) -> str:
    return f"You have {most} messages waiting, which is the most. Send 'cancel' to delete them."


FULL = "I'm full. Nothing was kept. Please try again another day."


def cancelled(count: int, on_its_way: bool) -> str:
    what = "1 message" if count == 1 else f"{count} messages"
    return f"Deleted {what}." + (" One I have tried to send may still arrive." * on_its_way)


def delivered(key: str, name: str) -> str:
    return f"Delivered to {called(key, name)}"


def given_up(key: str, name: str) -> str:
    return f"Your message for {called(key, name)} could not be delivered. It is deleted."


def letter(key: str, name: str, at: float, text: str) -> str:
    """The message as its receiver gets it."""
    day = time.localtime(at)
    months = "JanFebMarAprMayJunJulAugSepOctNovDec"
    month = months[day.tm_mon * 3 - 3 : day.tm_mon * 3]
    when = f"{day.tm_mday} {month} {day.tm_hour:02}:{day.tm_min:02}"
    return f"{called(key, name)}, {when}: {text}"
