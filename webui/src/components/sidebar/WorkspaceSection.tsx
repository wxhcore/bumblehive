import { useId, useLayoutEffect, useRef } from "react";
import { Icon } from "../Icon";
import { branchIsRunning } from "./session-tree";
import { SessionBranch } from "./SessionBranch";
import type { WorkspaceGroup } from "./types";

interface WorkspaceSectionProps {
  group: WorkspaceGroup;
  selected: boolean;
  expanded: boolean;
  searching: boolean;
  disabled: boolean;
  sessionSelectionDisabled: boolean;
  activeSessionId: string | null;
  expandedSessionIds: ReadonlySet<string>;
  runningSessionIds: ReadonlySet<string>;
  blockingSessionIds: ReadonlySet<string>;
  onToggleWorkspace: (workspaceKey: string) => void;
  onToggleSession: (sessionId: string) => void;
  onCopyPath: (workspace: string) => void;
  onNewChat: () => void;
  onRemove: (workspace: string) => void;
  onSelectSession: (sessionId: string) => void;
  onDeleteSession: (sessionId: string) => void;
}

export function WorkspaceSection({
  group,
  selected,
  expanded,
  searching,
  disabled,
  sessionSelectionDisabled,
  activeSessionId,
  expandedSessionIds,
  runningSessionIds,
  blockingSessionIds,
  onToggleWorkspace,
  onToggleSession,
  onNewChat,
  onCopyPath,
  onRemove,
  onSelectSession,
  onDeleteSession,
}: WorkspaceSectionProps) {
  const heading = useRef<HTMLButtonElement>(null);
  useLayoutEffect(() => {
    if (selected && !activeSessionId && !searching) {
      heading.current?.scrollIntoView({ block: "nearest" });
    }
  }, [selected, activeSessionId, searching]);

  const menuId = useId();
  const menu = useRef<HTMLDivElement>(null);
  const workspaceRunning = group.sessions.some((session) =>
    branchIsRunning(session, runningSessionIds),
  );

  return (
    <section
      className="workspace-group"
      aria-label={group.label}
    >
      <div className="workspace-heading-row">
        <button
          type="button"
          className="workspace-action workspace-toggle"
          aria-expanded={expanded}
          aria-label={`${expanded ? "折叠" : "展开"}项目 ${group.label}`}
          disabled={searching}
          onClick={() => onToggleWorkspace(group.key)}
        >
          <Icon name="chevron" width="15" height="15" />
        </button>
        <button
          ref={heading}
          className="workspace-heading"
          type="button"
          title={group.path || group.label}
          aria-current={selected ? "true" : undefined}
          disabled={disabled}
          onClick={onNewChat}
        >
          <Icon name="project" />
          <span className="workspace-heading-label">{group.label}</span>
        </button>
        <div className="workspace-actions">
          <button
            className="workspace-action"
            type="button"
            disabled={disabled}
            aria-label={`${group.label} 的更多操作`}
            title="更多操作"
            popoverTarget={menuId}
            onClick={(event) => {
              if (!menu.current) return;
              const rect = event.currentTarget.getBoundingClientRect();
              const above = rect.bottom + 96 > window.innerHeight;
              menu.current.style.right = `${window.innerWidth - rect.right}px`;
              menu.current.style.top = above ? "auto" : `${rect.bottom + 4}px`;
              menu.current.style.bottom = above ? `${window.innerHeight - rect.top + 4}px` : "auto";
            }}
          >
            <Icon name="more" strokeWidth="3" />
          </button>
          <div ref={menu} id={menuId} className="workspace-menu" popover="auto"
            onClick={() => menu.current?.hidePopover()}>
            <button type="button" onClick={() => onCopyPath(group.path)}>复制路径</button>
            <button
              className="workspace-remove"
              type="button"
              disabled={disabled || workspaceRunning}
              title={workspaceRunning ? "项目中有任务正在运行" : undefined}
              onClick={() => onRemove(group.path)}
            >
              从侧栏移除
            </button>
          </div>
          <button
            className="workspace-action workspace-add-session"
            type="button"
            disabled={disabled}
            aria-label={`在 ${group.label} 中新建对话`}
            title="新建对话"
            onClick={onNewChat}
          >
            <Icon name="newChat" />
          </button>
        </div>
      </div>

      {expanded ? (
        <div className="workspace-sessions">
          {group.sessions.map((session) => (
            <SessionBranch
              key={session.id}
              session={session}
              depth={0}
              activeSessionId={activeSessionId}
              expandedSessionIds={expandedSessionIds}
              runningSessionIds={runningSessionIds}
              blockingSessionIds={blockingSessionIds}
              searching={searching}
              sessionSelectionDisabled={sessionSelectionDisabled}
              onToggle={onToggleSession}
              onSelect={onSelectSession}
              onDelete={onDeleteSession}
            />
          ))}
          {group.sessions.length === 0 ? (
            <div className="empty-workspace">还没有会话</div>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
