"use strict";
// A local render of the studio uses the real draft and wardrobe helpers. No
// Electron window, role files, model assets or live service are needed.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const ts = require("typescript");

function source(name) {
  return ts.transpileModule(fs.readFileSync(require.resolve("../src/" + name), "utf8"), {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
}
const helpers = {}, studio = source("components/CharacterStudio.tsx");
vm.runInNewContext(source("services/studio.ts"), { exports: helpers });
const language = {};
vm.runInNewContext(source("i18n.ts"), { exports: language, require: () => ({ default:{} }) });
const settle = () => new Promise(resolve => setImmediate(resolve));
const role = (id, name) => ({ id, name, models: [id], selected: id, address_as: "", persona: "Story" });

function editor({ justActivated, initialRole, create, owner = {id:"cat",name:"Cat"}, active = owner.id, stock = false, bundled = false, hasCore = true, reimport, t } = {}) {
  const targets = [], writes = [], applied = [], themes = [], rosters = [], slots = [], effects = [], component = {};
  let subject;
  const data = { active, owner: owner.id, default_persona: "Story", default_address: "Captain",
    roles: [{...role("cat", owner.name), id:owner.id}, role("bat", "Grok")],
    models: ["cat", "bat", "spare"].map(name => ({ name, label: name, imported: true, expressions: [], motions: [] })) };
  if (stock || bundled) {
    const builtIns = require("../../tools/public_live2d.json").models;
    data.models.push(...builtIns.map(row => ({ ...row, label: row.outfit.label, expressions: [], motions: [] })));
    const catModels = builtIns.map(row => row.name).filter(name => name !== "GrokChan");
    if (bundled) {
      data.models = data.models.filter(row => !row.imported);
      Object.assign(data.roles[0], { persona: "", selected: "StarCat_Reactions", models: catModels });
      Object.assign(data.roles[1], { selected: "GrokChan", models: ["GrokChan"] });
    } else data.roles[0].models.push(...catModels);
  }
  let cursor = 0;
  const hooks = {
    useState(initial) {
      const i = cursor++;
      if (!(i in slots)) slots[i] = initial;
      return [slots[i], next => { slots[i] = typeof next === "function" ? next(slots[i]) : next; }];
    },
    useRef(value) { return slots[cursor++] ??= { current: value }; },
    useMemo(fn) { return fn(); },
    useCallback(fn) { return fn; },
    useLayoutEffect(fn) { effects.push(fn); },
    useEffect(fn, deps) {
      const i = cursor++;
      if (deps && slots[i] && deps.every((d, j) => d === slots[i][j])) return;
      slots[i] = deps;
      effects.push(fn);
    },
  };
  const jsx = (type, props) => ({ type, props });
  const api = async (_base, path, body) => {
    if (!path) return data;
    if (path === "/import" && reimport) {
      assert.equal(body.path, "chosen.model3.json");
      return { reused: true, item: data.models.find(row => row.name === reimport) };
    }
    assert.equal(path, "/save");
    writes.push(body);
    return { ...body.profile, id: body.profile.id || "saved-new" };
  };
  const modules = {
    react: { default: hooks, ...hooks }, "react/jsx-runtime": { jsx, jsxs: jsx }, "lucide-react": {},
    "./StudioFrame": { StudioFrame: "Frame" }, "./orbit/orbit": { isOrbit: () => false, hasCore: () => hasCore },
    "./FramingPicker": { FramingPicker: "FramePicker" },
    "./host": { useHost: () => ({ addEventListener() {}, removeEventListener() {} }) },
    "./useCompanion": { useTheme: id => ({ palette: id === "bat" ? "garnet" : "iris", choice: "auto" }) },
    "./CompanionHome": { ThemeSwatches: "Swatches" }, "./StarDial": { StarDial: "Stars" },
    "../services/companion": { spareTheme: ids => ids.length === 2 ? "lagoon" : "amber", chooseTheme: (...args) => themes.push(args) },
    "../services/studio": { ...helpers, studioRequest: api,
      pickLive2D: (base, folder) => folder ? undefined : api(base, "/import", { path: "chosen.model3.json" }) },
    "../services/framing": { canFrame: () => true },
    "../services/outfits": { outfitLabel: row => row.label },
    "../i18n": { ...language, t: t ?? language.t },
  };
  vm.runInNewContext(studio, { exports: component, require: id => modules[id] ?? {},
    requestAnimationFrame: run => run(), window: { addEventListener() {}, removeEventListener() {} } });
  const props = { base: "/local", guardRef: {}, justActivated, initialRole, create,
    onSubject: value => { subject = value; }, onRosterChange: () => rosters.push(true),
    onApply: (outfit, newcomer) => applied.push({ outfit, newcomer }), onConfigureConnection: () => targets.push("open") };
  const flat = node => Array.isArray(node) ? node.flatMap(flat) : node?.props ? [node, ...flat(node.props.children)] : [];
  const label = node => Array.isArray(node) ? node.map(label).join("") : typeof node === "string" ? node : labelChild(node);
  const labelChild = node => node?.props ? label(node.props.children) : "";
  function render() {
    cursor = 0;
    const rows = flat(component.CharacterStudio(props));
    for (const run of effects.splice(0)) run();
    const find = (type, predicate = () => true) => rows.find(row => row.type === type && predicate(row.props))?.props;
    return {
      find, link: find("button", p => !!p["data-studio-connection"]),
      card: name => find("button", p => p.className === "cs-card" && label(p.children) === name),
      primary: find("button", p => p.className === "cs-primary"),
      next: find("button", p => !!p["data-studio-next"]),
      starter: name => find("button", p => p["data-starter"] === name),
      press: name => find("button", p => label(p.children) === name).onClick(),
      has: name => rows.some(row => row.type === "button" && label(row.props.children) === name),
      status: () => label(find("div", p => p.role === "status")?.children ?? ""),
      subject: subject && { ...subject },
    };
  }
  render();
  return { targets, writes, applied, themes, rosters, render };
}

function createDraft(render) {
  render().press("新建角色");
  assert.equal(render().link, undefined);
  render().find("input", p => p.maxLength === 32).onChange({ target: { value: "New" } });
  render().find("textarea").onChange({ target: { value: "Story" } });
  render().press("立绘衣橱");
  render().press("绑定并穿上");
  render().find("Frame").onReady("spare", true);
}

test("the studio has no second character picker and stays on the desktop character", async () => {
  const { render } = editor();
  await settle();
  const view = render();
  assert.equal(view.find("select", p => /角色/.test(p["aria-label"] ?? "")), undefined);
  assert.equal(view.link["data-studio-connection"], "cat");
  assert.equal(render().subject, undefined);
});

test("the studio renders the Chinese name but saves the original character and outfit IDs", async () => {
  const owner = { id:"jikimao_001", name:"jikimao" };
  const { render, writes } = editor({ bundled:true, owner });
  await settle();
  assert.equal(render().link.title,"为 极其猫 设置 API");
  render().find("Frame").onReady("StarCat_Reactions",true);
  render().card("Q 版").onClick();
  render().find("Frame").onReady("jikimao",true);
  render().press("保存并应用");
  await settle();
  assert.equal(writes[0].profile.name,owner.name);
  assert.equal(writes[0].profile.id,owner.id);
  assert.equal(writes[0].profile.selected,"jikimao");
});

test("one card click selects the displayed outfit for Save and apply, even across studio tabs", async () => {
  const { render, writes, applied } = editor({ bundled: true });
  await settle();
  const original = render();
  const frame = original.find("Frame");
  const labels = Object.fromEntries(frame.models.map(m => [m.name, m.label]));
  assert.deepEqual(Object.keys(labels).sort(), ["StarCat_Reactions", "jikimao"]);
  frame.onReady("StarCat_Reactions", true);
  render().card(labels.jikimao).onClick();
  assert.equal(render().find("Frame").model.name, "jikimao");
  render().find("Frame").onReady("jikimao", true);
  render().press("角色设定");
  render().press("表情动作");
  render().press("立绘衣橱");
  assert.equal(render().find("Frame").model.name, "jikimao");
  assert.equal(writes.length, 0);
  assert.equal(render().primary.disabled, false);
  render().press("保存并应用");
  await settle();
  assert.equal(writes.length, 1);
  assert.equal(writes[0].profile.id, "cat");
  assert.equal(writes[0].profile.selected, "jikimao");
  assert.equal(writes[0].profile.persona, "");
  assert.equal(applied[0].outfit.name, "jikimao");
  assert.equal(applied[0].newcomer, undefined);
});

test("arrow selections are drafts, can be cancelled, and require the right preview to succeed", async () => {
  const { render, writes, applied, targets } = editor({ bundled: true });
  await settle();
  const arrow = label => render().find("button", p => p["aria-label"] === label).onClick();
  render().find("Frame").onReady("StarCat_Reactions", true);
  arrow("下一套");
  assert.equal(render().find("Frame").model.name, "jikimao");
  assert.equal(render().find("button", p => p["data-outfit"] === "jikimao")["aria-pressed"], true);
  assert.equal(render().find("span", p => p.className === "cs-wearing")["data-pending"], true);
  assert.equal(render().primary.disabled, true);
  render().find("Frame").onReady("StarCat_Reactions", true);
  assert.equal(render().primary.disabled, true);
  render().find("Frame").onReady("jikimao", false);
  assert.equal(render().primary.disabled, true);
  render().press("重试预览");
  render().find("Frame").onReady("jikimao", true);
  assert.equal(render().primary.disabled, false);
  render().link.onClick();
  render().press("继续编辑");
  assert.equal(render().find("Frame").model.name, "jikimao");
  arrow("上一套");
  assert.equal(render().find("Frame").model.name, "StarCat_Reactions");
  assert.equal(render().find("span", p => p.className === "cs-wearing")["data-pending"], false);
  render().link.onClick();
  assert.deepEqual(targets, ["open"]);
  assert.deepEqual([writes, applied], [[], []]);
});

test("Link only keeps the original outfit until the user selects the linked card", async () => {
  for (const wear of [false, true]) {
    const { render, writes } = editor();
    await settle();
    render().find("Frame").onReady("cat", true);
    render().press("只绑定");
    assert.equal(render().find("Frame").model.name, "spare");
    render().find("Frame").onReady("spare", true);
    assert.equal(render().card("cat")["aria-pressed"], true);
    assert.equal(render().card("spare")["aria-pressed"], false);
    assert.equal(render().has("穿上这套"), true);
    if (wear) render().card("spare").onClick();
    assert.equal(render().primary.disabled, false);
    render().press("保存并应用");
    await settle();
    assert.deepEqual(Array.from(writes[0].profile.models), ["cat", "spare"]);
    assert.equal(writes[0].profile.selected, wear ? "spare" : "cat");
  }
});

test("a cancelled import keeps the draft and an unlinked selection returns to the original outfit", async () => {
  const { render, writes } = editor();
  await settle();
  render().find("Frame").onReady("cat", true);
  render().press("绑定并穿上");
  render().find("Frame").onReady("spare", true);
  render().press("文件夹");
  await settle();
  assert.equal(render().card("spare")["aria-pressed"], true);
  render().press("解绑");
  assert.equal(render().card("spare"), undefined);
  assert.equal(render().card("cat")["aria-pressed"], true);
  assert.equal(render().has("解绑"), false);
  assert.equal(render().find("Frame").model.name, "cat");
  assert.equal(writes.length, 0);
});

test("the vampire cannot browse either cat outfit", async () => {
  const { render, writes } = editor({ bundled: true, active: "bat" });
  await settle();
  const view = render();
  assert.deepEqual(Array.from(view.find("Frame").models, m => m.name), ["GrokChan"]);
  assert.equal(view.find("button", p => p["aria-label"] === "下一套"), undefined);
  assert.equal(view.has("绑定并穿上"), false);
  assert.equal(view.has("解绑"), false);
  assert.equal(writes.length, 0);
});

test("saving for later returns to the desktop character and says where to find the new one", async () => {
  const { targets, writes, applied, themes, rosters, render } = editor();
  await settle();
  createDraft(render);
  assert.deepEqual(render().subject, { id: "", name: "New", kind: "draft", palette: "lagoon" });
  render().press("仅保存");
  await settle();
  render();
  assert.equal(writes.length, 1);
  assert.equal(writes[0].activate, false);
  const view = render();
  assert.equal(view.subject, undefined);
  assert.equal(view.link["data-studio-connection"], "cat");
  assert.doesNotMatch(view.link.className, /is-next/);
  assert.match(view.status(), /已保存「New」.*左上角/);
  assert.deepEqual(themes, [["saved-new", "lagoon"]]);
  assert.equal(rosters.length, 1);
  assert.deepEqual([targets, applied], [[], []]);
});

test("a new character keeps the colour that was chosen on screen", async () => {
  const { themes, render } = editor();
  await settle();
  createDraft(render);
  render().press("角色设定");
  const swatches = render().find("Swatches");
  assert.deepEqual([swatches.role, swatches.draft.choice, swatches.draft.palette], ["", "auto", "lagoon"]);
  swatches.draft.pick("azure");
  render();
  assert.equal(render().subject.palette, "azure");
  render().press("保存并启用");
  await settle();
  assert.deepEqual(themes, [["saved-new", "azure"]]);
});

test("save and activate announces the newcomer and highlights setup only on the matching role", async () => {
  const { targets, writes, applied, render } = editor();
  await settle();
  createDraft(render);
  render().press("保存并启用");
  await settle();
  assert.equal(writes.length, 1);
  assert.equal(writes[0].activate, true);
  assert.deepEqual(JSON.parse(JSON.stringify(applied)), [{ newcomer: { id: "saved-new", name: "New" } }]);
  assert.deepEqual(targets, []);
  const reloaded = editor({ justActivated: "bat", active: "bat" });
  const changedAgain = editor({ justActivated: "bat", active: "cat" });
  await settle();
  assert.match(reloaded.render().link.className, /is-next/);
  assert.doesNotMatch(changedAgain.render().link.className, /is-next/);
  reloaded.render().link.onClick();
  assert.deepEqual(reloaded.targets, ["open"]);
  assert.deepEqual(reloaded.applied, []);
});

test("someone who could not come opens for repair in her own colours, without API setup", async () => {
  const { writes, applied, themes, render } = editor({ initialRole: "bat" });
  await settle();
  render();
  const view = render();
  assert.deepEqual(view.subject, { id: "bat", name: "Grok", kind: "away", palette: "garnet" });
  assert.equal(view.link, undefined);
  assert.match(view.status(), /不完整/);
  assert.deepEqual([view.has("返回"), view.has("新建角色")], [true, false]);
  view.find("Frame").onReady("bat", true);
  render().press("启用角色");
  await settle();
  assert.equal(writes[0].profile.id, "bat");
  assert.deepEqual(JSON.parse(JSON.stringify(applied)), [{ newcomer: { id: "bat", name: "Grok" } }]);
  assert.deepEqual(themes, []);
  const later = editor({ initialRole: "bat" });
  await settle();
  later.render().press("返回");
  later.render();
  assert.equal(later.render().subject, undefined);
  assert.equal(later.render().link["data-studio-connection"], "cat");
});

test("API setup belongs to the desktop character, respecting unsaved profile and binding changes", async () => {
  const { targets, writes, applied, render } = editor({ active: "bat" });
  await settle();
  render().link.onClick();
  assert.deepEqual(targets, ["open"]);
  render().press("角色设定");
  render().find("input", p => p.maxLength === 32).onChange({ target: { value: "Renamed" } });
  assert.equal(render().link["aria-label"], "为 Grok 设置 API");
  render().link.onClick();
  assert.deepEqual(targets, ["open"]);
  render().press("继续编辑");
  assert.equal(render().find("input", p => p.maxLength === 32).value, "Renamed");
  render().find("input", p => p.maxLength === 32).onChange({ target: { value: "Grok" } });
  render().press("表情动作");
  render().find("input", p => p.maxLength === 48).onChange({ target: { value: "New binding" } });
  render().link.onClick();
  assert.deepEqual(targets, ["open"]);
  render().press("放弃并设置 API");
  assert.deepEqual(targets, ["open", "open"]);
  assert.deepEqual(writes, []);
  assert.deepEqual(applied, []);
});

test("a fresh install can create a separate character from a single starter and keep the desktop role active", async () => {
  const { targets, writes, applied, render } = editor({ stock: true, create: true });
  await settle();
  assert.ok(render().has("取消新建"));
  assert.equal(render().next["data-studio-next"], "name");
  assert.equal(render().find("Frame"), undefined);
  assert.equal(render().starter("bat"), undefined);
  assert.equal(render().starter("spare"), undefined);
  render().find("input", p => p.maxLength === 32).onChange({ target: { value: "  cAt " } });
  assert.equal(render().find("input", p => p.maxLength === 32)["aria-invalid"], true);
  assert.equal(render().next["data-studio-next"], "name");
  render().find("input", p => p.maxLength === 32).onChange({ target: { value: "Sora" } });
  assert.equal(render().find("input", p => p.maxLength === 32)["aria-invalid"], undefined);
  assert.equal(render().next["data-studio-next"], "persona");
  render().press("深夜电台");
  assert.match(render().find("textarea").value, /深夜电台/);
  render().press("天文社长");
  assert.match(render().find("textarea").value, /天文社/);
  render().find("textarea").onChange({ target: { value: "Custom lore" } });
  assert.equal(render().find("button", p => p["data-persona-example"]), undefined);
  assert.equal(render().next["data-studio-next"], "outfit");
  render().next.onClick();
  render().starter("StarCat_Reactions").onClick();
  assert.equal(render().find("button", p => p.className === "cs-primary").disabled, true);
  assert.equal(render().find("Frame").model.name, "StarCat_Reactions");
  render().starter("jikimao").onClick();
  assert.deepEqual(Array.from(render().find("Frame").models, m => m.name), ["jikimao"]);
  render().find("Frame").onReady("StarCat_Reactions", true);
  assert.equal(render().find("button", p => p.className === "cs-primary").disabled, true);
  render().find("Frame").onReady("jikimao", true);
  assert.equal(render().find("button", p => p.className === "cs-primary").disabled, false);
  assert.equal(writes.length, 0);
  render().press("仅保存");
  await settle();
  assert.deepEqual(JSON.parse(JSON.stringify(writes)), [{ activate: false, profile: {
    id: "", name: "Sora", address_as: "", persona: "Custom lore", selected: "jikimao", models: ["jikimao"],
  } }]);
  assert.equal(render().starter("StarCat_Reactions"), undefined);
  assert.equal(render().link["data-studio-connection"], "cat");
  assert.deepEqual(targets, []);
  assert.deepEqual(applied, []);
});

test("a draft does not change outfits automatically or copy stock without a live renderer", async () => {
  const { writes, render } = editor({ stock: true, hasCore: false });
  await settle();
  render().press("新建角色");
  assert.equal(render().starter("jikimao"), undefined);
  assert.equal(render().find("Frame"), undefined);
  render().press("观影损友");
  render().press("取消新建");
  render().press("继续编辑");
  assert.match(render().find("textarea").value, /电影/);
  render().press("查看衣橱");
  assert.equal(render().find("summary").children, "如何启用导入");
  assert.equal(render().find("button", p => p.children === "绑定并穿上"), undefined);
  assert.deepEqual(writes, []);
});

test("leaving an untouched draft needs no confirmation, but choosing an outfit protects pending work", async () => {
  const { writes, render } = editor({ stock: true });
  await settle();
  assert.ok(render().find("FramePicker"));
  render().press("新建角色");
  render().press("取消新建");
  assert.equal(render().link["data-studio-connection"], "cat");
  assert.ok(render().find("FramePicker"));
  render().press("新建角色");
  render().starter("StarCat_Reactions").onClick();
  assert.equal(render().find("FramePicker"), undefined);
  assert.ok(render().find("button", p => p["aria-label"] === "放大预览"));
  render().press("取消新建");
  render().press("放弃修改");
  assert.equal(render().find("Frame").model.name, "cat");
  assert.deepEqual(writes, []);
});

test("a failed preview can be retried without clearing the outfit, name or edited personality", async () => {
  const { writes, render } = editor();
  await settle();
  createDraft(render);
  render().find("Frame").onReady("spare", false);
  assert.equal(render().next["data-studio-next"], "failed");
  render().press("重试预览");
  assert.equal(render().next, undefined);
  assert.equal(render().find("button", p => p.className === "cs-primary").disabled, true);
  assert.equal(render().find("Frame").model.name, "spare");
  render().find("Frame").onReady("spare", true);
  render().press("仅保存");
  await settle();
  assert.equal(writes[0].profile.name, "New");
  assert.equal(writes[0].profile.persona, "Story");
  assert.equal(writes[0].profile.selected, "spare");
});

test("explicitly reimporting another role's outfit warns about shared bindings without a second prompt", async () => {
  const { writes, render } = editor({ stock: true, reimport: "bat" });
  await settle();
  render().press("新建角色");
  render().press("立绘衣橱");
  assert.equal(render().find("Frame"), undefined);
  render().press("选文件");
  await settle();
  assert.match(render().find("div", p => p.role === "status").children.at(-1), /修改表情或动作绑定会影响/);
  assert.equal(render().find("div", p => p.role === "alertdialog"), undefined);
  assert.deepEqual(Array.from(render().find("Frame").models, m => m.name), ["bat"]);
  assert.equal(render().starter("jikimao"), undefined);
  assert.deepEqual(writes, []);
});

test("switching interface language does not translate a chosen or edited personality in place", async () => {
  const messages = {};
  vm.runInNewContext(source("locales/studio.ts"), { exports: messages });
  for (let i = 0; i < 3; i++) {
    let locale = -1;
    const { render } = editor({ t: text => messages.default[text]?.[locale] ?? text });
    await settle();
    render().press("新建角色");
    locale = i;
    render().press(messages.default["观影损友"][i]);
    const inserted = render().find("textarea").value;
    assert.ok(inserted.length > 35 && !inserted.startsWith("我们从小一起看电影"));
    locale = -1;
    assert.equal(render().find("textarea").value, inserted);
    render().find("textarea").onChange({ target: { value: "My own words" } });
    locale = i;
    assert.equal(render().find("textarea").value, "My own words");
    assert.equal(render().find("button", p => p["data-persona-example"]), undefined);
  }
});
