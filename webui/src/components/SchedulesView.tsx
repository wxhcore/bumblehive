import { useCallback, useEffect, useRef, useState } from "react";
import { schedules, type Plan, type Rule, type Run, type ScheduleInput, type ScheduleList } from "../api/schedules";
import { useMenuNavigation } from "../hooks/useMenuNavigation";
import { ConfirmDialog } from "./ConfirmDialog";
import { Icon } from "./Icon";
import { ScheduleEditor, days, errorText, localZone } from "./ScheduleEditor";
import "../styles/schedules.css";

const examples = [
  ["每日项目汇报 PPT", "读取 reports 目录中今天的日报，按进展、风险、明日计划制作三页中文 PPT，保存为 output/YYYY-MM-DD.pptx。缺少日报时说明原因。", "16:00"],
  ["工作日晨报", "阅读项目最近一天的提交和待办，整理今天要跟进的事项并注明出处。", "09:00"],
  ["每周代码回顾", "回顾过去一周的提交，列出重点变更、潜在风险和建议补充的测试。", "17:00"],
];
const labels: Record<string, string> = {
  running: "运行中", succeeded: "已完成", failed: "执行失败", cancelled: "已停止", timed_out: "已超时",
  needs_attention: "需处理", interrupted: "已中断", skipped_busy: "上次未结束，已跳过", missed: "已错过",
};
const filters = { all:"全部状态", active:"已启用", paused:"已暂停", completed:"已结束", warn:"需处理" };
const issue = (run?: Run | null) => !!run && ["failed","timed_out","needs_attention","interrupted","missed"].includes(run.status);
function stamp(iso: string) {
  const d = new Date(iso), today = new Date(), tomorrow = new Date();
  tomorrow.setDate(today.getDate()+1);
  const day = d.toDateString() === today.toDateString() ? "今天" : d.toDateString() === tomorrow.toDateString() ? "明天" :
    d.toLocaleDateString("zh-CN", { month:"numeric", day:"numeric", year: d.getFullYear() === today.getFullYear() ? undefined : "numeric" });
  return day + " " + d.toLocaleTimeString("zh-CN", { hour:"2-digit", minute:"2-digit", hour12:false });
}
function repeat(rule: Rule) {
  if (rule.type === "once") return "仅一次";
  if (rule.type === "interval") return "每隔 " + rule.minutes + " 分钟";
  const prefix = rule.type === "daily" ? "每天" : rule.weekdays.join("") === "12345" ? "工作日" :
    "每周" + rule.weekdays.map(i => days[i-1]).join("、");
  return prefix + " " + rule.time + (rule.timezone === localZone ? "" : " " + rule.timezone);
}
function next(plan: Plan) {
  return plan.next_run_at_utc ? stamp(plan.next_run_at_utc) : plan.status === "completed" ? "已结束" : "已暂停";
}
function duration(run: Run) {
  const seconds = Math.max(0, Math.round(((run.finished_at ? Date.parse(run.finished_at) : Date.now()) - Date.parse(run.started_at))/1000));
  return (seconds >= 60 ? Math.floor(seconds/60) + " 分 " : "") + seconds%60 + " 秒";
}

function ScheduleActions({ plan, disabled, onDelete }: { plan: Plan; disabled: boolean; onDelete: () => void }) {
  const menu = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const close = useCallback(() => setOpen(false), []);
  // WebKit can blur the trigger with no relatedTarget before the menu item receives its click.
  useMenuNavigation(open, menu, close);
  return <div className="sc-menu" ref={menu}>
    <button ref={trigger} aria-label="更多操作" aria-haspopup="menu" aria-expanded={open}
      disabled={disabled} onClick={() => setOpen(!open)}>•••</button>
    {open && <div role="menu" data-menu aria-label="任务操作">
      <button role="menuitem" disabled={disabled} onClick={() => {
        close();
        trigger.current?.focus();
        setConfirming(true);
      }}>删除任务</button>
    </div>}
    {confirming && <ConfirmDialog title="删除定时任务？" titleId="deleteScheduleTitle" confirmLabel="删除"
      onCancel={() => setConfirming(false)}
      onConfirm={() => { setConfirming(false); onDelete(); }}>
      “{plan.name}”将被删除，已生成的会话会保留。{plan.running && "本次运行会继续。"}
    </ConfirmDialog>}
  </div>;
}

type Props = { workspace: string | null; onSession: (id: string) => void };

export function SchedulesView({ workspace, onSession }: Props) {
  const [list, setList] = useState<ScheduleList>();
  const [selected, setSelected] = useState<string>();
  const [runs, setRuns] = useState<Run[]>([]);
  const [filter, setFilter] = useState<keyof typeof filters>("all");
  const [history, setHistory] = useState("all");
  const [query, setQuery] = useState("");
  const [editor, setEditor] = useState<{ data: ScheduleInput; id?: string }>();
  const [failure, setFailure] = useState("");
  const [offline, setOffline] = useState("");
  const [pending, setPending] = useState(false);
  const revision = useRef(0);
  const refresh = useCallback(async () => {
    const version = ++revision.current;
    try {
      const data = await schedules.list();
      const records = selected && data.plans.some(p => p.id === selected) ? (await schedules.runs(selected)).runs : [];
      if (version !== revision.current) return;
      setList(data);
      setRuns(records);
      setOffline("");
    } catch (e) {
      if (version === revision.current) setOffline(errorText(e));
    }
  }, [selected]);
  useEffect(() => {
    void refresh();
    const timer = setInterval(() => { if (!document.hidden) void refresh(); }, 3500);
    return () => { ++revision.current; clearInterval(timer); };
  }, [refresh]);
  function open(id?: string) {
    if (selected === id) return;
    setSelected(id);
    setRuns([]);
    setHistory("all");
    setFailure("");
  }
  async function perform(fn: () => Promise<unknown>) {
    setPending(true);
    setFailure("");
    try {
      await fn();
      await refresh();
    } catch(e) { setFailure(errorText(e)); }
    finally { setPending(false); }
  }
  const plans = [...(list?.plans ?? [])].sort((a,b) => (a.next_run_at_utc ? Date.parse(a.next_run_at_utc) : Infinity) - (b.next_run_at_utc ? Date.parse(b.next_run_at_utc) : Infinity) );
  const current = plans.find(p => p.id === selected);
  const blocked = pending || !!offline || !!list?.error;
  const visible = plans.filter(p => (filter === "all" || p.status === filter || (filter === "warn" && issue(p.last_run))) &&
    (p.name + " " + p.prompt).toLowerCase().includes(query.trim().toLowerCase()));
  const records = runs.filter(r => history === "all" || history === r.status || (history === "warn" && issue(r)));
  function add(i?: number) {
    const [name,prompt,time] = i === undefined ? ["","","09:00"] : examples[i];
    const schedule: Rule = i === 1 || i === 2 ? {type:"weekly", time, timezone:localZone, weekdays:i === 1 ? [1,2,3,4,5] : [5]}
      : {type:"daily", time, timezone:localZone};
    setEditor({data:{ name, prompt, schedule, workspace:workspace || list?.workspace || "", approval_mode:"never" }});
  }
  const alert = failure || list?.error || (pending ? "" : offline);
  return <section className="sc-page">
    {current && <aside>
      <button onClick={() => open()}>‹　全部任务</button>
      <nav>{plans.map(p => <button key={p.id} aria-current={p.id === selected} onClick={() => open(p.id)}>{p.name}</button>)}</nav>
    </aside>}
    <div className="sc-scroll" key={current?.id ?? "list"}><div className={current ? "sc-detail" : "sc-board"}>
      {alert && <p role="alert">{alert} <button onClick={() => { setFailure(""); void refresh(); }}>刷新</button></p>}
      {!list && !offline && <p>正在读取定时任务…</p>}
      {list && !current && <>
        <header>
          <h1>定时任务</h1>
          {plans.length > 0 && <>
            <label className="sc-filter" title="按状态筛选"><Icon name="filter" />{filter !== "all" && filters[filter]}
              <select aria-label="按状态筛选" value={filter} onChange={e => setFilter(e.target.value as keyof typeof filters)}>
                {Object.entries(filters).map(([v,l]) => <option key={v} value={v}>{l}</option>)}
              </select>
            </label>
            <label className="sc-search"><Icon name="search" /><input type="search" placeholder="搜索" aria-label="搜索任务" value={query} onChange={e => setQuery(e.target.value)} /></label>
          </>}
          <button className="sc-primary" disabled={blocked} onClick={() => add()}>＋ 添加</button>
        </header>
        {plans.length ? <>
          <div className="sc-row sc-head"><span>任务</span><span>下次运行</span><span>重复规则</span></div>
          {visible.map(p => <button className="sc-row" key={p.id} onClick={() => open(p.id)}>
            <span><b>{p.name}</b>{p.running ? <small>运行中</small> : issue(p.last_run) && <small>需处理</small>}</span>
            <span>{next(p)}</span><span>{repeat(p.schedule)}</span>
          </button>)}
          {!visible.length && <p className="sc-muted">没有匹配的任务</p>}
        </> : !list.error && <section className="sc-empty">
          <h2>从常用任务开始</h2>
          <p>选择示例，调整指令和执行时间后再创建。</p>
          {examples.map(([name,,time],i) => <button key={name} onClick={() => add(i)}>{name}<span>{["每天","工作日","每周五"][i]} {time}</span></button>)}
        </section>}
      </>}
      {current && <>
        <header>
          <div className="sc-grow"><h1>{current.name}</h1>
            <small>{current.next_run_at_utc && "下次运行　"}{next(current)}</small></div>
          <button className="sc-primary" disabled={blocked || current.running} onClick={() => void perform(() => schedules.run(current.id))}>{current.running ? "运行中" : "立即执行"}</button>
          <button disabled={blocked} onClick={() => setEditor({id:current.id, data:current})}>编辑</button>
          <ScheduleActions plan={current} disabled={blocked} onDelete={() => void perform(async () => {
            await schedules.remove(current.id);
            open();
          })} />
        </header>
        <dl>
          <dt>执行计划</dt><dd>{repeat(current.schedule)} {current.schedule.type === "once" && stamp(current.schedule.at)}
            {current.status !== "completed" && <button role="switch" aria-label="启用定时任务" aria-checked={current.status === "active"} disabled={blocked}
              onClick={() => void perform(() => schedules.update(current.id, {active: current.status !== "active"}))} />}</dd>
          <dt>工作目录</dt><dd>{current.workspace}</dd>
          <dt>执行权限</dt><dd>{current.approval_mode === "full_access" ? "完全访问" : "标准权限"}</dd>
        </dl>
        <h3>任务指令</h3><p className="sc-prompt">{current.prompt}</p>
        {current.last_run?.status === "needs_attention" && <p role="alert">上次运行需要处理。请查看会话，调整指令或确认权限后重跑。</p>}
        <header><h2>运行记录</h2><select aria-label="筛选运行记录" value={history} onChange={e => setHistory(e.target.value)}>
          <option value="all">全部状态</option><option value="succeeded">已完成</option><option value="warn">需处理</option><option value="running">运行中</option>
        </select></header>
        {!records.length && <p className="sc-muted">{runs.length ? "没有匹配的记录" : "暂无运行记录"}</p>}
        {records.map(r => <button key={r.run_id} className="sc-run" disabled={!r.session_id} onClick={() => r.session_id && onSession(r.session_id)}>
          <span>{labels[r.status]}</span>
          <span className="sc-grow"><b>{r.error_summary || r.summary || stamp(r.started_at)}</b>{(r.error_summary || r.summary) && <small>{stamp(r.started_at)}</small>}</span>
          <small>{r.trigger === "manual" ? "手动" : "定时"}</small><small>{duration(r)}</small>
        </button>)}
      </>}
    </div></div>
    {editor && <ScheduleEditor initial={editor.data} editing={!!editor.id} onClose={() => setEditor(undefined)}
      onSave={async data => {
        const saved = editor.id ? await schedules.update(editor.id,data) : await schedules.add(data);
        setEditor(undefined);
        open(saved.id);
        await refresh();
      }} />}
  </section>;
}
