import assert from "node:assert/strict";
import { test } from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { server } from "../helpers/vite.mjs";

const { applyAgentEventFrames, historyMessages } = await server.ssrLoadModule("/src/lib/chat-events.ts");
const { collectDeliveries, fullPath } = await server.ssrLoadModule("/src/lib/deliveries.ts");
const { DeliveryLayout } = await server.ssrLoadModule("/src/components/deliveries/DeliveryCards.tsx");
const { MessageView } = await server.ssrLoadModule("/src/components/chat/AssistantMessage.tsx");
const files = [{ path: "output/日报.xlsx", size: 2048, description: "销售数据" },
  { path: "汇报.pptx", size: 1000000 }];
const call = { id: "call-a", function: { name: "present", arguments: "{}" } };
const stored = [
  { role: "assistant", tool_calls: [call] },
  { role: "tool", name: "present", tool_call_id: call.id, content: JSON.stringify({ files }) },
  { role: "assistant", content: "整理完毕" },
];

test("live and restored deliveries keep their original tool ID and index", () => {
  const meta = { type: "event", iteration: 0, session_id: "s", run_id: "r" };
  const live = applyAgentEventFrames([{ role: "assistant", id: "a", iterations: [] }], "a", [
    { ...meta, kind: "tool.call.started", payload: { tool_call: { name: "present", call_id: call.id } } },
    { ...meta, kind: "tool.call.finished", payload: { ok: true,
      tool_result: { name: "present", tool_call_id: call.id, detail: { kind: "present", files } } } },
  ]);
  const expected = collectDeliveries(historyMessages(stored)[0].iterations);
  assert.deepEqual(collectDeliveries(live[0].iterations), expected);
  assert.deepEqual(expected.map(f => [f.callId, f.index]), [["call-a", 0], ["call-a", 1]]);
  assert.equal(fullPath("C:\\work", files[0].path), "C:\\work\\output\\日报.xlsx");
  assert.equal(fullPath("/work/", files[1].path), "/work/汇报.pptx");
});

test("cards follow the final answer and never appear during execution or on failure", () => {
  function render(history, active = false) {
    return renderToStaticMarkup(createElement(DeliveryLayout, { sessionId: "s", workspace: "/tmp" },
      createElement(MessageView, { message: historyMessages(history)[0], active })));
  }
  const html = render(stored);
  assert.ok(html.indexOf("日报.xlsx") > html.indexOf("整理完毕"));
  assert.match(html, /Excel · 2 KB/);
  assert.doesNotMatch(render(stored, true), /delivery-list/);
  assert.doesNotMatch(render([stored[0], { ...stored[1], content: { error: "invalid", files } }, stored[2]]), /delivery-list/);
  assert.doesNotMatch(render([{ role: "assistant", content: "output/日报.xlsx" }]), /delivery-list/);
});

test("repeated paths use the latest successful call within the answer", () => {
  const tool = { id: "first", name: "present", status: "completed", detail: { kind: "present", files } };
  const second = { ...tool, id: "last", detail: { ...tool.detail, files: [files[1]] } };
  const result = collectDeliveries([{ tools: [tool] }, { tools: [second, { ...tool, status: "error" }] }]);
  assert.deepEqual(result.map(f => [f.callId, f.index]), [["first", 0], ["last", 0]]);
});
