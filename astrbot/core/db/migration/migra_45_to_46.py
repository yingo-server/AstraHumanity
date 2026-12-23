from astrbot.api import logger, sp
from astrbot.core.astrbot_config_mgr import AstrBotConfigManager
from astrbot.core.umop_config_router import UmopConfigRouter


async def migrate_45_to_46(acm: AstrBotConfigManager, ucr: UmopConfigRouter) -> None:
    abconf_data = acm.abconf_data

    if not isinstance(abconf_data, dict):
        # should be unreachable
        logger.warning(
            f"migrate_45_to_46: abconf_data is not a dict (type={type(abconf_data)}). Value: {abconf_data!r}",
        )
        return

    # 如果任何一项带有 umop，则说明需要迁移
    need_migration = False
    for conf_id, conf_info in abconf_data.items():
        if isinstance(conf_info, dict) and "umop" in conf_info:
            need_migration = True
            break

    if not need_migration:
        return

    logger.info("Starting migration from version 4.5 to 4.6")

    # Build the migrated mapping without mutating live state before persistence.
    umo_to_conf_id = {}
    migrated_data = {}
    for conf_id, conf_info in abconf_data.items():
        if isinstance(conf_info, dict) and "umop" in conf_info:
            umop_ls = conf_info.get("umop")
            cleaned = {k: v for k, v in conf_info.items() if k != "umop"}
            migrated_data[conf_id] = cleaned
            if isinstance(umop_ls, list):
                for umo in umop_ls:
                    if isinstance(umo, str) and umo not in umo_to_conf_id:
                        umo_to_conf_id[umo] = conf_id
        else:
            migrated_data[conf_id] = conf_info

    # Persist routing first; if the later mapping write fails, the untouched
    # umop field makes a retry idempotent instead of losing routes.
    await ucr.update_routing_data(umo_to_conf_id)
    await sp.global_put("abconf_mapping", migrated_data)
    abconf_data.clear()
    abconf_data.update(migrated_data)

    logger.info("Migration from version 45 to 46 completed successfully")
