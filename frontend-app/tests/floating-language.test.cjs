"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const ts = require("typescript");

// Render the real components and language store in memory. Ignore mount effects
// so this never creates a canvas, opens a device or contacts the desktop shell.
function fixture() {
  let slots, index, nodes;
  const react = {
    createElement(type, props, ...children) {
      const node = { ...props, tag: type, children };
      nodes.push(node);
      return node;
    },
    useState(initial) {
      const i = index++, state = slots;
      if (!(i in state)) state[i] = typeof initial === "function" ? initial() : initial;
      return [state[i], value => { state[i] = value; }];
    },
    useRef: current => ({ current }),
    forwardRef: render => render,
    useCallback: fn => fn,
    useMemo: create => react.useState(create)[0],
    useSyncExternalStore: (_, read) => read(),
    useLayoutEffect() {}, useEffect() {}, useImperativeHandle() {},
  };
  const window = { petApi: { uiLanguage: "zh" } };
  const imports = { react };
  function load(name) {
    const fileName = path.join(__dirname, "../src", name);
    const { outputText } = ts.transpileModule(fs.readFileSync(fileName, "utf8"), {
      fileName, compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS,
        jsx: ts.JsxEmit.React, esModuleInterop: true },
    });
    const exports = {};
    vm.runInNewContext(outputText, { window, React: react, exports, require(id) {
      if (id.startsWith("./locales/")) return load(id + ".ts");
      return imports[id] || {};
    } });
    return exports;
  }
  const store = load("i18n.ts");
  imports["./i18n"] = imports["../i18n"] = imports["../../i18n"] = store;
  imports["../services/localizeNotice"] = load("services/localizeNotice.ts");
  imports["./orbit"] = load("components/orbit/orbit.ts");
  imports["./useDraft"] = load("components/useDraft.ts");
  imports["./useCompanion"] = { useFigure() {}, useAvatar() {}, useTheme: () => ({palette:"iris"}) };
  imports["../services/companion"] = { modelLabel: role => role.model };
  function mount(name, props, component = path.basename(name)) {
    const render = load(name + ".tsx")[component];
    const state = [];
    const tree = {};
    function refresh() {
      nodes = [];
      slots = state;
      index = 0;
      render(props);
      tree.nodes = nodes;
    }
    store.subscribeLanguage(refresh);
    refresh();
    tree.refresh = refresh;
    tree.find = predicate => tree.nodes.find(predicate);
    return tree;
  }
  return { store, mount };
}

test("language changes update the floating controls, both stages and boot errors in place", () => {
  const { store, mount } = fixture();
  const buttons = mount("components/FloatingPill", { connected: true, isBusy: true });
  const boot = mount("components/BootSplash", { role: { id: "", name: "" }, status: { phase: "error", progress: 0 } });
  const live = mount("components/Live2DStage", { modelInfo: null });
  const orbit = mount("components/orbit/OrbitStage", { fallback: "core" });
  const damaged = mount("components/orbit/OrbitStage", { fallback: "model" });
  const agy = mount("AgyPet", {});
  for (const [locale, mic, retry, stage, manual] of [
    ["en", "Turn on microphone", "Try again", "Desktop companion", "Manual chat"],
    ["ja", "マイクをオンにする", "再試行", "デスクトップのキャラクター", "手動チャット"],
    ["ko", "마이크 켜기", "다시 시도", "데스크톱 캐릭터", "직접 채팅"],
    ["zh", "开启麦克风", "重试启动", "桌宠立绘", "手动聊天"],
  ]) {
    store.setLanguage(locale, true);
    assert.equal(buttons.find(n => n.className === "pill-btn muted").title, mic);
    assert.equal(boot.find(n => n.className === "primary-btn").children[0], retry);
    assert.equal(live.find(n => n.role === "img")["aria-label"], stage);
    assert.equal(orbit.find(n => n.tag === "canvas")["aria-label"], stage);
    assert.equal(orbit.find(n => n.role === "status").children[0].startsWith("未找到"), locale === "zh");
    const fix = damaged.find(n => n.role === "status").children[0];
    assert.equal(fix.startsWith("立绘加载失败"), locale === "zh");
    assert.ok(fix.includes(store.t("角色工坊")));
    assert.ok(!fix.includes("Cubism"));
    assert.ok(agy.find(n => n.role === "status").title.includes(manual));
  }
});

test("a draft and a reply identical to a label stay untouched when the label and notice change", () => {
  const { store, mount } = fixture();
  const sent = [];
  const bar = mount("components/BottomInputBar", { open: true, onSendText: text => sent.push(text) });
  const bubble = mount("components/ComicBubble", {
    visible: true, text: "发送\n打字", notice: { text: "发送", status: "ok" },
  });
  bar.find(n => n.tag === "input").onChange({ target: { value: "发送" } });
  for (const [locale, label] of [["ja", "送信"], ["en", "Send"], ["ko", "보내기"]]) {
    store.setLanguage(locale, true);
    const input = bar.find(n => n.tag === "input");
    assert.equal(input.value, "发送");
    assert.equal(input["aria-label"], store.t("输入聊天内容"));
    assert.equal(bar.find(n => n.className === "bar-icon-btn send").title, label);
    assert.equal(bubble.find(n => n.role === "status").children[0], label);
    assert.equal(bubble.find(n => n.className?.startsWith("comic-main")).children[0], "发送");
    assert.equal(bubble.find(n => n.className === "comic-sub").children[0], "打字");
  }
  bar.find(n => n.className === "bar-icon-btn send").onClick();
  assert.deepEqual(sent, ["发送"]);
});

test("only the original cat's exact default name follows the Chinese UI, never drafts or replies", () => {
  const { store, mount } = fixture();
  const cat = Object.freeze({ id: "jikimao_001", name: "jikimao" });
  const boot = mount("components/BootSplash", { role:cat });
  const arrival = mount("components/Arrival", { role:cat });
  const bar = mount("components/BottomInputBar", { open:true, roleId:cat.id, roleName:cat.name });
  const bubble = mount("components/ComicBubble", { visible:true, text:"jikimao" });
  const input = () => bar.find(n => n.tag === "input");
  input().onChange({ target:{ value:"jikimao" } });
  for (const locale of ["en", "zh", "ja", "ko", "zh"]) {
    store.setLanguage(locale, true);
    const expected = locale === "zh" ? "极其猫" : cat.name;
    assert.equal(boot.find(n => n.tag === "bdi").children[0], expected);
    assert.equal(arrival.find(n => n.tag === "bdi").children[0], expected);
    assert.equal(arrival.find(n => n.role === "status")["aria-label"], store.t("切换中…") + " " + expected);
    assert.equal(input().placeholder, store.t("给 {0} 发消息…", expected));
    assert.equal(input().value, "jikimao");
    assert.equal(bubble.find(n => n.className?.startsWith("comic-main")).children[0], "jikimao");
    for (const name of ["Jikimao", "jikimao ", "小雨", "StarCat", "极其猫"])
      assert.equal(store.roleDisplayName(cat.id, name), name);
    for (const id of ["", undefined, "jikimao", "custom", "grokchan"])
      assert.equal(store.roleDisplayName(id, cat.name), cat.name);
  }
});

test("the Chinese switcher finds the display name and the saved name without changing the clicked role", () => {
  const { mount } = fixture();
  const cat = Object.freeze({ id:"jikimao_001", name:"jikimao", model:"demo" });
  const other = Object.freeze({ id:"custom", name:"jikimao", model:"demo" });
  const roles = [cat,other,...Array.from({length:5},(_,n) => ({id:String(n),name:"A"+n}))];
  let picked;
  const picker = mount("components/DeskDialogs", {roles,active:"1",onSwitch:role => { picked = role; }}, "RolePicker");
  function find(query) {
    picker.find(n => n.tag === "input").onChange({target:{value:query}});
    picker.refresh();
    return picker.nodes.filter(n => n.role?.id);
  }
  const tile = find("极其猫");
  assert.equal(tile.length,1);
  assert.equal(tile[0].role,cat);
  tile[0].tag(tile[0]);
  assert.equal(picker.find(n => n.tag === "bdi").children[0],"极其猫");
  picker.find(n => n["data-switch-role"] === cat.id).onClick();
  assert.equal(picked,cat);
  assert.deepEqual(find("JIKIMAO").map(n => n.role),[cat,other]);
});
