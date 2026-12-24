import json
from types import SimpleNamespace

import pytest

from bumblehive.tools.mcp.manager import MCPManager
from bumblehive_server.agent_roles import role_config
from bumblehive_server.runtime_service import RuntimeService, RuntimeBusyError


@pytest.fixture
def connections(monkeypatch):
    calls = []

    async def connect(self, stack, server):
        calls.append(server.name)
        if server.name == "broken":
            raise ConnectionError("offline")

        async def list_tools():
            return [
                SimpleNamespace(name=name, description=f"描述 {name}", inputSchema={})
                for name in ["find", "write"]
            ]

        return SimpleNamespace(list_tools=list_tools)

    monkeypatch.setattr(MCPManager, "_connect_client", connect)
    return calls


def service_for(tmp_path, servers):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({
        "provider": {"model": "test-model"},
        "mcp_servers": [
            {"url": "https://example.test/mcp", **server} for server in servers
        ],
        "skills_dir": str(tmp_path / "skills"),
    }), encoding="utf-8")
    return RuntimeService(path)


@pytest.mark.asyncio
async def test_new_server_enables_its_tools_without_resetting_existing_switches(tmp_path, connections):
    service = service_for(tmp_path, [{"name": "notes"}])
    await service.startup()
    try:
        selected = [
            tool["name"] for tool in service.settings_options()["tools"]
            if tool["name"] not in {"read_file", "mcp_notes_write"}
        ]
        await service.update_config({"agent": {"tool_names": selected}})
        servers = service.public_config()["mcp_servers"]
        servers.append({"name": "docs", "url": "https://example.test/mcp"})
        saved = await service.update_config({"mcp_servers": servers})
        expected = [*selected, "mcp_docs_find", "mcp_docs_write"]
        assert saved.agent.tool_names == tuple(expected)
        assert service.public_config()["agent"]["tool_names"] == expected
        async with service.lease() as runtime:
            offered = role_config(runtime, None, "single")["agent"]["tool_names"]
            assert {"mcp_docs_find", "mcp_docs_write", "mcp_notes_find"} <= set(offered)
            assert "read_file" not in offered and "mcp_notes_write" not in offered

        await service.shutdown()
        await service.startup()
        assert service.config.agent.tool_names == tuple(expected)
        await service.update_config({"agent": {"tool_names": expected[:-1]}})
        servers[-1]["enabled"] = False
        await service.update_config({"mcp_servers": servers})
        servers[-1]["enabled"] = True
        await service.update_config({"mcp_servers": servers})
        assert service.config.agent.tool_names == tuple(expected[:-1])
    finally:
        await service.shutdown()


@pytest.mark.asyncio
async def test_new_server_respects_explicit_selection_and_service_filter(tmp_path, connections):
    service = service_for(tmp_path, [])
    await service.startup()
    try:
        servers = [{"name": "docs", "url": "https://example.test/mcp"}]
        await service.update_config({"mcp_servers": servers, "agent": {"tool_names": []}})
        assert service.config.agent.tool_names == ()
        servers.append({
            "name": "notes", "url": "https://example.test/mcp", "enabled_tools": ["find"],
        })
        await service.update_config({"mcp_servers": servers})
        assert service.config.agent.tool_names == ("mcp_notes_find",)
    finally:
        await service.shutdown()


@pytest.mark.asyncio
async def test_service_switch_skips_connections_and_preserves_tool_metadata(tmp_path, connections):
    service = service_for(tmp_path, [
        {"name": "broken"},
        {
            "name": "docs", "headers": {"Authorization": "test-secret"},
            "enabled_tools": ["find"], "tool_timeout": 22,
        },
    ])
    await service.startup()
    assert connections == ["broken", "docs"]
    options = service.settings_options()
    assert [s["connected"] for s in options["mcp_statuses"]] == [False, True]
    tools = [t for t in options["tools"] if t["source"] == "mcp"]
    assert len(tools) == 1
    assert tools[0]["original_name"] == "find"
    assert tools[0]["description"] == "描述 find"
    servers = service.public_config()["mcp_servers"]
    assert servers[1]["headers"] == {"Authorization": ""}
    servers[1]["enabled"] = False
    await service.update_config({"mcp_servers": servers})
    assert [s.name for s in service.config.mcp_servers] == ["broken"]
    assert await service.reload_mcp_servers() == []
    assert await service.reload_mcp_servers("docs") == []
    await service.update_config({"agent": {"tool_names": ["read_file"]}})
    await service.shutdown()
    await service.startup()
    assert connections.count("docs") == 1
    assert service.settings_options()["mcp_statuses"][1] == {
        "name": "docs", "connected": False, "registered_tools": [],
    }
    assert all(t["source"] != "mcp" for t in service.settings_options()["tools"])
    servers = service.public_config()["mcp_servers"]
    assert servers[1]["enabled"] is False
    servers[1]["enabled"] = True
    await service.update_config({"mcp_servers": servers})
    assert connections.count("docs") == 2
    saved = service.config.mcp_servers[1]
    assert saved.headers == {"Authorization": "test-secret"}
    assert saved.tool_timeout == 22
    assert saved.enabled_tools == ["find"]
    await service.shutdown()


@pytest.mark.asyncio
async def test_selection_survives_rename_and_is_cleaned_on_removal(tmp_path, connections):
    service = service_for(tmp_path, [
        {"name": "docs", "enabled_tools": ["mcp_docs_find"]},
        {"name": "docs_prod", "enabled": False},
    ])
    await service.startup()
    choices = ["read_file", "mcp_docs_find", "mcp_docs_prod_write"]
    await service.update_config({"agent": {"tool_names": choices}})
    assert connections == ["docs"]
    async with service.lease():
        with pytest.raises(RuntimeBusyError):
            await service.update_config({"agent": {"tool_names": []}})
    assert list(service.config.agent.tool_names) == choices
    servers = service.public_config()["mcp_servers"]
    servers[0]["name"] = "renamed"
    await service.update_config({"mcp_servers": servers})
    assert service.config.agent.tool_names == ("read_file", "mcp_renamed_find", "mcp_docs_prod_write")
    assert service.config.mcp_servers[0].enabled_tools == ["mcp_renamed_find"]
    assert service.settings_options()["mcp_statuses"][0]["registered_tools"] == ["mcp_renamed_find"]
    await service.update_config({"mcp_servers": servers[1:]})
    assert service.config.agent.tool_names == ("read_file", "mcp_docs_prod_write")
    await service.update_config({"mcp_servers": []})
    assert service.config.agent.tool_names == ("read_file",)
    await service.shutdown()


@pytest.mark.asyncio
async def test_refresh_continues_after_failure_and_skips_disabled(tmp_path, connections):
    service = service_for(tmp_path, [
        {"name": "broken"}, {"name": "off", "enabled": False}, {"name": "docs"},
    ])
    await service.startup()
    try:
        assert connections == ["broken", "docs"]
        assert await service.reload_mcp_servers() == ["mcp_docs_find", "mcp_docs_write"]
        assert connections == ["broken", "docs"] * 2
        servers = service.public_config()["mcp_servers"]
        servers[1]["enabled"] = "false"
        with pytest.raises(TypeError, match="enabled"):
            await service.update_config({"mcp_servers": servers})
        assert service.public_config()["mcp_servers"][1]["enabled"] is False
    finally:
        await service.shutdown()
