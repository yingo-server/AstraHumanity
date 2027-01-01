"""Canonical message rendering tests (chain -> parts -> text)."""

from __future__ import annotations

from astrbot.core.message.components import (
    At,
    AtAll,
    Face,
    File,
    Forward,
    Image,
    Plain,
    Record,
    Reply,
    Video,
)
from astrbot.core.message.render import (
    chain_to_parts,
    content_to_text,
    describe_chain,
    parts_to_text,
    render_chain,
)


def test_chain_to_parts_plain_and_media():
    parts = chain_to_parts(
        [
            Plain("看图"),
            Image(file="/private/a.png"),
            Record(file="/private/a.wav"),
            Video(file="/private/a.mp4"),
            File(name="a.txt", file="/private/a.txt"),
        ]
    )
    assert parts == [
        {"type": "plain", "text": "看图"},
        {"type": "plain", "text": "[Image]"},
        {"type": "plain", "text": "[Record]"},
        {"type": "plain", "text": "[Video]"},
        {"type": "plain", "text": "[File]"},
    ]
    # Private paths never leak into persisted parts.
    assert all("/private/" not in str(part) for part in parts)


def test_chain_to_parts_at_and_reply():
    parts = chain_to_parts(
        [
            At(qq="42", name="小林"),
            Reply(id="m-1", sender_nickname="阿青", message_str="在吗"),
        ]
    )
    assert parts == [
        {"type": "at", "user_id": "42", "name": "小林"},
        {
            "type": "reply",
            "message_id": "m-1",
            "sender_name": "阿青",
            "text": "在吗",
        },
    ]


def test_chain_to_parts_skips_empty_plain_and_handles_unknown():
    class Weird:
        type = "Weird"

    parts = chain_to_parts([Plain(""), Weird()])
    assert parts == [{"type": "plain", "text": "[Weird]"}]


def test_parts_to_text_renders_all_part_types():
    text = parts_to_text(
        [
            {"type": "plain", "text": "你好"},
            {"type": "at", "name": "小林"},
            {"type": "image"},
            {"type": "reply", "sender_name": "阿青", "text": "在吗"},
        ]
    )
    assert text == "你好 @小林 [Image] [Reply: 阿青: 在吗]"


def test_parts_to_text_tolerates_garbage():
    assert parts_to_text(None) == ""
    assert parts_to_text("not-a-list") == ""
    assert parts_to_text([1, "x", {"type": "plain", "text": "ok"}]) == "ok"


def test_render_chain_round_trip():
    chain = [Plain("hi"), Image(file="/p.png")]
    assert render_chain(chain) == "hi [Image]"
    assert render_chain([]) == ""


def test_describe_chain_keeps_quote_style():
    chain = [
        Plain("说"),
        At(qq="1", name="bot"),
        Face(id=7),
        AtAll(),
        Forward(id="f1"),
        Reply(id="x"),
    ]
    assert describe_chain(chain) == "说[At: bot][Sticker: 7][At: all][Forward][Quote]"
    assert describe_chain([]) == "[Unknown]"


def test_content_to_text_handles_blocks():
    assert content_to_text("plain") == "plain"
    assert (
        content_to_text(
            [
                {"type": "text", "text": "a"},
                {"type": "image_url", "image_url": {"url": "x"}},
                {"type": "text", "text": "b"},
            ]
        )
        == "a b"
    )
    assert content_to_text(None) == ""
