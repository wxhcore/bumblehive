import { useEffect, useRef, useState } from "react";
import { schedules, type Rule, type ScheduleInput } from "../api/schedules";
import { pickWorkspaceDirectory } from "../lib/platform";
import { Icon } from "./Icon";

export const days = [..."一二三四五六日"];
export const localZone = Intl.DateTimeFormat().resolvedOptions().timeZone;
const timezones = typeof Intl.supportedValuesOf === "function" ? Intl.supportedValuesOf("timeZone") : [];
export function errorText(e: unknown) {
  return e instanceof Error ? e.message : String(e);
}

function localISO(date: Date) {
  return new Date(+date - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

export function scheduleError(rule: Rule, now = Date.now()) {
  if (rule.type === "interval") {
    return Number.isInteger(rule.minutes) && rule.minutes >= 1 && rule.minutes <= 525600
      ? "" : "间隔请输入 1 到 525600 之间的整数";
  }
  if (rule.type === "once") {
    if (!Number.isFinite(Date.parse(rule.at))) return "请选择有效的日期和时间";
    return Date.parse(rule.at) > now ? "" : "单次执行时间必须晚于当前时间";
  }
  if (!rule.time) return "请选择执行时间";
  return rule.type === "weekly" && !rule.weekdays.length ? "请至少选择一天" : "";
}

type Props = {
  initial: ScheduleInput;
  editing: boolean;
  onClose: () => void;
  onSave: (data: ScheduleInput) => Promise<void>;
};

export function ScheduleEditor({ initial, editing, onSave, onClose }: Props) {
  const rule = initial.schedule;
  const once = localISO(rule.type === "once" ? new Date(rule.at) : new Date(Date.now() + 3600000));
  const dialog = useRef<HTMLDialogElement>(null);
  const [name, setName] = useState(initial.name);
  const [prompt, setPrompt] = useState(initial.prompt);
  const [workspace, setWorkspace] = useState(initial.workspace);
  const [full, setFull] = useState(initial.approval_mode === "full_access");
  const [advanced, setAdvanced] = useState(full);
  const [confirmed, setConfirmed] = useState(false);
  const [type, setType] = useState(rule.type);
  const [time, setTime] = useState("time" in rule ? rule.time : once.slice(11));
  const [date, setDate] = useState(once.slice(0,10));
  const [zone, setZone] = useState("timezone" in rule ? rule.timezone : localZone);
  const [minutes, setMinutes] = useState(rule.type === "interval" ? rule.minutes : 60);
  const [week, setWeek] = useState(rule.type === "weekly" ? rule.weekdays : [1,2,3,4,5]);
  const [preview, setPreview] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const at = new Date(date + "T" + time);
  const schedule: Rule = type === "once" ?
    (rule.type === "once" && once === date + "T" + time ? rule : {
      type, at: !isNaN(+at) && localISO(at) === date + "T" + time ? at.toISOString() : "",
    })
    : type === "interval" ? { type, minutes }
    : type === "weekly" ? { type, time, timezone: zone, weekdays: week }
    : { type, time, timezone: zone };
  const serialized = JSON.stringify(schedule);
  const validation = scheduleError(schedule);
  // An unchanged past occurrence can still be renamed without scheduling it again.
  const past = editing && schedule === rule && rule.type === "once" && Date.parse(rule.at) <= Date.now();
  const valid = !validation || past;
  useEffect(() => {
    const el = dialog.current!;
    el.showModal();
    return () => el.close();
  }, []);
  useEffect(() => {
    setPreview("");
    if (!valid || past) return;
    let alive = true;
    const timer = setTimeout(() => {
      schedules.preview(JSON.parse(serialized)).then(({ times }) => {
        const format = new Intl.DateTimeFormat("zh-CN", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", timeZone: type === "once" || type === "interval" ? localZone : zone });
        if (alive) setPreview("预计执行　" + times.map(t => format.format(new Date(t))).join("　·　"));
      }).catch(e => { if (alive) setPreview(errorText(e)); });
    }, 180);
    return () => { alive = false; clearTimeout(timer); };
  }, [serialized, type, valid, zone, past]);

  async function save() {
    if (saving || !valid || (full && !confirmed)) return;
    setSaving(true);
    try {
      await onSave({ name, prompt, workspace, approval_mode: full ? "full_access" : "never", schedule });
    } catch (e) {
      setError(errorText(e));
      setSaving(false);
    }
  }

  return <dialog ref={dialog} className="sc-editor" aria-labelledby="sc-title" onCancel={e => { e.preventDefault(); if (!saving) onClose(); }}>
    <form onChange={() => setError("")} onSubmit={e => { e.preventDefault(); void save(); }}>
      <header><h2 id="sc-title">{editing ? "编辑" : "新建"}定时任务</h2>
        <button type="button" disabled={saving} aria-label="关闭" onClick={onClose}><Icon name="close" /></button></header>
      <div className="sc-fields">
        <input aria-label="任务名称" required maxLength={120} placeholder="任务名称" value={name} onChange={e => setName(e.target.value)} />
        <textarea aria-label="任务指令" required maxLength={32000} placeholder="描述要处理的资料、执行步骤和输出要求…" value={prompt} onChange={e => { setPrompt(e.target.value); setConfirmed(false); }} />
        <div className="sc-group">
          <label>重复<select value={type} onChange={e => setType(e.target.value as Rule["type"])}>
            <option value="once">仅一次</option><option value="interval">固定间隔</option>
            <option value="daily">每天</option><option value="weekly">每周</option>
          </select></label>
          {type === "once" && <label>日期<input type="date" required value={date} onChange={e => setDate(e.target.value)} /></label>}
          {type === "interval" ? <label>间隔（分钟）<input type="number" min="1" max="525600" required value={minutes || ""} onChange={e => setMinutes(Number(e.target.value))} /></label> :
            <div>时间<span className="sc-grow" />
              {type === "once" ? <small>{localZone}</small> : <select aria-label="时区" value={zone} onChange={e => setZone(e.target.value)}>
                {[...new Set([localZone, zone, "UTC", ...timezones])].map(z => <option key={z}>{z}</option>)}
              </select>}
              <input aria-label="执行时间" type="time" required value={time} onChange={e => setTime(e.target.value)} />
            </div>}
          {type === "weekly" && <div className="sc-week">{days.map((day,i) => <button key={day} type="button" aria-pressed={week.includes(i+1)}
            onClick={() => setWeek(week.includes(i+1) ? week.filter(v => v !== i+1) : [...week, i+1].sort())}>周{day}</button>)}</div>}
        </div>
        <small>{past ? "原执行时间已过，修改时间可重新安排。" : validation || preview}</small>
        <details open={advanced} onToggle={e => setAdvanced(e.currentTarget.open)}>
          <summary>高级<span>{workspace.split(/[\\/]/).pop() || workspace}　·　{full ? "完全访问" : "标准权限"}</span></summary>
          <div className="sc-group">
            <div>工作目录<input aria-label="工作目录" className="sc-grow" value={workspace} onChange={e => { setWorkspace(e.target.value); setConfirmed(false); }} />
              {window.__TAURI_INTERNALS__ && <button type="button" onClick={async () => {
                try {
                  const path = await pickWorkspaceDirectory();
                  if (path) { setWorkspace(path); setConfirmed(false); setError(""); }
                } catch (e) { setError(errorText(e)); }
              }}>选择</button>}
            </div>
            <label>执行权限<select value={full ? "full_access" : "never"} onChange={e => { setFull(e.target.value === "full_access"); setConfirmed(false); }}>
              <option value="never">标准权限</option><option value="full_access">完全访问</option>
            </select></label>
          </div>
          {full ? <label className="sc-consent"><input type="checkbox" checked={confirmed} onChange={e => setConfirmed(e.target.checked)} />
            我确认允许此任务无人值守执行命令和修改工作目录外的文件</label>
            : <small>需要审批的操作将自动拒绝，任务可以尝试其他方式。</small>}
        </details>
      </div>
      <footer>{error && <span role="alert">{error}</span>}
        <button type="button" disabled={saving} onClick={onClose}>取消</button>
        <button className="sc-primary" disabled={saving || !valid || !name.trim() || !prompt.trim() || !workspace.trim() || (full && !confirmed)}>{editing ? "保存修改" : "创建任务"}</button>
      </footer>
    </form>
  </dialog>;
}
