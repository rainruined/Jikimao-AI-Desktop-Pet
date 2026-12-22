"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const ts = require("typescript");

function source(path) {
  return ts.transpileModule(fs.readFileSync(require.resolve("../src/" + path), "utf8"), {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
}
const ui = {}, connection = {};
vm.runInNewContext(source("services/modelConnection.ts"), { exports: connection });
vm.runInNewContext(source("services/modelSettings.ts"), { exports: ui, require: () => connection });

function example() {
  const route = { model: "gemini-3.8-flash", effort: "low", effort_override: "auto",
    effort_choices: ["low", "medium", "high"], effort_locked: false };
  const tasks = Object.fromEntries(ui.taskIds.map((id) => [id, { ...route, override: "", limit: 20, remaining: 20 }]));
  const snapshot = { total: { limit: 40, remaining: 20 }, ok: true, destination: connection.geminiBase,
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

test("provider-specific controls follow the actual endpoints, even when a proxy uses Gemini model names", () => {
  const { snapshot } = example();
  Object.assign(snapshot, { foreground_endpoint: connection.geminiBase + "/", foreground_model: "gemini-3.8-flash",
    quick_reply: false, watch_reply: "auto" });
  assert.equal(ui.modelFeatures(snapshot).quick, true);
  assert.equal(ui.modelFeatures(snapshot).chooseWatch, true);
  assert.equal(ui.modelFeatures({ ...snapshot, foreground_model: "gemini-helium" }).quick, false);
  assert.equal(ui.modelFeatures({ ...snapshot, profile: "single" }).chooseWatch, false);
  assert.equal(ui.modelFeatures({ ...snapshot, destination: "" }).chooseWatch, false);
  assert.equal(ui.modelFeatures({ ...snapshot, destination: "" }).quick, true);
  for (const base of [connection.grokBase, connection.cliProxyBase, connection.geminiBase + "/proxy", ""]) {
    const features = ui.modelFeatures({ ...snapshot, foreground_endpoint: base });
    assert.ok(!features.gemini && !features.quick && !features.chooseWatch);
  }
  const local = ui.modelFeatures({ ...snapshot, local_model: true });
  assert.ok(!local.gemini && !local.lookup && !local.chooseWatch && !local.quick);
});

test("saving a Grok limit preserves hidden preferences and never grants background access", () => {
  const { snapshot } = example();
  Object.assign(snapshot, { role_id: "bat", foreground_endpoint: connection.grokBase, foreground_model: "grok-4.7",
    destination: "", quick_reply: true, watch_reply: "deep", watch_facts: true, auto_cast: true });
  snapshot.foreground.chat.effort_override = "high";
  const fields = new Map([["watch-limit", "17"], ["watch_reply", "observe"], ["chat-effort", "low"]]);
  const payload = ui.settingsPayload(snapshot, fields);
  assert.equal(payload.tasks.watch.limit, 17);
  assert.equal(payload.tasks.tap.limit, 20);
  assert.equal(payload.limit, 40);
  assert.equal(payload.quick_reply, true);
  assert.equal(payload.watch_reply, "deep");
  assert.equal(payload.watch_facts, true);
  assert.equal(payload.auto_cast, true);
  assert.equal(payload.efforts.chat, "high");
  assert.doesNotMatch(JSON.stringify(payload), /destination|use_for_background|role_id|foreground_/);
  snapshot.destination = connection.grokBase;
  assert.equal(ui.settingsPayload(snapshot, fields).auto_cast, false);
  assert.equal(ui.settingsPayload(snapshot, fields).watch_facts, false);
});

// Render the real card against delayed responses, without a server or browser.
const panelSource = source("components/BackgroundSettings.tsx");
const translations = {};
vm.runInNewContext(source("locales/connect.ts"), { exports: translations });
function panel(locale = "zh") {
  const position = ["en", "ja", "ko"].indexOf(locale);
  const controls = {}, slots = [], requests = [], effects = [];
  let index, changes = 0;
  const onRoleChanged = () => changes++;
  const hooks = {
    useRef(value) { return slots[index++] ??= { current: value }; },
    useState(value) {
      const i = index++;
      if (!(i in slots)) slots[i] = value;
      return [slots[i], next => { slots[i] = typeof next === "function" ? next(slots[i]) : next; }];
    },
    useCallback(run, deps) {
      const i = index++, previous = slots[i];
      if (!previous || !deps.every((d, j) => previous.deps[j] === d)) slots[i] = { deps, run };
      return slots[i].run;
    },
    useLayoutEffect(run, deps) {
      const i = index++, previous = slots[i];
      if (previous && deps.every((d, j) => previous.deps[j] === d)) return;
      effects.push(() => { previous?.clean?.(); slots[i] = { deps, clean: run() }; });
    },
  };
  const jsx = (type, props) => ({ type, props });
  const modules = {
    react: hooks, "react/jsx-runtime": { jsx, jsxs: jsx }, "lucide-react": {},
    "../services/config": { resolveBackendUrl: (base, path) => base + path },
    "../services/api": { RoleChanged: class extends Error {} }, "../services/modelSettings": ui,
    "../i18n": { language: () => locale, t: (key, ...args) =>
      (translations.default[key]?.[position] || key).replace(/\{(\d+)\}/g, (_, i) => args[i]) },
  };
  vm.runInNewContext(panelSource, {
    exports: controls, require: key => modules[key], AbortController, FormData: Map,
    window: { setTimeout, clearTimeout },
    // Intentionally resolve even after abort to exercise late response handling.
    fetch: (url, options) => new Promise(resolve => {
      requests.push({ url, ...options, respond: async (data, status = 200) => {
        resolve({ status, ok: status === 200, json: async () => data });
        await new Promise(setImmediate);
      } });
    }),
  });
  function render(refresh = 0, expectedRoleId) {
    index = 0;
    const root = controls.BackgroundSettings({ base: "/backend", refresh, expectedRoleId, onRoleChanged });
    const flat = node => Array.isArray(node) ? node.flatMap(flat) : node?.props ? [node, ...flat(node.props.children)] : [];
    const form = flat(root).find(node => node.type === "form");
    const child = flat(root).find(node => node.type?.name === "Performance");
    const metrics = child?.type(child.props);
    for (const run of effects.splice(0)) run();
    return { text: JSON.stringify([root, metrics]), changes, form,
      expand: () => metrics.props.onToggle({ currentTarget: { open: true } }),
      save: () => form.props.onSubmit({ preventDefault() {}, currentTarget: [["limit", "39"]] }) };
  }
  return { requests, render };
}

test("late loads and saves never repopulate a different character’s form", async () => {
  const { requests, render } = panel();
  const cat = { ...example().snapshot, role_id: "cat", quick_reply: true, watch_reply: "auto", watch_reply_model: "gemini-helium" };
  const bat = { ...example().snapshot, role_id: "bat", foreground_endpoint: connection.grokBase, foreground_model: "grok-4.7",
    foreground: undefined, destination: "", watch_reply: "auto", quick_reply: true };
  for (const task of Object.values(bat.tasks)) task.model = "";
  render();
  await requests[0].respond(cat);
  assert.match(render().text, /Helium/);
  const pending = render().save();
  render(1);
  render(2);
  assert.ok(requests[1].signal.aborted && requests[2].signal.aborted);
  assert.equal(render(2).form, undefined);
  await requests[3].respond(bat);
  await requests[2].respond(cat);
  await requests[1].respond(cat);
  await pending;
  const view = render(2);
  assert.match(view.text, /grok-4.7/);
  assert.match(view.text, /尚未授权后台任务/);
  assert.doesNotMatch(view.text, /Gemini|Helium|quick_reply|已保存/);
});

test("save pins the form’s role in the URL and never replays a conflict or wrong-role acknowledgement", async () => {
  for (const status of [409, 200]) {
    const { requests, render } = panel();
    const first = { ...example().snapshot, role_id: "A/白 & +" };
    render();
    await requests[0].respond(first);
    const pending = render().save();
    const post = requests[1];
    assert.equal(post.method, "POST");
    assert.equal(post.url, "/backend/api/jkm/background?role_id=" + encodeURIComponent(first.role_id));
    assert.equal(JSON.parse(post.body).limit, 39);
    assert.equal("role_id" in JSON.parse(post.body), false);
    await post.respond({ ...first, role_id: "other" }, status);
    await pending;
    assert.equal(render().changes, 1);
    assert.equal(render().form, undefined);
    assert.equal(requests.length, 2);
  }
  assert.equal(ui.roleUrl("/legacy"), "/legacy");
});

test("background waits for its window's role and rejects missing or stale role data without retrying", async () => {
  for (const [status, id] of [[409, "A"], [200, "B"], [200, undefined]]) {
    const { render, requests } = panel();
    render(0, "");
    assert.equal(requests.length, 0);
    render(0, "A");
    assert.equal(requests[0].url, "/backend/api/jkm/background?role_id=A");
    await requests[0].respond({ ...example().snapshot, role_id: id, foreground_model: "wrong-role" }, status);
    const view = render(0, "A");
    assert.equal(view.form, undefined);
    assert.doesNotMatch(view.text, /wrong-role/);
    assert.match(view.text, /已停止读写/);
    assert.equal(requests.length, 1);
    assert.equal(view.changes, 0);
  }
});

test("changing role without a remount invalidates old submit handlers and guarded reads", async () => {
  const { render, requests } = panel();
  render(0, "A");
  await requests[0].respond({ ...example().snapshot, role_id: "A" });
  const old = render(0, "A");
  assert.equal(render(0, "B").form, undefined);
  assert.equal(requests[1].url, "/backend/api/jkm/background?role_id=B");
  await requests[1].respond({ ...example().snapshot, role_id: "B" });
  await old.save();
  assert.equal(requests.length, 2);
  const pending = render(0, "B").save();
  assert.equal(requests[2].url, "/backend/api/jkm/background?role_id=B");
  await requests[2].respond({ ...example().snapshot, role_id: "B" });
  await pending;
  assert.match(render(0, "B").text, /已保存/);
});

test("response times show the measured model and distinguish reasoning off from provider defaults", async () => {
  const labels = {
    zh: ["无思考", "低", "服务决定"], en: ["Reasoning off", "Low", "Provider"],
    ja: ["推論なし", "低", "サービス任せ"], ko: ["추론 안 함", "낮음", "서비스 기본값"],
  };
  for (const [locale, expected] of Object.entries(labels)) {
    const { render, requests } = panel(locale);
    render(0, "A");
    await requests[0].respond({ ...example().snapshot, role_id: "A" });
    render(0, "A").expand();
    render(0, "A");
    const sample = { calls: 1, successes: 1, retries: 0, first_ms: 230, total_ms: 690 };
    await requests[1].respond({ role_id: "A", window: 32, rows: [
      { ...sample, task: "quick", model: "grok-4.3", effort: "none" },
      { ...sample, task: "chat", model: "grok-4.7", effort: "low" },
      { ...sample, task: "vision", model: "grok-4.7", effort: "" },
    ] });
    const text = render(0, "A").text;
    assert.match(text, /grok-4\.3/);
    assert.match(text, /grok-4\.7/);
    assert.match(text, /230 ms/);
    for (const label of expected) assert.ok(text.includes(" · " + label), locale + " / " + label);
  }
});

test("a wrong or missing performance UID clears the card and cancels any in-flight save", async () => {
  for (const role_id of ["B", undefined]) {
    const { render, requests } = panel();
    const current = { ...example().snapshot, role_id: "A" };
    render(0, "A");
    await requests[0].respond(current);
    render(0, "A").expand();
    const pending = render(0, "A").save();
    assert.equal(requests[1].url, "/backend/api/jkm/performance?role_id=A");
    await requests[1].respond({ role_id, rows: [{ task: "chat", model: "foreign", calls: 1 }], window: 5 });
    assert.ok(requests[2].signal.aborted);
    await requests[2].respond(current);
    await pending;
    const stopped = render(0, "A");
    assert.equal(stopped.form, undefined);
    assert.equal(stopped.changes, 1);
    assert.doesNotMatch(stopped.text, /foreign|已保存/);
    assert.match(stopped.text, /已停止读写/);
  }
});

test("wardrobe requests bind to the initiating character and reject missing or stale acknowledgements", async () => {
  const api = {}, calls = [];
  const roleId = "A/白 & +";
  let status = 200, reply = roleId;
  vm.runInNewContext(source("services/api.ts"), { exports: api, fetch: async (url, options) => {
    calls.push({ url, options });
    return { ok: status === 200, status, json: async () => ({ role_id: reply, models: [], ok: true,
      model_info: { name: "shared", url: "/shared.model3.json" }, expressions: [] }) };
  } });
  const read = () => api.fetchModels("/local", roleId);
  const change = () => api.switchLive2DModel("/local", "shared", true, roleId);
  await read();
  await change();
  assert.equal(calls[0].url, "/local/api/jkm/models?role_id=" + encodeURIComponent(roleId));
  assert.equal(calls[0].options.cache, "no-store");
  assert.deepEqual(JSON.parse(calls[1].options.body), { name: "shared", persist: true, role_id: roleId });
  for ([status, reply] of [[409, roleId], [200, "B"], [200, undefined]]) {
    await assert.rejects(read(), api.RoleChanged);
    await assert.rejects(change(), api.RoleChanged);
  }
  assert.equal(calls.length, 8);
});

test("an outfit switch requires a successful acknowledgement for the exact selected model", async () => {
  const api = {};
  const expected = { name: "chibi", url: "/chibi.model3.json" };
  let body;
  vm.runInNewContext(source("services/api.ts"), { exports: api, fetch: async () => ({
    ok: true, status: 200, json: async () => body,
  }) });
  const change = () => api.switchLive2DModel("/local", expected.name, true, "cat");
  for (const patch of [{ ok: false }, { model_info: null }, { model_info: { ...expected, name: "different" } },
      { model_info: { ...expected, url: "  " } }, { expressions: null }]) {
    body = { role_id: "cat", ok: true, model_info: expected, expressions: [], ...patch };
    await assert.rejects(change(), api.OutfitSwitchError);
  }
  body = { ...body, role_id: "bat" };
  await assert.rejects(change(), api.RoleChanged);
});

test("switch errors map known statuses locally and never echo service details", async () => {
  const api = {};
  let status;
  vm.runInNewContext(source("services/api.ts"), { exports: api, fetch: async () => ({
    ok: false, status, json: async () => ({ detail: "private server traceback" }),
  }) });
  for (const [code, expected] of [[400, /模型或贴图/], [404, /重新打开衣橱/], [500, /安装目录是否可写/], [502, /换装失败/]]) {
    status = code;
    await assert.rejects(api.switchLive2DModel("/local", "chibi", true, "cat"), error => {
      assert.equal(error.status, code);
      assert.match(error.message, expected);
      assert.doesNotMatch(error.message, /private|traceback/);
      return true;
    });
  }
});
