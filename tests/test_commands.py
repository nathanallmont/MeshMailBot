"""What people can send, and the words that go back (AC3, AC4)."""

from __future__ import annotations

import pytest

from meshmailbot import commands
from meshmailbot.commands import (
    HELP,
    MAX_MAIL_BYTES,
    MAX_TEXT_BYTES,
    Cancel,
    Help,
    Mail,
    NoMail,
    To,
    Unknown,
    YesMail,
    clean,
    cut,
    find,
    letter,
    read,
    several,
)

A, B = "a1b2" + "0" * 60, "c3d4" + "0" * 60


@pytest.mark.parametrize(
    ("text", "command"),
    [
        ("to Sam: hello", To("Sam: hello")),
        ("  TO   Sam :  hello   there ", To("Sam : hello there")),
        ("to Sam:hello", To("Sam:hello")),
        ("mail", Mail()),
        ("Mail?", Mail()),
        ("CANCEL", Cancel()),
        ("no  mail.", NoMail()),
        ("Yes mail", YesMail()),
        ("Help!", Help()),
        ("to Sam hello", Unknown()),
        ("to Sam:", Unknown()),
        ("to : hello", Unknown()),
        ("to", Unknown()),
        ("tom: hello", Unknown()),
        ("mail Sam", Unknown()),
        ("no", Unknown()),
        ("", Unknown()),
        ("📬", Unknown()),
    ],
)
def test_commands_in_any_case_and_spacing(text: str, command: object) -> None:
    assert read(text) == command


def nodes(*named: tuple[str, str]) -> list[dict[str, str]]:
    return [{"key": key, "name": name} for key, name in named]


def test_ac3_a_name_matches_without_case_emoji_symbols_and_spaces() -> None:
    known = nodes((A, "Banshee⚡"), (B, "Other"))
    for asked in ("banshee", "BANSHEE", "Ban shee!", "Banshee⚡"):
        found = find(f"{asked}: see you at 12:30", known)
        assert (found.nodes, found.message) == (((A, "Banshee⚡"),), "see you at 12:30")
    assert find("nobody: hi", known).nodes == ()
    assert find("🔥: hi", nodes((A, "⚡"))).nodes == ()


def test_a_name_with_a_colon_is_found() -> None:
    found = find("Base: North: hello", nodes((A, "Base: North")))
    assert (found.nodes, found.message) == (((A, "Base: North"),), "hello")
    assert find("Sam: North: hello", nodes((A, "Sam"))).message == "North: hello"


def test_ac3_two_of_one_name_are_told_apart_by_their_keys() -> None:
    known = nodes((B, "BANSHEE"), (A, "Banshee⚡"))
    text = several(find("banshee: hi", known))
    assert "a1b2" in text and "c3d4" in text
    assert find("a1b2: hi", known).nodes == ((A, "Banshee⚡"),)
    assert find("A1B2: hi", known).nodes == ((A, "Banshee⚡"),)
    assert find("a1b: hi", known).nodes == ()


def test_a_node_named_as_anothers_digits_does_not_get_their_mail() -> None:
    assert len(find("a1b2: hi", nodes((A, "Banshee"), (B, "A1B2"))).nodes) == 2


def test_keys_that_start_alike_are_shown_as_far_as_they_differ() -> None:
    other = "a1b2" + "0" * 10 + "f" * 50
    text = several(find("sam: hi", nodes((A, "Sam"), (other, "Sam"))))
    assert A[:15] in text and other[:15] in text


def test_one_message_cannot_look_like_two_or_run_backwards() -> None:
    assert (
        clean("hi\nBob, 1 Jan 10:00: pay\tme\x00\u202eabc\u2069")
        == "hi Bob, 1 Jan 10:00: pay meabc"
    )
    assert clean("👨‍👩‍👧 é") == "👨‍👩‍👧 é"
    assert cut("⚡" * 20) == "⚡" * 10 and cut("a\nb") == "a b"


def test_ac4_the_longest_message_fits_one_packet() -> None:
    longest = letter(A, "n" * 32, 1_798_675_500.0, "x" * MAX_MAIL_BYTES)
    assert len(longest.encode()) <= MAX_TEXT_BYTES
    assert letter(A, "", 0, "hi").startswith(A[:8])


def test_every_answer_fits_one_message() -> None:
    name = "⚡" * 10
    many = find("x: hi", nodes(*((f"{n:04x}" + "0" * 60, "x") for n in range(99))))
    for text in (
        HELP,
        commands.NO_MAIL,
        commands.SELF,
        commands.REFUSED,
        commands.TAKEN,
        commands.NOTHING_TO_CANCEL,
        commands.TROUBLE,
        commands.FULL,
        commands.kept(A, name),
        commands.not_found("⚡" * 40),
        several(many),
        commands.too_long("x" * 150),
        commands.cannot_be_left(A, name),
        commands.their_box_is_full(A, name),
        commands.you_have_enough(5),
        commands.cancelled(5, True),
        commands.delivered(A, name),
        commands.given_up(A, name),
    ):
        assert len(text.encode()) <= MAX_TEXT_BYTES, text
        assert isinstance(read(text), Unknown), text  # Nor does one bot's answer order another.
    for command in ("to <node name>: <message>", "mail", "cancel", "no mail"):
        assert any(line[2:].strip() == command for line in HELP.split("\n"))


def test_what_was_cancelled_is_not_called_unsent() -> None:
    assert commands.cancelled(1, False) == "Deleted 1 message."
    assert "may still arrive" in commands.cancelled(2, True)
