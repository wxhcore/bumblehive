import { useEffect, useRef, useState, type DragEvent } from "react";
import {
  ApiError, getSettingsOptions, getSkill, importSkillArchives, refreshSkills,
  setSkillEnabled, type SkillDocument,
} from "../api/http";
import type { SettingsOptions, SettingsSkillOption } from "../types/api";
import { confirmAction } from "../lib/platform";
import { optionIsEnabled } from "./settings/selection";
import { Icon } from "./Icon";
import { SkillEditor } from "./SkillEditor";
import { ManagementDialog, ToolSwitch, errorText } from "./ManagementDialog";
import "../styles/skills.css";

type Props = { disabled: boolean; notify: (message: string) => void };

export function SkillsView({ disabled, notify }: Props) {
  const [options, setOptions] = useState<SettingsOptions>();
  const [query, setQuery] = useState("");
  const [error, setError] = useState("");
  const [pending, setPending] = useState<string | null>("load");
  const [editor, setEditor] = useState<SkillDocument | null>(null);
  const [importing, setImporting] = useState(false);
  const [dragging, setDragging] = useState(false);
  const selected = options?.skill_names ?? null;
  const busy = pending !== null;
  const locked = disabled || busy;
  const allEnabled = options?.skills.every(skill => optionIsEnabled(selected, skill.name));

  useEffect(() => {
    let cancelled = false;
    getSettingsOptions()
      .then(data => { if (!cancelled) setOptions(data); })
      .catch(e => { if (!cancelled) setError(errorText(e)); })
      .finally(() => { if (!cancelled) setPending(null); });
    return () => { cancelled = true; };
  }, []);

  async function run(key: string, action: () => Promise<void>) {
    if (busy) return;
    setPending(key);
    setError("");
    try {
      await action();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setPending(null);
    }
  }

  function accept(data: SettingsOptions, message: string) {
    setEditor(null);
    setImporting(false);
    setOptions(data);
    setQuery("");
    setError("");
    notify(message);
  }

  function drop(event: DragEvent) {
    event.preventDefault();
    setDragging(false);
    if (!editor && !locked && event.dataTransfer.files.length) {
      setImporting(true);
      importFiles(Array.from(event.dataTransfer.files));
    }
  }

  function importFiles(files: File[]) {
    if (!files.length || locked) return;
    void run("import", async () => {
      if (files.some(file => !file.name.toLowerCase().endsWith(".zip"))) {
        throw new Error("请选择 ZIP 格式的技能包");
      }
      let data: SettingsOptions;
      try {
        data = await importSkillArchives(files);
      } catch (e) {
        if (!(e instanceof ApiError && e.status === 409 && e.message.startsWith("Skills already installed:"))) throw e;
        const names = e.message.slice("Skills already installed:".length).trim();
        if (!await confirmAction(`技能 ${names} 已存在，是否覆盖？`)) return;
        data = await importSkillArchives(files, true);
      }
      accept(data, "技能已导入");
    });
  }

  const dragEvents = {
    onDragOver(event: DragEvent) {
      if (!event.dataTransfer.types.includes("Files")) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = editor || locked ? "none" : "copy";
      setDragging(!editor && !locked);
    },
    onDragLeave(event: DragEvent) {
      if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setDragging(false);
    },
    onDrop: drop,
  };

  return <section className="skills-page" aria-label="技能管理" {...dragEvents}>
    <div className="skills-scroll">
      <div className="skills-content">
        <header className="skills-toolbar">
          <h1>技能</h1>
          <label className="skills-search">
            <Icon name="search" width={16} height={16} />
            <input type="search" placeholder="搜索技能" aria-label="搜索技能"
              value={query} onChange={event => setQuery(event.target.value)} />
          </label>
          <button className="secondary-button" disabled={locked} onClick={() => { setError(""); setImporting(true); }}>
            <Icon name="upload" />导入技能
          </button>
          <button className="primary-button" disabled={locked} onClick={() => {
            setError("");
            setEditor({ name: "", description: "", instructions: "" });
          }}><Icon name="plus" />新建技能</button>
        </header>

        {disabled && <p className="skills-notice">任务运行中，完成后可修改技能。</p>}
        {!importing && error && <p role="alert" className="skills-error">{error}</p>}
        <div className="skills-heading">
          <h2>已安装 {options && <span>{options.skills.length}</span>}</h2>
          {!!options?.skills.length && !query.trim() && (
            <button className="skill-bulk" disabled={locked}
              onClick={() => void run("bulk", async () => setOptions(await setSkillEnabled(null, !allEnabled)))}>
              {allEnabled ? "全部关闭" : "全部开启"}
            </button>
          )}
          <button className="skill-icon-button" title="刷新技能" aria-label="刷新技能" disabled={locked}
            onClick={() => void run("load", async () => setOptions(await refreshSkills()))}>
            <Icon name="refresh" width={16} height={16} />
          </button>
        </div>
        {pending === "load" ? <p role="status">正在读取技能…</p> : options && (
          <SkillCards skills={options.skills} selected={selected} query={query} disabled={locked}
            loading={pending}
            onEdit={name => void run("read:" + name, async () => setEditor(await getSkill(name)))}
            onToggle={(name, enabled) => void run("toggle:" + name, async () => {
              setOptions(await setSkillEnabled(name, enabled));
            })}
          />
        )}
        {!!options?.skill_errors.length && <details className="skill-load-errors">
          <summary>{options.skill_errors.length} 个技能未能加载</summary>
          {options.skill_errors.map(({ path, message }) => (
            <p key={path}><strong>{path.split(/[\\/]/).slice(-2).join("/")}</strong> {message}</p>
          ))}
        </details>}
      </div>
    </div>
    {dragging && !importing && <div className="skills-drop-overlay">松开以导入 ZIP 技能包</div>}

    {importing && <ManagementDialog title="导入技能" className="skill-import" busy={busy}
      onClose={() => { setImporting(false); setDragging(false); setError(""); }}>
      <div className={`skills-dropzone${dragging ? " dragging" : ""}`}>
        <Icon name="archive" width={42} height={42} strokeWidth={1.35} />
        <strong>{dragging ? "松开以导入技能" : "将 ZIP 技能包拖到这里"}</strong>
        <span>支持一次导入多个 ZIP 文件</span>
        <ChooseZipFiles disabled={locked} busy={busy} onSelect={importFiles} />
      </div>
      <p>每个技能目录需包含 SKILL.md 文件</p>
      {error && <div role="alert" className="skills-error">{error}</div>}
    </ManagementDialog>}

    {editor && <SkillEditor initial={editor} disabled={disabled}
      initialEnabled={!editor.revision || optionIsEnabled(selected, editor.name)}
      onClose={() => setEditor(null)} onSaved={accept} />}
  </section>;
}

function ChooseZipFiles({ disabled, busy, onSelect }: {
  disabled: boolean; busy: boolean; onSelect: (files: File[]) => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  return <>
    <input type="file" hidden multiple ref={input} accept=".zip,application/zip" onChange={event => {
      onSelect(Array.from(event.currentTarget.files ?? []));
      event.currentTarget.value = "";
    }} />
    <button className="primary-button" data-initial-focus disabled={disabled} onClick={() => input.current?.click()}>
      {busy ? "正在导入…" : "选择 ZIP 文件"}
    </button>
  </>;
}

export function SkillCards({ skills, selected, query, disabled, loading, onEdit, onToggle }: {
  skills: SettingsSkillOption[]; selected: string[] | null; query: string; disabled: boolean;
  loading: string | null; onEdit: (name: string) => void; onToggle: (name: string, value: boolean) => void;
}) {
  const search = query.trim().toLowerCase();
  const visible = skills.filter(item => `${item.name} ${item.description}`.toLowerCase().includes(search));
  if (!visible.length) return <div className="skills-empty">
    <strong>{search ? "没有匹配的技能" : "还没有安装技能"}</strong>
    <span>{search ? "试试其他名称或描述。" : "新建一个技能，或将 ZIP 技能包拖到这里。"}</span>
  </div>;
  return <div className="skills-grid">
    {visible.map(({ name, description }) => {
      const enabled = optionIsEnabled(selected, name);
      return <article key={name} className="skill-card">
        <button className="skill-card-copy" onClick={() => onEdit(name)} disabled={!!loading}
          aria-label={`编辑技能 ${name}`}>
          <strong title={name}>{name}</strong>
          <span title={description}>{description}</span>
        </button>
        <ToolSwitch checked={loading === "toggle:" + name ? !enabled : enabled}
          disabled={disabled} label={`启用技能 ${name}`} onChange={value => onToggle(name, value)} />
      </article>;
    })}
  </div>;
}
