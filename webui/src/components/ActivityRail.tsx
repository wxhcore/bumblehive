import { Icon } from "./Icon";
import { Tooltip } from "./Tooltip";

interface ActivityRailProps {
  panel: "schedules" | "skills" | "tools" | null;
  onOpenPanel: (panel: "schedules" | "skills" | "tools") => void;
  settingsOpen: boolean;
  sidebarCollapsed: boolean;
  disabled: boolean;
  onChat: () => void;
  onSearch: () => void;
  onSettings: () => void;
  onNewChat: () => void;
}

export function ActivityRail({ panel, onOpenPanel, settingsOpen, sidebarCollapsed, disabled, onChat, onSearch, onSettings, onNewChat }: ActivityRailProps) {
  return <nav className="activity-rail" aria-label="应用导航">
    <Tooltip placement="right" label="返回聊天"><button className="rail-button" type="button" aria-label="返回聊天" aria-current={!settingsOpen && !panel ? "page" : undefined} onClick={onChat}><Icon name="home" /></button></Tooltip>
    <Tooltip placement="right" label="搜索项目或会话"><button className="rail-button" type="button" aria-label="搜索项目或会话" disabled={disabled} onClick={onSearch}><Icon name="search" /></button></Tooltip>
    <Tooltip placement="right" label="定时任务"><button className="rail-button" type="button" aria-label="定时任务" disabled={disabled} aria-current={panel === "schedules" ? "page" : undefined} onClick={() => onOpenPanel("schedules")}><Icon name="clock" /></button></Tooltip>
    <Tooltip placement="right" label="技能"><button className="rail-button" type="button" aria-label="技能" disabled={disabled} aria-current={panel === "skills" ? "page" : undefined} onClick={() => onOpenPanel("skills")}><Icon name="puzzle" /></button></Tooltip>
    <Tooltip placement="right" label="工具"><button className="rail-button" type="button" aria-label="工具" disabled={disabled} aria-current={panel === "tools" ? "page" : undefined} onClick={() => onOpenPanel("tools")}><Icon name="wrench" /></button></Tooltip>
    <span className={`rail-new-chat${sidebarCollapsed ? " is-visible" : ""}`}><Tooltip placement="right" label="新建对话"><button className="rail-button" type="button" aria-label="新建对话" disabled={disabled} onClick={onNewChat}><Icon name="newChat" /></button></Tooltip></span>
    <div className="rail-bottom"><Tooltip placement="right" label="设置"><button className="rail-button" type="button" aria-label="设置" aria-current={settingsOpen ? "page" : undefined} disabled={disabled} onClick={onSettings}><Icon name="settings" /></button></Tooltip></div>
  </nav>;
}
