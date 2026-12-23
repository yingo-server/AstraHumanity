from __future__ import annotations

from typing import Any

import inspect
import logging

from astrbot.core.core_lifecycle import AstrBotCoreLifecycle
from astrbot.core.persona_contract import (
    MAX_OBJECTIVE_CHARS,
    MAX_REPLY_CHARS,
    MAX_REQUIREMENT_CHARS,
    PersonaNotFoundError,
    PersonaProviderUnavailableError,
)
from astrbot.core.resource_settings import without_sandbox_skill_selections
from astrbot.core.sentinels import NOT_GIVEN

logger = logging.getLogger(__name__)


class PersonaServiceError(Exception):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


    _OPTIONAL_BACKEND_FIELD_DEFAULTS = {
        "folder_id": None,
        "sort_order": 0,
        "chat_prefix_prompt": None,
        "postprocess_prompt": None,
        "messages": None,
        "objectives": None,
    }

    @classmethod
    def _prepare_backend_kwargs(
        cls, method: Any, kwargs: dict[str, Any]
    ) -> dict[str, Any]:
        """Filter harmless defaults and reject unsupported meaningful fields."""
        try:
            signature = inspect.signature(method)
        except (TypeError, ValueError):
            return kwargs
        if any(
            parameter.kind is inspect.Parameter.VAR_KEYWORD
            for parameter in signature.parameters.values()
        ):
            return kwargs
        unsupported = [
            key for key in kwargs if key not in signature.parameters
        ]
        for key in unsupported:
            value = kwargs[key]
            if (
                key in cls._OPTIONAL_BACKEND_FIELD_DEFAULTS
                and value == cls._OPTIONAL_BACKEND_FIELD_DEFAULTS[key]
            ):
                kwargs.pop(key)
                continue
            raise PersonaServiceError(
                f"当前人格后端不支持字段: {key}", 501
            )
        return kwargs

class PersonaService:
    def __init__(self, core_lifecycle: AstrBotCoreLifecycle) -> None:
        self.persona_mgr = core_lifecycle.persona_mgr

    async def list_personas(
        self,
        folder_id: str | None,
        filter_by_folder: bool,
    ) -> list[dict]:
        if filter_by_folder:
            personas = await self.persona_mgr.get_personas_by_folder(
                folder_id if folder_id else None
            )
        else:
            personas = await self.persona_mgr.get_all_personas()
        return [self.serialize_persona(persona) for persona in personas]

    async def get_persona_detail(self, data: object) -> dict:
        payload = self._payload(data)
        persona_id = payload.get("persona_id")

        if not persona_id:
            raise PersonaServiceError("缺少必要参数: persona_id")

        try:
            persona = await self.persona_mgr.get_persona(persona_id)
        except (ValueError, LookupError) as exc:
            raise PersonaServiceError("人格不存在", 404) from exc
        if not persona:
            raise PersonaServiceError("人格不存在", 404)

        return await self._persona_with_context(persona)

    async def _persona_with_context(self, persona) -> dict:
        data = self.serialize_persona(persona)
        get_context = getattr(self.persona_mgr, "get_persona_context", None)
        ctx = await get_context(persona.persona_id) if callable(get_context) else None
        if ctx is not None:
            data["messages"] = [
                {
                    "role": m.role,
                    "content": m.content,
                    "seq": m.seq,
                    "created_at": m.created_at,
                }
                for m in ctx.messages
            ]
            data["objectives"] = [
                {
                    "text": o.text,
                    "round_index": o.round_index,
                    "seq": o.seq,
                    "created_at": o.created_at,
                }
                for o in ctx.objectives
            ]
        else:
            data["messages"] = []
            data["objectives"] = []
        data["rendered_prompt"] = getattr(persona, "rendered_prompt", "")
        return data

    async def add_persona_requirement(self, persona_id: str, text: str) -> dict:
        """One persona-creation conversation round: requirement -> reply + O."""
        if not persona_id:
            raise PersonaServiceError("缺少必要参数: persona_id")
        if not isinstance(text, str):
            raise PersonaServiceError("要求内容必须为字符串", 400)
        text = text.strip()
        if not text:
            raise PersonaServiceError("要求内容不能为空")
        if len(text) > MAX_REQUIREMENT_CHARS:
            raise PersonaServiceError(
                f"要求内容不能超过 {MAX_REQUIREMENT_CHARS} 字", 400
            )
        append_requirement = getattr(self.persona_mgr, "append_requirement_with_llm", None)
        if not callable(append_requirement):
            raise PersonaServiceError(
                "当前人格后端不支持人格创建对话", 501
            )
        try:
            await append_requirement(persona_id, text)
        except PersonaNotFoundError as exc:
            raise PersonaServiceError("人格不存在", 404) from exc
        except PersonaProviderUnavailableError as exc:
            logger.warning("persona requirement round unavailable", exc_info=True)
            raise PersonaServiceError("人格对话服务暂不可用，请稍后重试", 503) from exc
        except ValueError as exc:
            raise PersonaServiceError(str(exc) or "请求参数无效", 400) from exc
        except Exception as exc:  # provider/model failure, already logged by conversation
            logger.warning("persona requirement round failed", exc_info=True)
            raise PersonaServiceError("人格对话失败，请稍后重试", 502) from exc
        try:
            record = await self.persona_mgr.get_persona(persona_id)
        except ValueError as exc:
            raise PersonaServiceError("人格不存在", 404) from exc
        payload = await self._persona_with_context(record)
        payload["message"] = "已记录要求"
        return payload

    async def create_persona(self, data: object) -> dict:
        payload = self._payload(data)
        raw_persona_id = payload.get("persona_id")
        raw_system_prompt = payload.get("system_prompt")
        persona_id = str(raw_persona_id).strip() if raw_persona_id is not None else ""
        system_prompt = (
            str(raw_system_prompt).strip() if raw_system_prompt is not None else ""
        )
        begin_dialogs = payload.get("begin_dialogs", [])
        tools = payload.get("tools")
        skills = payload.get("skills")
        custom_error_message = self._normalize_custom_error_message(
            payload.get("custom_error_message")
        )
        chat_prefix_prompt = payload.get("chat_prefix_prompt")
        postprocess_prompt = payload.get("postprocess_prompt")
        messages = payload.get("messages")
        objectives = payload.get("objectives")
        folder_id = payload.get("folder_id") or None
        sort_order = payload.get("sort_order", 0)

        if not persona_id:
            raise PersonaServiceError("人格ID不能为空")
        if messages is not None and not isinstance(messages, list):
            raise PersonaServiceError("messages 必须是列表")
        if objectives is not None and not isinstance(objectives, list):
            raise PersonaServiceError("objectives 必须是列表")
        if isinstance(messages, list):
            if len(messages) > 5000:
                raise PersonaServiceError("导入的对话记录过多（最多 5000 条）")
            for item in messages:
                if not isinstance(item, dict):
                    raise PersonaServiceError("对话记录格式不正确")
                # Writer truncates to MAX_REPLY_CHARS + "…"; accept that exact
                # round-tripped length so self-exported files always re-import.
                if len(str(item.get("content") or "")) > MAX_REPLY_CHARS + 1:
                    raise PersonaServiceError("单条对话记录过长")
        if isinstance(objectives, list):
            if len(objectives) > 5000:
                raise PersonaServiceError("导入的客观要点过多（最多 5000 条）")
            for item in objectives:
                text = item.get("text") if isinstance(item, dict) else item
                if item is not None and not isinstance(item, (dict, str)):
                    raise PersonaServiceError("客观要点格式不正确")
                if len(str(text or "")) > MAX_OBJECTIVE_CHARS + 1:
                    raise PersonaServiceError("单条客观要点过长")

        self._validate_begin_dialogs(begin_dialogs)

        create_kwargs: dict[str, Any] = {
            "persona_id": persona_id,
            "system_prompt": system_prompt,
            "begin_dialogs": begin_dialogs if begin_dialogs else None,
            "tools": tools,
            "skills": skills,
            "custom_error_message": custom_error_message,
            "folder_id": folder_id,
            "sort_order": sort_order,
        }
        # Only forward optional prompt/context fields when set, keeping
        # compatibility with older or third-party persona managers.
        if chat_prefix_prompt:
            create_kwargs["chat_prefix_prompt"] = chat_prefix_prompt
        if postprocess_prompt:
            create_kwargs["postprocess_prompt"] = postprocess_prompt
        if isinstance(messages, list) and messages:
            create_kwargs["messages"] = messages
        if isinstance(objectives, list) and objectives:
            create_kwargs["objectives"] = objectives
        try:
            existing = await self.persona_mgr.get_persona(persona_id)
        except (ValueError, LookupError, PersonaNotFoundError):
            existing = None
        if existing is not None:
            raise PersonaServiceError(f"人格 {persona_id} 已存在", 409)
        create_kwargs = self._prepare_backend_kwargs(
            self.persona_mgr.create_persona, create_kwargs
        )
        try:
            persona = await self.persona_mgr.create_persona(**create_kwargs)
        except ValueError as exc:
            message = str(exc) or "人格创建失败"
            raise PersonaServiceError(
                message, 409 if "already exists" in message.lower() else 400
            ) from exc

        return {
            "message": "人格创建成功",
            "persona": self.serialize_persona(persona, empty_lists_for_tools=True),
        }

    async def update_persona(self, data: object) -> dict:
        payload = self._payload(data)
        persona_id = payload.get("persona_id")
        system_prompt = payload.get("system_prompt")
        begin_dialogs = payload.get("begin_dialogs")
        has_tools = "tools" in payload
        tools = payload.get("tools")
        has_skills = "skills" in payload
        skills = payload.get("skills")
        has_custom_error_message = "custom_error_message" in payload
        custom_error_message = payload.get("custom_error_message")
        has_chat_prefix_prompt = "chat_prefix_prompt" in payload
        chat_prefix_prompt = payload.get("chat_prefix_prompt")
        has_postprocess_prompt = "postprocess_prompt" in payload
        postprocess_prompt = payload.get("postprocess_prompt")

        if not persona_id:
            raise PersonaServiceError("缺少必要参数: persona_id")

        if has_custom_error_message:
            custom_error_message = self._normalize_custom_error_message(
                custom_error_message
            )

        if begin_dialogs is not None:
            self._validate_begin_dialogs(begin_dialogs)

        update_kwargs: dict[str, Any] = {"persona_id": persona_id}
        if "system_prompt" in payload:
            update_kwargs["system_prompt"] = system_prompt
        if "begin_dialogs" in payload:
            update_kwargs["begin_dialogs"] = begin_dialogs
        if has_tools:
            update_kwargs["tools"] = tools
        if has_skills:
            update_kwargs["skills"] = skills
        if has_custom_error_message:
            update_kwargs["custom_error_message"] = custom_error_message
        if has_chat_prefix_prompt:
            update_kwargs["chat_prefix_prompt"] = chat_prefix_prompt or ""
        if has_postprocess_prompt:
            update_kwargs["postprocess_prompt"] = postprocess_prompt or ""
        if "folder_id" in payload:
            update_kwargs["folder_id"] = payload.get("folder_id") or None
        if "sort_order" in payload:
            update_kwargs["sort_order"] = int(payload.get("sort_order") or 0)

        try:
            await self.persona_mgr.get_persona(persona_id)
        except ValueError as exc:
            raise PersonaServiceError("人格不存在", 404) from exc
        update_kwargs = self._prepare_backend_kwargs(
            self.persona_mgr.update_persona, update_kwargs
        )
        try:
            await self.persona_mgr.update_persona(**update_kwargs)
        except (PersonaNotFoundError, ValueError) as exc:
            if isinstance(exc, PersonaNotFoundError) or "不存在" in str(exc):
                raise PersonaServiceError("人格不存在", 404) from exc
            raise PersonaServiceError(str(exc) or "人格更新失败", 400) from exc
        return {"message": "人格更新成功"}

    async def delete_persona(self, data: object) -> dict:
        payload = self._payload(data)
        persona_id = payload.get("persona_id")

        if not persona_id:
            raise PersonaServiceError("缺少必要参数: persona_id")

        try:
            persona = await self.persona_mgr.get_persona(persona_id)
        except (ValueError, LookupError, PersonaNotFoundError) as exc:
            raise PersonaServiceError("人格不存在", 404) from exc
        if not persona:
            raise PersonaServiceError("人格不存在", 404)
        try:
            await self.persona_mgr.delete_persona(persona_id)
        except (PersonaNotFoundError, LookupError) as exc:
            raise PersonaServiceError("人格不存在", 404) from exc
        except ValueError as exc:
            message = str(exc) or "人格删除失败"
            raise PersonaServiceError(
                message, 404 if "does not exist" in message.lower() else 400
            ) from exc
        return {"message": "人格删除成功"}

    async def move_persona(self, data: object) -> dict:
        payload = self._payload(data)
        persona_id = payload.get("persona_id")
        folder_id = payload.get("folder_id")

        if not persona_id:
            raise PersonaServiceError("缺少必要参数: persona_id")

        try:
            await self.persona_mgr.move_persona_to_folder(persona_id, folder_id or None)
        except (ValueError, LookupError) as exc:
            raise PersonaServiceError(str(exc) or "人格不存在", 404) from exc
        return {"message": "人格移动成功"}

    async def list_folders(self, parent_id: str | None) -> list[dict]:
        if parent_id == "":
            parent_id = None
        folders = await self.persona_mgr.get_folders(parent_id)
        return [self.serialize_folder(folder) for folder in folders]

    async def get_folder_tree(self):
        return await self.persona_mgr.get_folder_tree()

    async def get_folder_detail(self, data: object) -> dict:
        payload = self._payload(data)
        folder_id = payload.get("folder_id")

        if not folder_id:
            raise PersonaServiceError("缺少必要参数: folder_id")

        folder = await self.persona_mgr.get_folder(folder_id)
        if not folder:
            raise PersonaServiceError("文件夹不存在", 404)

        return self.serialize_folder(folder)

    async def create_folder(self, data: object) -> dict:
        payload = self._payload(data)
        name = str(payload.get("name", "")).strip()
        parent_id = payload.get("parent_id")
        description = payload.get("description")
        sort_order = payload.get("sort_order", 0)

        if not name:
            raise PersonaServiceError("文件夹名称不能为空")

        folder = await self.persona_mgr.create_folder(
            name=name,
            parent_id=parent_id or None,
            description=description,
            sort_order=sort_order,
        )

        return {
            "message": "文件夹创建成功",
            "folder": self.serialize_folder(folder),
        }

    async def update_folder(self, data: object) -> dict:
        payload = self._payload(data)
        folder_id = payload.get("folder_id")
        name = payload.get("name") if "name" in payload else None
        parent_id = payload.get("parent_id") if "parent_id" in payload else NOT_GIVEN
        description = (
            payload.get("description") if "description" in payload else NOT_GIVEN
        )
        sort_order = payload.get("sort_order") if "sort_order" in payload else None

        if not folder_id:
            raise PersonaServiceError("缺少必要参数: folder_id")

        folder = await self.persona_mgr.get_folder(folder_id)
        if not folder:
            raise PersonaServiceError("文件夹不存在", 404)
        if parent_id is not NOT_GIVEN:
            new_parent = parent_id or None
            if new_parent is not None:
                if new_parent == folder_id:
                    raise PersonaServiceError("文件夹不能移动到自身")
                all_folders = await self.persona_mgr.get_all_folders()
                parent_map = {
                    getattr(f, "folder_id", None): getattr(f, "parent_id", None)
                    for f in all_folders
                }
                ancestors = set()
                cursor = new_parent
                while cursor is not None and cursor not in ancestors:
                    ancestors.add(cursor)
                    cursor = parent_map.get(cursor)
                if folder_id in ancestors:
                    raise PersonaServiceError("文件夹不能移动到自己的子文件夹")

        await self.persona_mgr.update_folder(
            folder_id=folder_id,
            name=name,
            parent_id=parent_id,
            description=description,
            sort_order=sort_order,
        )

        return {"message": "文件夹更新成功"}

    async def delete_folder(self, data: object) -> dict:
        payload = self._payload(data)
        folder_id = payload.get("folder_id")

        if not folder_id:
            raise PersonaServiceError("缺少必要参数: folder_id")
        folder = await self.persona_mgr.get_folder(folder_id)
        if not folder:
            raise PersonaServiceError("文件夹不存在", 404)

        await self.persona_mgr.delete_folder(folder_id)
        return {"message": "文件夹删除成功"}

    async def reorder_items(self, data: object) -> dict:
        payload = self._payload(data)
        items = payload.get("items", [])

        if not items:
            raise PersonaServiceError("items 不能为空")

        for item in items:
            if not all(key in item for key in ("id", "type", "sort_order")):
                raise PersonaServiceError(
                    "每个 item 必须包含 id, type, sort_order 字段"
                )
            if item["type"] not in ("persona", "folder"):
                raise PersonaServiceError("type 字段必须是 'persona' 或 'folder'")

        await self.persona_mgr.batch_update_sort_order(items)
        return {"message": "排序更新成功"}

    @staticmethod
    def serialize_persona(persona, empty_lists_for_tools: bool = False) -> dict:
        skills = without_sandbox_skill_selections(persona.skills)
        return {
            "persona_id": persona.persona_id,
            "system_prompt": persona.system_prompt,
            "system_prompt_override": getattr(persona, "system_prompt_override", None),
            "begin_dialogs": persona.begin_dialogs or [],
            "tools": (persona.tools or []) if empty_lists_for_tools else persona.tools,
            "skills": (skills or []) if empty_lists_for_tools else skills,
            "custom_error_message": persona.custom_error_message,
            "chat_prefix_prompt": getattr(persona, "chat_prefix_prompt", None),
            "postprocess_prompt": getattr(persona, "postprocess_prompt", None),
            "folder_id": persona.folder_id,
            "sort_order": persona.sort_order,
            "created_at": persona.created_at.isoformat()
            if persona.created_at
            else None,
            "updated_at": persona.updated_at.isoformat()
            if persona.updated_at
            else None,
        }

    @staticmethod
    def serialize_folder(folder) -> dict:
        return {
            "folder_id": folder.folder_id,
            "name": folder.name,
            "parent_id": folder.parent_id,
            "description": folder.description,
            "sort_order": folder.sort_order,
            "created_at": folder.created_at.isoformat() if folder.created_at else None,
            "updated_at": folder.updated_at.isoformat() if folder.updated_at else None,
        }

    @staticmethod
    def _normalize_custom_error_message(value):
        if value is not None:
            if not isinstance(value, str):
                raise PersonaServiceError("自定义报错回复信息必须是字符串")
            return value.strip() or None
        return None

    @staticmethod
    def _validate_begin_dialogs(begin_dialogs) -> None:
        if begin_dialogs and len(begin_dialogs) % 2 != 0:
            raise PersonaServiceError("预设对话数量必须为偶数（用户和助手轮流对话）")

    @staticmethod
    def _payload(data: object) -> dict:
        if not isinstance(data, dict):
            return {}
        if "skills" in data:
            return {**data, "skills": without_sandbox_skill_selections(data["skills"])}
        return data
