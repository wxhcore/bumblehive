import assert from "node:assert/strict";
import { test } from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { server } from "../helpers/vite.mjs";

const render = (component, props) => renderToStaticMarkup(createElement(component, props));

test("skills have a dedicated active rail button after schedules", async () => {
  const { ActivityRail } = await server.ssrLoadModule("/src/components/ActivityRail.tsx");
  const html = render(ActivityRail, { panel: "skills" });
  assert.match(html, /aria-label="定时任务".*aria-label="技能" aria-current="page"/);
  assert.equal(html.match(/aria-current="page"/g).length, 1);
});

test("installed skill cards search descriptions and expose independent switches", async () => {
  const { SkillCards } = await server.ssrLoadModule("/src/components/SkillsView.tsx");
  const skills = [
    { name: "review", description: "检查 Git 差异" },
    { name: "weekly", description: "生成周报" },
  ];
  const html = render(SkillCards, { skills, selected: ["weekly"], query: "" });
  assert.equal(html.match(/role="switch"/g).length, 2);
  assert.equal(html.match(/checked=""/g).length, 1);
  assert.doesNotMatch(html, /<img|<svg|次使用|推荐技能/);
  const filtered = render(SkillCards, { skills, selected: null, query: " git " });
  assert.match(filtered, /检查 Git 差异/);
  assert.doesNotMatch(filtered, /weekly/);
  assert.match(filtered, /checked=""/);
});

test("create and edit share Markdown controls, only existing names are locked", async () => {
  const { SkillEditor } = await server.ssrLoadModule("/src/components/SkillEditor.tsx");
  const initial = { name: "", description: "", instructions: "" };
  const create = render(SkillEditor, { initial, initialEnabled: true });
  assert.match(create, /新建技能/);
  assert.match(create, /创建后启用/);
  assert.doesNotMatch(create, /readOnly|删除技能/);
  const edit = render(SkillEditor, { initial: { ...initial, name: "review", revision: "123" } });
  assert.match(edit, /编辑技能/);
  assert.match(edit, /readOnly/i);
  assert.match(edit, /删除技能/);
  assert.match(edit, /保存更改/);
  for (const view of [create, edit]) assert.match(view, /技能指令.*编辑.*预览/);
});
