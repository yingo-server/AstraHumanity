"""Built-in service meta commands: /version and /status."""

from __future__ import annotations

import time

from astrbot.api import star
from astrbot.api.event import AstrMessageEvent, MessageEventResult
from astrbot.core import brand as _brand
from astrbot.core.config.default import VERSION
from astrbot.core.dashboard_assets import get_dashboard_version

from ..i18n import translate


def _format_uptime(seconds: int) -> str:
    seconds = max(0, int(seconds))
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, _ = divmod(rem, 60)
    parts: list[str] = []
    if days:
        parts.append(f"{days}d")
    if hours or days:
        parts.append(f"{hours}h")
    parts.append(f"{minutes}m")
    return " ".join(parts)


class MetaCommands:
    """Expose service version/copyright/license and runtime status."""

    def __init__(self, context: star.Context) -> None:
        self.context = context

    async def _version_lines(self, locale: str) -> list[str]:
        dashboard_version = await get_dashboard_version()
        return [
            translate(
                "version_line",
                locale,
                name=_brand.NAME,
                version=VERSION,
                dashboard=dashboard_version,
            ),
            translate("copyright_line", locale, name=_brand.NAME),
            translate(
                "license_line",
                locale,
                license=_brand.LICENSE,
                url=_brand.LICENSE_URL,
            ),
            translate(
                "upstream_line",
                locale,
                upstream=_brand.UPSTREAM_NAME,
                url=_brand.UPSTREAM_URL,
            ),
        ]

    async def version(self, event: AstrMessageEvent) -> None:
        """Show service version, copyright and license."""
        locale = await self.context.get_locale(event.unified_msg_origin)
        lines = await self._version_lines(locale)
        event.set_result(MessageEventResult().message("\n".join(lines)).use_t2i(False))

    def _collect_status(
        self,
        *,
        locale: str,
        umo: str,
        platform_name: str,
        message_type: str,
    ) -> list[str]:
        lines: list[str] = []

        lines.append(
            translate(
                "status_service",
                locale,
                name=_brand.NAME,
                version=VERSION,
                dashboard="-",
            )
        )

        # Uptime (best-effort: core lifecycle may not be exposed).
        uptime_text = "-"
        try:
            core_lifecycle = getattr(self.context, "_core_lifecycle", None)
            start_time = getattr(core_lifecycle, "start_time", None)
            if isinstance(start_time, (int, float)) and start_time > 0:
                uptime_text = _format_uptime(int(time.time() - start_time))
        except Exception:
            uptime_text = "-"
        lines.append(translate("status_uptime", locale, uptime=uptime_text))

        # Platforms and their running state.
        try:
            platform_manager = self.context.platform_manager
            platform_insts = list(getattr(platform_manager, "platform_insts", []) or [])
        except Exception:
            platform_insts = []

        platform_names: list[str] = []
        for inst in platform_insts:
            name = None
            try:
                meta = inst.meta() if callable(getattr(inst, "meta", None)) else None
                name = getattr(meta, "name", None)
            except Exception:
                name = None
            if not name:
                name = getattr(inst, "platform_type", None)
            if name:
                platform_names.append(str(name))
        lines.append(
            translate(
                "status_platforms",
                locale,
                count=len(platform_insts),
                names=", ".join(platform_names) if platform_names else "-",
            )
        )

        lines.append(
            translate(
                "status_session",
                locale,
                platform=platform_name,
                message_type=message_type,
                umo=umo,
            )
        )

        # LLM providers.
        try:
            provider_manager = self.context.provider_manager
            provider_count = len(
                getattr(provider_manager, "provider_insts", None) or []
            )
        except Exception:
            provider_count = 0

        current_provider = "-"
        try:
            provider = self.context.get_using_provider(umo=umo)
            if provider is not None:
                meta = getattr(provider, "meta", None)
                meta_obj = meta() if callable(meta) else meta
                current_provider = str(
                    getattr(meta_obj, "id", None)
                    or getattr(meta_obj, "model", None)
                    or type(provider).__name__
                )
        except Exception:
            current_provider = "-"
        lines.append(
            translate(
                "status_providers",
                locale,
                count=provider_count,
                current=current_provider,
            )
        )

        # Persona backend.
        persona_backend = "-"
        try:
            persona_manager = getattr(self.context, "persona_manager", None)
            persona_backend = str(
                getattr(persona_manager, "backend_name", None)
                or type(persona_manager).__name__
            )
        except Exception:
            persona_backend = "-"
        lines.append(translate("status_persona", locale, backend=persona_backend))

        # Plugins.
        plugin_count = 0
        try:
            from astrbot.core.star import star_map as _star_map

            plugin_count = len(_star_map)
        except Exception:
            plugin_count = 0
        lines.append(translate("status_plugins", locale, count=plugin_count))

        lines.append(
            translate(
                "license_line",
                locale,
                license=_brand.LICENSE,
                url=_brand.LICENSE_URL,
            )
        )
        return lines

    async def status(self, event: AstrMessageEvent) -> None:
        """Show service status summary."""
        locale = await self.context.get_locale(event.unified_msg_origin)
        umo = event.unified_msg_origin

        platform_name = "-"
        try:
            platform_name = str(event.get_platform_name() or "-")
        except Exception:
            platform_name = "-"

        message_type = "-"
        try:
            message_type = "group" if event.get_group_id() else "private"
        except Exception:
            message_type = "-"

        lines = self._collect_status(
            locale=locale,
            umo=umo,
            platform_name=platform_name,
            message_type=message_type,
        )
        event.set_result(MessageEventResult().message("\n".join(lines)).use_t2i(False))
