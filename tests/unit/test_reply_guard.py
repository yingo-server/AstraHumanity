from types import SimpleNamespace

from astrbot.core.message.components import Plain
from astrbot.core.pipeline.reply_guard import (
    apply_reply_guard,
    collapse_repeated_text,
    is_echo_of_user,
    reply_guard_settings,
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


ECHO_REPLY = "嗯，那我就不多说了，有什么直接说吧"
ECHO_USER = "嗯，那我就不多说了，有什么直接说吧@bot"


def test_echo_default_policy_flags_but_keeps_the_reply():
    result = SimpleNamespace(chain=[_plain(ECHO_REPLY)])
    probe = apply_reply_guard(_event(ECHO_USER), result)
    assert probe["echo"] is True
    assert probe["action"] == "pass"
    assert probe["reason"] == "echo"
    assert probe["source"] == "rule:pass"
    assert probe["dropped"] is False
    assert result.chain[0].text == ECHO_REPLY


def test_echo_drop_policy_withholds_the_reply():
    result = SimpleNamespace(chain=[_plain(ECHO_REPLY)])
    probe = apply_reply_guard(_event(ECHO_USER), result, echo_action="drop")
    assert probe["action"] == "drop"
    assert probe["reason"] == "echo"
    assert probe["dropped"] is True
    assert probe["source"] == "rule:echo_drop"
    assert result.chain == []


def test_unknown_echo_policy_falls_back_to_pass():
    result = SimpleNamespace(chain=[_plain(ECHO_REPLY)])
    probe = apply_reply_guard(_event(ECHO_USER), result, echo_action="explode")
    assert probe["action"] == "pass"
    assert probe["dropped"] is False


def test_duplicate_collapse_wins_over_pass():
    result = SimpleNamespace(chain=[_plain("好的。好的。")])
    probe = apply_reply_guard(_event("在吗"), result)
    assert probe["action"] == "collapse"
    assert probe["source"] == "rule:dup_collapse"
    assert probe["dropped"] is False


def test_whitespace_only_reply_is_not_judged():
    result = SimpleNamespace(chain=[_plain("   ")])
    probe = apply_reply_guard(_event("在吗"), result)
    assert probe["action"] == "pass"  # no plain text at all -> nothing to judge


def test_reply_guard_settings_defaults_and_overrides():
    assert reply_guard_settings(None) == {"enable": True, "echo_action": "pass"}
    assert reply_guard_settings({}) == {"enable": True, "echo_action": "pass"}
    assert reply_guard_settings(
        {"newhuman": {"reply_guard": {"enable": False, "echo_action": "drop"}}}
    ) == {"enable": False, "echo_action": "drop"}
    # Unknown echo_action / junk shapes fall back to safe defaults.
    assert reply_guard_settings(
        {"newhuman": {"reply_guard": {"echo_action": "explode"}}}
    ) == {"enable": True, "echo_action": "pass"}
    assert reply_guard_settings({"newhuman": {"reply_guard": "junk"}}) == {
        "enable": True,
        "echo_action": "pass",
    }
