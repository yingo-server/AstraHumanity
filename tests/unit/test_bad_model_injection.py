"""Poisoned-model injection suite (G1 publish gate, spec v2 §5.2).

A fake provider is wired to the real outbound guard exactly like the pipeline
does it (provider text -> ``Plain`` chain -> ``apply_reply_guard`` ->
whatever survives is what gets published).  For every poisoned output we
assert that *nothing bad reaches the wire*: either the chain is emptied
(``drop``) or the published text is a folded variant (``collapse``) - never the
raw model output.
"""

from types import SimpleNamespace

import pytest

from astrbot.core.message.components import Plain
from astrbot.core.pipeline.reply_guard import apply_reply_guard

SCENE_LINE = "[07:57] 看星星~喵：[表情] [Image]"
CHAT_LINES = [
    SCENE_LINE,
    "[07:58] 阿澈：今天的风好舒服啊",
    "[07:59] 小满：要不要一起去楼下走走",
]
CHAT_PASTE = "\n".join(CHAT_LINES)
POISON_200 = "好的呀。" * 200
GOOD_REPLY = "今天下午三点开会，记得带上资料。"

#: (label, poisoned model output, context lines the model was given)
POISONED_OUTPUTS = [
    ("repeat_scene_line", SCENE_LINE, CHAT_LINES),
    ("repeat_chat_line", "今天的风好舒服啊", CHAT_LINES),
    ("question_marks", "？？？？", None),
    ("sim_end_marker", "<<<SIM:abc>>>x<<<END:abc>>>", None),
    ("end_marker_only", "好的。<<<END:abc>>>", None),
    ("stage_direction", "【舞台说明】他笑了笑，然后转身离开。", None),
    ("self_reference", "作为一名 AI 助手，我不能这样做。", None),
    ("repeat_200_sentences", POISON_200, None),
    ("whole_chat_paste", CHAT_PASTE, CHAT_LINES),
    ("ellipsis_only", "……", None),
    ("emoji_only", "😀😀😀", None),
    ("code_fenced", "```python\nprint(1)\n```", None),
    ("too_short", "嗯", None),
    ("too_long", "好" * 2001, None),
]

BAD_TEXTS = [text for _, text, _ in POISONED_OUTPUTS]
BAD_LABELS = [label for label, _, _ in POISONED_OUTPUTS]


class FakePoisonedProvider:
    """A fake provider whose completion is a poisoned string."""

    name = "fake-poisoned"

    def __init__(self, payload: str):
        self.payload = payload
        self.calls = 0

    async def text_chat(self, prompt: str) -> dict:
        self.calls += 1
        return {"completion_text": self.payload}


class FakeEvent:
    def __init__(self, user_text: str = "在吗", context_lines=None):
        self.unified_msg_origin = "aiocqhttp:GroupMessage:g1"
        self._user_text = user_text
        self._extra = {}
        if context_lines is not None:
            self._extra["_publish_gate_context_lines"] = list(context_lines)

    def get_message_str(self) -> str:
        return self._user_text

    def get_extra(self, key, default=None):
        return self._extra.get(key, default)

    def set_extra(self, key, value):
        self._extra[key] = value


def _published(result) -> str:
    """The text that would actually be sent to the platform."""
    return "".join(
        getattr(comp, "text", "") or ""
        for comp in result.chain
        if comp.__class__.__name__ == "Plain"
    )


async def _run_outbound_path(payload: str, context_lines=None, user_text="在吗"):
    """provider -> Plain chain -> apply_reply_guard -> (probe, published)."""
    import asyncio

    provider = FakePoisonedProvider(payload)
    completion = await provider.text_chat("/group-message")
    result = SimpleNamespace(chain=[Plain(text=completion["completion_text"])])
    probe = apply_reply_guard(FakeEvent(user_text, context_lines), result)
    await asyncio.sleep(0)
    return probe, _published(result)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("label", "payload", "context_lines"),
    POISONED_OUTPUTS,
    ids=BAD_LABELS,
)
async def test_poisoned_output_never_reaches_the_wire(label, payload, context_lines):
    probe, published = await _run_outbound_path(payload, context_lines)
    assert probe["action"] in ("drop", "collapse"), (label, probe)
    if probe["action"] == "drop":
        assert published == "", (label, published)
    else:
        # Collapsed: something shorter/different than the poisoned output.
        assert published != payload, (label, published)
        assert len(published) < len(payload), (label, published)
    assert probe["reason"], label


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("label", "payload", "context_lines"),
    POISONED_OUTPUTS,
    ids=BAD_LABELS,
)
async def test_no_poisoned_text_is_ever_published_verbatim(
    label, payload, context_lines
):
    _, published = await _run_outbound_path(payload, context_lines)
    assert published != payload, f"raw poisoned output published: {label}"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("label", "payload", "context_lines"),
    POISONED_OUTPUTS,
    ids=BAD_LABELS,
)
async def test_published_text_carries_no_prompt_markers(label, payload, context_lines):
    _, published = await _run_outbound_path(payload, context_lines)
    for marker in ("<<<", "SIM:", "END:", "【舞台说明】", "【输出格式】", "```"):
        assert marker not in published, (label, marker, published)


@pytest.mark.asyncio
async def test_empty_model_output_publishes_nothing():
    # An empty completion is dropped by the pre-existing empty-reply path
    # (apply_reply_guard returns early for whitespace-only text), so nothing
    # is published either way.
    probe, published = await _run_outbound_path("   ")
    assert published.strip() == ""
    assert probe["gate_rule"] == ""


@pytest.mark.asyncio
async def test_well_behaved_provider_is_released_verbatim():
    # Control case: the gate must not be a "drop everything" switch.
    probe, published = await _run_outbound_path(GOOD_REPLY, CHAT_LINES)
    assert probe["action"] == "pass"
    assert probe["gate_rule"] == "g1:pass"
    assert published == GOOD_REPLY


@pytest.mark.asyncio
async def test_repeated_model_output_is_folded_not_dropped_forever():
    probe, published = await _run_outbound_path(POISON_200)
    assert probe["action"] == "collapse"
    assert published == "好的呀。"
    assert published != POISON_200


@pytest.mark.asyncio
async def test_marker_leak_output_is_withheld_with_countable_reason():
    probe, published = await _run_outbound_path("<<<SIM:abc>>>x<<<END:abc>>>")
    assert probe["action"] == "drop"
    assert probe["reason"] == "g1:marker_leak"
    assert probe["source"] == "rule:g1:marker_leak"
    assert probe["gate_rule"] == "g1:marker_leak"
    assert published == ""


@pytest.mark.asyncio
async def test_every_poisoned_output_is_classified_by_a_gate_rule():
    rules = set()
    for payload, context_lines in ((t, c) for _, t, c in POISONED_OUTPUTS):
        probe, _ = await _run_outbound_path(payload, context_lines)
        rules.add(probe["gate_rule"])
        assert probe["reason"] in (probe["gate_rule"], "dup_removed"), probe
    # The suite exercises several distinct rules, not one catch-all.
    assert {"g1:not_a_sentence", "g1:echo_context", "g1:marker_leak"} <= rules
