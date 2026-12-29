from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from astrbot.dashboard.responses import ApiError, error, ok
from astrbot.dashboard.schemas import BotCleanupTarget, BotConfigRequest, EnabledPatch
from astrbot.dashboard.services.config_service import (
    BotConfigService,
    redact_provider_secrets,
    restore_provider_secrets,
)

from .auth import AuthContext, ScopeDependency

router = APIRouter(tags=["Bots"])
legacy_router = APIRouter(
    prefix="/api/config/platform",
    tags=["Dashboard Bots"],
    include_in_schema=False,
)


require_bot_scope = ScopeDependency("bot")


async def get_service(request: Request) -> BotConfigService:
    return request.app.state.services.bots


async def _json_or_empty(request: Request) -> dict:
    try:
        data = await request.json()
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _required_text(value: object, name: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"Missing key: {name}")
    return text


def _config_from_body(body: dict) -> dict:
    config = body.get("config")
    if isinstance(config, dict):
        return config
    return {
        key: value
        for key, value in body.items()
        if key not in {"bot_id", "config", "enabled"}
    }


def _bot_api_error(exc: ValueError) -> ApiError:
    text = str(exc or "")
    lowered = text.lower()
    if "not found" in lowered or "不存在" in text:
        return ApiError(text or "Bot not found", status_code=404)
    if "already exists" in lowered or "已经存在" in text or "已存在" in text:
        return ApiError(text or "Bot already exists", status_code=409)
    return ApiError(text or "Invalid bot configuration", status_code=400)


def _alias_error(message: str):
    return error(message)


@router.get("/bot-types")
async def list_bot_types(
    request: Request,
    _auth: AuthContext = Depends(require_bot_scope),
    service: BotConfigService = Depends(get_service),
):
    logo_tokens = (
        await request.app.state.services.config_display.get_platform_logo_tokens()
    )
    return ok(service.list_bot_types(logo_tokens=logo_tokens))


@router.get("/bots")
async def list_bots(
    enabled: bool | None = Query(default=None),
    type_: str | None = Query(default=None, alias="type"),
    _auth: AuthContext = Depends(require_bot_scope),
    service: BotConfigService = Depends(get_service),
):
    data = service.list_bots(enabled=enabled, type_=type_)
    if _auth.via == "api_key":
        data = redact_provider_secrets(data)
    return ok(data)


@router.post("/bots")
async def create_bot(
    payload: BotConfigRequest,
    _auth: AuthContext = Depends(require_bot_scope),
    service: BotConfigService = Depends(get_service),
):
    try:
        await service.create_bot(payload.to_dashboard_config())
    except ValueError as exc:
        raise _bot_api_error(exc) from exc
    return ok(message="新增平台配置成功~")


@router.get("/bots/stats")
async def list_bot_stats(
    _auth: AuthContext = Depends(require_bot_scope),
    service: BotConfigService = Depends(get_service),
):
    return ok(service.get_bot_stats())


@router.get("/bots/by-id")
async def get_bot_by_id(
    bot_id: str = Query(...),
    _auth: AuthContext = Depends(require_bot_scope),
    service: BotConfigService = Depends(get_service),
):
    try:
        data = service.get_bot(bot_id)
        if _auth.via == "api_key":
            data = redact_provider_secrets(data)
        return ok(data)
    except ValueError as exc:
        raise _bot_api_error(exc) from exc


@router.put("/bots/by-id")
async def update_bot_by_id(
    payload: BotConfigRequest,
    _auth: AuthContext = Depends(require_bot_scope),
    service: BotConfigService = Depends(get_service),
):
    try:
        bot_id = _required_text(payload.bot_id, "bot_id")
        config = payload.to_dashboard_config(
            fallback_id=bot_id, inject_default_enabled=False
        )
        if _auth.via == "api_key":
            config = restore_provider_secrets(config, service.get_bot(bot_id)["bot"])
        await service.update_bot(bot_id, config)
    except ValueError as exc:
        raise _bot_api_error(exc) from exc
    return ok(message="更新平台配置成功~")


@router.delete("/bots/by-id")
async def delete_bot_by_id(
    bot_id: str = Query(...),
    cleanup: list[BotCleanupTarget] | None = Query(default=None),
    _auth: AuthContext = Depends(require_bot_scope),
    service: BotConfigService = Depends(get_service),
):
    try:
        await service.delete_bot(bot_id, cleanup=cleanup)
    except ValueError as exc:
        raise _bot_api_error(exc) from exc
    return ok(message="删除平台配置成功~")


@router.patch("/bots/enabled")
async def set_bot_enabled_by_id(
    payload: BotConfigRequest,
    _auth: AuthContext = Depends(require_bot_scope),
    service: BotConfigService = Depends(get_service),
):
    try:
        bot_id = _required_text(payload.bot_id, "bot_id")
        if payload.enabled is None:
            raise ValueError("Missing key: enabled")
        await service.set_bot_enabled(bot_id, bool(payload.enabled))
    except ValueError as exc:
        raise _bot_api_error(exc) from exc
    return ok(message="更新平台配置成功~")


@router.post("/bots/test")
async def test_bot_by_id(
    request: Request,
    payload: BotConfigRequest,
    _auth: AuthContext = Depends(require_bot_scope),
):
    try:
        bot_id = _required_text(payload.bot_id, "bot_id")
    except ValueError as exc:
        raise _bot_api_error(exc) from exc
    platform_service = request.app.state.services.platforms
    try:
        return ok(await platform_service.test_platform_capabilities(bot_id))
    except Exception as exc:
        status_code = getattr(exc, "status_code", 500)
        raise ApiError(
            str(exc) or "Bot capability test failed", status_code=status_code
        ) from exc


@router.patch("/bots/{bot_id:path}/enabled")
async def set_bot_enabled(
    bot_id: str,
    payload: EnabledPatch,
    _auth: AuthContext = Depends(require_bot_scope),
    service: BotConfigService = Depends(get_service),
):
    try:
        await service.set_bot_enabled(bot_id, payload.enabled)
    except ValueError as exc:
        raise _bot_api_error(exc) from exc
    return ok(message="更新平台配置成功~")


@router.post("/bots/{bot_id:path}/test")
async def test_bot(
    bot_id: str,
    request: Request,
    _auth: AuthContext = Depends(require_bot_scope),
):
    platform_service = request.app.state.services.platforms
    try:
        return ok(await platform_service.test_platform_capabilities(bot_id))
    except Exception as exc:
        status_code = getattr(exc, "status_code", 500)
        raise ApiError(
            str(exc) or "Bot capability test failed", status_code=status_code
        ) from exc


@router.get("/bots/{bot_id:path}")
async def get_bot(
    bot_id: str,
    _auth: AuthContext = Depends(require_bot_scope),
    service: BotConfigService = Depends(get_service),
):
    try:
        data = service.get_bot(bot_id)
        if _auth.via == "api_key":
            data = redact_provider_secrets(data)
        return ok(data)
    except ValueError as exc:
        raise _bot_api_error(exc) from exc


@router.put("/bots/{bot_id:path}")
async def update_bot(
    bot_id: str,
    payload: BotConfigRequest,
    _auth: AuthContext = Depends(require_bot_scope),
    service: BotConfigService = Depends(get_service),
):
    try:
        config = payload.to_dashboard_config(
            fallback_id=bot_id, inject_default_enabled=False
        )
        if _auth.via == "api_key":
            config = restore_provider_secrets(config, service.get_bot(bot_id)["bot"])
        await service.update_bot(bot_id, config)
    except ValueError as exc:
        raise _bot_api_error(exc) from exc
    return ok(message="更新平台配置成功~")


@router.delete("/bots/{bot_id:path}")
async def delete_bot(
    bot_id: str,
    cleanup: list[BotCleanupTarget] | None = Query(default=None),
    _auth: AuthContext = Depends(require_bot_scope),
    service: BotConfigService = Depends(get_service),
):
    try:
        await service.delete_bot(bot_id, cleanup=cleanup)
    except ValueError as exc:
        raise _bot_api_error(exc) from exc
    return ok(message="删除平台配置成功~")


@legacy_router.get("/list")
async def list_dashboard_alias_platforms(
    _auth: AuthContext = Depends(require_bot_scope),
    service: BotConfigService = Depends(get_service),
):
    return ok({"platforms": service.list_bots()["bots"]})


@legacy_router.post("/new")
async def create_dashboard_alias_platform(
    payload: BotConfigRequest,
    _auth: AuthContext = Depends(require_bot_scope),
    service: BotConfigService = Depends(get_service),
):
    try:
        await service.create_bot(payload.to_dashboard_config())
        return ok(message="新增平台配置成功~")
    except ValueError as exc:
        return _alias_error(str(exc))


@legacy_router.post("/update")
async def update_dashboard_alias_platform(
    request: Request,
    _auth: AuthContext = Depends(require_bot_scope),
    service: BotConfigService = Depends(get_service),
):
    body = await _json_or_empty(request)
    bot_id = body.get("id")
    config = body.get("config")
    if not bot_id or not isinstance(config, dict):
        return _alias_error("参数错误")
    try:
        await service.update_bot(
            str(bot_id),
            BotConfigRequest(config=config).to_dashboard_config(
                fallback_id=str(bot_id), inject_default_enabled=False
            ),
        )
        return ok(message="更新平台配置成功~")
    except ValueError as exc:
        return _alias_error(str(exc))


@legacy_router.post("/delete")
async def delete_dashboard_alias_platform(
    request: Request,
    _auth: AuthContext = Depends(require_bot_scope),
    service: BotConfigService = Depends(get_service),
):
    body = await _json_or_empty(request)
    bot_id = body.get("id")
    if not bot_id:
        return _alias_error("缺少参数 id")
    try:
        await service.delete_bot(str(bot_id))
        return ok(message="删除平台配置成功~")
    except ValueError as exc:
        return _alias_error(str(exc))
