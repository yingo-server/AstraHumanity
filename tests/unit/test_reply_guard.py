from types import SimpleNamespace

from astrbot.core.message.components import Plain
from astrbot.core.pipeline.reply_guard import (
    apply_reply_guard,
    collapse_repeated_text,
    is_echo_of_user,
)


def _event(user_text: str):
    store = {}
    return SimpleNamespace(
        unified_msg_origin="aiocqhttp:GroupMessage:g1",
        get_message_str=lambda: user_text,
        set_extra=lambda k, v: store.__setitem__(k, v),
    )


def _plain(text: str):
    return Plain(text=text)


def test_collapse_duplicate_sentence():
    text = "嗯，那我就不多说了，有什么直接说吧。嗯，那我就不多说了，有什么直接说吧。"
    cleaned, changed = collapse_repeated_text(text)
    assert changed
    assert cleaned == "嗯，那我就不多说了，有什么直接说吧。"


def test_collapse_whole_reply_without_punctuation():
    text = "嗯，那我就不多说了，有什么直接说吧"
    cleaned, changed = collapse_repeated_text(text + text)
    assert changed and cleaned == text


def test_collapse_keeps_legit_long_reply():
    text = "第一段内容。" * 60
    cleaned, changed = collapse_repeated_text(text)
    assert not changed and cleaned == text


def test_apply_reply_guard_sets_probe_and_fixes_chain():
    result = SimpleNamespace(chain=[_plain("好的。好的。")])
    probe = apply_reply_guard(_event("在吗"), result)
    assert probe["dup_removed"] is True
    assert result.chain[0].text == "好的。"


def test_apply_reply_guard_flags_echo():
    result = SimpleNamespace(chain=[_plain("嗯，那我就不多说了，有什么直接说吧")])
    probe = apply_reply_guard(_event("嗯，那我就不多说了，有什么直接说吧@bot"), result)
    assert probe["echo"] is True
    assert not is_echo_of_user("嗯，那我就不多说了，有什么直接说吧", "今天天气怎么样")
