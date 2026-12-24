import asyncio
import json
import logging
import os
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import asdict, replace
from pathlib import Path
from time import perf_counter
from typing import Any
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

from bumblehive import (
    BumblehiveConfig,
    BumblehiveRuntime,
    ToolManager,
)
from bumblehive.paths import get_workspace_path
from bumblehive.protocols import MCPServerConfig
from bumblehive.skills import SkillLoadResult
from bumblehive.tools.adapters.mcp import MCPToolWrapper
from bumblehive.tools.mcp.manager import mcp_tool_name
from openai import AsyncOpenAI

from .config_defaults import apply_config_defaults
from .deliveries import register_present_tool
from .chat.session import SessionController
from .schedules.tools import register_schedule_tools
from .chat.ask_user import register_ask_user_tool
from .logging_utils import elapsed_since, safe_log_value
from .mcp_settings import ManagedServer, connect_mcp_servers, split_mcp_settings
from .session_reader import SessionReader
from .skill_editor import EditedSkill, NewSkill, read_skill, skill_path, write_skill
from .subagents import SubagentTasks, register_subagent_tool


RuntimeFactory = Callable[[BumblehiveConfig], BumblehiveRuntime]
OpenAIClientFactory = Callable[..., AsyncOpenAI]
ToolManagerFactory = Callable[..., ToolManager]
logger = logging.getLogger("uvicorn.error.bumblehive")


class RuntimeBusyError(RuntimeError):
    """Raised when settings are changed while a run is active."""


class ModelListError(RuntimeError):
    """Raised when the provider cannot return a model list."""


class MCPConnectionError(RuntimeError):
    """Raised when an MCP server cannot connect or list its tools."""


class RuntimeNotStartedError(RuntimeError):
    """Raised when the server runtime has not been started."""


class RuntimeService:
    def __init__(
        self,
        config_path: str | Path,
        *,
        session_reader: SessionReader | None = None,
        runtime_factory: RuntimeFactory = BumblehiveRuntime.from_config,
        openai_client_factory: OpenAIClientFactory | None = None,
        tool_manager_factory: ToolManagerFactory = ToolManager,
    ) -> None:
        self.config_path = Path(config_path).expanduser()
        self._session_reader = session_reader
        self._runtime_factory = runtime_factory
        self._openai_client_factory = openai_client_factory or AsyncOpenAI
        self._tool_manager_factory = tool_manager_factory
        self._runtime: BumblehiveRuntime | None = None
        self._mcp_servers: tuple[ManagedServer, ...] = ()
        self.schedules = None
        self._active_runs = 0
        self._lock = asyncio.Lock()
        self._session_controllers: dict[str, SessionController] = {}
        self.subagents = SubagentTasks(self.lease, self.notify_session, self.get_session_controller)

    def release_controller(self, controller: SessionController) -> None:
        key = controller.session_id
        if controller.disposable and self._session_controllers.get(key) is controller:
            del self._session_controllers[key]

    async def notify_session(self, session_id: str, message_id: str, content: str) -> bool:
        controller = self._session_controllers.get(session_id)
        if controller is None:
            return False
        return await controller.notify(message_id, content)

    async def close_session(self, session_id: str) -> None:
        controller = self._session_controllers.get(session_id)
        if controller is not None:
            await controller.close()

    def get_session_controller(self, session_id: str) -> SessionController:
        if session_id not in self._session_controllers:
            self._session_controllers[session_id] = SessionController(
                self.lease, session_id, self._session_reader
            )
        return self._session_controllers[session_id]

    async def set_super_mode(self, reader: SessionReader, session_id: str, enabled: bool) -> None:
        async with self.subagents.dispatch_lock:
            children = await reader.descendant_ids(session_id)
            branch_busy = self.subagents.has_children(session_id) or any(
                self._session_controllers[child].active_task is not None
                for child in children if child in self._session_controllers
            )
            await self.get_session_controller(session_id).set_super_mode(reader, enabled, branch_busy)

    @property
    def ready(self) -> bool:
        return self._runtime is not None

    @property
    def config(self) -> BumblehiveConfig:
        runtime = self._runtime
        if runtime is None:
            raise RuntimeNotStartedError("runtime is not started")
        return runtime.config

    @property
    def workspace(self) -> Path:
        return get_workspace_path(self.config.runtime.workspace)

    async def startup(self) -> None:
        async with self._lock:
            if self._runtime is not None:
                return
            source = "file" if self.config_path.exists() else "defaults"
            load_started_at = perf_counter()
            try:
                config = self._load_config()
            except Exception:
                logger.exception(
                    "[config] load failed | source=%s | duration=%s",
                    source,
                    elapsed_since(load_started_at),
                )
                raise
            logger.info(
                "[config] loaded | source=%s | duration=%s",
                source,
                elapsed_since(load_started_at),
            )
            runtime = await self._create_ready_runtime(config)
            self._runtime = runtime

    async def shutdown(self) -> None:
        controllers = list(self._session_controllers.values())
        self._session_controllers.clear()
        await asyncio.gather(*(controller.close() for controller in controllers))
        await self.subagents.cancel()
        async with self._lock:
            runtime = self._runtime
            self._runtime = None
        if runtime is not None:
            await runtime.close()

    @asynccontextmanager
    async def lease(self) -> AsyncIterator[BumblehiveRuntime]:
        async with self._lock:
            runtime = self._runtime
            if runtime is None:
                raise RuntimeNotStartedError("runtime is not started")
            self._active_runs += 1
        try:
            yield runtime
        finally:
            async with self._lock:
                self._active_runs -= 1

    async def delete_session(self, session_id: str) -> bool:
        started_at = perf_counter()
        try:
            await self.close_session(session_id)
            async with self.subagents.dispatch_lock:
                await self.subagents.cancel(session_id)
                async with self.lease() as runtime:
                    deleted = await runtime.delete_session(session_id)
            self._session_controllers.pop(session_id, None)
        except Exception:
            logger.exception(
                "[session] delete failed | session_id=%s | duration=%s",
                safe_log_value(session_id),
                elapsed_since(started_at),
            )
            raise
        logger.info(
            "[session] delete completed | session_id=%s | deleted=%s | duration=%s",
            safe_log_value(session_id),
            str(deleted).lower(),
            elapsed_since(started_at),
        )
        return deleted

    async def list_models(
        self,
        *,
        base_url: str,
        api_key: str | None = None,
    ) -> list[str]:
        cleaned_base_url = _normalize_base_url(base_url)
        async with self._lock:
            runtime = self._runtime
            if runtime is None:
                raise RuntimeNotStartedError("runtime is not started")
            provider_config = runtime.config.provider

        resolved_api_key = _text_or_none(api_key)
        if resolved_api_key is None:
            saved_base_url = (
                _normalize_base_url(provider_config.base_url)
                if provider_config.base_url
                else None
            )
            if saved_base_url != cleaned_base_url:
                raise ValueError(
                    "API Key is required when querying a different Base URL"
                )
            resolved_api_key = _text_or_none(provider_config.api_key)
        if resolved_api_key is None:
            raise ValueError("API Key is required")

        client: AsyncOpenAI | None = None
        try:
            client = self._openai_client_factory(
                api_key=resolved_api_key,
                base_url=cleaned_base_url,
            )
            response = await client.models.list()
            return _model_ids(response)
        except Exception as exc:
            logger.warning(
                "[models] provider request failed | base_url=%s | error_type=%s",
                safe_log_value(cleaned_base_url),
                type(exc).__name__,
            )
            raise ModelListError("third-party model query failed") from exc
        finally:
            if client is not None:
                await client.close()

    async def update_config(
        self,
        patch: Mapping[str, Any],
    ) -> BumblehiveConfig:
        started_at = perf_counter()
        logger.info("[config] update started")
        try:
            async with self._lock:
                current = self._runtime
                if current is None:
                    raise RuntimeNotStartedError("runtime is not started")
                if self._active_runs:
                    raise RuntimeBusyError("runtime has active runs")

                base = self._settings_data()
                resolved_patch, added_servers = _resolve_mcp_patch(base, patch, current.tools)
                merged = _merge_config_patch(base, resolved_patch)
                config, servers = split_mcp_settings(apply_config_defaults(merged))
                # Selection changes affect subsequent turns only. Do not reconnect
                # every MCP server when a user flips a single tool switch.
                if (
                    set(patch) == {"agent"}
                    and isinstance(patch["agent"], Mapping)
                    and set(patch["agent"]) == {"tool_names"}
                ):
                    self._write_config(config, servers)
                    current.config = config
                    return config
                replacement = await self._create_ready_runtime(config)
                try:
                    # An explicit list predates the new tools. Keep every existing switch.
                    selected = config.agent.tool_names
                    if added_servers and selected is not None:
                        registered = replacement.tools.registered_mcp_tool_names
                        enabled = list(selected)
                        for name in added_servers:
                            enabled.extend(registered.get(name, ()))
                        agent = replace(config.agent, tool_names=tuple(dict.fromkeys(enabled)))
                        config = replace(config, agent=agent)
                        replacement.config = config
                    self._write_config(config, servers)
                except BaseException:
                    await replacement.close()
                    raise
                self._runtime = replacement
                self._mcp_servers = servers

            await current.close()
        except RuntimeBusyError:
            logger.warning(
                "[config] update rejected | reason=active_run | duration=%s",
                elapsed_since(started_at),
            )
            raise
        except Exception:
            logger.exception(
                "[config] update failed | duration=%s",
                elapsed_since(started_at),
            )
            raise
        logger.info(
            "[config] update completed | duration=%s",
            elapsed_since(started_at),
        )
        return config

    async def test_mcp_server(
        self,
        server: Mapping[str, Any],
        *,
        original_name: str | None = None,
    ) -> list[str]:
        """Test one draft MCP config without changing the active runtime."""
        async with self._lock:
            runtime = self._runtime
            if runtime is None:
                raise RuntimeNotStartedError("runtime is not started")
            current_config = self._settings_data()

        resolved = _mcp_test_config(
            current_config,
            server,
            original_name=original_name,
        )
        manager = self._tool_manager_factory(mcp_servers=[resolved])
        try:
            return await manager.connect_mcp_server(resolved.name)
        except Exception as exc:
            logger.warning(
                "[mcp] test failed | server=%s | error_type=%s",
                safe_log_value(resolved.name),
                type(exc).__name__,
            )
            raise MCPConnectionError(
                "无法连接 MCP 服务或读取工具，请检查 URL、鉴权信息和服务状态"
            ) from exc
        finally:
            await manager.close()

    async def reload_mcp_servers(
        self,
        server_name: str | None = None,
    ) -> list[str]:
        """Reload one or all configured MCP servers in the active runtime."""
        started_at = perf_counter()
        target = server_name or "all"
        try:
            async with self._lock:
                runtime = self._runtime
                if runtime is None:
                    raise RuntimeNotStartedError("runtime is not started")
                if self._active_runs:
                    raise RuntimeBusyError("runtime has active runs")
                if server_name is None:
                    await runtime.tools.close_mcp()
                    registered = await connect_mcp_servers(runtime.tools)
                elif any(
                    item.config.name == server_name and not item.enabled
                    for item in self._mcp_servers
                ):
                    registered = []
                else:
                    registered = await runtime.tools.reload_mcp_server(
                        server_name
                    )
        except (RuntimeBusyError, ValueError):
            raise
        except Exception as exc:
            logger.warning(
                "[mcp] reload failed | server=%s | error_type=%s | duration=%s",
                safe_log_value(target),
                type(exc).__name__,
                elapsed_since(started_at),
            )
            raise MCPConnectionError(
                "刷新 MCP 服务失败，请检查服务状态后重试"
            ) from exc
        logger.info(
            "[mcp] reload completed | server=%s | tools=%d | duration=%s",
            safe_log_value(target),
            len(registered),
            elapsed_since(started_at),
        )
        return registered

    def _idle_runtime(self) -> BumblehiveRuntime:
        if self._runtime is None:
            raise RuntimeNotStartedError("runtime is not started")
        if self._active_runs:
            raise RuntimeBusyError("runtime has active runs")
        return self._runtime

    def _select_skills(self, runtime: BumblehiveRuntime, names: list[str], enabled: bool) -> None:
        # This only changes the selection used on the next turn. Keep MCP connections alive.
        config = runtime.config
        current = config.agent.skill_names
        if current is None and enabled:
            return
        available = [skill.name for skill in runtime.skills.list_skills().skills]
        selected = list(current) if current is not None else available
        if enabled:
            selected.extend(name for name in names if name not in selected)
        else:
            selected = [name for name in selected if name not in names]
        result = None if enabled and set(available).issubset(selected) else tuple(selected)
        if result != current:
            updated = replace(config, agent=replace(config.agent, skill_names=result))
            self._write_config(updated, self._mcp_servers)
            runtime.config = updated

    async def skill_document(self, name: str) -> dict[str, str]:
        async with self._lock:
            if self._runtime is None:
                raise RuntimeNotStartedError("runtime is not started")
            return await asyncio.to_thread(read_skill, self._runtime.skills, name)

    async def skill_file(self, name: str) -> Path:
        async with self._lock:
            if self._runtime is None:
                raise RuntimeNotStartedError("runtime is not started")
            return skill_path(self._runtime.skills, name)

    async def set_skill_enabled(self, name: str | None, enabled: bool) -> None:
        async with self._lock:
            runtime = self._idle_runtime()
            if name is None:
                names = [skill.name for skill in runtime.skills.list_skills().skills]
                self._select_skills(runtime, names, enabled)
                return
            if runtime.skills.get_skill(name) is None:
                raise FileNotFoundError("技能不存在，请刷新列表")
            self._select_skills(runtime, [name], enabled)

    async def save_skill(self, name: str, draft: NewSkill | EditedSkill) -> None:
        async with self._lock:
            runtime = self._idle_runtime()
            original = runtime.config

            def apply_selection() -> None:
                self._select_skills(runtime, [name], draft.enabled)

            try:
                await asyncio.to_thread(
                    write_skill, runtime.skills, name, draft, apply_selection
                )
            except Exception:
                if original is not runtime.config:
                    self._write_config(original, self._mcp_servers)
                    runtime.config = original
                raise

    async def install_skills(
        self,
        sources: list[Path],
        *,
        replace: bool = False,
    ) -> SkillLoadResult:
        """Enable new imports, preserving the state of replaced skills."""
        async with self._lock:
            runtime = self._idle_runtime()
            existing = {s.name for s in runtime.skills.list_skills().skills}
            result = await asyncio.to_thread(runtime.skills.install_skills, sources, replace=replace)
            added = [s.name for s in result.skills if s.name not in existing]
            if added:
                self._select_skills(runtime, added, True)
            return result

    async def remove_skill(self, name: str) -> SkillLoadResult:
        async with self._lock:
            runtime = self._idle_runtime()
            skill_path(runtime.skills, name)
            result = await asyncio.to_thread(runtime.skills.remove_skill, name)
            if runtime.config.agent.skill_names is not None:
                self._select_skills(runtime, [name], False)
            return result

    async def reload_skills(self) -> SkillLoadResult:
        """Rescan installed skills when the runtime is idle."""
        async with self._lock:
            runtime = self._idle_runtime()
            return await asyncio.to_thread(runtime.skills.reload)

    def _settings_data(self) -> dict[str, Any]:
        data = self.config.to_dict()
        data["mcp_servers"] = [item.to_dict() for item in self._mcp_servers]
        return data

    def public_config(self) -> dict[str, Any]:
        data = self.config.to_dict()
        provider = data["provider"]
        api_key = provider.pop("api_key", None)
        provider["api_key_configured"] = bool(api_key)
        data["mcp_servers"] = [
            {
                "name": item.config.name,
                "url": item.config.url,
                "headers": {str(name): "" for name in item.config.headers},
                **({} if item.enabled else {"enabled": False}),
            }
            for item in self._mcp_servers
        ]
        data.setdefault("agent", {})
        runtime = data.setdefault("runtime", {})
        runtime["workspace"] = str(self.workspace)
        return data

    def settings_options(self) -> dict[str, Any]:
        """Return runtime-discovered choices used by the settings UI."""
        runtime = self._runtime
        if runtime is None:
            raise RuntimeNotStartedError("runtime is not started")

        result = runtime.skills.list_skills()
        skills = [
            {
                "name": skill.name,
                "description": skill.description,
            }
            for skill in result.skills
        ]
        skill_errors = [
            {
                "path": str(error.path),
                "message": error.message,
            }
            for error in result.errors
        ]
        tools = [
            {
                "name": tool.name,
                "description": tool.description,
                "source": tool.source,
                "parallel_safe": tool.parallel_safe,
                **({"original_name": tool.original_name} if isinstance(tool, MCPToolWrapper) else {}),
            }
            for tool in runtime.tools.list_tools()
        ]
        mcp_statuses = [
            {
                "name": status.name,
                "connected": status.connected,
                "registered_tools": status.registered_tools,
            }
            for status in runtime.tools.list_mcp_server_statuses()
        ]
        # Disabled entries have no SDK registration. Keep the UI list in config order.
        for index, item in enumerate(self._mcp_servers):
            if not item.enabled:
                mcp_statuses.insert(index, {
                    "name": item.config.name, "connected": False, "registered_tools": [],
                })

        return {
            "skills": skills,
            "skill_names": runtime.config.agent.skill_names,
            "skill_errors": skill_errors,
            "tools": tools,
            "mcp_statuses": mcp_statuses,
        }

    def _load_config(self) -> BumblehiveConfig:
        if not self.config_path.exists():
            self._mcp_servers = ()
            return BumblehiveConfig.from_mapping(apply_config_defaults({}))
        if self.config_path.suffix.lower() != ".json":
            raise ValueError("Bumblehive config files must be JSON files")
        with self.config_path.open(encoding="utf-8") as file:
            data = json.load(file)
        if not isinstance(data, dict):
            raise TypeError("Bumblehive JSON config must contain an object")
        agent = data.get("agent")
        if isinstance(agent, dict) and "tool_selection_version" not in agent:
            # Older desktop selections predate present. Preserve an explicit "disable all".
            names = agent.get("tool_names")
            if isinstance(names, list) and names and "present" not in names:
                names.append("present")
        loaded, self._mcp_servers = split_mcp_settings(data)
        return BumblehiveConfig.from_mapping(
            apply_config_defaults(loaded.to_dict())
        )

    async def _create_ready_runtime(
        self,
        config: BumblehiveConfig,
    ) -> BumblehiveRuntime:
        # Initialize built-ins separately so one unavailable MCP cannot block startup.
        runtime = self._runtime_factory(replace(config, mcp_servers=()))
        try:
            await runtime.initialize_tools()
            runtime.config = config
            for server in config.mcp_servers:
                runtime.tools.set_mcp_server(server)
            await connect_mcp_servers(runtime.tools)
            register_subagent_tool(runtime, self._session_reader, self.subagents)
            register_ask_user_tool(runtime, self._session_controllers.get)
            register_present_tool(runtime)
            if self.schedules:
                register_schedule_tools(runtime, self.schedules)
        except BaseException:
            await runtime.close()
            raise
        return runtime

    def _write_config(
        self, config: BumblehiveConfig, servers: tuple[ManagedServer, ...],
    ) -> None:
        self.config_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        temporary = self.config_path.with_name(
            f".{self.config_path.name}.{uuid4().hex}.tmp"
        )
        try:
            with temporary.open("x", encoding="utf-8") as file:
                try:
                    os.chmod(temporary, 0o600)
                except OSError:
                    pass
                data = asdict(config)
                data["mcp_servers"] = [item.to_dict() for item in servers]
                if config.agent.tool_names is not None:
                    data["agent"]["tool_selection_version"] = 1
                json.dump(data, file, ensure_ascii=False, indent=2)
                file.write("\n")
            os.replace(temporary, self.config_path)
        except Exception:
            temporary.unlink(missing_ok=True)
            raise


def _merge_config_patch(
    base: Mapping[str, Any],
    patch: Mapping[str, Any],
) -> dict[str, Any]:
    merged = dict(base)
    for key, value in patch.items():
        current = merged.get(key)
        if (
            key in {"provider", "generation", "agent", "runtime"}
            and isinstance(current, Mapping)
            and isinstance(value, Mapping)
        ):
            section = dict(current)
            section.update(value)
            merged[key] = section
        else:
            merged[key] = value
    return merged


def _resolve_mcp_patch(
    current: Mapping[str, Any],
    patch: Mapping[str, Any],
    tools: ToolManager,
) -> tuple[dict[str, Any], list[str]]:
    """Reconcile saved settings and identify new services needing default selections."""
    incoming = patch.get("mcp_servers")
    if not isinstance(incoming, list):
        return dict(patch), []

    previous = current.get("mcp_servers", [])
    by_name = {server["name"]: server for server in previous}
    names = {str(item.get("name")) for item in incoming if isinstance(item, Mapping)}
    resolved = dict(patch)
    servers = []
    renamed = {}
    added = []
    agent = dict(patch.get("agent") or {})
    for index, item in enumerate(incoming):
        if not isinstance(item, Mapping):
            raise TypeError("MCP 服务配置必须是对象")
        server = dict(item)
        name = str(server.get("name"))
        saved = by_name.get(name)
        # The editor replaces a single entry in place when renaming.
        if saved is None and len(incoming) == len(previous) and previous[index]["name"] not in names:
            saved = previous[index]
            renamed[saved["name"]] = name
        if saved is None and "tool_names" not in agent:
            added.append(name)
        if saved:
            for field in ("tool_timeout", "enabled_tools", "enabled"):
                if field in saved:
                    server.setdefault(field, saved[field])
            if saved["name"] != name and "enabled_tools" not in item:
                prefix = mcp_tool_name(saved["name"], "") + "_"
                server["enabled_tools"] = [
                    mcp_tool_name(name, tool[len(prefix):]) if tool.startswith(prefix) else tool
                    for tool in saved["enabled_tools"]
                ]
            headers = server.get("headers")
            if isinstance(headers, Mapping):
                server["headers"] = {
                    key: saved["headers"].get(key, "") if value == "" else value
                    for key, value in headers.items()
                }
        servers.append(server)

    resolved["mcp_servers"] = servers
    removed = by_name.keys() - names
    if not removed:
        return resolved, added
    selected = agent.get("tool_names", current.get("agent", {}).get("tool_names"))
    if selected is None:
        return resolved, added

    # Prefer registry ownership. For offline services use the longest matching
    # prefix so removing "docs" doesn't also remove "docs_prod" tools.
    prefixes = {name: mcp_tool_name(name, "") + "_" for name in by_name}
    ordered = sorted(prefixes, key=lambda key: len(prefixes[key]), reverse=True)
    selection = []
    for key in selected:
        if not isinstance(key, str):
            raise TypeError("工具名称必须是字符串")
        tool = tools.get_tool(key)
        if isinstance(tool, MCPToolWrapper):
            owner = tool.server_name
        else:
            owner = next((n for n in ordered if key.startswith(prefixes[n])), None)
        if owner not in removed:
            selection.append(key)
        elif owner in renamed:
            selection.append(mcp_tool_name(renamed[owner], key[len(prefixes[owner]):]))
    resolved["agent"] = {**agent, "tool_names": selection}
    return resolved, added


def _mcp_test_config(
    current: Mapping[str, Any],
    incoming: Mapping[str, Any],
    *,
    original_name: str | None,
) -> MCPServerConfig:
    name = _text_or_none(incoming.get("name"))
    if name is None:
        raise ValueError("MCP 服务名称不能为空")
    url = _text_or_none(incoming.get("url"))
    if url is None:
        raise ValueError("MCP 服务 URL 不能为空")

    raw_headers = incoming.get("headers") or {}
    if not isinstance(raw_headers, Mapping):
        raise TypeError("MCP Headers 必须是对象")

    current_servers = current.get("mcp_servers")
    saved_servers = (
        current_servers
        if isinstance(current_servers, list)
        else []
    )
    saved_name = _text_or_none(original_name) or name
    saved_server = next(
        (
            item
            for item in saved_servers
            if isinstance(item, Mapping)
            and str(item.get("name")) == saved_name
        ),
        None,
    )
    saved_headers = (
        saved_server.get("headers", {})
        if isinstance(saved_server, Mapping)
        else {}
    )
    resolved_headers: dict[str, str] = {}
    for raw_name, raw_value in raw_headers.items():
        header_name = str(raw_name).strip()
        if not header_name:
            raise ValueError("Header 名称不能为空")
        value = str(raw_value)
        if value == "" and isinstance(saved_headers, Mapping):
            if header_name in saved_headers:
                value = str(saved_headers[header_name])
            else:
                raise ValueError(f"Header“{header_name}”缺少值")
        resolved_headers[header_name] = value

    return MCPServerConfig(
        name=name,
        url=url,
        headers=resolved_headers,
    )


def _text_or_none(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _normalize_base_url(value: str) -> str:
    text = _text_or_none(value)
    if text is None:
        raise ValueError("Base URL is required")
    parsed = urlsplit(text)
    if (
        parsed.scheme.lower() not in {"http", "https"}
        or not parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Base URL must be a valid HTTP(S) URL")
    path = parsed.path.rstrip("/")
    return urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), path, "", ""))


def _model_ids(response: Any) -> list[str]:
    raw_models = getattr(response, "data", response)
    models: list[str] = []
    seen: set[str] = set()
    for raw_model in raw_models:
        model_id = (
            raw_model.get("id")
            if isinstance(raw_model, Mapping)
            else getattr(raw_model, "id", None)
        )
        cleaned = _text_or_none(model_id)
        if cleaned is None or cleaned in seen:
            continue
        seen.add(cleaned)
        models.append(cleaned)
    return models
