from __future__ import annotations

import secrets
import string
from time import monotonic

from astrbot.core import logger
from astrbot.core.core_lifecycle import AstrBotCoreLifecycle
from astrbot.core.log import log_context
from astrbot.core.platform import Platform
from astrbot.core.platform.sources.dingtalk.app_registration import (
    poll_dingtalk_app_registration_once,
    request_dingtalk_app_registration,
)
from astrbot.core.platform.sources.lark.app_registration import (
    poll_app_registration_once,
    request_app_registration,
)
from astrbot.core.platform.sources.lark.bot_info import request_lark_bot_info
from astrbot.core.platform.sources.qqofficial.login_registration import (
    poll_qqofficial_login_once,
    request_qqofficial_login_qr,
)
from astrbot.core.platform.sources.weixin_oc.login_registration import (
    WeixinOCLoginRegistration,
    poll_weixin_oc_login_once,
    request_weixin_oc_login_qr,
)


class PlatformServiceError(Exception):
    def __init__(self, message: str, status_code: int = 500) -> None:
        super().__init__(message)
        self.status_code = status_code


def random_platform_id_suffix() -> str:
    return "_" + "".join(secrets.choice(string.ascii_lowercase) for _ in range(4))


class PlatformService:
    def __init__(self, core_lifecycle: AstrBotCoreLifecycle) -> None:
        self.core_lifecycle = core_lifecycle
        self.platform_manager = core_lifecycle.platform_manager
        self._weixin_logins: dict[str, WeixinOCLoginRegistration] = {}

    async def handle_webhook_callback(self, webhook_uuid: str, request_obj):
        platform_adapter = self.find_platform_by_uuid(webhook_uuid)

        if not platform_adapter:
            logger.warning(f"未找到 webhook_uuid 为 {webhook_uuid} 的平台")
            raise PlatformServiceError("未找到对应平台", 404)

        meta = platform_adapter.meta()
        platform_id = meta.id or platform_adapter.config.get("id")
        with log_context(platform_id, meta.name):
            try:
                return await platform_adapter.webhook_callback(request_obj)
            except NotImplementedError as exc:
                logger.error(f"平台 {meta.name} 未实现 webhook_callback 方法")
                raise PlatformServiceError("平台未支持统一 Webhook 模式", 500) from exc
            except Exception as exc:
                logger.error(f"处理 webhook 回调时发生错误: {exc}", exc_info=True)
                raise PlatformServiceError("处理回调失败", 500) from exc

    def find_platform_by_uuid(self, webhook_uuid: str) -> Platform | None:
        for platform in self.platform_manager.platform_insts:
            if platform.config.get("webhook_uuid") == webhook_uuid:
                if platform.unified_webhook():
                    return platform
        return None

    async def test_platform_capabilities(self, platform_id: str) -> dict:
        """Probe one bot's real capabilities.

        QQ Official exposes no permission-query API, so capabilities are
        derived from the saved configuration, the live runtime instance and a
        real credential/gateway probe.
        """
        platform_id = str(platform_id or "").strip()
        if not platform_id:
            raise PlatformServiceError("Missing key: bot_id", 400)

        configs = getattr(self.platform_manager, "platforms_config", None)
        if configs is None:
            astrbot_config = getattr(self.core_lifecycle, "astrbot_config", None) or {}
            try:
                configs = astrbot_config.get("platform", [])
            except Exception:
                configs = []
        configs = list(configs or [])
        config = next(
            (
                item
                for item in configs
                if isinstance(item, dict) and item.get("id") == platform_id
            ),
            None,
        )

        instance: Platform | None = None
        for candidate in list(
            getattr(self.platform_manager, "platform_insts", []) or []
        ):
            try:
                meta = candidate.meta()
            except Exception:
                meta = None
            if getattr(meta, "id", None) == platform_id:
                instance = candidate
                break

        checks: list[dict] = []

        def add_check(name: str, ok: bool | None, detail: str = "") -> None:
            checks.append({"name": name, "ok": ok, "detail": detail})

        configured = config is not None or instance is not None
        add_check(
            "configured",
            configured,
            platform_id if configured else "platform config not found",
        )

        enabled = bool(config.get("enable")) if isinstance(config, dict) else False
        add_check("enabled", enabled, "enable=true" if enabled else "platform disabled")

        status_value = None
        if instance is not None:
            raw_status = getattr(instance, "status", None)
            status_value = getattr(raw_status, "value", raw_status)
        running = status_value == "running"
        add_check(
            "running",
            running,
            f"status={status_value}" if status_value else "no live instance",
        )

        meta_obj = None
        if instance is not None:
            try:
                meta_obj = instance.meta()
            except Exception:
                meta_obj = None

        platform_type = (
            (config or {}).get("type")
            or getattr(meta_obj, "name", None)
            or getattr(instance, "platform_type", None)
            or ""
        )

        capabilities: dict[str, object] = {
            "streaming_message": bool(
                getattr(meta_obj, "support_streaming_message", False)
            ),
            "proactive_message": bool(
                getattr(meta_obj, "support_proactive_message", False)
            ),
        }

        if platform_type in {"qq_official", "qq_official_webhook"} and isinstance(
            config, dict
        ):
            capabilities["group_c2c"] = bool(config.get("enable_group_c2c"))
            capabilities["guild_direct_message"] = bool(
                config.get("enable_guild_direct_message")
            )
            allow_group_proactive = True
            if instance is not None:
                allow_group_proactive = bool(
                    getattr(instance, "_allow_group_proactive_send", True)
                )
            capabilities["group_proactive_send"] = allow_group_proactive

            appid = str(config.get("appid") or "").strip()
            secret = str(config.get("secret") or "").strip()
            add_check("qq_credentials_configured", bool(appid and secret), "")

            if appid and secret:
                (
                    token_ok,
                    token_detail,
                    access_token,
                ) = await _probe_qq_official_access_token(appid, secret)
                add_check("qq_access_token", token_ok, token_detail)
                if token_ok and access_token:
                    gateway_ok, gateway_detail = await _probe_qq_official_gateway(
                        access_token
                    )
                    add_check("qq_gateway", gateway_ok, gateway_detail)

        last_error = None
        error_count = 0
        if instance is not None:
            try:
                error_count = len(getattr(instance, "errors", []) or [])
                err = getattr(instance, "last_error", None)
                if err is not None:
                    last_error = {
                        "message": str(getattr(err, "message", "") or ""),
                        "timestamp": getattr(
                            getattr(err, "timestamp", None), "isoformat", lambda: None
                        )(),
                    }
            except Exception:
                last_error = None

        return {
            "id": platform_id,
            "type": platform_type,
            "configured": configured,
            "enabled": enabled,
            "running": running,
            "status": status_value,
            "capabilities": capabilities,
            "checks": checks,
            "error_count": error_count,
            "last_error": last_error,
        }

    def get_platform_stats(self):
        try:
            return self.platform_manager.get_all_stats()
        except Exception as exc:
            logger.error(f"获取平台统计信息失败: {exc}", exc_info=True)
            raise PlatformServiceError(f"获取统计信息失败: {exc}", 500) from exc

    async def handle_platform_registration(
        self,
        platform_type: str,
        payload: dict,
    ) -> dict:
        try:
            action = str(payload.get("action", "")).strip().lower()
            if not action:
                raise PlatformServiceError("Missing action", 400)

            platform_config = payload.get("platform_config")
            if not isinstance(platform_config, dict):
                platform_config = {}

            if platform_type == "lark":
                return await self._handle_lark_registration(
                    action,
                    payload,
                    platform_config,
                )
            if platform_type == "weixin_oc":
                return await self._handle_weixin_oc_registration(
                    action,
                    payload,
                    platform_config,
                )
            if platform_type == "dingtalk":
                return await self._handle_dingtalk_registration(action, payload)
            if platform_type in {"qq_official", "qq_official_webhook"}:
                return await self._handle_qqofficial_registration(
                    action,
                    payload,
                    platform_config,
                )

            raise PlatformServiceError(
                f"Unsupported platform registration: {platform_type}",
                404,
            )
        except PlatformServiceError:
            raise
        except Exception as exc:
            logger.error(f"处理平台一键创建请求失败: {exc}", exc_info=True)
            raise PlatformServiceError(str(exc), 500) from exc

    async def _handle_lark_registration(
        self,
        action: str,
        payload: dict,
        platform_config: dict,
    ) -> dict:
        domain = str(platform_config.get("domain") or "").strip()

        if action == "start":
            registration = await request_app_registration(domain)
            return {
                "status": "pending",
                "device_code": registration.device_code,
                "registration_code": registration.device_code,
                "user_code": registration.user_code,
                "verification_uri": registration.verification_uri,
                "verification_uri_complete": registration.verification_uri_complete,
                "expires_in": registration.expires_in,
                "interval": registration.interval,
            }

        if action == "poll":
            device_code = str(
                payload.get("device_code") or payload.get("registration_code") or ""
            ).strip()
            if not device_code:
                raise PlatformServiceError("Missing device_code", 400)
            result = await poll_app_registration_once(
                domain=domain,
                device_code=device_code,
            )
            if result.get("status") == "created":
                try:
                    bot_info = await request_lark_bot_info(
                        domain=str(result.get("domain") or domain),
                        app_id=str(result.get("app_id") or ""),
                        app_secret=str(result.get("app_secret") or ""),
                    )
                    if bot_info.app_name:
                        result["bot_name"] = bot_info.app_name
                    if bot_info.open_id:
                        result["bot_open_id"] = bot_info.open_id
                except Exception as exc:
                    logger.error(f"获取飞书机器人信息失败: {exc}", exc_info=True)
            return result

        raise PlatformServiceError(f"Unsupported action: {action}", 400)

    async def _handle_dingtalk_registration(
        self,
        action: str,
        payload: dict,
    ) -> dict:
        if action == "start":
            registration = await request_dingtalk_app_registration()
            return {
                "status": "pending",
                "device_code": registration.device_code,
                "registration_code": registration.device_code,
                "user_code": registration.user_code,
                "verification_uri": registration.verification_uri,
                "verification_uri_complete": registration.verification_uri_complete,
                "expires_in": registration.expires_in,
                "interval": registration.interval,
            }

        if action == "poll":
            device_code = str(
                payload.get("device_code") or payload.get("registration_code") or ""
            ).strip()
            if not device_code:
                raise PlatformServiceError("Missing device_code", 400)
            result = await poll_dingtalk_app_registration_once(device_code)
            if result.get("status") == "created":
                result["platform_id_suffix"] = random_platform_id_suffix()
            return result

        raise PlatformServiceError(f"Unsupported action: {action}", 400)

    async def _handle_qqofficial_registration(
        self,
        action: str,
        payload: dict,
        platform_config: dict,
    ) -> dict:
        if action == "start":
            registration = await request_qqofficial_login_qr(platform_config)
            return {
                "status": "pending",
                "registration_code": registration.task_id,
                "task_id": registration.task_id,
                "bind_key": registration.bind_key,
                "qrcode": registration.qrcode,
                "qrcode_img_content": registration.qrcode,
                "interval": registration.interval,
            }

        if action == "poll":
            task_id = str(
                payload.get("task_id") or payload.get("registration_code") or ""
            ).strip()
            bind_key = str(payload.get("bind_key") or "").strip()
            if not task_id:
                raise PlatformServiceError("Missing task_id", 400)
            if not bind_key:
                raise PlatformServiceError("Missing bind_key", 400)
            return await poll_qqofficial_login_once(
                platform_config=platform_config,
                task_id=task_id,
                bind_key=bind_key,
            )

        raise PlatformServiceError(f"Unsupported action: {action}", 400)

    async def _handle_weixin_oc_registration(
        self,
        action: str,
        payload: dict,
        platform_config: dict,
    ) -> dict:
        # WebUI QR login starts at the official origin. Only iLink can change
        # the polling host, and only for the ticket it redirected.
        platform_config = platform_config.copy()
        platform_config.pop("weixin_oc_base_url", None)
        if action == "start":
            registration = await request_weixin_oc_login_qr(platform_config)
            now = monotonic()
            self._weixin_logins = {
                key: login
                for key, login in self._weixin_logins.items()
                if login.expires_at > now
            }
            if len(self._weixin_logins) >= 256:
                self._weixin_logins.pop(next(iter(self._weixin_logins)))
            self._weixin_logins[registration.qrcode] = registration
            return {
                "status": "pending",
                "registration_code": registration.qrcode,
                "qrcode": registration.qrcode,
                "qrcode_img_content": registration.qrcode_img_content,
                "interval": registration.interval,
            }

        verify_code = str(payload.get("verify_code") or "").strip()
        if verify_code and (not verify_code.isascii() or not verify_code.isdecimal()):
            raise PlatformServiceError("Invalid WeChat verification code", 400)
        if action == "verify":
            from astrbot.core.platform.sources.weixin_oc.weixin_oc_adapter import (
                WeixinOCAdapter,
            )

            session_key = str(payload.get("registration_code") or "")
            platform_id = platform_config.get("id")
            for adapter in self.platform_manager.platform_insts:
                if adapter.meta().id == platform_id and isinstance(
                    adapter, WeixinOCAdapter
                ):
                    if adapter.submit_login_code(session_key, verify_code):
                        return {"status": "verifying"}
                    break
            raise PlatformServiceError("WeChat QR challenge is no longer active", 409)

        if action == "poll":
            qrcode = str(
                payload.get("qrcode") or payload.get("registration_code") or ""
            ).strip()
            if not qrcode:
                raise PlatformServiceError("Missing qrcode", 400)
            login = self._weixin_logins.get(qrcode)
            if login is None or login.expires_at <= monotonic():
                self._weixin_logins.pop(qrcode, None)
                return {"status": "expired", "qr_status": "expired"}
            result = await poll_weixin_oc_login_once(
                platform_config=platform_config,
                qrcode=qrcode,
                redirect_host=login.redirect_host,
                verify_code=verify_code,
            )
            if host := result.pop("redirect_host", None):
                login.redirect_host = host
            if result["status"] not in {"pending", "verification_required", "retry"}:
                self._weixin_logins.pop(qrcode, None)
            if result.get("status") == "created":
                result["platform_id_suffix"] = random_platform_id_suffix()
            return result

        raise PlatformServiceError(f"Unsupported action: {action}", 400)


async def _probe_qq_official_access_token(
    appid: str, secret: str
) -> tuple[bool, str, str]:
    """Ask QQ for an app access token to verify the configured credentials."""
    import aiohttp

    url = "https://bots.qq.com/app/getAppAccessToken"
    try:
        timeout = aiohttp.ClientTimeout(total=8)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(
                url, json={"appId": appid, "clientSecret": secret}
            ) as response:
                data = await response.json(content_type=None)
    except Exception as exc:  # noqa: BLE001 - probe failures are reported, not raised
        return False, f"request failed: {type(exc).__name__}", ""
    if isinstance(data, dict) and data.get("access_token"):
        return True, "access token issued", str(data["access_token"])
    detail = ""
    if isinstance(data, dict):
        detail = str(data.get("message") or data.get("code") or "")
    return False, detail or "access token rejected", ""


async def _probe_qq_official_gateway(access_token: str) -> tuple[bool, str]:
    """Verify the QQ bot gateway endpoint is reachable with the bot token."""
    import aiohttp

    url = "https://api.sgroup.qq.com/gateway/bot"
    headers = {"Authorization": f"QQBot {access_token}"}
    try:
        timeout = aiohttp.ClientTimeout(total=8)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url, headers=headers) as response:
                ok = response.status == 200
                return ok, f"http={response.status}"
    except Exception as exc:  # noqa: BLE001
        return False, f"request failed: {type(exc).__name__}"
