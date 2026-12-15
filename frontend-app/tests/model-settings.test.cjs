"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const ts = require("typescript");

const source = fs.readFileSync(require.resolve("../src/services/modelSettings.ts"), "utf8");
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
});
const ui = {};
vm.runInNewContext(outputText, { exports: ui });

function example() {
  const route = { model: "gemini-3.8-flash", effort: "low", effort_override: "auto",
    effort_choices: ["low", "medium", "high"], effort_locked: false };
  const tasks = Object.fromEntries(ui.taskIds.map((id) => [id, { ...route, override: "", limit: 20, remaining: 20 }]));
  const snapshot = { total: { limit: 40, remaining: 20 }, ok: true, destination: "https://example.invalid/v1",
    foreground: { chat: { ...route }, vision: { ...route } }, tasks,
    locked: { initiative: false, auto_cast: false }, auto_cast: false,
    profile: "low", initiative: "quiet", profile_locked: false };
  const fields = new Map([["limit", "40"], ["profile", "balanced"], ["initiative", "low"]]);
  for (const id of ui.taskIds) fields.set(id + "-limit", "20");
  return { snapshot, fields };
}

test("automatic effort does not turn the current model or level into an override", () => {
  const { snapshot, fields } = example();
  fields.set("watch", "  custom-model  ");
  fields.set("watch-limit", "0");
  fields.set("vision-effort", "medium");
  fields.set("tap-effort", "auto");
  const payload = ui.settingsPayload(snapshot, fields);
  assert.equal(Object.keys(payload.efforts).length, 9);
  assert.equal(Object.keys(payload.tasks).length, 7);
  assert.equal(payload.efforts.vision, "medium");
  assert.equal(payload.efforts.chat, "auto");
  assert.equal(payload.efforts.tap, "auto");
  assert.equal(payload.tasks.tap.model, "");
  assert.equal(payload.tasks.watch.model, "custom-model");
  assert.equal(payload.tasks.watch.limit, 0);
  assert.equal(payload.profile, "balanced");
  assert.doesNotMatch(JSON.stringify(payload), /gemini-/);
});

test("locked fields keep saved preferences rather than currently effective values", () => {
  const { snapshot, fields } = example();
  snapshot.profile_locked = true;
  snapshot.locked = { initiative: true, auto_cast: true };
  snapshot.foreground.chat.effort_locked = true;
  snapshot.foreground.chat.effort_override = "medium";
  fields.set("chat-effort", "high");
  fields.set("auto_cast", "on");
  const payload = ui.settingsPayload(snapshot, fields);
  assert.equal(payload.profile, "low");
  assert.equal(payload.initiative, "quiet");
  assert.equal(payload.auto_cast, false);
  assert.equal(payload.efforts.chat, "medium");
});

test("unsupported preferences survive a model switch until explicitly reset", () => {
  const { snapshot, fields } = example();
  snapshot.tasks.tap.effort_override = "minimal";
  snapshot.tasks.peek.effort_choices = [];
  snapshot.tasks.peek.effort_override = "high";
  fields.set("chat-effort", "minimal");
  const result = ui.settingsPayload(snapshot, fields);
  assert.equal(result.efforts.chat, "auto");
  assert.equal(result.efforts.tap, "minimal");
  assert.equal(result.efforts.peek, "high");
  fields.set("tap-effort", "auto");
  fields.set("peek-effort", "auto");
  const reset = ui.settingsPayload(snapshot, fields);
  assert.equal(reset.efforts.tap, "auto");
  assert.equal(reset.efforts.peek, "auto");
});

test("legacy snapshots post the original payload without the new fields", () => {
  const { snapshot, fields } = example();
  delete snapshot.foreground;
  fields.set("chat-effort", "high");
  const payload = ui.settingsPayload(snapshot, fields);
  assert.equal("quick_reply" in payload, false);
  assert.deepEqual(Object.keys(payload).sort(), ["auto_cast", "initiative", "limit", "profile", "tasks"]);
  assert.equal(payload.tasks.summary.limit, 20);
});

test("only supporting backends receive the quick reply preference, independent of effective state", () => {
  const { snapshot, fields } = example();
  snapshot.quick_reply = true;
  snapshot.quick_active = false;
  assert.equal(ui.settingsPayload(snapshot, fields).quick_reply, false);
  fields.set("quick_reply", "on");
  assert.equal(ui.settingsPayload(snapshot, fields).quick_reply, true);
  assert.equal("quick_active" in ui.settingsPayload(snapshot, fields), false);
  snapshot.locked.quick_reply = true;
  snapshot.quick_reply = false;
  assert.equal(ui.settingsPayload(snapshot, fields).quick_reply, false);
  assert.equal(ui.taskTitle("quick"), "快速回应");
});

test("metrics distinguish an absent first chunk from zero elapsed time", () => {
  assert.equal(ui.duration(0), "0 ms");
  assert.equal(ui.duration(179.4), "179 ms");
  assert.equal(ui.duration(1731), "1.73 s");
  for (const v of [null, NaN, -1, Infinity]) assert.equal(ui.duration(v), "—");
  assert.equal(ui.taskTitle("image"), "图片生成");
  assert.equal(ui.taskTitle("watch"), "视频观察与吐槽");
  assert.equal(ui.taskTitle("anime_summary"), "长期观看记忆");
  assert.equal(ui.taskTitle("constructor"), "constructor");
  assert.equal(ui.effortTitle("minimal"), "最低");
  assert.equal(ui.effortTitle(""), "服务决定");
});

test("locked model and daily limits never post environment values or break schema validation", () => {
  const { snapshot, fields } = example();
  Object.assign(snapshot.total, { limit: 999999, limit_locked: true });
  Object.assign(snapshot.tasks.watch, {
    model: "temporary-model", model_locked: true, override: "saved-model", limit: 900000, limit_locked: true,
  });
  fields.delete("limit");
  fields.delete("watch-limit");
  fields.set("watch", "other-model");
  const payload = ui.settingsPayload(snapshot, fields);
  assert.equal(payload.limit, 0);
  assert.equal(payload.tasks.watch.limit, 0);
  assert.equal(payload.tasks.watch.model, "saved-model");
  assert.equal(payload.tasks.peek.limit, 20);
  assert.doesNotMatch(JSON.stringify(payload), /temporary-model|999999|900000/);
});

test("remaining quota is distinct from a usable background service", () => {
  const { snapshot } = example();
  assert.match(ui.backgroundStatus(snapshot), /还剩 20 次/);
  assert.match(ui.backgroundStatus({ ...snapshot, ok: false }), /暂停/);
  assert.match(ui.backgroundStatus({ ...snapshot, destination: "" }), /未启用/);
  assert.match(ui.backgroundStatus({ ...snapshot, total: { limit: 0 } }), /关闭/);
  assert.match(ui.backgroundStatus({ ...snapshot, total: { limit: 4, remaining: 0 } }), /用完/);
  for (const task of Object.values(snapshot.tasks)) task.remaining = 0;
  assert.match(ui.backgroundStatus(snapshot), /暂无可用次数/);
  for (const task of Object.values(snapshot.tasks)) task.model = "";
  assert.match(ui.backgroundStatus(snapshot), /检查接口和密钥/);
});

test("watch parallels keep old backends compatible and respect launcher overrides", () => {
  const { snapshot, fields } = example();
  fields.set("watch_parallels", "off");
  assert.equal("watch_parallels" in ui.settingsPayload(snapshot, fields), false);
  snapshot.watch_parallels = "natural";
  assert.equal(ui.settingsPayload(snapshot, fields).watch_parallels, "off");
  fields.set("watch_parallels", "asked");
  assert.equal(ui.settingsPayload(snapshot, fields).watch_parallels, "asked");
  snapshot.locked.watch_parallels = true;
  assert.equal(ui.settingsPayload(snapshot, fields).watch_parallels, "natural");
});

test("watch settings separate credit lookup from cast lookup, and explain the limiting quota", () => {
  const {snapshot,fields}=example();
  snapshot.watch_reply="auto";
  snapshot.watch_facts=false;
  fields.set("watch_reply","observe");
  fields.set("watch_facts","on");
  const payload=ui.settingsPayload(snapshot,fields);
  assert.equal(payload.watch_facts,true);
  assert.equal(payload.auto_cast,false);
  assert.equal(payload.watch_reply,"observe");
  snapshot.total.remaining=4;
  assert.match(ui.watchStatus(snapshot),/请求 4 次.*静默/);
  snapshot.tasks.watch.remaining=0;
  assert.match(ui.watchStatus(snapshot),/视频陪看额度已用完/);
  snapshot.total.remaining=0;
  assert.match(ui.watchStatus(snapshot),/总额度已用完/);
  snapshot.locked.watch_facts=true;
  assert.equal(ui.settingsPayload(snapshot,fields).watch_facts,false);
});
