import assert from "node:assert/strict";
import { test } from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { server } from "../helpers/vite.mjs";

const render = (component, props) => renderToStaticMarkup(createElement(component, props));
const github = { name: "GitHub", url: "https://example.test/mcp", headers: { Authorization: "" } };
const tool = { name: "mcp_GitHub_find", original_name: "find", source: "mcp", description: "按关键词查找仓库" };

test("tools have an independent rail entry and two tabs", async () => {
  const { ActivityRail } = await server.ssrLoadModule("/src/components/ActivityRail.tsx");
  const { ToolsView } = await server.ssrLoadModule("/src/components/ToolsView.tsx");
  const rail = render(ActivityRail, { panel: "tools" });
  assert.match(rail, /aria-label="技能".*aria-label="工具" aria-current="page"/);
  const html = render(ToolsView, { settings: { agent: {}, mcp_servers: [github] } });
  assert.match(html, /搜索内置工具/);
  assert.match(html, /aria-selected="true".*内置工具.*aria-selected="false".*MCP 服务/);
});

test("tools match localized text, original identifiers and full descriptions", async () => {
  const { filterTools, toolCopy, ServiceStatus } = await server.ssrLoadModule("/src/components/ToolControls.tsx");
  const builtin = { name: "read_file", source: "local", description: "Read contents" };
  for (const query of ["读取文件", "read_file", " CONTENTS "])
    assert.deepEqual(filterTools([builtin, tool], query), [builtin]);
  const other = { name: "exec", source: "local", description: "Prefer read_file" };
  assert.deepEqual(filterTools([other, builtin], "read_file"), [builtin]);
  assert.equal(toolCopy(tool).title, "find");
  assert.deepEqual(filterTools([tool], "关键词"), [tool]);
  assert.deepEqual(filterTools([tool], "文件"), []);
  assert.match(render(ServiceStatus, { enabled: false, connected: false }), /已停用/);
  assert.match(render(ServiceStatus, { enabled: true, connected: false }), /连接失败/);
  assert.match(render(ServiceStatus, { enabled: true, connected: true, count: 3 }), /已连接 · 3 个工具/);
});

test("MCP drawer keeps tool identifiers separate from their switch keys", async () => {
  const { McpEditor } = await server.ssrLoadModule("/src/components/McpEditor.tsx");
  const html = render(McpEditor, { initial: github, tools: [tool], connected: true, selected: [tool.name], pending: null });
  assert.match(html, /服务配置.*可用工具.*搜索工具名称或描述.*>find<.*按关键词查找仓库/);
  assert.match(html, /role="switch" aria-label="启用工具 find" checked=""/);
  assert.match(html, /已配置，留空不修改/);
  assert.match(html, /删除服务/);
  const create = render(McpEditor, { tools: [], pending: null });
  assert.match(create, /添加 MCP 服务.*连接并添加/);
  assert.doesNotMatch(create, /删除服务/);
});

test("MCP form preserves masked headers only on the same origin and rejects ambiguous entries", async () => {
  const { validateServer } = await server.ssrLoadModule("/src/components/McpEditor.tsx");
  const headers = Object.entries(github.headers);
  assert.equal(validateServer("renamed", github.url, headers, github), "");
  assert.match(validateServer("renamed", "https://new.example.test", headers, github), /重新填写/);
  assert.match(validateServer("docs", github.url, headers), /请填写/);
  assert.match(validateServer("docs", github.url, [["X-Test", "one"], ["x-test", "two"]]), /重复/);
  assert.match(validateServer("docs", "file:///tmp/file", []), /HTTP/);
});

test("selecting all visible tools while offline keeps the explicit selection", async () => {
  const { setOptionsEnabled } = await server.ssrLoadModule("/src/components/settings/selection.ts");
  assert.deepEqual(setOptionsEnabled(["hidden"], ["read"], true, ["read"], false), ["hidden", "read"]);
});
