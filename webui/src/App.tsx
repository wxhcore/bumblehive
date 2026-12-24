import { ToolsView } from "./components/ToolsView";
import { SkillsView } from "./components/SkillsView";
import { SchedulesView } from "./components/SchedulesView";
import { ServerSocket } from "./api/chat-socket";
import { readApprovalMode, writeApprovalMode } from "./lib/approval-mode";
import type { ApprovalMode } from "./types/api";
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  deleteSession,
  getSession,
  getSessions,
  setSuperMode,
  updateSettings,
} from "./api/http";
import { ActivityRail } from "./components/ActivityRail";
import { ChatView } from "./components/ChatView";
import { DeliveryLayout } from "./components/deliveries/DeliveryCards";
import { ApprovalCard } from "./components/ApprovalCard";
import { QuestionCard } from "./components/QuestionCard";
import { Composer } from "./components/Composer";
import { ConfirmDialog } from "./components/ConfirmDialog";
import { DesktopTitlebar } from "./components/DesktopTitlebar";
import { HomeView } from "./components/HomeView";
import { SettingsView, type SettingsViewHandle } from "./components/SettingsView";
import { Sidebar } from "./components/Sidebar";
import { useChatRuntime } from "./hooks/useChatRuntime";
import { useBlankSessions } from "./hooks/useBlankSessions";
import { useModels } from "./hooks/useModels";
import { useServerBootstrap } from "./hooks/useServerBootstrap";
import { historyMessages } from "./lib/chat-events";
import {
  MAX_SIDEBAR_WIDTH,
  MIN_SIDEBAR_WIDTH,
  useSidebarWidth,
} from "./hooks/useSidebarWidth";
import { useStableCallback } from "./hooks/useStableCallback";
import { useToast } from "./hooks/useToast";
import {
  isMacDesktop,
  isWindowsDesktop,
  pickWorkspaceDirectory,
} from "./lib/platform";
import {
  sessionBranchIds,
  type PendingSessionInfo,
} from "./lib/session-tree";
import {
  mergeDiscoveredWorkspaces,
  readSelectedWorkspace,
  readWorkspaceRegistry,
  removeKnownWorkspace,
  workspaceKey,
  workspaceLabel,
  workspaceSettingChanged,
  writeSelectedWorkspace,
  writeWorkspaceRegistry,
} from "./lib/workspaces";
import type {
  SessionSummary,
  Settings,
  SettingsUpdate,
} from "./types/api";

function isProviderConfigured(settings: Settings): boolean {
  return (
    settings.provider.api_key_configured &&
    Boolean(settings.provider.base_url?.trim()) &&
    Boolean(settings.provider.model?.trim())
  );
}

export default function App() {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [workspaceRegistry, setWorkspaceRegistry] = useState(
    readWorkspaceRegistry,
  );
  const [selectedWorkspace, setSelectedWorkspace] = useState<string | null>(
    readSelectedWorkspace,
  );
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [pendingSessionInfo, setPendingSessionInfo] = useState<
    ReadonlyMap<string, PendingSessionInfo>
  >(() => new Map());
  const [input, setInput] = useState("");
  const [savingMode, setSavingMode] = useState(false);
  const [approvalMode, setApprovalMode] = useState(readApprovalMode);

  const [panel, setPanel] = useState<"schedules" | "skills" | "tools" | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const [focusSettingsWorkspace, setFocusSettingsWorkspace] =
    useState(false);
  const [deleteSessionId, setDeleteSessionId] = useState<string | null>(null);
  const [removeWorkspacePath, setRemoveWorkspacePath] = useState<string | null>(
    null,
  );
  const { message: toast, notify } = useToast();
  const sidebar = useSidebarWidth();
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [searchOpen, setSearchOpen] = useState(false);
  const [loadingSessionId, setLoadingSessionId] = useState<string | null>(null);
  const searchTriggerRef = useRef<HTMLElement | null>(null);
  const settingsViewRef = useRef<SettingsViewHandle>(null);
  function focusComposer() {
    window.requestAnimationFrame(() => document.querySelector<HTMLTextAreaElement>(".composer-input")?.focus({ preventScroll: true }));
  }

  const sessionsLoadVersionRef = useRef(0);
  const sessionSelectionVersionRef = useRef(0);
  const loadSessions = useCallback(async () => {
    const version = ++sessionsLoadVersionRef.current;
    const loaded = await getSessions();
    if (version !== sessionsLoadVersionRef.current) return;
    setSessions(loaded);
    setWorkspaceRegistry((current) =>
      mergeDiscoveredWorkspaces(
        current,
        loaded.map((session) => ({
          path: session.workspace,
          createdAt: session.created_at,
        })),
      ),
    );
    const persistedIds = new Set(loaded.map((session) => session.session_id));
    setPendingSessionInfo((pending) => {
      const next = new Map(pending);
      persistedIds.forEach((sessionId) => next.delete(sessionId));
      return next;
    });
  }, []);

  const {
    activeSessionId,
    pendingApprovals,
    questions,
    answerQuestion,
    pendingMessages,
    actOnPending,
    isDisconnected,
    decideApproval,
    displaySession,
    forgetSessions,
    getSessionMessages,
    isSessionRunning: isChatRunning,
    messages,
    runningSessionIds: chatRunningIds,
    backgroundSessionIds,
    setCachedSessionMessages,
    startRun,
    stopActiveRun,
    stoppingSessionIds,
  } = useChatRuntime({
    getParentSessionId: (sessionId) => sessions.find((session) => session.session_id === sessionId)?.parent_session_id
      ?? pendingSessionInfo.get(sessionId)?.parentSessionId,
    onNotify: notify,
    onSessionCreated: (sessionId, session) => {
      setPendingSessionInfo((current) =>
        new Map(current).set(sessionId, session),
      );
    },
    onSessionSettled: () => {
      void loadSessions().catch(() => notify("会话列表刷新失败"));
    },
  });
  const [scheduledIds, setScheduledIds] = useState<ReadonlySet<string>>(() => new Set());
  const runningSessionIds = useMemo(() => scheduledIds.size
    ? new Set([...chatRunningIds, ...scheduledIds]) : chatRunningIds, [chatRunningIds, scheduledIds]);
  const isSessionRunning = (id: string) => isChatRunning(id) || scheduledIds.has(id);
  const {
    load: loadAvailableModels,
    select: selectModel,
    selectable: selectableModels,
    switching: modelSwitching,
  } = useModels({
    settings,
    setSettings,
    hasRunningSessions: runningSessionIds.size > 0,
    notify,
  });
  const { retry: retryBootstrap, status: bootstrapStatus, failure: bootstrapFailure } =
    useServerBootstrap({
      onReady: (loadedSettings, loadedSessions) => {
        const currentWorkspace = loadedSettings.runtime.workspace?.trim();
        const discoveredRegistry = mergeDiscoveredWorkspaces(
          readWorkspaceRegistry(),
          [
            ...loadedSessions.map((session) => ({
              path: session.workspace,
              createdAt: session.created_at,
            })),
            ...(currentWorkspace
              ? [
                  {
                    path: currentWorkspace,
                    createdAt: Date.now() / 1000,
                  },
                ]
              : []),
          ],
        );
        const storedSelection = readSelectedWorkspace();
        const nextSelection =
          discoveredRegistry.items.find(
            (workspace) =>
              workspaceKey(workspace.path) === workspaceKey(storedSelection),
          )?.path ??
          discoveredRegistry.items.find(
            (workspace) =>
              workspaceKey(workspace.path) === workspaceKey(currentWorkspace),
          )?.path ??
          discoveredRegistry.items[0]?.path ??
          null;
        setSettings(loadedSettings);
        setWorkspaceRegistry(discoveredRegistry);
        setSelectedWorkspace(nextSelection);
        void loadAvailableModels(loadedSettings);
        setSessions(loadedSessions);
        setShowSettings(!isProviderConfigured(loadedSettings));
      },
    });

  useEffect(() => {
    if (bootstrapStatus !== "ready" || !window.__TAURI_INTERNALS__) return;
    const activity = new ServerSocket<{ type: "ready"; running: string[] }>("/api/v1/schedules/activity", {
      onFrame: ({ running }) => {
        setScheduledIds(new Set(running));
        void loadSessions().catch(() => notify("会话列表刷新失败"));
      },
      // Keep the last snapshot until the socket reconnects and supplies a fresh one.
      onDisconnect: () => {},
    });
    void activity.connect().catch(() => undefined);
    return () => activity.close();
  }, [bootstrapStatus, loadSessions, notify]);

  useEffect(() => {
    writeWorkspaceRegistry(workspaceRegistry);
  }, [workspaceRegistry]);

  useEffect(() => {
    writeSelectedWorkspace(selectedWorkspace);
  }, [selectedWorkspace]);

  const newChatShortcut = useStableCallback(() => { if (bootstrapStatus === "ready" && !showSettings && !panel) void newChat(); });
  useEffect(() => {
    function handleShortcut(event: KeyboardEvent) {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "n") {
        event.preventDefault();
        newChatShortcut();
      }
    }
    document.addEventListener("keydown", handleShortcut);
    return () => document.removeEventListener("keydown", handleShortcut);
  }, [newChatShortcut]);

  function workspaceForSession(sessionId: string | null): string | null {
    if (!sessionId) return null;
    return (
      pendingSessionInfo.get(sessionId)?.workspace ??
      sessions.find((session) => session.session_id === sessionId)
        ?.workspace ??
      null
    );
  }

  const blankSessions = useBlankSessions({
    sessions,
    pendingSessions: pendingSessionInfo,
    workspaceForSession,
    getSessionMessages,
    isSessionRunning,
  });

  function rememberWorkspace(
    workspace: string | null | undefined,
    createdAt = Date.now() / 1000,
    restore = true,
  ) {
    const path = workspace?.trim();
    if (!path) return;
    setWorkspaceRegistry((current) =>
      mergeDiscoveredWorkspaces(
        current,
        [{ path, createdAt }],
        restore,
      ),
    );
  }

  function newChatWorkspace(): string | null {
    return (
      workspaceForSession(activeSessionId) ??
      selectedWorkspace?.trim() ??
      null
    );
  }

  async function newChat(requestedWorkspace?: string | null) {
    if (!settings || !isProviderConfigured(settings)) {
      setPanel(null);
      setShowSettings(true);
      notify("请先完成 Base URL、API Key 和模型设置");
      return;
    }
    const workspace = requestedWorkspace?.trim() || newChatWorkspace();
    if (!workspace) {
      setPanel(null);
      setShowSettings(true);
      notify("请先在设置中添加工作空间");
      return;
    }
    const selectionVersion = ++sessionSelectionVersionRef.current;
    setLoadingSessionId(null);
    try {
      const reusableSessionId = blankSessions.reusableSession(workspace);
      if (reusableSessionId) {
        rememberWorkspace(workspace);
        setSelectedWorkspace(workspace);
        if (reusableSessionId !== activeSessionId) {
          displaySession(reusableSessionId, []);
          setInput("");
        }
        setShowSettings(false);
        focusComposer();
        return;
      }

      const created = await blankSessions.create(workspace);
      setCachedSessionMessages(created.session_id, []);
      setPendingSessionInfo((current) =>
        new Map(current).set(created.session_id, {
          workspace: created.workspace,
        }),
      );
      rememberWorkspace(created.workspace, Date.now() / 1000);
      if (selectionVersion !== sessionSelectionVersionRef.current) return;
      setSelectedWorkspace(created.workspace);
      displaySession(created.session_id, []);
      setInput("");
      setShowSettings(false);
      focusComposer();
    } catch (error) {
      if (selectionVersion === sessionSelectionVersionRef.current) notify(error instanceof Error ? error.message : "新建会话失败");
    }
  }

  async function selectSession(sessionId: string) {
    const selectionVersion = ++sessionSelectionVersionRef.current;
    setLoadingSessionId(null);
    if (sessionId === activeSessionId) {
      setShowSettings(false);
      return;
    }
    // A scheduled session can be running before this window has opened its chat socket.
    if (isChatRunning(sessionId) || pendingSessionInfo.has(sessionId)) {
      const workspace = workspaceForSession(sessionId);
      if (workspace) {
        rememberWorkspace(workspace);
        setSelectedWorkspace(workspace);
      }
      displaySession(sessionId, getSessionMessages(sessionId) ?? []);
      setShowSettings(false);
      return;
    }
    setLoadingSessionId(sessionId);
    try {
      const detail = await getSession(sessionId);
      if (selectionVersion !== sessionSelectionVersionRef.current) return;
      rememberWorkspace(detail.workspace, detail.created_at);
      setSelectedWorkspace(detail.workspace);
      displaySession(sessionId, historyMessages(detail.messages));
      setShowSettings(false);
    } catch (error) {
      if (selectionVersion === sessionSelectionVersionRef.current) notify(error instanceof Error ? error.message : "会话加载失败");
    } finally {
      if (selectionVersion === sessionSelectionVersionRef.current) setLoadingSessionId(null);
    }
  }

  function requestDeleteSession(sessionId: string) {
    const branchIds = sessionBranchIds(
      sessionId,
      sessions,
      pendingSessionInfo,
    );
    if (
      [...branchIds].some((branchId) =>
        isSessionRunning(branchId) && !backgroundSessionIds.has(branchId),
      )
    ) {
      notify("请先停止这个会话及其 Bee 子会话中的任务");
      return;
    }
    setDeleteSessionId(sessionId);
  }

  async function confirmDeleteSession() {
    const sessionId = deleteSessionId;
    if (!sessionId) return;
    setDeleteSessionId(null);
    try {
      const deletedSessionIds = new Set(await deleteSession(sessionId));
      for (const deletedId of deletedSessionIds) {
        blankSessions.release(deletedId);
      }
      forgetSessions(deletedSessionIds);
      setSessions((current) =>
        current.filter(
          (session) => !deletedSessionIds.has(session.session_id),
        ),
      );
      setPendingSessionInfo((current) => {
        const next = new Map(current);
        deletedSessionIds.forEach((deletedId) => next.delete(deletedId));
        return next;
      });
      if (activeSessionId && deletedSessionIds.has(activeSessionId)) {
        displaySession(null, []);
      }
    } catch (error) {
      notify(error instanceof Error ? error.message : "会话删除失败");
    }
  }

  function requestRemoveWorkspace(workspace: string) {
    const key = workspaceKey(workspace);
    const sessionIds = [
      ...sessions
        .filter((session) => workspaceKey(session.workspace) === key)
        .map((session) => session.session_id),
      ...[...pendingSessionInfo]
        .filter(([, pending]) => workspaceKey(pending.workspace) === key)
        .map(([sessionId]) => sessionId),
    ];
    if (
      sessionIds.some((sessionId) =>
        isSessionRunning(sessionId),
      )
    ) {
      notify("请先停止这个工作空间中正在运行的任务");
      return;
    }
    setRemoveWorkspacePath(workspace);
  }

  async function addWorkspace() {
    try {
      const workspace = await pickWorkspaceDirectory();
      if (workspace === undefined) {
        setFocusSettingsWorkspace(true);
        setPanel(null);
        setShowSettings(true);
        notify("请在设置中填写工作区路径");
        return;
      }
      if (!workspace) return;

      rememberWorkspace(workspace, Date.now() / 1000, true);
      setSelectedWorkspace(workspace);
      displaySession(null, []);
      setInput("");
      setShowSettings(false);
    } catch (error) {
      notify(
        error instanceof Error ? error.message : "工作空间目录选择失败",
      );
    }
  }

  function confirmRemoveWorkspace() {
    const workspace = removeWorkspacePath;
    if (!workspace) return;
    setRemoveWorkspacePath(null);
    const key = workspaceKey(workspace);
    const remaining = workspaceRegistry.items.filter(
      (candidate) => workspaceKey(candidate.path) !== key,
    );
    setWorkspaceRegistry((current) =>
      removeKnownWorkspace(current, workspace),
    );
    if (workspaceKey(workspaceForSession(activeSessionId)) === key) {
      displaySession(null, []);
      setInput("");
    }
    if (workspaceKey(selectedWorkspace) === key) {
      setSelectedWorkspace(remaining[0]?.path ?? null);
    }
    notify(`${workspaceLabel(workspace)} 已从侧栏移除`);
  }

  const selectedSession = sessions.find((item) => item.session_id === activeSessionId);
  const isWorker = Boolean(selectedSession?.parent_session_id ||
    (activeSessionId && pendingSessionInfo.get(activeSessionId)?.parentSessionId));
  const branchRunning = Boolean(activeSessionId &&
    [...sessionBranchIds(activeSessionId, sessions, pendingSessionInfo)].some(isSessionRunning));

  async function selectAgentMode(multi: boolean) {
    if (savingMode || branchRunning || isWorker || multi === Boolean(selectedSession?.super_mode)) return;
    const version = sessionSelectionVersionRef.current;
    setSavingMode(true);
    try {
      let id = activeSessionId;
      if (!id) {
        const workspace = newChatWorkspace();
        if (!workspace) throw new Error("请先选择工作空间");
        const created = await blankSessions.create(workspace);
        id = created.session_id;
        if (version === sessionSelectionVersionRef.current) {
          setSelectedWorkspace(created.workspace);
          displaySession(id, []);
        }
      }
      await setSuperMode(id, multi);
      await loadSessions();
    } catch (error) {
      notify(error instanceof Error ? error.message : "模式切换失败");
    } finally {
      setSavingMode(false);
    }
  }

  async function sendMessage() {
    const task = input.trim();
    if (!task) return;
    if (!settings || !isProviderConfigured(settings)) {
      setPanel(null);
      setShowSettings(true);
      notify("请先完成 Base URL、API Key 和模型设置");
      return;
    }

    let sessionId = activeSessionId;
    let taskWorkspace =
      workspaceForSession(sessionId) ??
      selectedWorkspace ??
      settings.runtime.workspace ??
      null;
    try {
      if (!sessionId) {
        const workspace = newChatWorkspace();
        if (!workspace) {
          setPanel(null);
          setShowSettings(true);
          notify("请先在设置中添加工作空间");
          return;
        }
        const created = await blankSessions.create(
          workspace,
        );
        sessionId = created.session_id;
        taskWorkspace = created.workspace;
        rememberWorkspace(created.workspace, Date.now() / 1000);
        setSelectedWorkspace(created.workspace);
        displaySession(created.session_id, []);
        setPendingSessionInfo((current) =>
          new Map(current).set(created.session_id, {
            workspace: created.workspace,
          }),
        );
      }

      blankSessions.release(sessionId);
      setInput("");
      const sent = await startRun({
        sessionId,
        task,
        workspace: taskWorkspace,
        approvalMode,
        fallbackMessages: messages,
      });
      if (!sent) setInput((current) => current || task);
    } catch (error) {
      setInput((current) => current || task);
      notify(error instanceof Error ? error.message : "消息发送失败");
    }
  }

  async function saveSettings(update: SettingsUpdate): Promise<Settings> {
    const completingInitialSetup =
      !settings || !isProviderConfigured(settings);
    const previousWorkspace = settings?.runtime.workspace?.trim() ?? null;
    const saved = await updateSettings(update);
    const savedWorkspace = saved.runtime.workspace?.trim() ?? null;
    const workspaceChanged = workspaceSettingChanged(
      previousWorkspace,
      savedWorkspace,
    );
    setSettings(saved);
    if (workspaceChanged && savedWorkspace) {
      rememberWorkspace(savedWorkspace, Date.now() / 1000, true);
      setSelectedWorkspace(savedWorkspace);
    }
    if (workspaceChanged) {
      displaySession(null, []);
      setInput("");
    }
    void loadAvailableModels(saved);
    setFocusSettingsWorkspace(false);
    if (completingInitialSetup && isProviderConfigured(saved)) {
      setShowSettings(false);
    }
    notify("设置已保存");
    return saved;
  }

  const isViewingRunningSession = Boolean(
    activeSessionId && runningSessionIds.has(activeSessionId),
  );
  const isViewingStoppingSession = Boolean(
    activeSessionId && stoppingSessionIds.has(activeSessionId),
  );
  const hasRunningSessions = runningSessionIds.size > 0;
  const deleteSessionTitle = deleteSessionId
    ? sessions.find((session) => session.session_id === deleteSessionId)?.title
    : null;
  const deleteSessionChildCount = deleteSessionId
    ? sessionBranchIds(deleteSessionId, sessions, pendingSessionInfo).size - 1
    : 0;
  const activeFirstUserTitle =
    messages.find((message) => message.role === "user")?.content.trim() ?? "";
  const pendingSessions = useMemo(
    () =>
      [...pendingSessionInfo].map(([sessionId, pending]) => {
        const firstUserMessage = getSessionMessages(sessionId)
          ?.find((message) => message.role === "user");
        const messageTitle =
          typeof firstUserMessage?.content === "string"
            ? firstUserMessage.content.trim()
            : "";
        return {
          sessionId,
          workspace: pending.workspace,
          title: pending.title || messageTitle || "新对话",
          parentSessionId: pending.parentSessionId,
        };
      }),
    [activeFirstUserTitle, activeSessionId, pendingSessionInfo],
  );
  const activeSessionTitle = activeSessionId
    ? sessions.find((session) => session.session_id === activeSessionId)
        ?.title ??
      pendingSessions.find((session) => session.sessionId === activeSessionId)
        ?.title ??
      "新对话"
    : "新对话";
  const activeWorkspace =
    selectedWorkspace?.trim() ??
    workspaceForSession(activeSessionId) ??
    null;
  const handleSidebarNewChat = useStableCallback(() => void newChat());
  const handleSidebarAddWorkspace = useStableCallback(
    () => void addWorkspace(),
  );
  const handleSidebarNewChatInWorkspace = useStableCallback(
    (workspace: string) => void newChat(workspace),
  );
  const handleCopyWorkspacePath = useStableCallback(async (workspace: string) => {
    try {
      await navigator.clipboard.writeText(workspace);
      notify("已复制项目路径");
    } catch {
      notify("复制项目路径失败");
    }
  });
  const handleSidebarRemoveWorkspace = useStableCallback(
    requestRemoveWorkspace,
  );
  const handleSidebarSelectSession = useStableCallback(
    (sessionId: string) => {
      void selectSession(sessionId);
      if (window.matchMedia("(max-width: 900px)").matches) setSearchOpen(false);
    },
  );
  const handleSidebarDeleteSession = useStableCallback(requestDeleteSession);
  const handleSidebarOpenSettings = useStableCallback(() => {
    ++sessionSelectionVersionRef.current;
    setLoadingSessionId(null);
    setFocusSettingsWorkspace(false);
    setPanel(null);
    setShowSettings(true);
  });
  function selectApprovalMode(mode: ApprovalMode) {
    try {
      writeApprovalMode(mode);
      setApprovalMode(mode);
    } catch {
      notify("审批模式保存失败，请重试");
    }
  }

  const handleComposerSubmit = useStableCallback(() => { void sendMessage(); focusComposer(); });
  const handleComposerStop = useStableCallback(stopActiveRun);
  const handleComposerSelectModel = useStableCallback(selectModel);
  const settingsMode =
    bootstrapStatus === "ready" && settings !== null && showSettings;
  const initialSetupMode =
    settingsMode && settings !== null && !isProviderConfigured(settings);

  return (
    <div
      className={`app-shell${isMacDesktop ? " platform-macos" : ""}${isWindowsDesktop ? " platform-windows" : ""}${settingsMode ? " settings-mode" : ""}${initialSetupMode ? " initial-setup-mode" : ""}${sidebarCollapsed ? " sidebar-collapsed" : ""}${searchOpen ? " search-open" : ""}`}
      aria-label="对话工作台"
      style={sidebar.style}
    >
      <DesktopTitlebar
          nativeDrag={isMacDesktop}
          collapsed={sidebar.compact ? !searchOpen : sidebarCollapsed}
          hideSidebarToggle={settingsMode || panel !== null}
          onToggleSidebar={() => {
            if (sidebar.compact) { setSidebarCollapsed(false); setSearchOpen((open) => !open); }
            else setSidebarCollapsed((collapsed) => !collapsed);
          }}
          title={
            settingsMode
              ? initialSetupMode
                ? "连接模型"
                : "设置"
              : panel ? "" : activeSessionTitle
          }
        />
      <div className="workbench">
        {!initialSetupMode && <ActivityRail
          settingsOpen={settingsMode}
          sidebarCollapsed={sidebarCollapsed || sidebar.compact}
          disabled={bootstrapStatus !== "ready"}
          panel={panel}
          onOpenPanel={async (next) => {
            if (settingsMode && !await settingsViewRef.current?.requestClose()) return;
            ++sessionSelectionVersionRef.current;
            setLoadingSessionId(null);
            setSearchOpen(false);
            setPanel(next);
          }}
          onChat={() => { setPanel(null); if (settingsMode) void settingsViewRef.current?.requestClose(); }}
          onSearch={async () => {
            if (settingsMode && !await settingsViewRef.current?.requestClose()) return;
            setPanel(null);
            searchTriggerRef.current = document.activeElement as HTMLElement;
            setSidebarCollapsed(false);
            setSearchOpen(true);
          }}
          onSettings={handleSidebarOpenSettings}
          onNewChat={() => { setPanel(null); handleSidebarNewChat(); }}
        />}
        <div className="content-panel">
      {settingsMode && settings ? (
        <div className={`settings-layout${initialSetupMode ? " setup-layout" : ""}`}><SettingsView
          ref={settingsViewRef}
          settings={settings}
          mode={initialSetupMode ? "setup" : "settings"}
          focusWorkspace={focusSettingsWorkspace}
          hasRunningSessions={hasRunningSessions}
          onCancel={() => {
            setFocusSettingsWorkspace(false);
            setShowSettings(false);
          }}
          onSave={saveSettings}
        /></div>
      ) : null}
        {panel === "tools" && !settingsMode && settings && (
          <ToolsView settings={settings} onSettings={setSettings} disabled={hasRunningSessions} notify={notify} />
        )}
        {panel === "skills" && !settingsMode && <SkillsView disabled={hasRunningSessions} notify={notify} />}
        {panel === "schedules" && !settingsMode && <SchedulesView workspace={activeWorkspace} onSession={id => {
          setPanel(null);
          void loadSessions().catch(() => notify("会话列表刷新失败"));
          void selectSession(id);
        }} />}
        <div className="chat-workspace" hidden={settingsMode || panel !== null}>
          <button className="sidebar-scrim" type="button" aria-label="关闭项目搜索" onClick={() => setSearchOpen(false)} />
          <Sidebar
            workspaces={workspaceRegistry.items}
            sessions={sessions}
            activeSessionId={activeSessionId}
            currentWorkspace={activeWorkspace}
            pendingSessions={pendingSessions}
            runningSessionIds={runningSessionIds}
            backgroundSessionIds={backgroundSessionIds}
            disabled={bootstrapStatus !== "ready"}
            sessionSelectionDisabled={bootstrapStatus !== "ready"}
            onNewChat={handleSidebarNewChat}
            onAddWorkspace={handleSidebarAddWorkspace}
            onNewChatInWorkspace={handleSidebarNewChatInWorkspace}
            onCopyPath={handleCopyWorkspacePath}
            onRemoveWorkspace={handleSidebarRemoveWorkspace}
            onSelectSession={handleSidebarSelectSession}
            onDeleteSession={handleSidebarDeleteSession}
            visible={!panel && !settingsMode && !sidebarCollapsed}
            searchOpen={searchOpen}
            onSearchOpenChange={(open) => {
              if (open) searchTriggerRef.current = document.activeElement as HTMLElement;
              setSearchOpen(open);
              if (!open) window.requestAnimationFrame(() => searchTriggerRef.current?.focus());
            }}
          />

          <div
            className="sidebar-resizer"
            role="separator"
            aria-label="调整侧栏宽度"
            aria-orientation="vertical"
            aria-valuemin={MIN_SIDEBAR_WIDTH}
            aria-valuemax={MAX_SIDEBAR_WIDTH}
            aria-valuenow={Math.round(sidebar.width)}
            tabIndex={0}
            onDoubleClick={sidebar.reset}
            {...sidebar.resizerProps}
          />

          <DeliveryLayout
            sessionId={activeSessionId}
            workspace={workspaceForSession(activeSessionId) ?? activeWorkspace}
            notify={notify}
          >
          <section className={`main-panel${messages.length ? " chat-active" : ""}`}>
            {loadingSessionId && <div className="session-loading" role="status">正在加载会话…</div>}
            {bootstrapStatus === "loading" ? (
              <div className="connection-state">
                <span className="connection-spinner" aria-hidden="true" />
                <h1>正在启动…</h1>
                <p>桌面服务启动后会自动进入工作台</p>
              </div>
            ) : null}

            {bootstrapStatus === "error" ? (
              <div className="connection-state">
                <h1>无法连接桌面服务</h1>
                <p>{bootstrapFailure || "请确认本地服务已启动"}</p>
                <button
                  className="primary-button"
                  type="button"
                  onClick={retryBootstrap}
                >
                  重新连接
                </button>
              </div>
            ) : null}

            {bootstrapStatus === "ready" && settings ? (
              <>
                {messages.length ? (
                  <ChatView
                    key={activeSessionId ?? "active-chat"}
                    messages={messages}
                    isStreaming={isViewingRunningSession}
                  />
                ) : (
                  <HomeView />
                )}
                <Composer
                  superMode={Boolean(selectedSession?.super_mode)}
                  isWorker={isWorker}
                  modeLocked={branchRunning}
                  scheduled={Boolean(activeSessionId && scheduledIds.has(activeSessionId))}
                  onSelectMode={selectAgentMode}
                  questionSlot={questions.length > 0 ? (
                    <div className="question-cards" aria-label="用户提问">
                      {questions.map((question) => (
                        <QuestionCard
                          key={`${question.session_id}:${question.task_id}`}
                          question={question}
                          disconnected={isDisconnected}
                          onAnswer={answerQuestion}
                          onSkip={() => answerQuestion(question)}
                        />
                      ))}
                    </div>
                  ) : null}
                  pendingMessages={pendingMessages}
                  disconnected={isDisconnected}
                  onPendingAction={actOnPending}
                  approvalSlot={pendingApprovals[0] ? (
                    <ApprovalCard
                      key={pendingApprovals[0].approval_id}
                      approval={pendingApprovals[0]}
                      count={pendingApprovals.length}
                      isStopping={isViewingStoppingSession}
                      disconnected={isDisconnected}
                      onDecide={decideApproval}
                    />
                  ) : null}
                  approvalMode={approvalMode}
                  onSelectApprovalMode={selectApprovalMode}
                  value={input}
                  model={settings.provider.model ?? ""}
                  models={selectableModels}
                  modelSwitching={modelSwitching}
                  disabled={savingMode || bootstrapStatus !== "ready" || Boolean(activeSessionId && backgroundSessionIds.has(activeSessionId))}
                  isStreaming={isViewingRunningSession}
                  isStopping={isViewingStoppingSession}
                  modelSwitchDisabled={hasRunningSessions || modelSwitching}
                  onChange={setInput}
                  onSubmit={handleComposerSubmit}
                  onStop={handleComposerStop}
                  onSelectModel={handleComposerSelectModel}
                />
              </>
            ) : null}
          </section>
          </DeliveryLayout>
        </div>
        </div>
      </div>

      {deleteSessionId ? (
        <ConfirmDialog
          title="删除会话？"
          titleId="deleteSessionTitle"
          confirmLabel="删除"
          onCancel={() => setDeleteSessionId(null)}
          onConfirm={() => void confirmDeleteSession()}
        >
          {deleteSessionChildCount > 0
            ? `${
                deleteSessionTitle ? `“${deleteSessionTitle}”` : "该会话"
              }及其 ${deleteSessionChildCount} 个 Bee 子会话将被永久删除。`
            : deleteSessionTitle
              ? `“${deleteSessionTitle}”将被永久删除。`
              : "该会话将被永久删除。"}
        </ConfirmDialog>
      ) : null}

      {removeWorkspacePath ? (
        <ConfirmDialog
          title="从侧栏移除项目？"
          titleId="removeWorkspaceTitle"
          confirmLabel="移除"
          onCancel={() => setRemoveWorkspacePath(null)}
          onConfirm={confirmRemoveWorkspace}
        >
          移除“{workspaceLabel(removeWorkspacePath)}”后，本地文件夹和历史会话都会保留。重新添加该文件夹即可恢复。
        </ConfirmDialog>
      ) : null}

      <div
        className={`toast${toast ? " show" : ""}`}
        role="status"
        aria-live="polite"
      >
        {toast}
      </div>
    </div>
  );
}
