"""FastAPI HTTP API surface for the AstrBot dashboard."""

from fastapi import APIRouter
from fastapi.routing import APIRoute

from .agent_configs import router as agent_configs_router
from .api_keys import router as api_keys_router
from .auth import ScopeDependency
from .auth import router as auth_router
from .backups import router as backups_router
from .bots import router as bots_router
from .chat import router as chat_router
from .chat_projects import router as chat_projects_router
from .config_profiles import router as config_profiles_router
from .conversations import router as conversations_router
from .cron import router as cron_router
from .extensions import router as extensions_router
from .files import router as files_router
from .knowledge_bases import router as knowledge_bases_router
from .live_chat import router as live_chat_router
from .logs import router as logs_router
from .open_api import router as open_api_router
from .personas import router as personas_router
from .platform import router as platform_router
from .plugins import router as plugins_router
from .providers import router as providers_router
from .sessions import router as sessions_router
from .skills import router as skills_router
from .stats import router as stats_router
from .t2i import router as t2i_router
from .tools import router as tools_router
from .updates import router as updates_router

API_V1_PREFIX = "/api/v1"


def build_api_router() -> APIRouter:
    router = APIRouter(prefix=API_V1_PREFIX)
    child_routers = (
        auth_router,
        backups_router,
        config_profiles_router,
        api_keys_router,
        bots_router,
        providers_router,
        plugins_router,
        chat_router,
        chat_projects_router,
        conversations_router,
        cron_router,
        files_router,
        knowledge_bases_router,
        extensions_router,
        skills_router,
        sessions_router,
        agent_configs_router,
        logs_router,
        stats_router,
        tools_router,
        platform_router,
        t2i_router,
        personas_router,
        updates_router,
        open_api_router,
        live_chat_router,
    )
    for child_router in child_routers:
        for route in child_router.routes:
            if not isinstance(route, APIRoute) or not route.include_in_schema:
                continue
            scope_dependencies = [
                dependency.call
                for dependency in route.dependant.dependencies
                if isinstance(dependency.call, ScopeDependency)
            ]
            scope_names = {dependency.scope for dependency in scope_dependencies}
            if len(scope_names) != 1:
                continue
            base_scope = next(iter(scope_names))
            effective_scope = next(
                (
                    dependency.effective_scope
                    for dependency in scope_dependencies
                    if dependency.effective_scope
                ),
                base_scope,
            )
            route.openapi_extra = {
                **(route.openapi_extra or {}),
                "x-astrbot-scope": base_scope,
            }
            if effective_scope != base_scope:
                existing_sensitive = list(
                    route.openapi_extra.get("x-astrbot-sensitive-scopes", [])
                )
                if effective_scope not in existing_sensitive:
                    existing_sensitive.append(effective_scope)
                route.openapi_extra["x-astrbot-sensitive-scopes"] = existing_sensitive
            scope_description = f"**Required scope:** `{base_scope}`"
            if effective_scope != base_scope:
                scope_description += f"\n\n**Effective scope:** `{effective_scope}`"
            sensitive_scopes = route.openapi_extra.get("x-astrbot-sensitive-scopes", [])
            if sensitive_scopes:
                formatted_scopes = ", ".join(f"`{scope}`" for scope in sensitive_scopes)
                scope_description += (
                    "\n\n**Conditional sensitive scope:** " + formatted_scopes
                )
            if scope_description not in route.description:
                route.description = "\n\n".join(
                    part
                    for part in (route.description.strip(), scope_description)
                    if part
                )
        router.include_router(child_router)
    return router
