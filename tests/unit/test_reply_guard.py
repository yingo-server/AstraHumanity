from types import SimpleNamespace

from astrbot.core.message.components import Plain
from astrbot.core.pipeline import reply_guard as reply_guard_module
from astrbot.core.pipeline.reply_guard import (
    apply_reply_guard,
    collapse_repeated_text,
    is_echo_of_user,
    pending_probe_tasks,
    reply_guard_settings,
    schedule_reply_guard_probe,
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


def _long_distinct_reply(count: int = 40) -> str:
    """A legitimate long reply (well over 300 chars) with no repeats."""
    return "".join(f"第{i}段内容不一样。" for i in range(count))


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
    # Sentence-level dedupe now runs on replies of any length, so the old
    # "60 identical sentences" fixture is no longer a *legit* reply: it is one
    # sentence repeated 60 times and is expected to fold down to a single one
    # (see test_collapse_identical_sentences_in_long_reply_fold_to_one).
    # What must stay untouched is a long reply whose sentences differ.
    text = _long_distinct_reply()
    assert len(text) > 300
    cleaned, changed = collapse_repeated_text(text)
    assert not changed and cleaned == text


def test_collapse_identical_sentences_in_long_reply_fold_to_one():
    # Boundary: a run of identical sentences collapses to exactly one, also
    # when the reply is longer than the old 300-char cutoff.
    text = "第一段内容。" * 60
    assert len(text) > 300
    cleaned, changed = collapse_repeated_text(text)
    assert changed
    assert cleaned == "第一段内容。"


def test_collapse_duplicate_sentence_inside_long_reply():
    # One duplicated sentence buried in a long reply: only the repeat goes,
    # everything else is preserved verbatim.
    parts = [f"第{i}段内容不一样。" for i in range(40)]
    parts.insert(20, parts[19])
    text = "".join(parts)
    assert len(text) > 300
    cleaned, changed = collapse_repeated_text(text)
    assert changed
    assert cleaned == _long_distinct_reply()
    assert len(cleaned) < len(text)


def test_collapse_consecutive_identical_short_sentences_boundary():
    # Deliberate repetition ("哈哈哈。" x5) is the same shape as duplication:
    # the guard keeps exactly one and flags a change.
    cleaned, changed = collapse_repeated_text("哈哈哈。" * 5)
    assert changed and cleaned == "哈哈哈。"
    # A single sentence, or the same laughter separated by other text, is not
    # consecutive and must not be touched.
    assert collapse_repeated_text("哈哈哈。") == ("哈哈哈。", False)
    kept = "哈哈哈。好的。哈哈哈。"
    assert collapse_repeated_text(kept) == (kept, False)


def test_apply_reply_guard_collapses_duplicate_in_long_reply():
    parts = [f"第{i}段内容不一样。" for i in range(40)]
    parts.insert(20, parts[19])
    long_text = "".join(parts)
    result = SimpleNamespace(chain=[_plain(long_text)])
    probe = apply_reply_guard(_event("在吗"), result)
    assert probe["dup_removed"] is True
    assert result.chain[0].text == _long_distinct_reply()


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


def test_schedule_probe_keeps_strong_reference_and_cleans_up():
    """The probe task is referenced while in flight and dropped when done."""
    import asyncio
    import gc
    import weakref

    gate = asyncio.Event()
    started = asyncio.Event()
    calls: list = []

    async def fake_record(db_helper, event, probe):
        calls.append((db_helper, event, probe))
        started.set()
        await gate.wait()

    original = reply_guard_module.record_reply_guard_probe
    reply_guard_module.record_reply_guard_probe = fake_record
    try:

        async def main():
            event = _event("在吗")
            probe = {"length": 12, "action": "pass"}
            task = schedule_reply_guard_probe(object(), event, probe)
            assert task is not None
            assert task in pending_probe_tasks()
            ref = weakref.ref(task)
            del task
            await started.wait()
            gc.collect()
            # Still referenced by the module-level set: GC cannot drop it.
            assert ref() is not None
            assert len(pending_probe_tasks()) == 1
            gate.set()
            await ref()
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            assert not pending_probe_tasks()
            assert len(calls) == 1
            assert calls[0][2] is probe

        asyncio.run(main())
    finally:
        reply_guard_module.record_reply_guard_probe = original
    assert not pending_probe_tasks()


def test_schedule_probe_skips_when_db_helper_missing():
    import asyncio

    async def main():
        assert schedule_reply_guard_probe(None, _event("在吗"), {"length": 1}) is None
        assert not pending_probe_tasks()

    asyncio.run(main())
