import assert from "node:assert/strict";
import { test } from "node:test";
import { server } from "../helpers/vite.mjs";

test("schedule validation clears the past-time warning when the date is corrected", async () => {
  const { scheduleError } = await server.ssrLoadModule("/src/components/ScheduleEditor.tsx");
  const now = Date.parse("2026-12-21T08:00:00Z");
  const once = at => scheduleError({ type: "once", at }, now);
  assert.match(once(""), /有效/);
  assert.match(once("2026-12-21T16:00:00+08:00"), /晚于/);
  assert.equal(once("2026-12-21T16:01:00+08:00"), "");
});

test("preview and submit reject invalid intervals and empty weekday selections", async () => {
  const { scheduleError } = await server.ssrLoadModule("/src/components/ScheduleEditor.tsx");
  for (const minutes of [0, -1, 1.5, 525601]) {
    assert.match(scheduleError({ type: "interval", minutes }), /整数/);
  }
  assert.equal(scheduleError({ type: "interval", minutes: 1 }), "");
  const weekly = { type: "weekly", time: "09:00", timezone: "Asia/Shanghai", weekdays: [] };
  assert.match(scheduleError(weekly), /至少/);
  assert.equal(scheduleError({ ...weekly, weekdays: [1] }), "");
});
