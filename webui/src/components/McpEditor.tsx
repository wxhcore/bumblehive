import { useState, type FormEvent } from "react";
import { confirmAction } from "../lib/platform";
import type { McpServerSettings, SettingsToolOption } from "../types/api";
import { Icon } from "./Icon";
import { ManagementDialog } from "./ManagementDialog";
import { filterTools, McpToolRow, ServiceStatus, ToolSearch } from "./ToolControls";
import { optionIsEnabled } from "./settings/selection";

interface Props {
  initial?: McpServerSettings;
  connected: boolean;
  tools: SettingsToolOption[];
  selected: string[] | null;
  pending: string | null;
  error: string;
  disabled: boolean;
  onClose: () => void;
  onSave: (server: McpServerSettings, configChanged: boolean, changes: Record<string, boolean>) => Promise<void>;
  onDelete: () => Promise<void>;
  onRefresh: () => Promise<void>;
}

type Header = [string, string];

export function validateServer(name: string, url: string, headers: Header[], initial?: McpServerSettings) {
  if (!name.trim()) return "请输入服务名称";
  if (/[/?#]/.test(name)) return "服务名称不能包含 /、? 或 #";
  if (!url.trim()) return "请输入服务地址";
  let changedOrigin = false;
  try {
    const address = new URL(url);
    if (!["http:", "https:"].includes(address.protocol) || address.username || address.password)
      return "请使用 HTTP 或 HTTPS 地址，并通过请求头填写凭据";
    changedOrigin = !!initial && address.origin !== new URL(initial.url).origin;
  } catch {
    return "请输入有效的服务地址";
  }
  const names = new Set<string>();
  for (const [raw, value] of headers) {
    const key = raw.trim();
    if (!key || /[\s:]/.test(key)) return "请填写有效的请求头名称";
    if (names.has(key.toLowerCase())) return "请求头名称不能重复";
    names.add(key.toLowerCase());
    if (!value && (changedOrigin || !initial || !Object.hasOwn(initial.headers, key)))
      return changedOrigin ? "服务地址已更换，请重新填写请求头的值" : `请填写请求头“${key}”的值`;
  }
  return "";
}

export function McpEditor({ initial, connected, tools, selected, pending, error, disabled,
  onSave, onDelete, onClose, onRefresh }: Props) {
  const [name, setName] = useState(initial?.name ?? "");
  const [url, setUrl] = useState(initial?.url ?? "");
  const [headers, setHeaders] = useState<Header[]>(() => Object.entries(initial?.headers ?? {}));
  const [changes, setChanges] = useState<Record<string, boolean>>({});
  const [query, setQuery] = useState("");
  const [validation, setValidation] = useState("");
  const enabled = initial?.enabled !== false;
  const busy = pending !== null;
  const locked = busy || disabled;
  const configChanged = name !== (initial?.name ?? "") || url !== (initial?.url ?? "") ||
    JSON.stringify(headers) !== JSON.stringify(Object.entries(initial?.headers ?? {}));
  const dirty = configChanged || Object.keys(changes).length > 0;
  const checked = (tool: SettingsToolOption) => changes[tool.name] ?? optionIsEnabled(selected, tool.name);
  const allEnabled = tools.every(checked);
  const visible = filterTools(tools, query);

  function changeTools(targets: SettingsToolOption[], value: boolean) {
    const next = { ...changes };
    for (const tool of targets) {
      if (optionIsEnabled(selected, tool.name) === value) delete next[tool.name];
      else next[tool.name] = value;
    }
    setChanges(next);
  }

  function updateHeader(index: number, header: Header) {
    setHeaders(headers.map((entry, i) => i === index ? header : entry));
  }

  async function close() {
    if (!busy && (!dirty || await confirmAction("放弃尚未保存的服务和工具更改？"))) onClose();
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!dirty || locked) return;
    if (configChanged) {
      const message = validateServer(name, url, headers, initial);
      setValidation(message);
      if (message) return;
    }
    await onSave({
      ...initial, name: name.trim(), url: url.trim(),
      headers: Object.fromEntries(headers.map(([key, value]) => [key.trim(), value])),
    }, configChanged, changes);
  }

  const fields = <div className="mcp-fields">
    <label className="skill-field">服务名称
      <input value={name} disabled={busy} data-initial-focus={!initial || undefined}
        onChange={event => setName(event.target.value)} placeholder="例如 GitHub" />
    </label>
    <label className="skill-field">服务地址
      <input value={url} disabled={busy} onChange={event => setUrl(event.target.value)}
        placeholder="https://example.com/mcp" spellCheck={false} />
    </label>
    <div className="skill-editor-row">
      <strong>请求头</strong>
      <button type="button" className="skill-bulk" disabled={busy}
        onClick={() => setHeaders([...headers, ["", ""]])}>＋ 添加请求头</button>
    </div>
    {headers.map(([key, value], index) => <div className="mcp-header-field skill-field" key={index}>
      <input aria-label="请求头名称" value={key} placeholder="Authorization" disabled={busy}
        onChange={event => updateHeader(index, [event.target.value, value])} />
      <input type="password" aria-label={`${key || "请求头"} 值`} value={value} disabled={busy}
        autoComplete="new-password" placeholder={initial && Object.hasOwn(initial.headers, key) ? "已配置，留空不修改" : "请求头的值"}
        onChange={event => updateHeader(index, [key, event.target.value])} />
      <button type="button" className="skill-icon-button" aria-label="删除请求头" disabled={busy}
        onClick={() => setHeaders(headers.filter((_, i) => i !== index))}><Icon name="trash" width={16} /></button>
    </div>)}
  </div>;

  return <ManagementDialog className="skill-editor mcp-editor" title={initial?.name ?? "添加 MCP 服务"}
    busy={busy} onClose={close}>
    <form onSubmit={submit} onChange={() => setValidation("")}>
      <div className="skill-editor-content">
        {initial ? <>
          <div className="skill-editor-row service-connection">
            <ServiceStatus enabled={enabled} connected={connected} />
            {enabled && <button type="button" className="secondary-button" disabled={locked || dirty}
              title={dirty ? "请先保存更改" : "重新连接"} onClick={() => void onRefresh()}>
              <Icon name="refresh" width={16} className={pending === "refresh" ? "tool-spinning" : ""} />
              {pending === "refresh" ? "连接中…" : "重新连接"}
            </button>}
          </div>
          <details className="service-config" open={!connected && enabled}>
            <summary>服务配置<Icon name="chevron" /></summary>
            {fields}
          </details>
          <section className="mcp-tools" aria-label="可用工具">
            <div className="skill-editor-row">
              <h3>可用工具 <span>{tools.length}</span></h3>
              {!!tools.length && !query.trim() && <button className="skill-bulk" type="button"
                disabled={locked} onClick={() => changeTools(tools, !allEnabled)}>
                {allEnabled ? "全部关闭" : "全部开启"}
              </button>}
            </div>
            {!!tools.length && <ToolSearch placeholder="搜索工具名称或描述" value={query} onChange={setQuery} />}
            {!!tools.length && !tools.some(checked) && <p className="tools-empty-hint">
              此服务的工具均已关闭，开启并保存后即可使用。
            </p>}
            {!visible.length && <p className="tools-empty-hint">
              {!enabled ? "启用服务后可查看工具。" : !connected ? "连接失败，请检查服务地址和请求头后重试。"
                : query.trim() ? "没有匹配的工具" : "此服务暂无可用工具。"}
            </p>}
            {visible.map(tool => <McpToolRow key={tool.name} tool={tool} checked={checked(tool)}
              disabled={locked} onChange={value => changeTools([tool], value)} />)}
          </section>
        </> : fields}
      </div>
      {disabled && <div className="skills-notice">任务运行中，完成后可保存更改。</div>}
      {(validation || error) && <div className="skills-error" role="alert">{validation || error}</div>}
      <footer>
        {initial && <button type="button" className="skill-delete" disabled={locked} onClick={async () => {
          if (await confirmAction(`删除 MCP 服务“${initial.name}”？`)) await onDelete();
        }}><Icon name="trash" width={16} />删除服务</button>}
        <button type="button" className="secondary-button" disabled={busy} onClick={close}>取消</button>
        <button type="submit" className="primary-button" disabled={locked || !dirty}>
          {pending === "save" ? "正在保存…" : initial ? "保存" : "连接并添加"}
        </button>
      </footer>
    </form>
  </ManagementDialog>;
}
