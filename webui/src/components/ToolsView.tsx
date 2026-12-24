import { useEffect, useRef, useState } from "react";
import {
  getSettingsOptions, refreshMcpServer, refreshMcpServers, testMcpServer, updateSettings,
} from "../api/http";
import type { McpServerSettings, Settings, SettingsOptions, SettingsToolOption, SettingsUpdate } from "../types/api";
import { Icon } from "./Icon";
import { ManagementDialog, ToolSwitch, errorText } from "./ManagementDialog";
import { McpEditor } from "./McpEditor";
import { filterTools, ServiceStatus, toolCopy, ToolSearch } from "./ToolControls";
import { optionIsEnabled, setOptionsEnabled } from "./settings/selection";
import { buildToolSourceGroups } from "./settings/tool-selection";
import "../styles/skills.css";
import "../styles/tools.css";

interface Props {
  settings: Settings;
  onSettings: (settings: Settings) => void;
  disabled: boolean;
  notify: (message: string) => void;
}

type Tab = "builtin" | "mcp";

export function ToolsView({ settings, onSettings, disabled, notify }: Props) {
  const [options, setOptions] = useState<SettingsOptions>();
  const [tab, setTab] = useState<Tab>("builtin");
  const [queries, setQueries] = useState({ builtin: "", mcp: "" });
  const [pending, setPending] = useState<string | null>("load");
  const [error, setError] = useState("");
  const [editor, setEditor] = useState<string | null>(null);
  const [detail, setDetail] = useState<SettingsToolOption | null>(null);
  const servers = settings.mcp_servers;
  const [preview, setPreview] = useState<string[] | null>();
  const queued = useRef<string[] | null | undefined>(undefined);
  const selected = preview === undefined ? settings.agent.tool_names ?? null : preview;
  const groups = buildToolSourceGroups(options?.tools ?? [], servers, options?.mcp_statuses ?? []);
  const builtin = groups[0].tools;
  const services = new Map(groups.flatMap(group =>
    group.serverIndex === null ? [] : [[servers[group.serverIndex].name, group] as const]));
  const active = editor ? services.get(editor) : undefined;
  const busy = pending !== null;
  const locked = busy || disabled;
  const toolsLocked = disabled || (busy && pending !== "tools");
  const isMcp = tab === "mcp";
  const query = queries[tab].trim().toLowerCase();
  const visibleTools = filterTools(builtin, query);
  const visibleServers = servers.filter(server =>
    [server.name, server.url].some(value => value.toLowerCase().includes(query)));
  const allEnabled = builtin.every(tool => optionIsEnabled(selected, tool.name));

  useEffect(() => {
    let cancelled = false;
    getSettingsOptions()
      .then(data => { if (!cancelled) setOptions(data); })
      .catch(e => { if (!cancelled) setError(errorText(e)); })
      .finally(() => { if (!cancelled) setPending(null); });
    return () => { cancelled = true; };
  }, []);

  async function run(action: string, operation: () => Promise<void>) {
    if (busy) return;
    setError("");
    setPending(action);
    try {
      await operation();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setPending(null);
    }
  }

  function selection(changes: Record<string, boolean>) {
    const names = options!.tools.map(tool => tool.name);
    // Never switch to implicit "all" while another service is offline.
    const complete = groups.slice(1).every(group => group.connected);
    let next = selected;
    for (const enabled of [false, true]) {
      const targets = Object.keys(changes).filter(key => changes[key] === enabled);
      next = setOptionsEnabled(next, targets, enabled, names, complete);
    }
    return next;
  }

  function closeEditor() {
    setEditor(null);
    setError("");
  }

  async function save(update: SettingsUpdate, message?: string) {
    const saved = await updateSettings(update);
    onSettings(saved);
    closeEditor();
    if (update.mcp_servers) {
      setOptions(await getSettingsOptions());
    }
    if (message) notify(message);
  }

  function toggleTools(tools: SettingsToolOption[], enabled: boolean) {
    const changes = Object.fromEntries(tools.map(tool => [tool.name, enabled]));
    // Each PUT replaces the complete selection. Coalesce clicks during a save.
    const next = selection(changes);
    setPreview(next);
    queued.current = next;
    if (pending === "tools") return;
    return run("tools", async () => {
      try {
        while (queued.current !== undefined) {
          const tool_names = queued.current;
          queued.current = undefined;
          onSettings(await updateSettings({ agent: { tool_names } }));
        }
      } finally {
        queued.current = undefined;
        setPreview(undefined);
      }
    });
  }

  function refresh(name?: string) {
    return run("refresh", async () => {
      try {
        const data = name ? await refreshMcpServer(name) : await refreshMcpServers();
        setOptions(data);
        const failed = data.mcp_statuses.filter(s => !s.connected &&
          servers.some(server => server.name === s.name && server.enabled !== false));
        if (!name && failed.length) setError(`${failed.length} 个服务连接失败，请检查服务配置。`);
        else if (!name) notify("MCP 服务已刷新");
      } catch (e) {
        setOptions(await getSettingsOptions());
        throw e;
      }
    });
  }

  function saveServer(server: McpServerSettings, configChanged: boolean, changes: Record<string, boolean>) {
    return run("save", async () => {
      const update: SettingsUpdate = {};
      if (configChanged) {
        if (servers.some(item => item.name === server.name && item.name !== editor))
          throw new Error("MCP 服务名称不能重复");
        if (server.enabled !== false)
          await testMcpServer({ server, original_name: editor || undefined });
        update.mcp_servers = editor
          ? servers.map(item => item.name === editor ? server : item)
          : [...servers, server];
      }
      if (Object.keys(changes).length) update.agent = { tool_names: selection(changes) };
      await save(update, editor ? "更改已保存" : "MCP 服务已添加");
      if (!editor) setQueries(current => ({ ...current, mcp: "" }));
    });
  }

  function openEditor(name: string) {
    setError("");
    setEditor(name);
  }

  const placeholder = isMcp ? "搜索 MCP 服务" : "搜索内置工具";
  return <section className="skills-page tools-page" aria-label="工具管理"
    data-switching={!disabled && (pending === "toggle" || pending === "tools")}>
    <div className="skills-scroll">
      <div className="skills-content">
        <header className="skills-toolbar">
          <h1>工具</h1>
          <ToolSearch placeholder={placeholder} value={queries[tab]}
            onChange={value => setQueries({ ...queries, [tab]: value })} />
          {isMcp ? <>
            <button className="secondary-button tools-refresh" title="刷新 MCP 服务" aria-label="刷新 MCP 服务"
              disabled={locked || !servers.some(item => item.enabled !== false)} onClick={() => void refresh()}>
              <Icon name="refresh" className={pending === "refresh" ? "tool-spinning" : ""} />
            </button>
            <button className="primary-button" disabled={locked || !options} onClick={() => openEditor("")}>
              <Icon name="plus" />添加服务
            </button>
          </> : !query && <button className="secondary-button" disabled={toolsLocked || !builtin.length}
            onClick={() => void toggleTools(builtin, !allEnabled)}>{allEnabled ? "全部关闭" : "全部开启"}</button>}
        </header>
        <div className="tools-tabs-bar">
          <div role="tablist" aria-label="工具分类" className="skill-tabs">
            {(["builtin", "mcp"] as const).map(key =>
              <button key={key} id={`tab-${key}`} role="tab" aria-controls="tools-panel"
                aria-selected={tab === key} tabIndex={tab === key ? 0 : -1}
                onClick={() => setTab(key)}
                onKeyDown={event => {
                  if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
                  event.preventDefault();
                  const next = event.key === "Home" ? "builtin" : event.key === "End" ? "mcp" : isMcp ? "builtin" : "mcp";
                  setTab(next);
                  document.getElementById(`tab-${next}`)?.focus();
                }}>
                {key === "builtin" ? "内置工具" : "MCP 服务"}
                <span>{key === "builtin" ? options && builtin.length : servers.length}</span>
              </button>)}
          </div>
        </div>
        {disabled && <p className="skills-notice">任务运行中，完成后可修改工具和服务。</p>}
        {editor === null && error && <p role="alert" className="skills-error">{error}</p>}
        <div role="tabpanel" id="tools-panel" aria-labelledby={`tab-${tab}`}>
          {!options ? busy ? <p role="status">正在读取工具…</p> :
            <button className="secondary-button" onClick={() => void run("load", async () => setOptions(await getSettingsOptions()))}>重新加载</button>
          : !(isMcp ? visibleServers : visibleTools).length ?
            <div className="skills-empty">
              <strong>{query ? isMcp ? "没有匹配的服务" : "没有匹配的工具" : isMcp ? "还没有添加 MCP 服务" : "暂无内置工具"}</strong>
              {isMcp && !query && <span>点击「添加服务」连接外部工具。</span>}
            </div>
          : <div className="skills-grid">
            {isMcp ? visibleServers.map(server => {
              const group = services.get(server.name)!;
              const enabled = server.enabled !== false;
              return <article key={server.name} className="skill-card" data-selected={editor === server.name}>
                <button className="skill-card-copy" disabled={busy} onClick={() => openEditor(server.name)}
                  aria-label={`管理服务 ${server.name}`}>
                  <strong>{server.name}</strong>
                  <ServiceStatus enabled={enabled} connected={!!group.connected} count={group.tools.length} />
                </button>
                {enabled && !group.connected && <button className="skill-icon-button retry-service"
                  aria-label={`重新连接 ${server.name}`} title="重新连接" disabled={locked}
                  onClick={() => void refresh(server.name)}><Icon name="refresh" /></button>}
                <ToolSwitch label={`启用服务 ${server.name}`} checked={enabled} disabled={locked}
                  onChange={value => void run("toggle", () => save({
                    mcp_servers: servers.map(item => item === server ? { ...item, enabled: value } : item),
                  }))} />
              </article>;
            }) : visibleTools.map(tool => {
              const { title, summary } = toolCopy(tool);
              return <article className="skill-card" key={tool.name}>
                <button className="skill-card-copy" onClick={() => setDetail(tool)} aria-label={`查看工具 ${title}`}>
                  <strong>{title}</strong><span>{summary}</span>
                </button>
                <ToolSwitch label={`启用工具 ${title}`} checked={optionIsEnabled(selected, tool.name)}
                  disabled={toolsLocked} onChange={value => void toggleTools([tool], value)} />
              </article>;
            })}
          </div>}
        </div>
      </div>
    </div>
    {detail && <ManagementDialog className="skill-import builtin-detail" title={toolCopy(detail).title}
      busy={false} onClose={() => setDetail(null)}>
      <code>{detail.name}</code><p>{detail.description || "暂无描述"}</p>
    </ManagementDialog>}
    {editor !== null && <McpEditor initial={servers.find(item => item.name === editor)}
      connected={!!active?.connected} tools={active?.tools ?? []} selected={selected}
      pending={pending} error={error} disabled={disabled} onClose={closeEditor}
      onSave={saveServer} onRefresh={() => refresh(editor)}
      onDelete={() => run("delete", () => save({
        mcp_servers: servers.filter(server => server.name !== editor),
      }, "服务已删除"))} />}
  </section>;
}
