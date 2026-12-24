import { useState, type FormEvent } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { deleteSkill, revealSkill, saveSkill, type SkillDocument } from "../api/http";
import { confirmAction } from "../lib/platform";
import type { SettingsOptions } from "../types/api";
import { Icon } from "./Icon";
import { ManagementDialog, ToolSwitch, errorText } from "./ManagementDialog";

interface Props {
  initial: SkillDocument;
  initialEnabled: boolean;
  disabled: boolean;
  onClose: () => void;
  onSaved: (data: SettingsOptions, message: string) => void;
}

export function SkillEditor({ initial, initialEnabled, disabled, onClose, onSaved }: Props) {
  const editing = !!initial.revision;
  const [name, setName] = useState(initial.name);
  const [description, setDescription] = useState(initial.description);
  const [instructions, setInstructions] = useState(initial.instructions);
  const [enabled, setEnabled] = useState(initialEnabled);
  const [preview, setPreview] = useState(false);
  const [pending, setPending] = useState<"save" | "delete" | null>(null);
  const [error, setError] = useState("");
  const dirty = name !== initial.name || description !== initial.description ||
    instructions !== initial.instructions || enabled !== initialEnabled;
  const busy = pending !== null;
  const locked = busy || disabled;
  const validName = /^[a-z0-9]+(-[a-z0-9]+)*$/.test(name);

  async function close() {
    if (!busy && (!dirty || await confirmAction("放弃尚未保存的技能更改？"))) onClose();
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (locked || !dirty || !validName || !description.trim()) return;
    setError("");
    setPending("save");
    try {
      const saved = await saveSkill({ ...initial, name, description, instructions }, enabled);
      onSaved(saved, editing ? "技能已保存" : "技能已创建");
    } catch (e) {
      setError(errorText(e));
    } finally {
      setPending(null);
    }
  }

  async function remove() {
    if (locked || !await confirmAction(`确定删除技能“${name}”及其所有文件？此操作无法撤销。`)) return;
    setPending("delete");
    setError("");
    try {
      onSaved(await deleteSkill(name), "技能已删除");
    } catch (e) {
      setError(errorText(e));
    } finally {
      setPending(null);
    }
  }

  return <ManagementDialog title={editing ? "编辑技能" : "新建技能"} className="skill-editor" busy={busy} onClose={close}>
    <form onSubmit={submit}>
      <div className="skill-editor-content">
        <label className="skill-field">技能名称
          <span className="skill-name-input">
            <input readOnly={editing} disabled={busy} data-initial-focus={!editing || undefined}
              value={name} placeholder="weekly-report" spellCheck={false} aria-label="技能名称"
              aria-invalid={!!name && !validName} onChange={event => setName(event.target.value)} />
            {editing && <Icon name="lock" width={16} height={16} />}
          </span>
          <small>{editing ? "技能名称与文件夹同名，创建后不可修改" : "使用小写字母和数字，单词之间可用连字符连接"}</small>
        </label>
        <label className="skill-field">描述
          <textarea value={description} placeholder="说明技能的用途和适用场景" aria-label="描述"
            data-initial-focus={editing || undefined} disabled={busy} rows={2}
            onChange={event => setDescription(event.target.value)} />
        </label>
        <div className="skill-field skill-instructions">
          <div className="skill-editor-row">
            <span>技能指令</span>
            <div className="skill-tabs">
              <button type="button" aria-pressed={!preview} onClick={() => setPreview(false)}>编辑</button>
              <button type="button" aria-pressed={preview} onClick={() => setPreview(true)}>预览</button>
            </div>
          </div>
          {preview ? <div className="skill-preview markdown-body" aria-label="技能指令预览">
            {instructions.trim() ? <ReactMarkdown remarkPlugins={[remarkGfm]}
              components={{ img: ({ alt }) => <span>{alt}</span>, a: ({ children }) => <span>{children}</span> }}>
              {instructions}
            </ReactMarkdown> : <span>暂无内容</span>}
          </div> : <textarea className="skill-source" spellCheck={false} aria-label="技能指令"
            disabled={busy} value={instructions} onChange={event => setInstructions(event.target.value)}
            placeholder="用 Markdown 描述工作流程、注意事项和输出要求" />}
        </div>
        <div className="skill-editor-row">
          {editing && typeof window !== "undefined" && window.__TAURI_INTERNALS__ && <button className="skill-link" type="button"
            disabled={busy} onClick={() => void revealSkill(name).catch(e => setError(errorText(e)))}>
            <Icon name="folder" />在文件夹中显示
          </button>}
          <div className={editing ? "skill-enable inline" : "skill-enable"}>
            {editing ? "启用技能" : "创建后启用"}
            <ToolSwitch label={editing ? "启用技能" : "创建后启用"} checked={enabled} disabled={locked} onChange={setEnabled} />
          </div>
        </div>
      </div>
      {disabled && <div className="skills-notice">有任务正在运行，完成后可保存更改。</div>}
      {error && <div className="skills-error" role="alert">{error}</div>}
      <footer>
        {editing && <button type="button" className="skill-delete" disabled={locked} onClick={remove}>
          <Icon name="trash" width={16} height={16} />{pending === "delete" ? "正在删除…" : "删除技能"}
        </button>}
        <button type="button" className="secondary-button" disabled={busy} onClick={close}>取消</button>
        <button className="primary-button" type="submit" disabled={locked || !dirty || !validName || !description.trim()}>
          {pending === "save" ? "正在保存…" : editing ? "保存更改" : "创建技能"}
        </button>
      </footer>
    </form>
  </ManagementDialog>;
}
