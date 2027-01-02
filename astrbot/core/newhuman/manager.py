"""Compatibility persona manager backed by the dynamic persona layer.

This replaces AstrBot's static persona storage (the ``personas`` table) with
the dynamic persona layer (``PersonaContextService``): a persona is a
conversation context (A) + objective notes (O) rendered through the three
static prompt templates.

The public surface mirrors the legacy ``astrbot.core.persona_mgr.PersonaManager``
so every existing caller (dashboard API, provider manager, persona injection,
plugins) keeps working unchanged:

* ``get_persona`` / ``get_all_personas`` / ``create_persona`` /
  ``update_persona`` / ``delete_persona`` / folders
* ``personas``, ``personas_v3``, ``persona_v3_config``,
  ``selected_default_persona_v3``, ``default_persona``
* ``get_persona_v3_by_id`` / ``get_default_persona_v3`` /
  ``resolve_selected_persona``

``PersonaRecord.system_prompt`` is the **editable base prompt** (static prompt
①), so the WebUI round-trips it without duplicating the rendered chat prompt;
the rendered role-play prompt (①+②+A) is exposed as ``rendered_prompt`` and
as ``prompt`` in the v3 views.  Legacy attributes the dynamic layer does not
model itself (``begin_dialogs``, ``tools``, ``skills``, ``custom_error_message``,
``folder_id``, ``sort_order``) are persisted in ``PersonaContext.extra``.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from astrbot.core.persona_contract import PersonaProviderUnavailableError

from ._log import get_logger
from .models import PersonaContext
from .prompts import (
    DEFAULT_BASE_PROMPT,
    DEFAULT_CHAT_PREFIX_PROMPT,
    DEFAULT_OBJECTIVE_SUMMARY_PROMPT,
    DEFAULT_POSTPROCESS_PROMPT,
    PromptTemplates,
)
from .render import (
    CHAT_CONTEXT_MODE_DUAL_PHASE,
    CHAT_CONTEXT_MODE_MEMORY,
    CHAT_CONTEXT_MODES,
    render_chat_memory_turns,
    render_chat_stage_instruction,
    render_dual_phase_stage_instruction,
)
from .service import (
    DEFAULT_PERSONA_ID,
    PersonaAlreadyExistsError,
    PersonaContextService,
    PersonaNotFoundError,
)
from .settings import int_setting, newhuman_settings
from .sqlite_store import SQLitePersonaStore, default_data_v4_path, open_default_store

logger = get_logger(__name__)

SYSTEM_DEFAULT_PERSONA_ID = DEFAULT_PERSONA_ID


def is_dynamic_persona_manager(persona_manager: Any) -> bool:
    """True when the host persona manager is backed by the dynamic layer."""
    return getattr(persona_manager, "service", None) is not None


DEFAULT_SYSTEM_PROMPT = "You are a helpful and friendly assistant."

try:  # reuse the host's public sentinel so legacy call sites match by identity
    from astrbot.core.sentinels import NOT_GIVEN
except Exception:  # pragma: no cover - standalone use without the host package
    NOT_GIVEN: Any = object()

#: Legacy attributes kept inside ``PersonaContext.extra``.
LEGACY_FIELDS = (
    "begin_dialogs",
    "tools",
    "skills",
    "custom_error_message",
    "folder_id",
    "sort_order",
)


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        if isinstance(value, bool) or value is None:
            return default
        return int(value)
    except (TypeError, ValueError):
        return default


@dataclass
class PersonaRecord:
    """Duck-typed replacement of the legacy SQLModel ``Persona`` row."""

    persona_id: str
    system_prompt: str = ""
    begin_dialogs: list | None = None
    tools: list | None = None
    skills: list | None = None
    custom_error_message: str | None = None
    folder_id: str | None = None
    sort_order: int = 0
    created_at: datetime | None = None
    updated_at: datetime | None = None
    extra: dict = field(default_factory=dict)
    #: Editable system prompt override; None means inherit global default.
    system_prompt_override: str | None = None
    #: Per-persona prompt overrides (None -> global newhuman.prompts.*).
    chat_prefix_prompt: str | None = None
    postprocess_prompt: str | None = None
    #: Role-play prompt rendered from base + chat prefix + context A (read-only).
    rendered_prompt: str = ""

    # ---- legacy SQLModel.Persona compatibility surface --------------------
    @property
    def id(self) -> str:
        return self.persona_id

    def _dump(self) -> dict:
        return {
            "id": self.persona_id,
            "persona_id": self.persona_id,
            "system_prompt": self.system_prompt,
            "system_prompt_override": self.system_prompt_override,
            "begin_dialogs": self.begin_dialogs,
            "tools": self.tools,
            "skills": self.skills,
            "custom_error_message": self.custom_error_message,
            "folder_id": self.folder_id,
            "sort_order": self.sort_order,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "chat_prefix_prompt": self.chat_prefix_prompt,
            "postprocess_prompt": self.postprocess_prompt,
            "rendered_prompt": self.rendered_prompt,
        }

    def model_dump(self, *args: Any, **kwargs: Any) -> dict:
        return self._dump()

    dict = model_dump

    def model_copy(self, *, update: dict | None = None, deep: bool = False):
        import copy as _copy

        clone = _copy.deepcopy(self) if deep else _copy.copy(self)
        if not deep:
            clone.extra = dict(self.extra)
        for key, value in (update or {}).items():
            setattr(clone, key, value)
        return clone


class _LegacyDbFacade:
    """Routes legacy ``persona_manager.db.<persona method>`` calls to the nh store.

    Non-persona methods (persona folders, etc.) are delegated to the host db.
    """

    def __init__(self, raw_db: Any, manager: NewPersonaManager) -> None:
        self._raw_db = raw_db
        self._manager = manager

    def __getattr__(self, name: str) -> Any:
        return getattr(self._raw_db, name)

    async def get_persona_by_id(self, persona_id: str):
        try:
            return await self._manager.get_persona(persona_id)
        except ValueError:
            return None

    async def get_personas(self) -> list:
        return await self._manager.get_all_personas()

    async def insert_persona(
        self,
        persona_id,
        system_prompt,
        begin_dialogs=None,
        tools=None,
        skills=None,
        custom_error_message=None,
        folder_id=None,
        sort_order=0,
    ):
        return await self._manager.create_persona(
            persona_id,
            system_prompt,
            begin_dialogs,
            tools,
            skills,
            custom_error_message,
            folder_id,
            sort_order,
        )

    async def update_persona(
        self,
        persona_id,
        system_prompt=None,
        begin_dialogs=None,
        tools=NOT_GIVEN,
        skills=NOT_GIVEN,
        custom_error_message=NOT_GIVEN,
    ):
        try:
            return await self._manager.update_persona(
                persona_id,
                system_prompt,
                begin_dialogs,
                tools,
                skills,
                custom_error_message,
            )
        except ValueError:
            # Legacy db.update_persona() returned None for a missing row.
            return None

    async def delete_persona(self, persona_id) -> None:
        try:
            await self._manager.delete_persona(persona_id)
        except ValueError:
            pass

    async def get_personas_by_folder(self, folder_id: str | None = None):
        return await self._manager.get_personas_by_folder(folder_id)

    async def move_persona_to_folder(self, persona_id: str, folder_id: str | None):
        try:
            return await self._manager.move_persona_to_folder(persona_id, folder_id)
        except ValueError:
            return None

    async def batch_update_sort_order(self, items: list[dict]) -> None:
        await self._manager.batch_update_sort_order(items)


class NewPersonaManager:
    """Persona manager over the dynamic persona layer (same API as legacy)."""

    def __init__(
        self,
        store: Any = None,
        acm: Any = None,
        *,
        db_helper: Any = None,
        service: PersonaContextService | None = None,
        templates: Any = None,
    ) -> None:
        # Legacy signature: PersonaManager(db_helper, acm)
        if (
            store is not None
            and not isinstance(store, SQLitePersonaStore)
            and hasattr(store, "db_path")
        ):
            db_helper = db_helper or store
            store = SQLitePersonaStore(
                getattr(store, "db_path", None) or default_data_v4_path()
            )
        self.store = store or open_default_store()
        self.service = service or PersonaContextService(self.store, templates=templates)
        self._allow_template_refresh = service is None and templates is None
        self.acm = acm
        self._raw_db = db_helper
        self.db = _LegacyDbFacade(db_helper, self) if db_helper is not None else None
        self.default_persona: str = self._configured_default_persona()
        self._provider_getter: Any = None
        self._provider_lookup: Any = None
        self._requirement_locks: dict[str, asyncio.Lock] = {}
        self._reload_lock = asyncio.Lock()
        self._cache_revision = 0
        self._scoped_snapshots: dict[str, dict[str, Any]] = {}
        self.personas: list[PersonaRecord] = []
        self.selected_default_persona: PersonaRecord | None = None
        self.personas_v3: list[dict] = []
        self.selected_default_persona_v3: dict | None = None
        self.persona_v3_config: list[dict] = []

    def set_provider_getter(self, getter: Any) -> None:
        """Host hook returning the active provider for a session (async)."""
        self._provider_getter = getter

    def set_provider_lookup(self, lookup: Any) -> None:
        """Host hook resolving a configured provider id (sync or async)."""
        self._provider_lookup = lookup

    def _configured_default_persona(self, umo: Any = None) -> str:
        conf = self._config_for(umo)
        if not isinstance(conf, dict) or not conf:
            conf = (
                getattr(self.acm, "default_conf", None)
                if self.acm is not None
                else None
            )
        if not isinstance(conf, dict):
            return SYSTEM_DEFAULT_PERSONA_ID
        agent_runner = conf.get("agent")
        if not isinstance(agent_runner, dict):
            agent_runner = {}
        runner_config = agent_runner.get("config")
        if not isinstance(runner_config, dict):
            runner_config = {}
        if agent_runner.get("runtime") == "astrbot":
            persona_cfg = runner_config.get("persona")
            if isinstance(persona_cfg, dict):
                value = persona_cfg.get("persona_id", SYSTEM_DEFAULT_PERSONA_ID)
            else:
                value = SYSTEM_DEFAULT_PERSONA_ID
            return value or SYSTEM_DEFAULT_PERSONA_ID
        return (
            runner_config.get("persona_id", SYSTEM_DEFAULT_PERSONA_ID)
            or SYSTEM_DEFAULT_PERSONA_ID
        )

    # ---- lifecycle -------------------------------------------------------

    async def initialize(self) -> None:
        await self._migrate_legacy_personas()
        await self.service.ensure_default()
        await self.reload()
        logger.info("Loaded %s personas (dynamic persona layer).", len(self.personas))

    async def _migrate_legacy_personas(self) -> int:
        """Import legacy ``personas`` rows once, with storage access via store."""
        loader = getattr(self.store, "load_legacy_personas", None)
        if not callable(loader):
            return 0
        imported = await loader()
        if imported is None:
            return 0
        failures = 0
        for pid, prompt, extra in imported:
            if await self.store.get(pid) is not None:
                continue
            try:
                await self.service.create_persona(
                    pid, name=pid, extra=extra, base_prompt=prompt or None
                )
            except Exception:
                failures += 1
                logger.warning(
                    "legacy persona import failed for %s", pid, exc_info=True
                )
        marker = getattr(self.store, "mark_legacy_personas_migrated", None)
        if failures:
            logger.error(
                "legacy persona import incomplete: %s failed; will retry next startup",
                failures,
            )
            return len(imported) - failures
        if callable(marker):
            await marker()
        if imported:
            logger.info(
                "Imported %s legacy personas into the dynamic layer.", len(imported)
            )
        return len(imported)

    def _config_for(self, umo: Any = None) -> Any:
        if self.acm is None:
            return {}
        try:
            if umo:
                return self.acm.get_conf(umo)
            confs = getattr(self.acm, "confs", None)
            if isinstance(confs, dict) and confs.get("default") is not None:
                return confs["default"]
            return self.acm.get_conf(None)
        except Exception:
            return {}

    def _load_prompt_templates(self, umo: Any = None) -> PromptTemplates:
        prompts = newhuman_settings(self._config_for(umo)).get("prompts", {})

        def pick(key: str, default: str) -> str:
            value = prompts.get(key) if isinstance(prompts, dict) else None
            return (
                value.strip() if isinstance(value, str) and value.strip() else default
            )

        return PromptTemplates(
            base=pick("base", DEFAULT_BASE_PROMPT),
            chat_prefix=pick("chat_prefix", DEFAULT_CHAT_PREFIX_PROMPT),
            postprocess=pick("postprocess", DEFAULT_POSTPROCESS_PROMPT),
            objective_summary=pick(
                "objective_summary", DEFAULT_OBJECTIVE_SUMMARY_PROMPT
            ),
        )

    def templates_for(self, umo: Any = None) -> PromptTemplates:
        if not self._allow_template_refresh:
            return self.service.templates
        return self._load_prompt_templates(umo)

    async def reload(self, umo: Any = None) -> None:
        # Serialize cache publication across concurrent UMO/config scopes.
        # A slow snapshot from one scope must never overwrite a newer snapshot
        # produced by another scope or by a persona CRUD write.
        async with self._reload_lock:
            revision = self._cache_revision
            if self._allow_template_refresh:
                templates = self._load_prompt_templates(umo)
                if umo is None:
                    self.service.templates = templates
            else:
                templates = self.service.templates
            default_persona = self._configured_default_persona(umo)
            contexts = await self.service.list_personas()
            if self._cache_revision != revision:
                return
            records = [self._to_record(c, templates) for c in contexts]
            floor = datetime.min.replace(tzinfo=UTC)
            records.sort(
                key=lambda r: (r.sort_order, r.created_at or floor, r.persona_id)
            )
            if umo is not None:
                v3_config, personas_v3, selected_default = self._build_v3_data(
                    records, templates, default_persona
                )
                self._scoped_snapshots[str(umo)] = {
                    "personas": records,
                    "personas_v3": personas_v3,
                    "v3_config": v3_config,
                    "selected_default_persona": selected_default,
                    "default_persona": default_persona,
                }
                return
            self.personas = records
            self.default_persona = default_persona
            self.get_v3_persona_data(
                templates=templates, default_persona=default_persona
            )
            self._cache_revision += 1

    def _invalidate_cache(self) -> None:
        """Invalidate in-flight reload snapshots after a local persona write."""
        self._cache_revision += 1
        self._scoped_snapshots.clear()

    # ---- mapping to legacy record ---------------------------------------

    def _to_record(
        self, persona: PersonaContext, templates: Any = None
    ) -> PersonaRecord:
        template_set = templates or self.service.templates
        extra = dict(persona.extra or {})
        base = (
            persona.base_prompt
            if persona.base_prompt is not None
            else template_set.base
        )
        return PersonaRecord(
            persona_id=persona.persona_id,
            system_prompt=base,
            system_prompt_override=persona.base_prompt,
            rendered_prompt=self.service.chat_system_prompt(
                persona, templates=template_set
            ),
            begin_dialogs=extra.get("begin_dialogs"),
            tools=extra.get("tools"),
            skills=extra.get("skills"),
            custom_error_message=extra.get("custom_error_message"),
            folder_id=extra.get("folder_id"),
            sort_order=_safe_int(extra.get("sort_order")),
            created_at=_parse_dt(persona.created_at),
            updated_at=_parse_dt(persona.updated_at),
            chat_prefix_prompt=persona.chat_prefix_prompt,
            postprocess_prompt=persona.postprocess_prompt,
            extra={k: v for k, v in extra.items() if k not in LEGACY_FIELDS},
        )

    # ---- CRUD -------------------------------------------------------------

    async def get_all_personas(self) -> list[PersonaRecord]:
        await self.reload()
        return list(self.personas)

    async def get_persona(self, persona_id: str) -> PersonaRecord:
        ctx = await self.service.get_persona(persona_id)
        if ctx is None:
            raise ValueError(f"Persona with ID {persona_id} does not exist.")
        return self._to_record(ctx)

    async def create_persona(
        self,
        persona_id: str,
        system_prompt: str = "",
        begin_dialogs: list[str] | None = None,
        tools: list | None = None,
        skills: list | None = None,
        custom_error_message: str | None = None,
        folder_id: str | None = None,
        sort_order: int = 0,
        chat_prefix_prompt: str | None = None,
        postprocess_prompt: str | None = None,
        messages: list[dict] | None = None,
        objectives: list[dict] | None = None,
    ) -> PersonaRecord:
        if persona_id == SYSTEM_DEFAULT_PERSONA_ID:
            raise ValueError(
                "Persona ID 'default' is reserved for the system default persona."
            )
        if system_prompt is not None and not isinstance(system_prompt, str):
            raise ValueError("system_prompt must be a string")
        system_prompt = (system_prompt or "").strip()
        try:
            sort_order_value = int(sort_order or 0)
        except (TypeError, ValueError) as exc:
            raise ValueError("sort_order must be an integer") from exc
        extra = {
            "begin_dialogs": begin_dialogs,
            "tools": tools,
            "skills": skills,
            "custom_error_message": custom_error_message,
            "folder_id": folder_id,
            "sort_order": sort_order_value,
        }
        try:
            ctx = await self.service.create_persona(
                persona_id,
                extra=extra,
                base_prompt=system_prompt or None,
            )
        except ValueError as exc:
            if await self.service.get_persona(persona_id) is not None:
                raise PersonaAlreadyExistsError(
                    f"Persona with ID {persona_id} already exists."
                ) from exc
            raise
        try:
            if chat_prefix_prompt or postprocess_prompt:
                ctx = await self.service.update_persona(
                    persona_id,
                    chat_prefix_prompt=chat_prefix_prompt or None,
                    postprocess_prompt=postprocess_prompt or None,
                )
            if messages is not None or objectives is not None:
                ctx = await self.service.replace_context(
                    persona_id, messages=messages, objectives=objectives
                )
        except Exception:
            # Do not leave a half-imported persona behind (created without the
            # required prompt overrides / A+O context).
            try:
                await self.service.delete_persona(persona_id)
            except Exception:
                logger.warning(
                    "Failed to roll back persona %s", persona_id, exc_info=True
                )
            raise
        self._invalidate_cache()
        await self.reload()
        return self._to_record(ctx)

    async def update_persona(
        self,
        persona_id: str,
        system_prompt: str | None = None,
        begin_dialogs: list[str] | None = None,
        tools: list | None = NOT_GIVEN,
        skills: list | None = NOT_GIVEN,
        custom_error_message: str | None = NOT_GIVEN,
        folder_id: str | None = NOT_GIVEN,
        sort_order: int = NOT_GIVEN,
        chat_prefix_prompt: str | None = NOT_GIVEN,
        postprocess_prompt: str | None = NOT_GIVEN,
    ) -> PersonaRecord:
        if await self.service.get_persona(persona_id) is None:
            raise ValueError(f"Persona with ID {persona_id} does not exist.")
        if system_prompt is not None and not isinstance(system_prompt, str):
            raise ValueError("system_prompt must be a string")
        if system_prompt is not None:
            system_prompt = system_prompt.strip()
        extra: dict[str, Any] = {}
        if folder_id is not NOT_GIVEN:
            extra["folder_id"] = folder_id or None
        if sort_order is not NOT_GIVEN:
            try:
                extra["sort_order"] = int(sort_order or 0)
            except (TypeError, ValueError) as exc:
                raise ValueError("sort_order must be an integer") from exc
        if begin_dialogs is not None:
            extra["begin_dialogs"] = begin_dialogs
        if tools is not NOT_GIVEN:
            extra["tools"] = tools
        if skills is not NOT_GIVEN:
            extra["skills"] = skills
        if custom_error_message is not NOT_GIVEN:
            extra["custom_error_message"] = custom_error_message

        def _prompt_value(value: Any, provided: bool) -> str | None:
            if not provided:
                return None
            if isinstance(value, str):
                return value.strip()
            return ""

        ctx = await self.service.update_persona(
            persona_id,
            base_prompt=system_prompt if system_prompt is not None else None,
            chat_prefix_prompt=_prompt_value(
                chat_prefix_prompt, chat_prefix_prompt is not NOT_GIVEN
            ),
            postprocess_prompt=_prompt_value(
                postprocess_prompt, postprocess_prompt is not NOT_GIVEN
            ),
            extra=extra or None,
        )
        self._invalidate_cache()
        await self.reload()
        return self._to_record(ctx)

    async def delete_persona(self, persona_id: str) -> None:
        if persona_id == SYSTEM_DEFAULT_PERSONA_ID:
            raise ValueError("The system default persona cannot be deleted.")
        try:
            await self.service.delete_persona(persona_id)
        except PersonaNotFoundError as exc:
            raise ValueError(f"Persona with ID {persona_id} does not exist.") from exc
        self._requirement_locks.pop(persona_id, None)
        self._invalidate_cache()
        await self.reload()

    # ---- persona layer specific API (new) --------------------------------

    async def get_persona_context(self, persona_id: str) -> PersonaContext | None:
        return await self.service.get_persona(persona_id)

    PROVIDER_TIMEOUT = 60.0

    async def append_requirement_with_llm(
        self,
        persona_id: str,
        requirement_text: str,
        llm_call=None,
        *,
        umo: str | None = None,
        timeout: float | None = None,
    ):
        """One persona-creation round driven by a model call (reply + note O).

        ``llm_call`` may be omitted when a provider getter has been injected by
        the host; otherwise a clear error is raised (no placeholder round).
        """
        from .conversation import append_requirement_round

        lock = self._requirement_locks.setdefault(persona_id, asyncio.Lock())
        async with lock:
            return await self._append_requirement_with_llm_locked(
                persona_id,
                requirement_text,
                llm_call,
                umo=umo,
                timeout=timeout,
                append_requirement_round=append_requirement_round,
            )

    async def _append_requirement_with_llm_locked(
        self,
        persona_id: str,
        requirement_text: str,
        llm_call,
        *,
        umo: str | None,
        timeout: float | None,
        append_requirement_round,
    ):
        summary_llm_call = None
        if llm_call is None:
            getter = getattr(self, "_provider_getter", None)
            if getter is None:
                raise PersonaProviderUnavailableError(
                    "no LLM provider configured for persona conversation"
                )
            settings = newhuman_settings(self._config_for(umo))
            creation_cfg = settings.get("creation", {})
            summary_cfg = settings.get("summary", {})
            limit = timeout or float(
                int_setting(
                    creation_cfg.get("timeout_seconds"),
                    int(self.PROVIDER_TIMEOUT),
                    minimum=1,
                    maximum=600,
                )
            )
            summary_limit = (
                timeout
                or float(
                    int_setting(
                        summary_cfg.get("timeout_seconds"),
                        0,
                        minimum=0,
                        maximum=600,
                    )
                )
                or limit
            )

            async def resolve_provider(provider_id: Any, call_timeout: float):
                if isinstance(provider_id, str) and provider_id.strip():
                    lookup = getattr(self, "_provider_lookup", None)
                    if lookup is not None:
                        try:
                            found = lookup(provider_id.strip())
                            if asyncio.iscoroutine(found):
                                found = await found
                            if found is not None:
                                return found
                            logger.warning(
                                "configured provider %s was not found; falling back",
                                provider_id,
                            )
                        except Exception:
                            logger.warning(
                                "configured provider lookup failed; falling back",
                                exc_info=True,
                            )
                provider = await asyncio.wait_for(getter(umo), timeout=call_timeout)
                if provider is None:
                    raise PersonaProviderUnavailableError(
                        "no LLM provider available for persona conversation"
                    )
                return provider

            def make_call(provider: Any, call_timeout: float):
                async def _call(system: str, prompt: str) -> str:
                    response = await asyncio.wait_for(
                        provider.text_chat(prompt=prompt, system_prompt=system),
                        timeout=call_timeout,
                    )
                    if getattr(response, "role", None) == "err":
                        raise RuntimeError("provider returned an error response")
                    return getattr(response, "completion_text", "") or ""

                return _call

            creation_provider = await resolve_provider(
                creation_cfg.get("provider_id"), limit
            )
            llm_call = make_call(creation_provider, limit)
            summary_provider_id = summary_cfg.get("provider_id")
            if isinstance(summary_provider_id, str) and summary_provider_id.strip():
                summary_provider = await resolve_provider(
                    summary_provider_id, summary_limit
                )
                summary_llm_call = make_call(summary_provider, summary_limit)
            else:
                summary_llm_call = make_call(creation_provider, summary_limit)

        templates = self.templates_for(umo) if self._allow_template_refresh else None
        persona, objective = await append_requirement_round(
            self.service,
            persona_id,
            requirement_text,
            llm_call,
            summary_llm_call=summary_llm_call,
            templates=templates,
        )
        # The round is already committed; a cache refresh failure must not turn
        # a successful write into an error (which would invite a duplicate retry).
        self._invalidate_cache()
        try:
            await self.reload()
        except Exception:
            logger.warning(
                "persona cache reload failed after requirement round", exc_info=True
            )
        return persona, objective

    async def append_requirement(
        self,
        persona_id: str,
        requirement_text: str,
        *,
        reply_text: str | None = None,
        objective_text: str | None = None,
    ):
        persona, objective = await self.service.append_requirement(
            persona_id,
            requirement_text,
            reply_text=reply_text,
            objective_text=objective_text,
        )
        self._invalidate_cache()
        await self.reload()
        return persona, objective

    # ---- v3 compatibility view -------------------------------------------

    def get_persona_v3_by_id(
        self, persona_id: str | None, umo: Any = None
    ) -> dict | None:
        if not persona_id:
            return None
        personas_v3 = self.personas_v3
        if umo is not None:
            snapshot = self._scoped_snapshots.get(str(umo))
            if snapshot is not None:
                personas_v3 = snapshot["personas_v3"]
        persona = next(
            (p for p in personas_v3 if p["name"] == persona_id),
            None,
        )
        if persona is not None:
            return persona
        if persona_id == SYSTEM_DEFAULT_PERSONA_ID:
            return self._default_personality(self.templates_for(umo))
        return None

    def _default_personality(self, templates: Any = None) -> dict:
        rendered = self.service.chat_system_prompt(
            PersonaContext(persona_id=SYSTEM_DEFAULT_PERSONA_ID),
            templates=templates,
        )
        return {
            "prompt": rendered,
            "name": SYSTEM_DEFAULT_PERSONA_ID,
            "begin_dialogs": [],
            "mood_imitation_dialogs": [],
            "tools": None,
            "skills": None,
            "custom_error_message": None,
            "_begin_dialogs_processed": [],
            "_mood_imitation_dialogs_processed": "",
        }

    async def get_default_persona_v3(self, umo: Any = None) -> dict:
        default_persona_id = self._configured_default_persona(umo)
        await self.reload(umo)
        snapshot = self._scoped_snapshots.get(str(umo)) if umo is not None else None
        personas_snapshot = list(
            snapshot["personas_v3"] if snapshot is not None else self.personas_v3
        )
        persona = next(
            (item for item in personas_snapshot if item["name"] == default_persona_id),
            None,
        )
        if persona is not None:
            return persona
        # Fall back to the stored system default persona (as get_v3_persona_data
        # does), and only then to the blank built-in default.
        persona = next(
            (
                item
                for item in personas_snapshot
                if item["name"] == SYSTEM_DEFAULT_PERSONA_ID
            ),
            None,
        )
        if persona is not None:
            return persona
        return self._default_personality(self.templates_for(umo))

    async def resolve_selected_persona(
        self,
        *,
        umo: Any,
        platform_name: str,
    ) -> tuple[str | None, dict | None, bool]:
        await self.reload(umo)
        snapshot = self._scoped_snapshots.get(str(umo)) if umo is not None else None
        personas_snapshot = list(
            snapshot["personas_v3"] if snapshot is not None else self.personas_v3
        )
        cfg = self.acm.get_conf(umo) if self.acm is not None else {}
        if not isinstance(cfg, dict):
            cfg = {}
        agent_runner = cfg.get("agent")
        if not isinstance(agent_runner, dict):
            agent_runner = {}
        runner_config = agent_runner.get("config")
        if not isinstance(runner_config, dict):
            runner_config = {}
        try:
            from astrbot.core.session_overrides import get_overrides

            overrides = await get_overrides(str(umo))
        except Exception:  # pragma: no cover - optional in standalone use
            overrides = {}
        persona_path = "agent.config.persona.persona_id"
        legacy_path = "agent.config.persona_id"
        persona_cfg = runner_config.get("persona")
        nested = (
            persona_cfg.get("persona_id") if isinstance(persona_cfg, dict) else None
        )
        flat = runner_config.get("persona_id")
        if agent_runner.get("runtime") == "astrbot":
            preferred = persona_path
            primary, fallback = nested, flat
        else:
            preferred = legacy_path
            primary, fallback = flat, nested
        # Only the path that the current runtime actually reads is authoritative;
        # reading the other runtime's legacy path here would make review/listing
        # disagree with the config actually injected for generation.
        override_id = overrides.get(preferred)
        if isinstance(override_id, str):
            override_id = override_id.strip()
        if override_id not in (None, ""):
            persona_id = override_id
        else:
            persona_id = primary or fallback or SYSTEM_DEFAULT_PERSONA_ID
        persona_id = persona_id or SYSTEM_DEFAULT_PERSONA_ID
        persona = next(
            (item for item in personas_snapshot if item["name"] == persona_id),
            None,
        )
        # WebChat used to silently replace the implicit default persona with a
        # hard-coded prompt while the reviewer still judged against the dynamic
        # default persona's notes.  The dynamic default persona is now used for
        # both generation and review; only a truly missing persona falls back
        # to the ChatUI special prompt.
        use_webchat_special_default = False
        if not persona and platform_name == "webchat" and persona_id != "[%None]":
            persona_id = "_chatui_default_"
            use_webchat_special_default = True
        if persona is not None:
            persona = await self._with_chat_context_mode(persona, umo)
        return persona_id, persona, use_webchat_special_default

    def _chat_context_mode(self, umo: Any = None) -> str:
        """Which way the persona reaches the chat window: memory | prompt | dual_phase."""
        try:
            mode = newhuman_settings(self._config_for(umo)).get("chat_context_mode")
        except Exception:
            mode = None
        mode = str(mode or "").strip().lower()
        if mode not in CHAT_CONTEXT_MODES:
            return CHAT_CONTEXT_MODE_MEMORY
        return mode

    async def _with_chat_context_mode(self, persona: dict, umo: Any = None) -> dict:
        """Rewrite a chat persona dict according to ``newhuman.chat_context_mode``.

        ``memory`` (default, the spec): the system prompt carries only the stage
        instruction; A is replayed as prior turns of the same window.
        ``dual_phase``: same stage instruction plus a two-block output format
        (``<<<A:nonce>>>`` persona digest first, ``<<<SIM:nonce>>>`` line
        second, one nonce); the old A is **not** replayed as prior turns, so
        ``_chat_memory_turns`` is empty and the digest is written by the model
        in this very completion.  ``prompt`` keeps the legacy behaviour (whole
        persona rendered into the system prompt).  Returns a copy; cached
        snapshots are not mutated.

        ``memory``/``dual_phase`` apply to *every* persona, including ones
        without an A row (e.g. the built-in system default): the stage
        instruction is rendered from an empty context there, so the shape of
        the system prompt never depends on whether A exists or on the store
        being reachable.
        """
        mode = self._chat_context_mode(umo)
        if mode not in (CHAT_CONTEXT_MODE_MEMORY, CHAT_CONTEXT_MODE_DUAL_PHASE):
            return persona
        dual_phase = mode == CHAT_CONTEXT_MODE_DUAL_PHASE
        persona_id = persona.get("name") or SYSTEM_DEFAULT_PERSONA_ID
        context = None
        try:
            context = await self.service.get_persona(persona_id)
        except Exception:
            # A store failure must not silently downgrade the persona back to
            # prompt mode; log it and degrade to the empty memory context.
            logger.warning(
                "chat_context_mode=%s: failed to load the persona context for "
                "%r; degrading to an empty context.",
                mode,
                persona_id,
                exc_info=True,
            )
            context = None
        if context is None:
            # No A for this persona (e.g. the built-in system default): memory
            # mode still applies, rendered from an empty context.
            context = PersonaContext(persona_id=persona_id, name=persona_id)
        from .simulation import new_sim_nonce

        nonce = new_sim_nonce()
        rewritten = dict(persona)
        if dual_phase:
            rewritten["prompt"] = render_dual_phase_stage_instruction(context, nonce)
            rewritten["_chat_memory_turns"] = []
            rewritten["_sim_nonce"] = nonce
            rewritten["_chat_dual_phase"] = True
            return rewritten
        rewritten["prompt"] = render_chat_stage_instruction(context, sim_nonce=nonce)
        rewritten["_chat_memory_turns"] = render_chat_memory_turns(context)
        rewritten["_sim_nonce"] = nonce
        return rewritten

    def _build_v3_data(
        self,
        personas: list[PersonaRecord],
        templates: Any = None,
        default_persona: str | None = None,
    ) -> tuple[list[dict], list[dict], dict | None]:
        selected_default_id = default_persona or self.default_persona
        v3_persona_config = [
            {
                "prompt": persona.rendered_prompt,
                "name": persona.persona_id,
                "begin_dialogs": persona.begin_dialogs or [],
                "mood_imitation_dialogs": [],
                "tools": persona.tools,
                "skills": persona.skills,
                "custom_error_message": persona.custom_error_message,
            }
            for persona in personas
        ]
        personas_v3: list[dict] = []
        selected_default_persona: dict | None = None
        for persona_cfg in v3_persona_config:
            bd_processed: list[dict] = []
            begin_dialogs = persona_cfg.get("begin_dialogs") or []
            if begin_dialogs:
                if len(begin_dialogs) % 2 != 0:
                    logger.error(
                        "%s 人格情景预设对话格式不对，条数应该为偶数。",
                        persona_cfg["name"],
                    )
                    begin_dialogs = []
                user_turn = True
                for dialog in begin_dialogs:
                    bd_processed.append(
                        {
                            "role": "user" if user_turn else "assistant",
                            "content": dialog,
                            "_no_save": True,
                        }
                    )
                    user_turn = not user_turn
            persona = {
                **persona_cfg,
                "_begin_dialogs_processed": bd_processed,
                "_mood_imitation_dialogs_processed": "",
            }
            if persona["name"] == selected_default_id:
                selected_default_persona = persona
            personas_v3.append(persona)
        if not selected_default_persona and personas_v3:
            selected_default_persona = next(
                (p for p in personas_v3 if p["name"] == SYSTEM_DEFAULT_PERSONA_ID),
                personas_v3[0],
            )
        if not selected_default_persona:
            selected_default_persona = self._default_personality(templates)
            personas_v3.append(selected_default_persona)
        return v3_persona_config, personas_v3, selected_default_persona

    def get_v3_persona_data(
        self, templates: Any = None, default_persona: str | None = None
    ):
        selected_default_id = default_persona or self.default_persona
        v3_persona_config, personas_v3, selected_default_persona = self._build_v3_data(
            self.personas, templates, selected_default_id
        )
        self.personas_v3 = personas_v3
        self.selected_default_persona_v3 = selected_default_persona
        self.persona_v3_config = v3_persona_config
        self.selected_default_persona = next(
            (
                p
                for p in self.personas
                if p.persona_id == selected_default_persona["name"]
            ),
            None,
        )
        return v3_persona_config, personas_v3, selected_default_persona

    # ---- folder compatibility (legacy attributes live in extra) ----------

    async def get_personas_by_folder(self, folder_id: str | None = None):
        personas = await self.get_all_personas()
        if folder_id is None:
            return [p for p in personas if p.folder_id is None]
        return [p for p in personas if p.folder_id == folder_id]

    async def move_persona_to_folder(self, persona_id: str, folder_id: str | None):
        try:
            ctx = await self.service.update_persona(
                persona_id, extra={"folder_id": folder_id or None}
            )
        except PersonaNotFoundError as exc:
            raise ValueError(f"Persona with ID {persona_id} does not exist.") from exc
        self._invalidate_cache()
        await self.reload()
        return self._to_record(ctx)

    async def batch_update_sort_order(self, items: list[dict]) -> None:
        persona_items = {
            i.get("id"): int(i.get("sort_order") or 0)
            for i in items
            if i.get("type") == "persona"
        }
        for persona_id, sort_order in persona_items.items():
            try:
                await self.service.update_persona(
                    persona_id, extra={"sort_order": sort_order}
                )
            except PersonaNotFoundError:
                continue
        if persona_items:
            self._invalidate_cache()
            await self.reload()
        folder_items = [i for i in items if i.get("type") == "folder"]
        raw_db = getattr(self, "_raw_db", None)
        if raw_db is not None and folder_items:
            await raw_db.batch_update_sort_order(folder_items)

    def _require_db(self):
        if self.db is None:
            raise RuntimeError("persona folder storage requires a host database")
        return self.db

    async def create_folder(self, *args, **kwargs):
        return await self._require_db().insert_persona_folder(*args, **kwargs)

    async def get_folder(self, folder_id: str):
        if not folder_id:
            return None
        return await self._require_db().get_persona_folder_by_id(folder_id)

    async def get_folders(self, parent_id: str | None = None):
        return await self._require_db().get_persona_folders(parent_id)

    async def get_all_folders(self):
        return await self._require_db().get_all_persona_folders()

    async def update_folder(self, *args, **kwargs):
        return await self._require_db().update_persona_folder(*args, **kwargs)

    async def delete_folder(self, folder_id: str) -> None:
        # Require host storage before mutating personas, so a missing DB does
        # not silently leave the host folder behind while reporting success.
        db = self._require_db()
        for record in await self.get_personas_by_folder(folder_id):
            try:
                await self.service.update_persona(
                    record.persona_id, extra={"folder_id": None}
                )
            except PersonaNotFoundError:
                continue
        await db.delete_persona_folder(folder_id)
        await self.reload()

    async def get_folder_tree(self) -> list[dict]:
        all_folders = await self.get_all_folders()
        folder_map: dict[str, dict] = {}
        for folder in all_folders:
            folder_map[folder.folder_id] = {
                "folder_id": folder.folder_id,
                "name": folder.name,
                "parent_id": folder.parent_id,
                "description": getattr(folder, "description", None),
                "sort_order": folder.sort_order,
                "children": [],
            }
        roots: list[dict] = []
        for folder_data in folder_map.values():
            parent_id = folder_data["parent_id"]
            if parent_id is None:
                roots.append(folder_data)
            elif parent_id in folder_map:
                folder_map[parent_id]["children"].append(folder_data)

        def sort_folders(folders: list[dict]) -> list[dict]:
            folders.sort(key=lambda f: (f["sort_order"], f["name"]))
            for f in folders:
                if f["children"]:
                    f["children"] = sort_folders(f["children"])
            return folders

        return sort_folders(roots)
