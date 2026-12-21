import { jsonInit, request } from "./http";

export type Rule =
  | { type: "once"; at: string }
  | { type: "interval"; minutes: number }
  | { type: "daily"; time: string; timezone: string }
  | { type: "weekly"; time: string; timezone: string; weekdays: number[] };

export type ScheduleInput = {
  name: string;
  prompt: string;
  workspace: string;
  approval_mode: "never" | "full_access";
  schedule: Rule;
};

export type Run = {
  run_id: string;
  trigger: "manual" | "scheduled";
  started_at: string;
  finished_at: string | null;
  status: string;
  summary: string;
  error_summary: string | null;
  session_id: string | null;
};

export type Plan = ScheduleInput & {
  id: string;
  status: "active" | "paused" | "completed";
  next_run_at_utc: string | null;
  last_run: Run | null;
  running: boolean;
};

export type ScheduleList = { workspace: string; plans: Plan[]; error: string | null };
const base = "/api/v1/schedules";
export const schedules = {
  list: () => request<ScheduleList>(base),
  preview: (rule: Rule) => request<{ times: string[] }>(base + "/preview", jsonInit("POST", rule)),
  runs: (id: string) => request<{ runs: Run[] }>(base + "/" + id + "/runs"),
  run: (id: string) => request<Run>(base + "/" + id + "/run", { method: "POST" }),
  add: (data: ScheduleInput) => request<Plan>(base, jsonInit("POST", data)),
  update: (id: string, data: Partial<ScheduleInput> & { active?: boolean }) =>
    request<Plan>(base + "/" + id, jsonInit("PUT", data)),
  remove: (id: string) => request(base + "/" + id, { method: "DELETE" }),
};
