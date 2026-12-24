import { useEffect, useRef, useState } from "react";
import type { SettingsToolOption } from "../types/api";
import { Icon } from "./Icon";
import { ToolSwitch } from "./ManagementDialog";

const builtinCopy: Record<string, [string, string]> = {
  read_file: ["读取文件", "查看文件内容，支持按行读取"],
  write_file: ["写入文件", "创建文件或覆盖已有内容"],
  edit_file: ["编辑文件", "查找并替换指定文本"],
  list_dir: ["列出目录", "查看目录中的文件和文件夹"],
  find_files: ["查找文件", "按文件名或路径匹配文件"],
  grep: ["搜索内容", "在多个文件中搜索文本"],
  apply_patch: ["应用补丁", "批量修改项目文件"],
  exec: ["终端执行", "在工作空间中运行命令"],
  write_stdin: ["终端输入", "向运行中的进程发送输入"],
  list_exec_sessions: ["终端会话", "查看正在运行的终端会话"],
  ask_user: ["询问用户", "在任务过程中向用户提问"],
  present: ["交付文件", "在对话中展示生成的文件"],
  sub_agent: ["子智能体", "将任务分配给其他智能体"],
  send_message: ["发送消息", "在智能体之间传递消息"],
  schedule_list: ["定时任务列表", "按状态查看定时任务"],
  schedule_create: ["创建定时任务", "安排在指定时间执行任务"],
  schedule_view: ["查看定时任务", "查看计划和最近一次运行结果"],
  schedule_edit: ["管理定时任务", "修改、暂停、恢复或删除定时任务"],
};

export function toolCopy(tool: SettingsToolOption) {
  const local = tool.source === "local" ? builtinCopy[tool.name] : undefined;
  return {
    title: local?.[0] ?? tool.original_name ?? tool.name,
    summary: local?.[1] ?? (tool.description || "暂无描述"),
  };
}

export function filterTools(tools: SettingsToolOption[], query: string) {
  const search = query.trim().toLowerCase();
  if (!search) return tools;
  const exact = tools.filter(tool =>
    [tool.name, toolCopy(tool).title].some(name => name.toLowerCase() === search));
  if (exact.length) return exact;
  return tools.filter(tool => {
    const { title, summary } = toolCopy(tool);
    return [title, summary, tool.name, tool.description].some(value => value.toLowerCase().includes(search));
  });
}

export function ToolSearch({ placeholder, value, onChange }: {
  placeholder: string; value: string; onChange: (value: string) => void;
}) {
  return <label className="skills-search">
    <Icon name="search" width={16} height={16} />
    <input type="search" aria-label={placeholder} placeholder={placeholder}
      value={value} onChange={event => onChange(event.target.value)} />
  </label>;
}

export function ServiceStatus({ enabled, connected, count }: {
  enabled: boolean; connected: boolean; count?: number;
}) {
  const status = !enabled ? "已停用" : connected ? "已连接" : "连接失败";
  return <span className="service-status" data-state={!enabled ? "off" : connected ? "on" : "error"}>
    {status}{enabled && connected && count !== undefined && ` · ${count} 个工具`}
  </span>;
}

export function McpToolRow({ tool, checked, disabled, onChange }: {
  tool: SettingsToolOption; checked: boolean; disabled: boolean; onChange: (enabled: boolean) => void;
}) {
  const { title, summary } = toolCopy(tool);
  const [expanded, setExpanded] = useState(false);
  const [overflow, setOverflow] = useState(false);
  const description = useRef<HTMLParagraphElement>(null);

  useEffect(() => {
    const node = description.current!;
    const observer = new ResizeObserver(() => {
      const lineHeight = parseFloat(getComputedStyle(node).lineHeight);
      setOverflow(node.scrollHeight > 2 * lineHeight + 1);
    });
    observer.observe(node);
    return () => observer.disconnect();
  }, [summary]);

  return <div className="mcp-tool-row">
    <div>
      <strong title={tool.name}>{title}</strong>
      <p ref={description} className={expanded ? "" : "clamped"}>{summary}</p>
      {overflow && <button type="button" aria-expanded={expanded}
        onClick={() => setExpanded(!expanded)}>
        {expanded ? "收起" : "展开"}<Icon name="chevron" width={14} height={14} />
      </button>}
    </div>
    <ToolSwitch label={`启用工具 ${title}`} checked={checked} disabled={disabled} onChange={onChange} />
  </div>;
}
