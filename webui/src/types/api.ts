export type ApprovalMode = "request" | "full_access";

export interface HealthResponse {
  status: string;
  runtime: "ready" | "unavailable";
}

export interface ProviderSettings {
  type: string;
  model?: string | null;
  base_url?: string | null;
  api_key_configured: boolean;
}

export interface GenerationSettings {
  max_completion_tokens?: number | null;
  temperature?: number | null;
  reasoning_effort?: string | null;
  extra_body?: Record<string, unknown> | null;
}

export interface ContextSettings {
  instructions?: string | null;
  dynamic_context?: Record<string, unknown>;
  skill_names?: string[] | null;
  tool_names?: string[] | null;
}

export interface RuntimeSettings {
  workspace?: string | null;
  timezone?: string | null;
  context_window_tokens?: number | null;
  max_tool_result_chars?: number | null;
  max_iterations?: number | null;
}

export interface McpServerSettings {
  enabled?: boolean;
  name: string;
  url: string;
  headers: Record<string, string>;
}

export interface McpServerTestRequest {
  server: McpServerSettings;
  original_name?: string;
}

export interface McpServerTestResponse {
  name: string;
  registered_tools: string[];
}

export interface Settings {
  provider: ProviderSettings;
  generation: GenerationSettings;
  agent: ContextSettings;
  runtime: RuntimeSettings;
  mcp_servers: McpServerSettings[];
}

export interface SettingsUpdate {
  provider?: Partial<Omit<ProviderSettings, "api_key_configured">> & {
    api_key?: string | null;
  };
  generation?: GenerationSettings;
  agent?: ContextSettings;
  runtime?: RuntimeSettings;
  mcp_servers?: McpServerSettings[];
}

export interface SettingsSkillOption {
  name: string;
  description: string;
}

export interface SettingsToolOption {
  original_name?: string;
  name: string;
  description: string;
  source: "local" | "mcp";
  parallel_safe: boolean;
}

export interface McpServerStatus {
  name: string;
  connected: boolean;
  registered_tools: string[];
}

export interface SettingsOptions {
  skill_names?: string[] | null;
  skills: SettingsSkillOption[];
  skill_errors: Array<{ path: string; message: string }>;
  tools: SettingsToolOption[];
  mcp_statuses: McpServerStatus[];
}

export interface ModelListRequest {
  base_url: string;
  api_key?: string;
}

export interface ModelListResponse {
  models: string[];
}

export interface SessionSummary {
  super_mode: boolean;
  session_id: string;
  parent_session_id: string | null;
  workspace: string;
  message_count: number;
  title: string;
  last_message: string;
  created_at: number;
  updated_at: number;
}

export interface StoredMessage {
  role?: string;
  content?: unknown;
  [key: string]: unknown;
}

export interface SessionDetail {
  session_id: string;
  workspace: string;
  messages: StoredMessage[];
  created_at: number;
  updated_at: number;
}

export interface CreatedSession {
  session_id: string;
  workspace: string;
}

export interface AgentEventFrame {
  type: "event";
  kind: string;
  run_id: string;
  payload: Record<string, unknown>;
  iteration: number | null;
  session_id: string | null;
  timestamp: number;
}

export interface ReadyFrame {
  type: "ready";
  session_id: string;
  running?: boolean;
  active_message_id?: string | null;
  active_message?: PendingChatMessage | null;
  started_at?: number | null;
  pending?: PendingChatMessage[];
  approvals?: ApprovalRequestFrame[];
  questions?: QuestionSnapshot[];
  running_subagents?: RunningSubagent[];
}

export interface RunningSubagent {
  message_id: string;
  session_id: string;
  title: string;
  workspace: string;
  content: string;
  started_at: number;
}

export interface WorkerReport {
  title: string;
  body: string;
}

export interface PendingChatMessage {
  report?: WorkerReport;
  message_id: string;
  content: string;
  submitting?: boolean;
}

export interface QuestionSnapshot {
  task_id: string;
  question: string;
  options: string[];
}

export interface UserQuestion extends QuestionSnapshot {
  session_id: string;
  submitting?: boolean;
  error?: string;
}

export interface QuestionRequestFrame extends QuestionSnapshot {
  type: "question_request";
  session_id: string;
}

export interface QuestionClosedFrame {
  type: "question_closed";
  session_id: string;
  task_id: string;
}

export interface MessageStatusFrame {
  type: "message_status";
  session_id: string;
  message_id: string;
  content: string;
  status: "queued" | "started" | "steered" | "removed";
  position?: number;
}

export interface SessionCreatedFrame {
  type: "session_created";
  session_id: string;
  workspace: string;
  title: string;
  content: string;
}

export interface ResultFrame {
  type: "result";
  session_id: string;
  final_content: string | null;
  tools_used: string[];
  usage: Record<string, number>;
  stop_reason: string;
  duration_s?: number;
  error: { code: string; message: string; recoverable: boolean } | null;
}

export interface ErrorFrame {
  type: "error";
  session_id?: string;
  code: string;
  message: string;
  scope?: "input";
  message_id?: string;
  task_id?: string;
}

export interface CancelledFrame {
  type: "cancelled";
  session_id: string;
}

export interface ApprovalRequestFrame {
  worker_session_id?: string;
  worker_title?: string;
  type: "approval_request";
  approval_id: string;
  session_id: string;
  call_id: string;
  name: string;
  reason: "write_file" | "edit_file" | "apply_patch" | "exec" | "write_stdin" | "tool";
  workspace: string;
  arguments: Record<string, unknown>;
  paths?: string[];
  outside_paths?: string[];
  command?: string;
  working_dir?: string;
}

export interface ApprovalResolvedFrame {
  worker_session_id?: string;
  type: "approval_resolved";
  approval_id: string;
  session_id: string;
  call_id: string;
  approved: boolean;
}

export interface PendingApproval extends ApprovalRequestFrame {
  sourceSessionId: string;
  submitting: boolean;
}

export type ChatFrame =
  | QuestionRequestFrame
  | QuestionClosedFrame
  | MessageStatusFrame
  | ApprovalRequestFrame
  | ApprovalResolvedFrame
  | ReadyFrame
  | SessionCreatedFrame
  | AgentEventFrame
  | ResultFrame
  | ErrorFrame
  | CancelledFrame;

export type ToolActivityStatus =
  | "waiting_approval"
  | "rejected"
  | "preparing"
  | "running"
  | "completed"
  | "cancelled"
  | "error";

export interface ShellToolDetail {
  kind: "shell";
  sessionId?: string;
  command?: string;
  workingDirectory?: string;
  output: string;
  stdout: string;
  stderr: string;
  exitCode?: number | null;
  running?: boolean;
  done?: boolean;
  timedOut?: boolean;
  terminated?: boolean;
  elapsedSeconds?: number;
  truncatedCharacters: number;
}

export interface ShellSessionSummary {
  sessionId: string;
  command: string;
  workingDirectory?: string;
  running: boolean;
  exitCode?: number | null;
  elapsedSeconds?: number;
  idleSeconds?: number;
  remainingSeconds?: number | null;
}

export interface ShellSessionsToolDetail {
  kind: "shellSessions";
  sessions: ShellSessionSummary[];
}

export interface MutationFileChange {
  path: string;
  added: number;
  deleted: number;
  unifiedDiff?: string;
  truncated?: boolean;
}

export interface MutationToolDetail {
  kind: "mutation";
  path?: string;
  created?: boolean;
  dryRun?: boolean;
  bytesWritten?: number;
  replacements?: number;
  warning?: string;
  fileChanges?: MutationFileChange[];
}

export interface ReadToolDetail {
  kind: "read";
  path?: string;
  startLine?: number;
  endLine?: number;
  totalLines?: number;
  pages?: string;
  totalPages?: number;
  totalEntries?: number;
  totalMatches?: number;
  items?: string[];
  truncated?: boolean;
  deduplicated?: boolean;
}

export interface PresentedFile {
  path: string;
  size: number;
  description?: string;
}

export type ToolActivityDetail =
  | { kind: "present"; files: PresentedFile[] }
  | ShellToolDetail
  | ShellSessionsToolDetail
  | MutationToolDetail
  | ReadToolDetail;

export interface ToolActivity {
  id: string;
  name: string;
  arguments?: unknown;
  streamedArguments?: string;
  streamIndex?: number;
  status: ToolActivityStatus;
  taskId?: string;
  durationSeconds?: number;
  errorMessage?: string;
  detail?: ToolActivityDetail;
}

export interface AssistantIteration {
  id: string;
  iteration: number | null;
  kind?: "steering";
  reasoning?: string;
  content: string;
  tools?: ToolActivity[];
}

export interface UiMessage {
  workerReports?: Array<WorkerReport & { id: string }>;
  id: string;
  role: "user" | "assistant" | "tool";
  content: string;
  iterations?: AssistantIteration[];
  startedAt?: number;
  durationSeconds?: number;
  stopped?: boolean;
  error?: boolean;
  modelError?: { code: string; message: string };
}
