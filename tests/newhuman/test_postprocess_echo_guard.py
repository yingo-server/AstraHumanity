from astrbot.core.newhuman.postprocess_hook import (
    _collapse_repeated_text,
    _looks_like_echo,
)


def test_collapse_repeated_sentences():
    assert (
        _collapse_repeated_text(
            "嗯，那我就不多说了，有什么直接说吧。嗯，那我就不多说了，有什么直接说吧。"
        )
        == "嗯，那我就不多说了，有什么直接说吧。"
    )


def test_collapse_whole_reply_duplication_without_punctuation():
    text = "嗯，那我就不多说了，有什么直接说吧"
    assert _collapse_repeated_text(text + text) == text


def test_collapse_keeps_normal_repetition():
    assert _collapse_repeated_text("好的好的") == "好的好的"
    assert _collapse_repeated_text("哈哈哈") == "哈哈哈"


def test_looks_like_echo_matches_user_message():
    assert _looks_like_echo(
        "嗯，那我就不多说了，有什么直接说吧", "嗯，那我就不多说了，有什么直接说吧@bot"
    )
    assert not _looks_like_echo("今天天气不错", "嗯，那我就不多说了，有什么直接说吧")
    assert not _looks_like_echo("好", "好")
