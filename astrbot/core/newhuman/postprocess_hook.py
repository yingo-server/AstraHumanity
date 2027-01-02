"""Post-processor wiring for role-play replies (dynamic persona layer).

Flow (per requirement):

    candidate reply --(LLM: static prompt ③ + objective notes O)-->
    {"decision": "pass" | "rewrite" | "refuse", "text": "..."}

* ``pass``    -> the candidate is sent unchanged;
* ``rewrite`` -> the cleaned ``text`` replaces the candidate;
* ``refuse``  -> nothing is sent (empty text, unless a refusal message is set).

This module is host-agnostic: :func:`run_postprocess` takes an LLM callable and
can be tested without AstrBot; :func:`postprocess_agent_response` is the thin
adapter called from ``MainAgentHooks.on_llm_response`` (and from the runner for
tool-call intermediate text).

Failure policy (spec v2 §5.3, gate G2): once the dynamic persona layer is
active the review gate is **fail-closed**.  Anything that keeps the reviewer
from producing a usable verdict — reviewer unavailable, timeout, exception,
unparsable verdict, unverifiable reply — refuses the reply.  The legacy
``newhuman.postprocess.on_error`` value ``pass`` is no longer honoured: it is
logged as deprecated and treated as ``refuse``.

Reviewer provider (G2): the gate uses its own provider list
``newhuman.gate.llm.provider_ids`` (ordered, first resolvable wins) so a
generator outage cannot take the reviewer down with it.  When the list is
empty the legacy single value ``newhuman.postprocess.provider_id`` (and then
the turn's provider) is used as before.  Every degradation is visible: it is
logged at WARNING level and appended to the fact ledger as a
``gate_degraded`` fact; each verdict is appended as a ``gate_decision`` fact.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from typing import Any

from ._log import get_logger
from .postprocess import Decision, PostprocessResult, parse_postprocess_result
from .prompts import PromptTemplates
from .render import MAX_CANDIDATE_CHARS, content_to_text, render_repair_user_prompt
from .service import DEFAULT_PERSONA_ID
from .settings import bool_setting, int_setting, newhuman_settings

logger = get_logger(__name__)

# (system_prompt, user_prompt) -> raw model text
LLMCall = Callable[[str, str], Awaitable[str]]

#: Text sent when the post-processor refuses. Empty = stay silent.
REFUSAL_TEXT = ""

#: Upper bound for one reviewer call; a hung reviewer must not freeze the turn.
POSTPROCESS_TIMEOUT = 20.0

#: Second-stage prompt used when the reviewer refuses a reply only because its
#: persona/style is wrong.  A refused reply should be repaired instead of
#: silently dropping the user's answer; refusal still applies if repair fails.
REPAIR_SYSTEM_PROMPT = """你是人格回复改写器。
根据「人格要求摘要」和可选的「审查上下文」（该会话最近的对话记录），把「候选回复」改写成一条符合人格、可以直接发送给用户的聊天回复。
要求：
- 保留候选回复表达的原意和必要信息；
- 必须顺着「审查上下文」里正在进行的对话改写，不得改变指代、称呼、时间和承接关系；
- 完全采用人格的语气、称呼和表达习惯；
- 只输出改写后的聊天正文，不要输出解释、引号、JSON、标题或“改写：”等前缀；
- 如果候选回复包含明显不应发送的内容，无法在不违反安全要求的情况下改写，则只输出：REFUSE。"""
#: Number of candidate segments we are willing to review for long replies.
MAX_REVIEW_SEGMENTS = 8
POSTPROCESS_MAX_ATTEMPTS = 2


class _SkipReview(Exception):
    """Internal marker: candidate already decided (e.g. echo of user input)."""


# --------------------------------------------------------------------------- #
# G2: independent reviewer provider list, fail-closed policy, fact visibility
# --------------------------------------------------------------------------- #

#: Fact kinds written by the LLM review gate (spec v2 §5.3).  Kept local so
#: the newhuman layer stays importable without the host ledger module.
FACT_GATE_DEGRADED = "gate_degraded"
FACT_GATE_DECISION = "gate_decision"
#: ``stage`` column for every gate fact.
GATE_LLM_STAGE = "gate_llm"

#: Decision -> ``gate_decision`` fact action.
_GATE_DECISION_ACTIONS = {
    Decision.PASS: "release",
    Decision.REWRITE: "rewrite",
    Decision.REFUSE: "refuse",
}


def _newhuman_settings_for(star_ctx: Any, event: Any) -> dict[str, Any]:
    """Merged ``newhuman`` settings for the session behind ``event``."""
    config = None
    try:
        get_config = getattr(star_ctx, "get_config", None)
        if callable(get_config):
            config = get_config(
                getattr(event, "unified_msg_origin", None)
                if event is not None
                else None
            )
    except Exception:
        config = None
    return newhuman_settings(config)


def _normalize_provider_ids(raw: Any) -> list[str]:
    """Normalize a provider id list (list, or comma/space separated text)."""
    if raw is None:
        return []
    if isinstance(raw, str):
        items = re.split(r"[\s,;]+", raw)
    elif isinstance(raw, (list, tuple, set)):
        items = [item for item in raw if item is not None]
    else:
        items = []
    out: list[str] = []
    for item in items:
        pid = str(item).strip()
        if pid and pid not in out:
            out.append(pid)
    return out


def _gate_settings(settings: dict[str, Any]) -> tuple[bool, list[str]]:
    """Return ``(gate_enabled, provider_ids)`` from merged newhuman settings."""
    gate = settings.get("gate")
    llm = gate.get("llm") if isinstance(gate, dict) else None
    if not isinstance(llm, dict):
        return False, []
    enabled = bool_setting(llm.get("enabled"), False)
    return enabled, _normalize_provider_ids(llm.get("provider_ids"))


def gate_provider_ids_from_settings(settings: dict[str, Any]) -> list[str]:
    """Ordered reviewer provider ids (G2), with legacy single-value fallback.

    ``newhuman.gate.llm.provider_ids`` wins; when it is empty the legacy
    ``newhuman.postprocess.provider_id`` single value is used so existing
    configurations keep working.
    """
    _enabled, ids = _gate_settings(settings)
    if ids:
        return ids
    pp = settings.get("postprocess")
    legacy = pp.get("provider_id") if isinstance(pp, dict) else None
    return _normalize_provider_ids(legacy)


def gate_llm_provider_ids(star_ctx: Any, event: Any = None) -> list[str]:
    """Ordered reviewer provider ids for this session (G2)."""
    return gate_provider_ids_from_settings(_newhuman_settings_for(star_ctx, event))


def gate_llm_enabled(star_ctx: Any, event: Any = None) -> bool:
    """Whether the dedicated (isolated) gate G2 is enabled for this session."""
    return _gate_settings(_newhuman_settings_for(star_ctx, event))[0]


def gate_decision_action(result: PostprocessResult) -> str:
    """Map a review verdict onto the ``gate_decision`` fact action."""
    return _GATE_DECISION_ACTIONS.get(result.decision, "refuse")


def _degraded_action(reason: object) -> str:
    """Classify a degradation reason into the fact ``action`` vocabulary."""
    text = str(reason or "").lower()
    if "timeout" in text or "timed out" in text:
        return "timeout"
    if "unparsable" in text or "parse" in text or "conflicting" in text:
        return "unparseable"
    if "unavailable" in text or "not found" in text or "not configured" in text:
        return "unavailable"
    return "error"


def _resolve_db_helper(star_ctx: Any, persona_mgr: Any) -> Any:
    """Best-effort host database handle used for fact-ledger writes."""
    holders = (
        persona_mgr,
        getattr(persona_mgr, "service", None),
        star_ctx,
    )
    for holder in holders:
        if holder is None:
            continue
        for attr in ("db_helper", "_raw_db"):
            value = getattr(holder, attr, None)
            if value is not None:
                return value
    try:
        import sys

        return getattr(sys.modules.get("astrbot.core"), "db_helper", None)
    except Exception:
        return None


async def _record_gate_fact(
    db_helper: Any,
    *,
    kind: str,
    action: str,
    reason: str,
    event: Any = None,
    payload: dict[str, Any] | None = None,
) -> None:
    """Append one gate fact (best effort; never raises)."""
    if db_helper is None:
        return
    try:
        # Build the row here instead of importing the host fact_ledger: the
        # newhuman layer must stay importable without the host (mcp, etc.).
        fields: dict[str, Any] = {
            "kind": kind,
            "action": action,
            "stage": GATE_LLM_STAGE,
            "trust": "system",
            "payload": payload,
        }
        umo = getattr(event, "unified_msg_origin", None) if event is not None else None
        if umo:
            fields["umo"] = str(umo)
        clipped = _safe_reason(reason, 240)
        if clipped:
            fields["reason"] = clipped
        await db_helper.insert_fact_event(**fields)
    except Exception:
        logger.debug("newhuman gate fact write failed (kind=%s)", kind, exc_info=True)


#: Bounds for the review context (the session's recent main-conversation turns).
REVIEW_CONTEXT_MAX_MESSAGES = 12
REVIEW_CONTEXT_MAX_CHARS = 6000


_SENT_SPLIT = re.compile(r"(?<=[。！？!?；;\n])")
_STRIP_RE = re.compile(r"[\s\W_]+", re.UNICODE)


def _norm_text(text: str) -> str:
    return _STRIP_RE.sub("", (text or "")).lower()


def _collapse_repeated_text(text: str) -> str:
    """Collapse immediately repeated sentences or whole-reply duplication."""
    stripped = (text or "").strip()
    if not stripped:
        return text
    if len(_norm_text(stripped)) >= 8:
        for cut in range(2, min(80, len(stripped) // 2) + 1):
            head = stripped[: len(stripped) - cut]
            tail = stripped[len(stripped) - cut :]
            if _norm_text(head) and _norm_text(head) == _norm_text(tail):
                stripped = head.strip()
                break
    if len(stripped) > 300:
        # Long replies may legitimately repeat short beats; only the whole-reply
        # duplication check above applies to them.
        return stripped
    parts = [seg for seg in _SENT_SPLIT.split(stripped) if seg.strip()]
    out: list[str] = []
    last_norm = ""
    for seg in parts:
        norm_seg = _norm_text(seg)
        if norm_seg and norm_seg == last_norm:
            continue
        out.append(seg)
        last_norm = norm_seg
    collapsed = "".join(out).strip()
    return collapsed or stripped


def _looks_like_echo(candidate: str, user_text: str) -> bool:
    """Detect a reply that merely parrots the user's message back."""
    cand = _norm_text(candidate)
    user = _norm_text(user_text)
    if len(cand) < 8 or len(user) < 8:
        return False
    if cand == user:
        return True
    # The reply is a verbatim chunk of the user's message (e.g. quoting it back).
    return cand in user and len(cand) >= len(user) * 0.6


def _build_review_context(event: Any, req: Any = None) -> str:
    """Build the review context from the session's main conversation history.

    The reviewer gets its own context (review context): the recent turns of the
    main conversation plus the current user message, read-only, so it can judge
    whether a candidate reply actually continues the dialogue instead of
    rewriting blindly.
    """
    if req is None:
        try:
            req = event.get_extra("provider_request")
        except Exception:
            req = None
    contexts = getattr(req, "contexts", None) if req is not None else None
    lines: list[str] = []
    if isinstance(contexts, list):
        dialog: list[tuple[str, str]] = []
        for item in contexts:
            if not isinstance(item, dict):
                continue
            role = item.get("role")
            if role == "user":
                who = "用户"
            elif role == "assistant":
                who = "人格"
            else:
                continue
            content = content_to_text(item.get("content"))
            if not content.strip():
                continue
            dialog.append((who, content.strip()))
        for who, content in dialog[-REVIEW_CONTEXT_MAX_MESSAGES:]:
            lines.append(f"{who}：{_inline_text(content)}")

    # The current user turn lives in req.prompt, not in the committed history.
    current = ""
    if req is not None:
        prompt = getattr(req, "prompt", None)
        if isinstance(prompt, str):
            current = prompt.strip()
    if not current:
        try:
            current = (event.get_message_str() or "").strip()
        except Exception:
            current = ""
    if current:
        lines.append(f"用户：{_inline_text(current)}")

    text = "\n".join(lines)
    if len(text) > REVIEW_CONTEXT_MAX_CHARS:
        text = text[-REVIEW_CONTEXT_MAX_CHARS:]
    return text


def _inline_text(text: str) -> str:
    """Collapse newlines so content cannot spoof an extra role line."""
    return " ⏎ ".join(line.strip() for line in text.splitlines() if line.strip())


def _split_review_segments(
    text: str, limit: int, max_segments: int = MAX_REVIEW_SEGMENTS
) -> list[str]:
    if len(text) <= limit:
        return [text]
    segments: list[str] = []
    remaining = text
    while remaining and len(segments) < max_segments + 1:
        if len(remaining) <= limit:
            segments.append(remaining)
            break
        cut = remaining.rfind("\n\n", 0, limit)
        if cut < limit // 2:
            cut = remaining.rfind("\n", 0, limit)
        if cut < limit // 2:
            cut = limit
        segments.append(remaining[:cut])
        remaining = remaining[cut:]
    if remaining:
        segments.append(remaining)
    return segments


async def run_postprocess(
    service: Any,
    persona_id: str,
    candidate: str,
    llm_call: LLMCall,
    *,
    group_context: str = "",
    templates: Any = None,
) -> PostprocessResult:
    """Judge + clean ``candidate`` against persona objective notes (O)."""
    if persona_id == "[%None]":
        return PostprocessResult(Decision.PASS, candidate, "persona disabled")
    persona = None
    if persona_id and persona_id not in ("[%None]", "_chatui_default_"):
        persona = await service.get_persona(persona_id)
        if persona is None:
            return PostprocessResult(
                Decision.REFUSE, "", f"persona {persona_id!r} not found", parsed=False
            )
    if persona is None:
        # ``_chatui_default_`` (WebChat implicit default) is reviewed against
        # the built-in default persona.
        persona = await service.get_persona(DEFAULT_PERSONA_ID)
        if persona is not None:
            persona_id = DEFAULT_PERSONA_ID
    if persona is None:
        return PostprocessResult(
            Decision.REFUSE, "", "no persona available for review", parsed=False
        )

    if not persona.objectives:
        # No objective notes (O) means there is no persona requirement to judge
        # the candidate against; review would have no criteria and could only
        # hallucinate refusals.  Force a pass without calling the reviewer.
        return PostprocessResult(Decision.PASS, candidate, "no objectives")

    system = service.postprocess_system_prompt(persona, templates=templates)
    prompt = service.postprocess_user_prompt(
        persona, candidate, group_context=group_context
    )
    try:
        raw = await llm_call(system, prompt)
    except TimeoutError:
        logger.warning("newhuman postprocess reviewer timed out")
        # Fail closed: an unavailable reviewer must not release unchecked text.
        return PostprocessResult(
            Decision.REFUSE, "", "postprocess timeout", parsed=False
        )
    except Exception:
        logger.warning("newhuman postprocess LLM call failed", exc_info=True)
        # Fail closed: an unavailable reviewer must not release unchecked text.
        return PostprocessResult(Decision.REFUSE, "", "postprocess error", parsed=False)

    result = parse_postprocess_result(raw or "", candidate)
    if not result.parsed:
        logger.warning(
            "newhuman postprocess: unparsable verdict (%s); refusing reply",
            result.reason,
        )
    return result


def _clear_text(llm_response: Any) -> None:
    """Drop result chain first, then the completion text and reasoning."""
    if getattr(llm_response, "result_chain", None) is not None:
        try:
            llm_response.result_chain = None
        except Exception:  # pragma: no cover - defensive
            logger.debug("could not clear result_chain", exc_info=True)
    if hasattr(llm_response, "completion_text"):
        # Setter writes _completion_text directly now that result_chain is None.
        llm_response.completion_text = REFUSAL_TEXT
    if hasattr(llm_response, "reasoning_content"):
        llm_response.reasoning_content = None
    if hasattr(llm_response, "reasoning_signature"):
        llm_response.reasoning_signature = None


def _apply(result: PostprocessResult, llm_response: Any) -> None:
    """Write the post-processor verdict back onto an AstrBot LLMResponse."""
    if result.decision is Decision.PASS:
        return
    if result.decision is Decision.REFUSE:
        _clear_text(llm_response)
        return
    # REWRITE: replace only Plain text. Non-Plain components (Image/At/Json/
    # Record/...) and chain metadata must be preserved for the platform.
    chain = getattr(llm_response, "result_chain", None)
    chain_parts = getattr(chain, "chain", None)
    if chain is not None and isinstance(chain_parts, list):
        try:
            from astrbot.core.message.components import Plain

            new_parts = []
            replaced = False
            for comp in chain_parts:
                if isinstance(comp, Plain):
                    if not replaced:
                        new_parts.append(Plain(result.text))
                        replaced = True
                else:
                    new_parts.append(comp)
            if not replaced:
                new_parts.insert(0, Plain(result.text))
            chain.chain = new_parts
        except Exception:
            logger.debug("could not rewrite chain components", exc_info=True)
            llm_response.result_chain = None
            if hasattr(llm_response, "completion_text"):
                llm_response.completion_text = result.text
    else:
        if getattr(llm_response, "result_chain", None) is not None:
            try:
                llm_response.result_chain = None
            except Exception:  # pragma: no cover - defensive
                logger.debug("could not clear result_chain", exc_info=True)
        if hasattr(llm_response, "completion_text"):
            llm_response.completion_text = result.text
    if hasattr(llm_response, "reasoning_content"):
        llm_response.reasoning_content = None
    if hasattr(llm_response, "reasoning_signature") and not getattr(
        llm_response, "tools_call_name", None
    ):
        llm_response.reasoning_signature = None


def _safe_reason(reason: object, limit: int = 120) -> str:
    text = " ".join(str(reason or "").split())
    return text[:limit]


def _clear_reasoning_extra(event: Any) -> None:
    if event is not None and hasattr(event, "set_extra"):
        try:
            event.set_extra("_llm_reasoning_content", None)
        except Exception:
            logger.debug("could not clear reasoning extra", exc_info=True)


def _refuse(llm_response: Any, reason: str, event: Any = None) -> PostprocessResult:
    logger.warning("newhuman postprocess refuses reply: %s", _safe_reason(reason))
    result = PostprocessResult(Decision.REFUSE, "", reason, parsed=False)
    _clear_text(llm_response)
    _clear_reasoning_extra(event)
    return result


def _on_error_policy(pp_settings: dict[str, Any]) -> str:
    """Failure policy when the reviewer itself cannot judge: always ``refuse``.

    Gate G2 is fail-closed: ``pass`` used to release the candidate unchanged
    when the reviewer was down, which turned any reviewer outage (or a shared
    provider outage) into a blanket release.  The value is still accepted in
    configs for compatibility but is logged and treated as ``refuse``.
    """
    raw = pp_settings.get("on_error") if isinstance(pp_settings, dict) else None
    policy = str(raw if raw is not None else "").strip().lower()
    if policy not in ("", "refuse"):
        logger.warning(
            "newhuman postprocess: on_error=%r is deprecated (gate G2 is "
            "fail-closed); treating it as 'refuse'",
            raw,
        )
    return "refuse"


async def _reviewer_unavailable(
    pp_settings: dict[str, Any],
    llm_response: Any,
    candidate: str,
    reason: str,
    event: Any = None,
    *,
    db_helper: Any = None,
    action: str | None = None,
) -> PostprocessResult:
    """Fail closed when the review could not be completed (G2).

    The reply is refused, a WARNING is logged and a ``gate_degraded`` fact is
    appended so a reviewer outage is measurable instead of silent.
    """
    _on_error_policy(pp_settings)
    stage_action = action or _degraded_action(reason)
    logger.warning(
        "newhuman gate degraded (%s): %s; reply refused (fail-closed)",
        stage_action,
        _safe_reason(reason),
    )
    await _record_gate_fact(
        db_helper,
        kind=FACT_GATE_DEGRADED,
        action=stage_action,
        reason=reason,
        event=event,
        payload={"policy": "refuse"},
    )
    return _refuse(llm_response, reason, event)


def postprocess_settings_for(star_ctx: Any, event: Any) -> dict[str, Any] | None:
    """Return effective postprocess settings when the dynamic layer is active.

    ``None`` means either the dynamic persona manager is not installed or the
    opt-in postprocess switch is off.
    """
    persona_mgr = getattr(star_ctx, "persona_manager", None)
    if getattr(persona_mgr, "service", None) is None:
        return None
    pp_settings = _newhuman_settings_for(star_ctx, event).get("postprocess", {})
    if not isinstance(pp_settings, dict):
        return None
    if not bool_setting(pp_settings.get("enable"), False):
        return None
    return pp_settings


def is_postprocess_enabled(star_ctx: Any, event: Any) -> bool:
    """Whether the opt-in persona response post-processor is active."""
    return postprocess_settings_for(star_ctx, event) is not None


def _clean_repaired_text(raw: str) -> str:
    """Normalize a plain-text repair response; empty means unusable."""
    text = (raw or "").strip()
    if text.startswith("```") and text.endswith("```"):
        text = text.strip("`").strip()
        if text.lower().startswith("text"):
            text = text[4:].lstrip(": \n").strip()
    text = text.strip().strip('"').strip("'").strip()
    if not text or text.upper() == "REFUSE":
        return ""
    if text.startswith("{") and "decision" in text.lower():
        return ""
    return text


async def postprocess_agent_response(
    agent_ctx: Any, llm_response: Any
) -> PostprocessResult | None:
    """Hook entry: post-process one LLM response for the active persona.

    Thin wrapper around :func:`_run_postprocess_agent_response` that adds the
    G2 ``gate_decision`` fact (only when the post-processor actually runs) so
    every release / rewrite / refuse is countable.
    """
    star_ctx = getattr(agent_ctx, "context", None)
    event = getattr(agent_ctx, "event", None)
    persona_mgr = getattr(star_ctx, "persona_manager", None)
    if getattr(persona_mgr, "service", None) is None:
        return None
    db_helper = _resolve_db_helper(star_ctx, persona_mgr)
    result = await _run_postprocess_agent_response(agent_ctx, llm_response, db_helper)
    if result is not None:
        await _record_gate_fact(
            db_helper,
            kind=FACT_GATE_DECISION,
            action=gate_decision_action(result),
            reason=_safe_reason(result.reason) or result.decision.value,
            event=event,
            payload={
                "decision": result.decision.value,
                "parsed": bool(result.parsed),
                "degraded": not bool(result.parsed),
            },
        )
    return result


async def _run_postprocess_agent_response(
    agent_ctx: Any, llm_response: Any, db_helper: Any = None
) -> PostprocessResult | None:
    """Post-process one LLM response for the active persona.

    ``agent_ctx`` is an ``AstrAgentContext`` (``.context`` = star Context,
    ``.event`` = AstrMessageEvent).  Skipped only when the persona manager is
    not the dynamic persona layer; every failure inside the dynamic layer
    refuses the reply (fail closed).
    """
    star_ctx = getattr(agent_ctx, "context", None)
    event = getattr(agent_ctx, "event", None)
    persona_mgr = getattr(star_ctx, "persona_manager", None)
    service = getattr(persona_mgr, "service", None)
    if service is None:
        return None

    settings = _newhuman_settings_for(star_ctx, event)
    pp_settings = postprocess_settings_for(star_ctx, event)
    if pp_settings is None:
        return None
    pp_timeout = float(
        int_setting(pp_settings.get("timeout_seconds"), 20, minimum=1, maximum=120)
    )
    pp_max_attempts = int_setting(
        pp_settings.get("max_attempts"), 2, minimum=1, maximum=5
    )
    pp_max_segments = int_setting(
        pp_settings.get("max_review_segments"), 8, minimum=1, maximum=16
    )

    candidate = ""

    async def degraded(reason: str, action: str | None = None) -> PostprocessResult:
        """Fail closed + record ``gate_degraded`` (G2)."""
        return await _reviewer_unavailable(
            pp_settings,
            llm_response,
            candidate,
            reason,
            event,
            db_helper=db_helper,
            action=action,
        )

    if getattr(llm_response, "role", None) == "err":
        # Upstream error text is not a persona reply; let the host's error
        # delivery path handle it instead of reviewing/rewriting it.
        return None
    candidate = getattr(llm_response, "completion_text", "") or ""
    if not isinstance(candidate, str):
        return _refuse(llm_response, "non-text candidate reply", event)
    if not candidate.strip():
        return None
    if event is None:
        return _refuse(llm_response, "no event context", event)

    cleaned = _collapse_repeated_text(candidate)
    if cleaned != candidate:
        candidate = cleaned
        llm_response.completion_text = candidate

    review_context = _build_review_context(
        event, req=getattr(agent_ctx, "provider_request", None)
    )
    user_text = ""
    try:
        _preq = getattr(agent_ctx, "provider_request", None) or event.get_extra(
            "provider_request"
        )
        if _preq is not None and isinstance(getattr(_preq, "prompt", None), str):
            user_text = _preq.prompt
        if not user_text:
            user_text = event.get_message_str() or ""
    except Exception:
        user_text = ""
    umo = getattr(event, "unified_msg_origin", "") or ""
    try:
        platform_name = (
            event.get_platform_name() if hasattr(event, "get_platform_name") else ""
        )
        persona_id, _persona, _special = await persona_mgr.resolve_selected_persona(
            umo=umo, platform_name=platform_name
        )
    except Exception:
        logger.warning("newhuman postprocess: persona resolution failed", exc_info=True)
        return await degraded("persona resolution failed")
    if persona_id == "[%None]":
        # Persona explicitly disabled for this session: generation injects no
        # persona, so there is no persona objective to review against.
        return None
    if not persona_id or persona_id == "_chatui_default_":
        persona_id = DEFAULT_PERSONA_ID
    else:
        try:
            if await service.get_persona(persona_id) is None:
                # Generation also injects no persona for an unknown id.
                return None
        except Exception:
            logger.warning("newhuman postprocess: persona lookup failed", exc_info=True)
            return await degraded("persona lookup failed")

    # --- G2: reviewer provider selection -----------------------------------
    # ``gate.llm.provider_ids`` (ordered) -> legacy ``postprocess.provider_id``
    # -> the turn's own provider (only when the dedicated gate is NOT enabled).
    gate_enabled, gate_ids = _gate_settings(settings)
    if not gate_enabled:
        gate_ids = gate_provider_ids_from_settings(settings)
    reviewer_providers: list[Any] = []
    lookup = getattr(star_ctx, "get_provider_by_id", None)
    for provider_id in gate_ids:
        provider = None
        if callable(lookup):
            try:
                provider = lookup(provider_id)
            except Exception:
                logger.warning(
                    "newhuman gate: provider lookup failed for %s",
                    provider_id,
                    exc_info=True,
                )
                provider = None
        if provider is None:
            logger.warning(
                "newhuman gate: configured provider %s not found; trying next",
                provider_id,
            )
            continue
        reviewer_providers.append(provider)

    if not reviewer_providers and gate_enabled:
        # The dedicated gate is on: never borrow the generator's provider.
        return await degraded(
            "gate provider unavailable" if gate_ids else "gate provider not configured",
            action="unavailable",
        )

    if not reviewer_providers:
        # Legacy topology (no dedicated reviewer configured): use the turn's
        # provider exactly as before.  Any failure below still fails closed.
        provider = None
        try:
            from astrbot.core.astr_agent_runtime.response_guard import (
                get_active_provider,
            )

            provider = get_active_provider(agent_ctx)
        except Exception:
            logger.debug(
                "newhuman postprocess: active provider lookup failed", exc_info=True
            )
            provider = None
        if provider is None:
            # Compatibility with events produced by builds before the host-level
            # run-provider binding was introduced.
            try:
                if hasattr(event, "get_extra"):
                    provider = event.get_extra("_newhuman_active_provider")
            except Exception:
                provider = None
        if provider is None:
            try:
                provider = await star_ctx.get_using_provider_async(umo)
            except Exception:
                logger.warning(
                    "newhuman postprocess: provider lookup failed", exc_info=True
                )
                return await degraded("provider lookup failed", action="unavailable")
        if provider is None:
            return await degraded("provider unavailable", action="unavailable")
        reviewer_providers.append(provider)

    async def _call_reviewer(provider: Any, system: str, prompt: str) -> str:
        response = await asyncio.wait_for(
            provider.text_chat(prompt=prompt, system_prompt=system),
            timeout=pp_timeout,
        )
        if getattr(response, "role", None) == "err":
            raise RuntimeError("reviewer provider returned an error response")
        return getattr(response, "completion_text", "") or ""

    async def llm_call(system: str, prompt: str) -> str:
        """Call the reviewers in order; the last error is re-raised."""
        last_exc: BaseException | None = None
        for index, provider in enumerate(reviewer_providers):
            try:
                return await _call_reviewer(provider, system, prompt)
            except TimeoutError as exc:
                last_exc = exc
                logger.warning(
                    "newhuman gate: reviewer %d/%d timed out after %ss",
                    index + 1,
                    len(reviewer_providers),
                    pp_timeout,
                )
            except Exception as exc:
                last_exc = exc
                logger.warning(
                    "newhuman gate: reviewer %d/%d failed: %s",
                    index + 1,
                    len(reviewer_providers),
                    _safe_reason(exc),
                    exc_info=True,
                )
        if last_exc is not None:
            raise last_exc
        raise RuntimeError("reviewer provider unavailable")

    configured_templates = getattr(
        getattr(persona_mgr, "service", None), "templates", None
    )
    fallback_templates = configured_templates or PromptTemplates()
    templates = fallback_templates
    templates_for = getattr(persona_mgr, "templates_for", None)
    if callable(templates_for):
        try:
            templates = templates_for(umo) or fallback_templates
        except Exception:
            logger.warning(
                "Failed to resolve prompt templates for session %s; using "
                "configured/default templates",
                umo,
                exc_info=True,
            )
            templates = fallback_templates

    async def review_with_retry(
        text: str, prior_context: str = ""
    ) -> PostprocessResult:
        last: PostprocessResult | None = None
        full_context = review_context
        if prior_context:
            full_context = (
                f"{review_context}\n人格（本回复前文）：{prior_context[-500:]}"
                if review_context
                else f"人格（本回复前文）：{prior_context[-500:]}"
            )
        for attempt in range(pp_max_attempts):
            try:
                result = await run_postprocess(
                    service,
                    persona_id,
                    text,
                    llm_call,
                    group_context=full_context,
                    templates=templates,
                )
            except Exception:
                logger.warning("newhuman postprocess: review failed", exc_info=True)
                last = PostprocessResult(
                    Decision.REFUSE, "", "postprocess failure", parsed=False
                )
            else:
                last = result
                if result.parsed:
                    return result
            if attempt + 1 < pp_max_attempts:
                logger.info("newhuman postprocess: retrying after failure")
        return last or PostprocessResult(
            Decision.REFUSE, "", "postprocess failure", parsed=False
        )

    result: PostprocessResult | None = None
    try:
        if _looks_like_echo(candidate, user_text):
            raise _SkipReview
        segments = _split_review_segments(
            candidate, MAX_CANDIDATE_CHARS, pp_max_segments
        )
        if len(segments) > pp_max_segments:
            return await degraded("candidate reply too long to review")
        if len(segments) == 1:
            result = await review_with_retry(segments[0])
        else:
            reviewed_parts: list[str] = []
            changed = False
            reasons: list[str] = []
            segment_refused: str | None = None
            segment_failed: str | None = None
            prior_parts: list[str] = []
            for segment in segments:
                seg_result = await review_with_retry(
                    segment, prior_context="".join(prior_parts)
                )
                if not seg_result.parsed:
                    segment_failed = seg_result.reason or "postprocess failure"
                    break
                if seg_result.decision is Decision.REFUSE:
                    segment_refused = seg_result.reason
                    break
                if seg_result.decision is Decision.REWRITE:
                    changed = True
                    reviewed_parts.append(seg_result.text)
                    prior_parts.append(seg_result.text)
                    if seg_result.reason:
                        reasons.append(seg_result.reason)
                else:
                    reviewed_parts.append(segment)
                    prior_parts.append(segment)
            if segment_failed is not None:
                result = PostprocessResult(
                    Decision.REFUSE,
                    "",
                    segment_failed,
                    parsed=False,
                )
            elif segment_refused is not None:
                result = PostprocessResult(
                    Decision.REFUSE,
                    "",
                    f"postprocess segment refused: {segment_refused}",
                    parsed=True,
                )
            else:
                result = PostprocessResult(
                    Decision.REWRITE if changed else Decision.PASS,
                    "".join(reviewed_parts) if changed else candidate,
                    "; ".join(reasons),
                )
    except _SkipReview:
        logger.info("newhuman postprocess: candidate echoes the user message")
        result = PostprocessResult(Decision.REFUSE, "", "echo of user message")
    except Exception:
        logger.warning("newhuman postprocess: review failed", exc_info=True)
        return await degraded("postprocess failure")

    if result is None:
        result = PostprocessResult(
            Decision.REFUSE, "", "postprocess failure", parsed=False
        )
    if result.decision is Decision.REFUSE and not result.parsed:
        # The reviewer failed (error / timeout / unparsable) rather than
        # judging the persona: gate G2 fails closed (refuse + gate_degraded).
        return await degraded(result.reason or "postprocess failure")

    if result.decision is Decision.REFUSE and result.parsed:
        # A persona-mismatch refusal should not leave the user with no reply:
        # ask the configured reviewer model for a persona-compliant rewrite.
        # Oversized replies are repaired segment by segment so the clipped
        # repair prompt never silently drops the tail.
        try:
            persona = await service.get_persona(persona_id)
            if persona is not None and persona.objectives:

                async def _repair_text(text: str) -> str:
                    repair_prompt = render_repair_user_prompt(
                        persona.objectives,
                        text,
                        group_context=review_context,
                    )
                    repaired_raw = await asyncio.wait_for(
                        llm_call(REPAIR_SYSTEM_PROMPT, repair_prompt),
                        timeout=pp_timeout,
                    )
                    return _clean_repaired_text(repaired_raw)

                repaired = ""
                if len(candidate) > MAX_CANDIDATE_CHARS:
                    repaired_parts: list[str] = []
                    for segment in _split_review_segments(
                        candidate, MAX_CANDIDATE_CHARS, pp_max_segments
                    ):
                        part = await _repair_text(segment)
                        if not part:
                            repaired_parts = []
                            break
                        repaired_parts.append(part)
                    repaired = "".join(repaired_parts)
                else:
                    repaired = await _repair_text(candidate)

                max_repair = max(
                    min(len(candidate) * 2, MAX_CANDIDATE_CHARS * pp_max_segments),
                    2000,
                )
                if repaired and len(repaired) <= max_repair:
                    logger.info(
                        "newhuman postprocess: repaired refused reply (reason=%s)",
                        _safe_reason(result.reason),
                    )
                    result = PostprocessResult(
                        Decision.REWRITE,
                        repaired,
                        f"repaired refusal: {result.reason}",
                    )
                else:
                    logger.warning(
                        "newhuman postprocess: refused reply could not be repaired",
                    )
        except Exception:
            logger.warning("newhuman postprocess: repair attempt failed", exc_info=True)

    if result.decision is Decision.REWRITE:
        max_rewrite = max(
            min(len(candidate) * 2, MAX_CANDIDATE_CHARS * pp_max_segments),
            2000,
        )
        if len(result.text) > max_rewrite:
            result = PostprocessResult(
                Decision.REFUSE, "", result.reason or "oversized rewrite"
            )
        if not result.text:
            result = PostprocessResult(
                Decision.REFUSE, "", result.reason or "rewrite without text"
            )
    try:
        _apply(result, llm_response)
    except Exception:
        logger.warning("newhuman postprocess: apply failed", exc_info=True)
        return _refuse(llm_response, "postprocess apply failure", event)
    if result.decision is not Decision.PASS:
        _clear_reasoning_extra(event)
        logger.info(
            "newhuman postprocess: persona=%s decision=%s reason=%s",
            persona_id,
            result.decision.value,
            _safe_reason(result.reason),
        )
    return result
