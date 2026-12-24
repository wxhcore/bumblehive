import assert from "node:assert/strict";
import { test } from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { server } from "../helpers/vite.mjs";

test("scheduled turns prevent queueing but keep the stop action available", async () => {
  const { Composer } = await server.ssrLoadModule("/src/components/Composer.tsx");
  const html = renderToStaticMarkup(createElement(Composer, {
    scheduled: true, isStreaming: true, disabled: false, isStopping: false,
    modeLocked: true, superMode: false, approvalMode: "request", model: "model",
    models: [], value: "保留草稿", modelSwitchDisabled: true,
  }));
  assert.match(html, /<textarea[^>]*disabled[^>]*定时任务正在运行/);
  assert.doesNotMatch(html, /排队发送/);
  assert.match(html, /<button[^>]*aria-label="停止运行"/);
  assert.doesNotMatch(html, /<button[^>]*disabled[^>]*aria-label="停止运行"/);
});

test("approval replaces composer input and toolbar while keeping questions and queued messages", async () => {
  const { Composer } = await server.ssrLoadModule("/src/components/Composer.tsx");
  const props = {
    value: "保留的草稿", model: "model", models: [], disabled: false,
    isStreaming: true, isStopping: false, modelSwitchDisabled: true,
    approvalMode: "request", onSelectApprovalMode() {}, onChange() {},
    onSubmit() {}, onStop() {}, async onSelectModel() {},
    questionSlot: createElement("div", null, "待回答的问题"),
    pendingMessages: [{ message_id: "queued", content: "待发送的消息", submitting: false }],
  };
  const html = renderToStaticMarkup(createElement(Composer, {
    ...props, approvalSlot: createElement("section", null, "审批卡片"),
  }));
  assert.match(html, /composer-approving/);
  for (const label of ["审批卡片", "待回答的问题", "待发送的消息"]) assert.ok(html.includes(label));
  assert.doesNotMatch(html, /输入任务|composer-toolbar|保留的草稿/);
  const normal = renderToStaticMarkup(createElement(Composer, props));
  assert.match(normal, /输入任务/);
  assert.match(normal, /保留的草稿/);
  assert.match(normal, /composer-toolbar/);
});

test("composer omits the workspace strip and locks approval during a run", async () => {
  const { Composer } = await server.ssrLoadModule("/src/components/Composer.tsx");
  const props = {
    value: "", model: "model", models: [], disabled: false,
    isStreaming: false, isStopping: false, modelSwitchDisabled: false,
    approvalMode: "request", onSelectApprovalMode() {}, onChange() {},
    onSubmit() {}, onStop() {}, async onSelectModel() {},
  };
  const html = renderToStaticMarkup(createElement(Composer, props));
  assert.doesNotMatch(html, /composer-context|demo|新建工作空间|此计算机/);
  const running = renderToStaticMarkup(createElement(Composer, {
    ...props, approvalMode: "full_access", isStreaming: true,
  }));
  assert.match(running, /aria-label="审批模式：完全访问"[^>]*disabled=""/);
});

test("composer renders multiple pending rows with independent steer and delete controls", async () => {
  const { Composer } = await server.ssrLoadModule("/src/components/Composer.tsx");
  const html = renderToStaticMarkup(createElement(Composer, {
    value: "第三条", model: "model", models: [], disabled: false,
    isStreaming: true, isStopping: false, modelSwitchDisabled: true,
    approvalMode: "request", onSelectApprovalMode() {}, onChange() {},
    onSubmit() {}, onStop() {}, async onSelectModel() {},
    pendingMessages: [{ message_id: "B", content: "只修改后端" }, { message_id: "C", content: "保留原样式", submitting: true }],
    onPendingAction() {},
  }));
  assert.ok(html.indexOf("只修改后端") < html.indexOf("保留原样式"));
  assert.equal((html.match(/class="pending-message"/g) ?? []).length, 2);
  assert.match(html, /删除待发送消息：只修改后端/);
  assert.match(html, /引导/);
  assert.match(html, /排队发送/);
  assert.doesNotMatch(html, /<textarea[^>]*disabled/);
});

test("switching and stopping expose the actual pending action instead of an enabled replacement", async () => {
  const { Composer } = await server.ssrLoadModule("/src/components/Composer.tsx");
  const html = renderToStaticMarkup(createElement(Composer, {
    value: "草稿", model: "old-model", models: ["old-model", "new-model"], disabled: false,
    modelSwitching: true, isStreaming: true, isStopping: true, modelSwitchDisabled: true,
    approvalMode: "request", onSelectApprovalMode() {}, onChange() {}, onSubmit() {}, onStop() {}, async onSelectModel() {},
  }));
  assert.match(html, /aria-busy="true"/);
  assert.match(html, /切换中…/);
  assert.match(html, /disabled="" aria-label="正在停止"/);
  assert.doesNotMatch(html, /role="listbox"/);
});

test("Single and Multi belong to the root chat and lock while its workers run", async () => {
  const { Composer } = await server.ssrLoadModule("/src/components/Composer.tsx");
  const render = (props) => renderToStaticMarkup(createElement(Composer, {
    value: "", models: [], approvalMode: "request", superMode: false, ...props,
  }));
  assert.match(render({}), /type="radio"[^>]*checked=""[^>]*value="Single"/);
  const multi = render({ superMode: true, modeLocked: true });
  assert.match(multi, /<fieldset[^>]*disabled=""/);
  assert.match(multi, /type="radio"[^>]*checked=""[^>]*value="Multi"/);
  const worker = render({ isWorker: true });
  assert.match(worker, />Worker</);
  assert.doesNotMatch(worker, /class="agent-mode"/);
});

test("saving the chat mode only locks the radios and guards submission", async () => {
  const { Composer } = await server.ssrLoadModule("/src/components/Composer.tsx");
  const html = renderToStaticMarkup(createElement(Composer, {
    modeSaving: true, modeLocked: false, superMode: true, isWorker: false,
    value: "草稿", model: "model", models: [], approvalMode: "request",
    disabled: false, modelSwitchDisabled: false, isStreaming: false,
  }));
  assert.match(html, /aria-busy="true"[^>]*data-multi="true"/);
  assert.equal((html.match(/<input[^>]*type="radio"[^>]*disabled/g) ?? []).length, 2);
  assert.doesNotMatch(html, /<textarea[^>]*disabled|<button[^>]* (?:class="model-button"|aria-label="审批模式：请求批准")[^>]* disabled/);
  assert.match(html, /class="send-button" aria-disabled="true"/);
});
