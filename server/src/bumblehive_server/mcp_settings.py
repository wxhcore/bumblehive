"""Server-owned MCP switches and connection policy."""

import logging
from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from typing import Any

from bumblehive import BumblehiveConfig, ToolManager
from bumblehive.protocols import MCPServerConfig

from .logging_utils import safe_log_value


logger = logging.getLogger("uvicorn.error.bumblehive")


@dataclass(frozen=True)
class ManagedServer:
    config: MCPServerConfig
    enabled: bool

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self.config), "enabled": self.enabled}


def split_mcp_settings(
    data: Mapping[str, Any],
) -> tuple[BumblehiveConfig, tuple[ManagedServer, ...]]:
    """Keep all settings for editing, exposing only enabled servers to the SDK."""
    config = BumblehiveConfig.from_mapping(data)
    servers = []
    for index, server in enumerate(config.mcp_servers):
        enabled = data["mcp_servers"][index].get("enabled", True)
        if not isinstance(enabled, bool):
            raise TypeError(f"mcp_servers[{index}].enabled must be a boolean")
        servers.append(ManagedServer(server, enabled))
    active = tuple(item.config for item in servers if item.enabled)
    return replace(config, mcp_servers=active), tuple(servers)


async def connect_mcp_servers(tools: ToolManager) -> list[str]:
    """Leave failed servers registered for status display and individual retries."""
    registered = []
    for server in tools.list_mcp_server_configs():
        try:
            registered.extend(await tools.connect_mcp_server(server.name))
        except Exception as exc:
            logger.warning(
                "[mcp] connection failed | server=%s | error_type=%s",
                safe_log_value(server.name), type(exc).__name__,
            )
    return registered
