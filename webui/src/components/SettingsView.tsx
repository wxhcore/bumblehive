import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type FormEvent,
  type Ref,
} from "react";
import { createPortal } from "react-dom";
import { getModels } from "../api/http";
import { detectSystemTimeZone } from "../lib/default-settings";
import { confirmAction } from "../lib/platform";
import type {
  Settings,
  SettingsUpdate,
} from "../types/api";
import {
  NullableNumberInput,
  SettingRow,
  SettingsSection,
} from "./settings/controls";
import {
  draftSignature,
  draftToUpdate,
  settingsToDraft,
  type SettingsDraft,
} from "./settings/draft";

type SettingsPage =
  | "provider"
  | "context"
  | "runtime";

export interface SettingsViewHandle {
  requestClose: () => Promise<boolean>;
}

interface SettingsViewProps {
  ref?: Ref<SettingsViewHandle>;
  settings: Settings;
  mode: "setup" | "settings";
  focusWorkspace?: boolean;
  hasRunningSessions: boolean;
  onCancel: () => void;
  onSave: (update: SettingsUpdate) => Promise<Settings>;
}

const NAV_ITEMS: Array<{
  id: SettingsPage;
  label: string;
  icon: string;
  keywords: string;
}> = [
  {
    id: "provider",
    label: "模型与服务商",
    icon: "✦",
    keywords: "模型 服务商 provider api key base url generation temperature token 推理",
  },
  {
    id: "context",
    label: "上下文",
    icon: "◎",
    keywords: "上下文 指令 instructions dynamic context prompt",
  },
  {
    id: "runtime",
    label: "运行环境",
    icon: "⌘",
    keywords: "运行 环境 workspace timezone context window 权限 路径",
  },
];

const PAGE_COPY: Record<SettingsPage, { title: string; description: string }> = {
  provider: {
    title: "模型与服务商",
    description: "配置模型连接，以及发送给模型的默认生成参数。",
  },
  context: {
    title: "上下文",
    description: "控制系统指令和每轮动态上下文的构建方式。",
  },
  runtime: {
    title: "运行环境",
    description: "管理默认工作区、上下文预算和文件系统访问范围。",
  },
};

export function SettingsView({
  ref,
  settings,
  mode,
  focusWorkspace = false,
  hasRunningSessions,
  onCancel,
  onSave,
}: SettingsViewProps) {
  const setupMode = mode === "setup";
  const canCancel = !setupMode;
  const [page, setPage] = useState<SettingsPage>(
    !setupMode && focusWorkspace ? "runtime" : "provider",
  );
  const systemTimeZone = useMemo(detectSystemTimeZone, []);
  const [query, setQuery] = useState("");
  const [draft, setDraft] = useState<SettingsDraft>(() =>
    settingsToDraft(settings, systemTimeZone),
  );
  const [apiKey, setApiKey] = useState("");
  const [modelOptions, setModelOptions] = useState<string[]>([]);
  const [modelPickerOpen, setModelPickerOpen] = useState(false);
  const [modelSearch, setModelSearch] = useState("");
  const [modelError, setModelError] = useState<string | null>(null);
  const [modelLoading, setModelLoading] = useState(false);
  const [modelPopoverStyle, setModelPopoverStyle] = useState<CSSProperties>({});
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [savedMessage, setSavedMessage] = useState<string | null>(null);
  const baselineRef = useRef(
    draftSignature(settingsToDraft(settings, systemTimeZone), ""),
  );
  const modelRequestId = useRef(0);
  const modelTriggerRef = useRef<HTMLButtonElement>(null);
  const modelPopoverRef = useRef<HTMLDivElement>(null);
  const modelSearchRef = useRef<HTMLInputElement>(null);
  const selectedModelRef = useRef<HTMLButtonElement>(null);
  const settingsContentRef = useRef<HTMLFormElement>(null);

  useEffect(() => {
    const nextDraft = settingsToDraft(settings, systemTimeZone);
    setDraft(nextDraft);
    setApiKey("");
    baselineRef.current = draftSignature(nextDraft, "");
  }, [settings, systemTimeZone]);

  useEffect(() => {
    if (setupMode) {
      setPage("provider");
    } else if (focusWorkspace) {
      setPage("runtime");
    }
  }, [focusWorkspace, setupMode]);

  useEffect(() => {
    if (page !== "provider") setModelPickerOpen(false);
  }, [page]);

  useLayoutEffect(() => {
    if (settingsContentRef.current) settingsContentRef.current.scrollTop = 0;
  }, [page]);

  useEffect(() => {
    modelRequestId.current += 1;
    setModelOptions([]);
    setModelError(null);
  }, [apiKey, draft.provider.baseUrl]);

  useLayoutEffect(() => {
    if (!modelPickerOpen) return;

    function positionPicker() {
      const trigger = modelTriggerRef.current;
      if (!trigger) return;
      const rect = trigger.getBoundingClientRect();
      const gutter = 12;
      const width = Math.min(
        Math.max(Math.min(rect.width, 400), 360),
        window.innerWidth - gutter * 2,
      );
      const estimatedHeight = Math.min(
        modelPopoverRef.current?.offsetHeight || 330,
        window.innerHeight - gutter * 2,
      );
      const left = Math.min(
        Math.max(gutter, rect.right - width),
        window.innerWidth - width - gutter,
      );
      const below = rect.bottom + 7;
      const top =
        below + estimatedHeight <= window.innerHeight - gutter
          ? below
          : Math.max(gutter, rect.top - estimatedHeight - 7);
      setModelPopoverStyle({ left, top, width });
    }

    positionPicker();
    window.addEventListener("resize", positionPicker);
    window.addEventListener("scroll", positionPicker, true);
    return () => {
      window.removeEventListener("resize", positionPicker);
      window.removeEventListener("scroll", positionPicker, true);
    };
  }, [modelLoading, modelOptions.length, modelPickerOpen]);

  useLayoutEffect(() => {
    if (!modelPickerOpen || modelSearch.trim()) return;

    const scrollFrame = window.requestAnimationFrame(() => {
      selectedModelRef.current?.scrollIntoView({ block: "nearest" });
    });
    return () => window.cancelAnimationFrame(scrollFrame);
  }, [
    draft.provider.model,
    modelOptions.length,
    modelPickerOpen,
    modelSearch,
  ]);

  useEffect(() => {
    if (!modelPickerOpen) return;

    const focusFrame = window.requestAnimationFrame(() => {
      modelSearchRef.current?.focus({ preventScroll: true });
    });

    function closeOnOutsidePointer(event: PointerEvent) {
      const target = event.target;
      if (!(target instanceof Node)) return;
      if (
        modelPopoverRef.current?.contains(target) ||
        modelTriggerRef.current?.contains(target)
      ) {
        return;
      }
      setModelPickerOpen(false);
    }

    function closeOnEscape(event: KeyboardEvent) {
      if (event.key === "Escape") setModelPickerOpen(false);
    }

    document.addEventListener("pointerdown", closeOnOutsidePointer);
    document.addEventListener("keydown", closeOnEscape);
    return () => {
      window.cancelAnimationFrame(focusFrame);
      document.removeEventListener("pointerdown", closeOnOutsidePointer);
      document.removeEventListener("keydown", closeOnEscape);
    };
  }, [modelPickerOpen]);

  const signature = draftSignature(draft, apiKey);
  const dirty = signature !== baselineRef.current;
  const pageCopy = setupMode
    ? {
        title: "连接模型",
        description: "连接模型后即可开始对话。",
      }
    : PAGE_COPY[page];
  const filteredNavItems = useMemo(() => {
    const normalized = query.trim().toLowerCase();
    if (!normalized) return NAV_ITEMS;
    return NAV_ITEMS.filter((item) =>
      `${item.label} ${item.keywords}`.toLowerCase().includes(normalized),
    );
  }, [query]);
  const visibleModels = useMemo(() => {
    const normalized = modelSearch.trim().toLowerCase();
    if (!normalized) return modelOptions;
    return modelOptions.filter((item) =>
      item.toLowerCase().includes(normalized),
    );
  }, [modelOptions, modelSearch]);
  const manualModelCandidate = modelSearch.trim();
  const hasExactModel = modelOptions.some(
    (model) => model.toLowerCase() === manualModelCandidate.toLowerCase(),
  );
  const canFetchModels = Boolean(
    draft.provider.baseUrl.trim() &&
      (apiKey.trim() || settings.provider.api_key_configured),
  );

  const updateProvider = useCallback(
    (update: Partial<SettingsDraft["provider"]>) => {
      setDraft((current) => ({
        ...current,
        provider: { ...current.provider, ...update },
      }));
      setSavedMessage(null);
    },
    [],
  );

  const updateGeneration = useCallback(
    (update: Partial<SettingsDraft["generation"]>) => {
      setDraft((current) => ({
        ...current,
        generation: { ...current.generation, ...update },
      }));
      setSavedMessage(null);
    },
    [],
  );

  const updateContext = useCallback(
    (update: Partial<SettingsDraft["context"]>) => {
      setDraft((current) => ({
        ...current,
        context: { ...current.context, ...update },
      }));
      setSavedMessage(null);
    },
    [],
  );

  const updateRuntime = useCallback(
    (update: Partial<SettingsDraft["runtime"]>) => {
      setDraft((current) => ({
        ...current,
        runtime: { ...current.runtime, ...update },
      }));
      setSavedMessage(null);
    },
    [],
  );

  const loadModels = useCallback(async () => {
    const requestId = ++modelRequestId.current;
    setModelLoading(true);
    setModelError(null);
    try {
      const key = apiKey.trim();
      const response = await getModels({
        base_url: draft.provider.baseUrl.trim(),
        ...(key ? { api_key: key } : {}),
      });
      const nextModels = Array.from(
        new Set(response.models.map((item) => item.trim()).filter(Boolean)),
      );
      if (requestId !== modelRequestId.current) return;
      setModelOptions(nextModels);
    } catch (reason) {
      if (requestId !== modelRequestId.current) return;
      setModelOptions([]);
      setModelError(
        reason instanceof Error ? reason.message : "模型列表加载失败",
      );
    } finally {
      if (requestId === modelRequestId.current) setModelLoading(false);
    }
  }, [apiKey, draft.provider.baseUrl]);

  function openModelPicker() {
    const opening = !modelPickerOpen;
    setModelPickerOpen(opening);
    if (!opening) return;
    setModelSearch("");
    if (!modelOptions.length && !modelLoading && canFetchModels) {
      void loadModels();
    }
  }

  function chooseModel(model: string) {
    const value = model.trim();
    if (!value) return;
    updateProvider({ model: value });
    setModelSearch("");
    setModelPickerOpen(false);
  }

  function resetDraft() {
    const nextDraft = settingsToDraft(settings, systemTimeZone);
    setDraft(nextDraft);
    setApiKey("");
    setError(null);
    setSavedMessage(null);
  }

  async function requestClose() {
    if (dirty && !await confirmAction("放弃尚未保存的设置更改？")) return false;
    onCancel();
    return true;
  }
  useImperativeHandle(ref, () => ({ requestClose }));

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    setSavedMessage(null);
    if (hasRunningSessions) {
      setError("有任务正在运行，请等待任务完成后再保存设置");
      return;
    }
    if (setupMode) {
      if (!draft.provider.baseUrl.trim()) {
        setError("请输入 Base URL");
        return;
      }
      if (!apiKey.trim() && !settings.provider.api_key_configured) {
        setError("请输入 API Key");
        return;
      }
      if (!draft.provider.model.trim()) {
        setError("请选择或输入模型");
        return;
      }
    }
    setSaving(true);
    try {
      const update = draftToUpdate(draft, apiKey);
      const saved = await onSave(update);
      const nextDraft = settingsToDraft(saved, systemTimeZone);
      setDraft(nextDraft);
      setApiKey("");
      baselineRef.current = draftSignature(nextDraft, "");
      setSavedMessage("设置已保存");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "设置保存失败");
    } finally {
      setSaving(false);
    }
  }

  function renderProviderPage() {
    return (
      <>
        <SettingsSection
          title="连接"
          description="当前通过 OpenAI Chat Completions 兼容协议访问模型。"
        >
          <SettingRow
            title="服务商类型"
            description="当前版本仅支持 OpenAI 兼容接口"
          >
            <select
              value={draft.provider.type}
              onChange={(event) => updateProvider({ type: event.target.value })}
            >
              <option value="openai_chat_completions">
                OpenAI Chat Completions
              </option>
            </select>
          </SettingRow>

          <SettingRow
            title="Base URL"
            description="服务商的 API 根地址"
          >
            <input
              type="url"
              value={draft.provider.baseUrl}
              placeholder="https://api.openai.com/v1"
              onChange={(event) => updateProvider({ baseUrl: event.target.value })}
            />
          </SettingRow>

          <SettingRow
            title="API Key"
            description={
              settings.provider.api_key_configured
                ? "已经安全配置，输入新值并保存即可替换"
                : "尚未配置"
            }
          >
            <input
              type="password"
              value={apiKey}
              autoComplete="off"
              placeholder={
                settings.provider.api_key_configured
                  ? "留空表示不修改"
                  : "输入 API Key"
              }
              onChange={(event) => {
                setApiKey(event.target.value);
                setSavedMessage(null);
              }}
            />
          </SettingRow>

          <SettingRow
            title="模型"
            description="选择服务商返回的模型，或手动输入 ID"
          >
            <div className="settings-model-field">
              <button
                ref={modelTriggerRef}
                className="settings-model-selector"
                type="button"
                aria-haspopup="dialog"
                aria-expanded={modelPickerOpen}
                onClick={openModelPicker}
              >
                <span className="settings-model-selector-copy">
                  <strong>
                    {draft.provider.model.trim() || "选择模型"}
                  </strong>
                </span>
                {modelLoading ? (
                  <span
                    className="settings-model-spinner"
                    aria-label="正在获取模型"
                  />
                ) : (
                  <span className="settings-model-chevron" aria-hidden="true" />
                )}
              </button>
              {modelError ? (
                <div
                  className="settings-field-note error"
                  role="alert"
                >
                  {modelError}
                </div>
              ) : null}
            </div>
          </SettingRow>
        </SettingsSection>

        {!setupMode ? (
          <SettingsSection
            title="生成参数"
            description="留空会使用内置值或模型服务商的默认值。"
          >
          <SettingRow
            title="最大输出 Token"
            description="默认 16,384；限制单次模型回复长度"
          >
            <NullableNumberInput
              value={draft.generation.maxCompletionTokens}
              placeholder="默认 16,384"
              min={1}
              step={1}
              ariaLabel="最大输出 Token"
              onChange={(maxCompletionTokens) =>
                updateGeneration({ maxCompletionTokens })
              }
            />
          </SettingRow>

          <SettingRow
            title="Temperature"
            description="数值越高，生成结果通常越随机"
          >
            <NullableNumberInput
              value={draft.generation.temperature}
              placeholder="服务商默认"
              min={0}
              step={0.1}
              ariaLabel="Temperature"
              onChange={(temperature) => updateGeneration({ temperature })}
            />
          </SettingRow>

          <SettingRow
            title="思考模式"
            description="关闭时发送 thinking.type=disabled"
            inlineControl
          >
            <label className="settings-switch-control">
              <span className="tool-toggle">
                <input
                  type="checkbox"
                  role="switch"
                  aria-label="思考模式"
                  checked={draft.generation.thinkingEnabled}
                  onChange={(event) =>
                    event.target.checked
                      ? updateGeneration({ thinkingEnabled: true })
                      : updateGeneration({
                          thinkingEnabled: false,
                          reasoningEffort: "",
                        })
                  }
                />
                <span aria-hidden="true" />
              </span>
            </label>
          </SettingRow>

          {draft.generation.thinkingEnabled ? (
            <SettingRow
              title="推理强度"
              description="按服务商要求填写 reasoning_effort；留空则不发送"
            >
              <input
                value={draft.generation.reasoningEffort}
                placeholder="例如 high、max 或服务商自定义值"
                aria-label="推理强度"
                onChange={(event) =>
                  updateGeneration({ reasoningEffort: event.target.value })
                }
              />
            </SettingRow>
          ) : null}
          </SettingsSection>
        ) : null}
      </>
    );
  }

  function renderContextPage() {
    return (
      <>
        <SettingsSection
          title="系统指令"
          description="为空时使用内置的默认系统指令。"
        >
          <SettingRow
            title="自定义指令"
            description="会替换内置系统指令，并注入每次模型请求"
            wide
          >
            <textarea
              className="settings-code-textarea settings-instructions"
              value={draft.context.instructions}
              placeholder="留空使用默认指令"
              onChange={(event) =>
                updateContext({ instructions: event.target.value })
              }
            />
          </SettingRow>
        </SettingsSection>

        <SettingsSection
          title="动态上下文"
          description="这些键值会作为运行时上下文附加到每一条用户消息。"
        >
          <SettingRow
            title="上下文数据"
            description='必须是 JSON 对象，例如 {"project":"demo"}'
            wide
          >
            <textarea
              className="settings-code-textarea"
              value={draft.context.dynamicContextJson}
              spellCheck={false}
              onChange={(event) =>
                updateContext({ dynamicContextJson: event.target.value })
              }
            />
          </SettingRow>
        </SettingsSection>
      </>
    );
  }

  function renderRuntimePage() {
    return (
      <>
        <SettingsSection
          title="默认环境"
          description="每个会话可以拥有自己的工作区；这里设置的是未指定时的默认值。"
        >
          <SettingRow
            title="默认工作区"
            description="新建任务未选择项目时使用的目录"
            wide
          >
            <input
              value={draft.runtime.workspace}
              autoFocus={focusWorkspace}
              placeholder="~/.bumblehive/workspace"
              onChange={(event) =>
                updateRuntime({ workspace: event.target.value })
              }
            />
          </SettingRow>
          <SettingRow
            title="时区"
            description="未配置时自动读取系统 IANA 时区；保存后写入配置"
          >
            <input
              value={draft.runtime.timezone}
              placeholder="未能读取，可手动填写（例如 Asia/Shanghai）"
              onChange={(event) =>
                updateRuntime({ timezone: event.target.value })
              }
            />
          </SettingRow>
        </SettingsSection>

        <SettingsSection
          title="上下文预算"
          description="控制历史裁剪、工具结果长度和模型/工具循环上限。"
        >
          <SettingRow
            title="上下文窗口"
            description="默认 200,000 Token"
          >
            <NullableNumberInput
              value={draft.runtime.contextWindowTokens}
              placeholder="默认 200,000"
              min={1}
              step={1}
              ariaLabel="上下文窗口"
              onChange={(contextWindowTokens) =>
                updateRuntime({ contextWindowTokens })
              }
            />
          </SettingRow>
          <SettingRow
            title="工具结果字符上限"
            description="默认 20,000 字符"
          >
            <NullableNumberInput
              value={draft.runtime.maxToolResultChars}
              placeholder="默认 20,000"
              min={1}
              step={1}
              ariaLabel="工具结果字符上限"
              onChange={(maxToolResultChars) =>
                updateRuntime({ maxToolResultChars })
              }
            />
          </SettingRow>
          <SettingRow
            title="最大迭代次数"
            description="默认 300 次模型/工具循环"
          >
            <NullableNumberInput
              value={draft.runtime.maxIterations}
              placeholder="默认 300"
              min={1}
              step={1}
              ariaLabel="最大迭代次数"
              onChange={(maxIterations) => updateRuntime({ maxIterations })}
            />
          </SettingRow>
        </SettingsSection>

      </>
    );
  }

  function renderModelPicker() {
    if (!modelPickerOpen) return null;

    const emptyMessage = !draft.provider.baseUrl.trim()
      ? "请先填写 Base URL，或直接输入模型 ID"
      : !apiKey.trim() && !settings.provider.api_key_configured
          ? "请先填写 API Key，或直接输入模型 ID"
        : modelError
          ? "获取失败，可以重试或直接输入模型 ID"
          : "服务商没有返回模型，可直接输入模型 ID";

    return createPortal(
      <div
        ref={modelPopoverRef}
        className={`settings-model-popover${
          typeof modelPopoverStyle.left === "number" ? " positioned" : ""
        }`}
        style={modelPopoverStyle}
        role="dialog"
        aria-label="选择模型"
      >
        <label className="settings-model-search">
          <span aria-hidden="true" />
          <input
            ref={modelSearchRef}
            value={modelSearch}
            placeholder="搜索或输入模型 ID"
            aria-label="搜索或输入模型 ID"
            onChange={(event) => setModelSearch(event.target.value)}
          />
        </label>

        <div className="settings-model-results" role="listbox">
          {modelLoading ? (
            <div className="settings-model-loading">
              <span className="settings-model-spinner" aria-hidden="true" />
              正在从服务商获取模型…
            </div>
          ) : (
            <>
              {visibleModels.map((model) => {
                const selected = model === draft.provider.model;
                return (
                  <button
                    key={model}
                    ref={selected ? selectedModelRef : undefined}
                    type="button"
                    role="option"
                    aria-selected={selected}
                    title={model}
                    className={`settings-model-result${
                      selected ? " selected" : ""
                    }`}
                    onClick={() => chooseModel(model)}
                  >
                    <span className="settings-model-result-check">
                      {selected ? "✓" : ""}
                    </span>
                    <span>{model}</span>
                  </button>
                );
              })}

              {manualModelCandidate && !hasExactModel ? (
                <button
                  type="button"
                  role="option"
                  aria-selected="false"
                  className="settings-model-result manual"
                  onClick={() => chooseModel(manualModelCandidate)}
                >
                  <span className="settings-model-result-check">＋</span>
                  <span className="settings-model-manual-copy">
                    <strong>使用“{manualModelCandidate}”</strong>
                    <small>手动输入模型 ID</small>
                  </span>
                </button>
              ) : null}

              {!visibleModels.length && !manualModelCandidate ? (
                <div className="settings-model-empty">
                  <span className="settings-model-empty-icon" aria-hidden="true">
                    ◈
                  </span>
                  <strong>{emptyMessage}</strong>
                  {modelError ? (
                    <span>{modelError}</span>
                  ) : null}
                </div>
              ) : null}
            </>
          )}
        </div>

        <div className="settings-model-popover-footer">
          <span>
            {modelOptions.length
              ? modelSearch.trim()
                ? `${visibleModels.length} / ${modelOptions.length} 个模型`
                : `${modelOptions.length} 个模型`
              : "支持手动输入"}
          </span>
          <button
            type="button"
            disabled={modelLoading || !canFetchModels}
            onClick={() => void loadModels()}
          >
            <span aria-hidden="true">↻</span>
            {modelOptions.length ? "刷新" : "获取"}
          </button>
        </div>
      </div>,
      document.body,
    );
  }

  function renderPage() {
    switch (page) {
      case "provider":
        return renderProviderPage();
      case "context":
        return renderContextPage();
      case "runtime":
        return renderRuntimePage();
    }
  }

  return (
    <>
      {!setupMode ? (
        <>
          <aside className="settings-sidebar">
            <div className="settings-sidebar-top">
            <button
              className="settings-back-button"
              type="button"
              onClick={requestClose}
            >
              <span aria-hidden="true">‹</span>
              返回对话
            </button>
            <div className="settings-sidebar-title">所有设置</div>
            <label className="settings-search">
              <span aria-hidden="true" />
              <input
                value={query}
                placeholder="搜索设置…"
                aria-label="搜索设置"
                onChange={(event) => setQuery(event.target.value)}
              />
            </label>
          </div>

          <nav className="settings-nav" aria-label="设置分类">
            {filteredNavItems.map((item) => (
              <button
                type="button"
                key={item.id}
                className={page === item.id ? "active" : ""}
                aria-current={page === item.id ? "page" : undefined}
                onClick={() => {
                  setPage(item.id);
                  setQuery("");
                }}
              >
                <span className="settings-nav-icon" aria-hidden="true">
                  {item.icon}
                </span>
                <span>{item.label}</span>
              </button>
            ))}
            {!filteredNavItems.length ? (
              <div className="settings-nav-empty">没有匹配的设置</div>
            ) : null}
          </nav>
        </aside>
        <div className="settings-divider" aria-hidden="true" />
      </>
      ) : null}

      <form
        ref={settingsContentRef}
        className={`settings-content${setupMode ? " settings-setup-content" : ""}`}
        onSubmit={submit}
      >
        <header className="settings-content-header">
          <div>
            <h1>{pageCopy.title}</h1>
            <p>{pageCopy.description}</p>
          </div>
          {canCancel ? (
            <button
              className="close-settings"
              type="button"
              aria-label="关闭设置"
              onClick={requestClose}
            >
              ×
            </button>
          ) : null}
        </header>

        {hasRunningSessions ? (
          <div className="settings-busy-banner">
            <span className="settings-busy-dot" aria-hidden="true" />
            有任务正在运行。你可以查看和编辑设置，任务完成后才能保存。
          </div>
        ) : null}

        <div className="settings-page">
          {setupMode ? renderProviderPage() : renderPage()}
        </div>

        <footer className="settings-savebar">
          <div className="settings-save-status">
            {error ? (
              <span className="settings-error-text" role="alert">{error}</span>
            ) : savedMessage ? (
              <span className="settings-success-text">{savedMessage}</span>
            ) : dirty ? (
              <span>有尚未保存的更改</span>
            ) : (
              <span>所有更改已保存</span>
            )}
          </div>
          <div className="settings-save-actions">
            {!setupMode ? (
              <button
                type="button"
                className="secondary-button"
                disabled={!dirty || saving}
                onClick={resetDraft}
              >
                放弃更改
              </button>
            ) : null}
            <button
              type="submit"
              className="primary-button"
              disabled={!dirty || saving || hasRunningSessions}
            >
              {saving ? "保存中…" : setupMode ? "保存并开始" : "保存设置"}
            </button>
          </div>
        </footer>
      </form>
      {renderModelPicker()}
    </>
  );
}
