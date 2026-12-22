"use strict";
// Execute the real component with in-memory hooks, requests and playback.
// No DOM, audio device, shell or network is needed for first-launch behavior.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const ts = require("typescript");

function source(name) {
  const text = fs.readFileSync(require.resolve("../src/components/" + name + ".tsx"), "utf8");
  return ts.transpileModule(text, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
}
const outputText = source("VoiceSettings"), replyOutput = source("ConversationSettings");
const draft = { provider: "voicevox", voice: "58", language: "ja", speed: 1, port: 8880, model: "" };
const endpoint = "/api/jkm/voice";

function panel(initial, reply = false, expectedRoleId) {
  const calls = [], slots = [], effects = [], module = {};
  let count, dirty = true, tree, base = "one";
  const ui = { calls, initial, fail: false, played: 0, paused: 0, payloads: [], deadlines: new Map() };
  const hooks = {
    useState(value) {
      const i = count++;
      if (!(i in slots)) slots[i] = value;
      return [slots[i], next => {
        const n = typeof next === "function" ? next(slots[i]) : next;
        if (!Object.is(n, slots[i])) dirty = true;
        slots[i] = n;
      }];
    },
    useRef(value) {
      return slots[count++] ??= { current: value };
    },
    useEffect(run, deps) {
      const i = count++, old = slots[i];
      if (old && deps.every((x, j) => Object.is(x, old.deps[j]))) return;
      effects.push(() => {
        old?.clean?.();
        slots[i] = { deps, clean: run() };
      });
    },
  };
  const jsx = (type, props) => ({ type, props });
  const substitutes = {
    react: hooks, "react/jsx-runtime": { jsx, jsxs: jsx }, "lucide-react": {},
    "../i18n": { language: () => "zh", t: (key, ...args) => key.replace(/\{(\d+)\}/g, (_, i) => args[i]),
      isLanguage: value => ["zh","ja","ko","en"].includes(value), uiLanguages: {zh:"简体中文",en:"English",ja:"日本語",ko:"한국어"} },
    "../services/config": { resolveBackendUrl: (base, path) => base + path },
    "../services/api": { fetchVoiceSpeakers: () => { throw Error("legacy probe"); } },
    "./VoiceSettings.css": {},
  };
  function response(data, ok = true) {
    const role = ui.headerRole === undefined ? ui.initial.role_id : ui.headerRole;
    const headers = { get: name => name === "X-Jikimao-Role-Id" && role ? encodeURIComponent(role) : null };
    return { ok, status: ok ? 200 : 503, headers, json: async () => data, blob: async () => ({}) };
  }
  vm.runInNewContext(reply ? replyOutput : outputText, {
    exports: module, AbortController, require: key => substitutes[key],
    window: reply ? { setTimeout, clearTimeout } : {
      setTimeout(fn, ms) { ui.deadlines.set(fn, ms); return fn; },
      clearTimeout(fn) { ui.deadlines.delete(fn); },
    },
    Audio: class { constructor(src) { this.src = src; } pause() { ui.paused++; } async play() { ui.played++; } },
    URL: { createObjectURL: () => "mock", revokeObjectURL(url) { (ui.revoked ??= []).push(url); } },
    fetch: async (url, options) => {
      calls.push([options.method || "GET", url]);
      if (options.method === "POST") {
        ui.payloads.push(options.body === undefined ? undefined : JSON.parse(options.body));
        ui.signal = options.signal;
        if (ui.hold) await new Promise(resolve => { ui.release = resolve; });
        if (options.signal?.aborted) throw Error("aborted");
        if (ui.conflict) {
          ui.initial = ui.conflict;
          ui.conflict = null;
          return { ...response({}, false), status: 409 };
        }
        if (ui.staleVoice) return { ...response({ detail: ui.failureDetail || "声线已在别处修改，请重新读取。" }, false), status: 412 };
        if (ui.offline) throw new TypeError("offline");
        if (ui.fail) return response({ detail: ui.failureDetail || "测试验证失败" }, false);
        if (ui.invalidConfirmation) return response(ui.invalidConfirmation);
        if (reply) return response(ui.replyRole === undefined ? ui.payloads.at(-1)
          : { ...ui.payloads.at(-1), role_id: ui.replyRole });
        if (url.split("?")[0].endsWith("/preview")) return response({});
        if (url.split("?")[0].endsWith("/automatic")) {
          ui.initial = { ...ui.initial, enabled: true, muted: false, builtin_default: true, current: ui.initial.automatic_voice };
          const { enabled, muted, builtin_default, current } = ui.initial;
          return response({ enabled, muted, builtin_default, current });
        }
        if (url.split("?")[0].endsWith("/captions")) {
          ui.initial = { ...ui.initial, enabled: false, muted: true };
          return response(ui.initial);
        }
        ui.initial = { ...ui.initial, enabled: true, muted: false, builtin_default: false, current: JSON.parse(options.body) };
        return response(ui.initial.current);
      }
      if (ui.holdRead) {
        ui.readSignal = options.signal;
        const snapshot = {default: draft, current: draft, ...ui.initial};
        await new Promise(resolve => { ui.releaseRead = resolve; });
        return response(snapshot);
      }
      if (ui.getStatus) return { ...response({}, false), status: ui.getStatus };
      const path = url.split("?")[0];
      if (reply && path.endsWith("/conversation-language")) return response(ui.initial);
      if (path.endsWith(endpoint)) return response({ default: draft, current: draft, ...ui.initial });
      if (url.includes("provider=windows")) return response(ui.windows ?? [{ id: "local-zh", label: "晴天", language: "zh" }]);
      if (url.includes("provider=edge") && ui.edge) return response(ui.edge);
      if (url.includes("provider=voicevox")) return response([{ id: "58", label: "猫使ビィ · ノーマル", language: "ja" }]);
      throw Error("Unexpected endpoint");
    },
  });
  const all = node => (Array.isArray(node) ? node.flatMap(all) :
    node && typeof node === "object" ? [node, ...all(node.props.children)] : [node]);
  ui.text = () => all(tree).filter(v => typeof v === "string").join("");
  ui.settle = async () => {
    for (let i = 0; i < 20; i++) {
      if (dirty) {
        dirty = false;
        count = 0;
        const props = {base, expectedRoleId, onRoleChanged: () => ui.changes = (ui.changes || 0) + 1};
        tree = reply ? module.ConversationSettings(props) : module.VoiceSettings({
          ...props, volume: 0.8, onOpenLanguage: () => ui.languages = (ui.languages || 0) + 1,
        });
        effects.splice(0).forEach(run => run());
      }
      await new Promise(resolve => setImmediate(resolve));
      if (!dirty) return;
    }
    assert.fail("Voice panel did not settle");
  };
  ui.click = async (key, value) => {
    const button = all(tree).find(v => v?.type === "button" && v.props[key] === value);
    assert.ok(button && !button.props.disabled, value);
    button.props.onClick();
    await ui.settle();
  };
  ui.switchBase = async value => { base = value; dirty = true; await ui.settle(); };
  ui.switchRole = async value => { expectedRoleId = value; dirty = true; await ui.settle(); };
  ui.control = (key, value) => all(tree).find(v => v?.props?.[key] === value)?.props;
  ui.guard = () => {
    const section = ui.control("className", "panel-card voice-settings");
    return { unsaved: section["data-unsaved"], writing: section["data-writing"] };
  };
  ui.change = async (key, value, next) => {
    const control = ui.control(key, value);
    assert.ok(control && !control.disabled, key);
    control.onChange({target: {value: next}});
    await ui.settle();
  };
  return ui;
}

const kokoro = [
  { id: "vale", label: "Vale · 英式", language: "en", installed: true },
  { id: "midnight", label: "Midnight · 小恶魔大小姐", language: "en", installed: true },
  { id: "sol", label: "Sol · 美式", language: "en", installed: false },
];
const english = {...draft, provider: "kokoro", voice: "midnight", language: "en", speed: 1.05};
const pocket = [
  { id: "blair", label: "Blair · 美式冷调", language: "en", installed: true },
  { id: "ivy", label: "Ivy · 美式俏皮", language: "en", installed: true },
];
const ivy = {...english, provider:"pocket", voice:"ivy"};
const qwen = [
  { id:"brat", label:"美式 · 娇蛮傲气", language:"en", installed:true },
  { id:"wry", label:"美式 · 轻声挖苦", language:"en", installed:true },
];
const wry = {...english, provider:"qwen_design", voice:"wry"};

test("a pending or mismatched role never opens another role's voice or language", async () => {
  for (const reply of [false, true]) {
    const ui = panel({role_id:"other", language:"ja"}, reply, "");
    await ui.settle();
    assert.equal(ui.calls.length, 0);
    await ui.switchRole("pet");
    assert.match(ui.text(), /当前角色已切换/);
    assert.equal(ui.calls.length, 1);
    assert.equal(ui.changes, undefined); // No parent refresh loop when a GET conflicts.
    if (reply) assert.ok(ui.control("data-reply-language", true).disabled);
    else assert.equal(ui.control("data-voice-role", "other"), undefined);
    ui.initial = { language: "en" };
    await ui.click("className", "ghost-btn");
    assert.match(ui.text(), /当前角色已切换/);
    ui.getStatus = 409;
    await ui.click("className", "ghost-btn");
    assert.match(ui.text(), /当前角色已切换/);
    assert.equal(ui.calls.length, 3);
    assert.ok(ui.calls.every(([method, url]) => method === "GET" && url.endsWith("?role_id=pet")));
  }
});

test("voice reads, catalog, preview and apply carry the window UID, including spaces and Unicode", async () => {
  const role = "角色 1";
  const ui = panel({role_id:role, pocket_voices:pocket}, false, role);
  await ui.settle();
  assert.match(ui.text(), /猫使ビィ/);
  await ui.click("data-pocket", "ivy");
  assert.equal(ui.played, 1);
  await ui.click("className", "primary-btn voice-apply");
  assert.match(ui.text(), /语音已启用并保存/);
  assert.equal(ui.calls.length, 4);
  assert.ok(ui.calls.every(([,url]) => url.endsWith("role_id=" + encodeURIComponent(role))));
});

test("strict mode rejects unlabelled or mislabelled catalog, audio and apply responses", async () => {
  for (const wrong of [null, "other"]) {
    for (const stage of ["catalog", "preview", "apply", "conflict"]) {
      const ui = panel({role_id:"bat",current:stage === "catalog" ? draft : ivy, pocket_voices:pocket}, false, "bat");
      ui.headerRole = wrong;
      await ui.settle();
      if (stage === "conflict") ui.conflict = {role_id:"another"};
      if (stage === "apply") await ui.click("className", "primary-btn voice-apply");
      if (stage === "preview" || stage === "conflict") await ui.click("data-pocket", "ivy");
      assert.match(ui.text(), /当前角色已切换/);
      assert.doesNotMatch(ui.text(), /Ivy|猫使ビィ|语音已启用并保存/);
      assert.equal(ui.played, 0);
      assert.equal(ui.changes, stage === "catalog" ? undefined : 1);
      assert.equal(ui.calls.length, 2);
    }
  }
});

test("language saves require the same role in the request and response; stale drafts are discarded", async () => {
  for (const wrong of ["other", null, "conflict", "bat"]) {
    const ui = panel({role_id:"bat", language:"ja"}, true, "bat");
    await ui.settle();
    if (wrong === "conflict") ui.conflict = {role_id:"other"};
    else ui.replyRole = wrong;
    await ui.change("data-reply-language", true, "ko");
    assert.deepEqual(ui.payloads, [{role_id:"bat", language:"ko"}]);
    assert.equal(ui.calls.length, 2);
    assert.ok(ui.calls.every(([, url]) => url.endsWith("/conversation-language?role_id=bat")));
    assert.equal(ui.control("data-reply-language", true).disabled, wrong !== "bat");
    assert.match(ui.text(), wrong === "bat" ? /从下一轮对话起生效/ : /当前角色已切换/);
    assert.equal(ui.changes, wrong === "bat" ? undefined : 1);
  }
});

test("switching pets on the same host aborts in-flight audio or language saves", async () => {
  for (const reply of [false, true]) {
    const ui = panel({role_id:"bat", language:"ja", current:ivy, pocket_voices:pocket}, reply, "bat");
    await ui.settle();
    ui.hold = true;
    if (reply) await ui.change("data-reply-language", true, "en");
    else await ui.click("data-pocket", "ivy");
    ui.initial = { role_id:"cat", language:"ko" };
    await ui.switchRole("cat");
    assert.ok(ui.signal.aborted);
    ui.release();
    await ui.settle();
    assert.equal(ui.played, 0);
    assert.equal(ui.payloads.length, 1);
    if (reply) assert.equal(ui.control("data-reply-language", true).value, "ko");
    else assert.match(ui.text(), /猫使ビィ/);
  }
});

test("changing the window UID stops a playing preview even when the host stays the same", async () => {
  const ui = panel({role_id:"one", current:ivy, pocket_voices:pocket}, false, "one");
  await ui.settle();
  await ui.click("data-pocket", "ivy");
  assert.equal(ui.played, 1);
  ui.initial = {role_id:"two"};
  await ui.switchRole("two");
  assert.equal(ui.paused, 1);
  assert.ok(ui.control("data-voice-role", "two"));
  assert.doesNotMatch(ui.text(), /Ivy/);
});

test("Qwen and Pocket share comparison lines, speed and role, without changing Ivy on preview", async () => {
  const ui = panel({current:ivy, role_id:"bat role", qwen_voices:qwen, pocket_voices:pocket, kokoro_voices:kokoro});
  await ui.settle();
  assert.equal(ui.calls.length, 1);
  assert.ok(ui.text().indexOf("轻声挖苦") < ui.text().indexOf("娇蛮傲气"));
  assert.match(ui.text(), /首次加载约需 15～40 秒.*4～5 GB 显存.*闲置 1 分钟/);
  assert.equal(ui.control("data-pocket","ivy")["aria-pressed"], true);
  assert.doesNotMatch(ui.text(), /Kokoro/);
  await ui.change("type", "range", "1.15");
  await ui.click("data-pocket-line","b");
  await ui.click("data-qwen","wry");
  assert.equal(ui.control("data-qwen-line","b")["aria-pressed"], true);
  assert.equal(ui.initial.current.provider,"pocket");
  assert.equal(ui.initial.current.voice,"ivy");
  await ui.click("data-qwen-line","a");
  await ui.click("data-qwen","brat");
  assert.equal(ui.played, 4);
  assert.equal(ui.paused, 3);
  assert.equal(ui.deadlines.size, 0);
  assert.deepEqual(ui.calls.slice(1).map(([,url]) => url), ["b","b","a","a"].map(line =>
    "one" + endpoint + "/preview?line=" + line + "&role_id=bat%20role"));
  await ui.click("className","primary-btn voice-apply");
  assert.equal(ui.calls.at(-1)[1], "one" + endpoint + "?role_id=bat%20role");
  assert.ok(ui.payloads.every(v => v.speed === 1.15 && v.language === "en"));
  assert.equal(ui.initial.current.provider,"qwen_design");
  assert.equal(ui.initial.current.voice,"brat");
  assert.match(ui.text(), /已启用 · Qwen3-TTS · 英语美式 · 娇蛮傲气/);
});

test("Qwen stays optional and no GPU work starts from loading settings or selecting an engine", async () => {
  for (const qwen_voices of [undefined, [], qwen.map(v => ({...v,installed:false}))]) {
    const cold = panel({enabled:false, qwen_voices, pocket_voices:pocket});
    await cold.settle();
    assert.doesNotMatch(cold.text(), /Qwen|显存/);
    assert.equal(cold.calls.length, 1);
  }
  const ui = panel({enabled:false, qwen_voices:qwen, pocket_voices:pocket});
  await ui.settle();
  assert.ok(ui.text().indexOf("Qwen3-TTS") < ui.text().indexOf("Pocket TTS"));
  await ui.click("data-provider","qwen_design");
  assert.equal(ui.control("data-qwen","wry")["aria-pressed"],true);
  assert.equal(ui.calls.length,1);
  assert.equal(ui.deadlines.size,0);
  assert.match(ui.text(), /仅字幕/);
});

test("only Qwen preview and apply have the 130 second deadline, and late audio cannot play", async () => {
  for (const button of [["data-qwen","wry"],["className","primary-btn voice-apply"]]) {
    const ui = panel({current:wry, qwen_voices:qwen, role_id:"bat"});
    await ui.settle();
    ui.hold = true;
    await ui.click(...button);
    assert.deepEqual([...ui.deadlines.values()], [130000]);
    const [expire] = ui.deadlines.keys();
    expire();
    await ui.settle();
    assert.ok(ui.signal.aborted);
    assert.match(ui.text(), /Qwen3-TTS 等待超时/);
    ui.release();
    await ui.settle();
    assert.equal(ui.deadlines.size,0);
    assert.equal(ui.played,0);
    assert.equal(ui.control("className","primary-btn voice-apply").disabled,false);
  }
  const ui = panel({current:ivy, pocket_voices:pocket, role_id:"bat"});
  await ui.settle();
  ui.hold=true;
  await ui.click("data-pocket","ivy");
  assert.equal(ui.deadlines.size,0);
  ui.release();
  await ui.settle();
  assert.equal(ui.played,1);
});

test("a role conflict while trying Qwen drops the old voice and does not replay a sample", async () => {
  const ui = panel({current:wry, role_id:"bat", qwen_voices:qwen});
  await ui.settle();
  ui.conflict={enabled:true, current:ivy, role_id:"second", pocket_voices:pocket};
  await ui.click("data-qwen-line","b");
  assert.equal(ui.played,0);
  assert.equal(ui.deadlines.size,0);
  assert.equal(ui.payloads.length,1);
  assert.match(ui.text(), /当前角色已切换/);
  assert.equal(ui.control("data-pocket-line","a")["aria-pressed"],true);
  assert.doesNotMatch(ui.text(), /Qwen|轻声挖苦|娇蛮傲气/);
});

test("Pocket defaults to Ivy, keeps roles and speed for both lines, and applies only on request", async () => {
  const ui = panel({enabled:false, role_id:"new role", pocket_voices:pocket, kokoro_voices:kokoro});
  await ui.settle();
  assert.match(ui.text(), /仅字幕/);
  assert.ok(ui.text().indexOf("Pocket TTS") < ui.text().indexOf("Kokoro"));
  await ui.click("data-provider", "pocket");
  assert.equal(ui.control("data-pocket","ivy")["aria-pressed"], true);
  assert.ok(ui.text().indexOf("Ivy") < ui.text().indexOf("Blair"));
  assert.match(ui.text(), /英文可以放在任一行/);
  assert.doesNotMatch(ui.text(), /Midnight|Kokoro/);
  assert.equal(ui.calls.length, 1);
  await ui.change("type","range","1.2");
  await ui.click("data-pocket-line","a");
  assert.equal(ui.calls.at(-1)[1], "one" + endpoint + "/preview?line=a&role_id=new%20role");
  await ui.click("data-pocket-line","b");
  await ui.click("data-pocket","blair");
  for (const [,url] of ui.calls.slice(-2))
    assert.equal(url, "one" + endpoint + "/preview?line=b&role_id=new%20role");
  assert.equal(ui.control("data-pocket-line","b")["aria-pressed"], true);
  assert.equal(ui.played, 3);
  assert.equal(ui.paused, 2);
  assert.match(ui.text(), /仅字幕/);
  await ui.click("data-pocket","blair");
  assert.equal(ui.played, 3);
  assert.equal(ui.paused, 3);
  await ui.click("className","primary-btn voice-apply");
  assert.equal(ui.calls.at(-1)[1], "one" + endpoint + "?role_id=new%20role");
  assert.deepEqual(ui.payloads.map(p => p.voice), ["ivy", "ivy", "blair", "blair"]);
  assert.ok(ui.payloads.every(p => p.speed === 1.2 && p.language === "en" && p.provider === "pocket"));
  assert.match(ui.text(), /已启用 · Pocket TTS · 英语Blair · 美式冷调/);
});

test("Pocket is easy to reach from Kokoro and switching engines does not reset comparison speed", async () => {
  const ui = panel({current:english, role_id:"bat", pocket_voices:pocket, kokoro_voices:kokoro});
  await ui.settle();
  await ui.click("data-pocket","ivy");
  assert.equal(ui.control("data-kokoro","midnight"), undefined);
  assert.equal(ui.payloads.at(-1).speed, 1.05);
  await ui.click("className","voice-pack-switch");
  await ui.click("data-kokoro","vale");
  assert.equal(ui.payloads.at(-1).speed, 1.05);
  assert.match(ui.text(), /英文可以放在任一行/);
  await ui.click("data-pocket","blair");
  assert.equal(ui.control("data-kokoro","midnight"), undefined);
  assert.equal(ui.payloads.at(-1).speed, 1.05);
  assert.equal(ui.initial.current.provider, "kokoro");
});

test("Pocket only offers installed voices and a stale sample never plays for a new role", async () => {
  const partial = pocket.map(v => ({ ...v, installed:v.id === "blair" }));
  const ui = panel({current:ivy,role_id:"bat",pocket_voices:partial});
  await ui.settle();
  assert.ok(ui.control("data-pocket","ivy").disabled);
  assert.ok(ui.control("className","primary-btn voice-apply").disabled);
  assert.match(ui.text(), /本机声库未安装/);
  ui.conflict = {current:english,role_id:"cat",kokoro_voices:kokoro};
  await ui.click("data-pocket","blair");
  assert.equal(ui.played, 0);
  assert.match(ui.text(), /当前角色已切换/);
  assert.doesNotMatch(ui.text(), /Pocket|Ivy|Blair/);
  assert.equal(ui.control("data-voice-role","cat")["data-voice-role"], "cat");
  assert.equal(ui.payloads.length, 1);
  const empty = panel({enabled:false, pocket_voices:partial.map(v => ({...v,installed:false}))});
  await empty.settle();
  assert.equal(empty.control("data-provider","pocket"), undefined);
});

test("switching between Japanese samples and Pocket keeps sample choices independent", async () => {
  const current = {...draft, provider:"japanese", voice:"alpha"};
  const ui = panel({current, role_id:"role", pocket_voices:pocket,
    japanese_voices:[{id:"alpha", installed:true, language:"ja", label:"Alpha", style:"a", terms:"b"}]});
  await ui.settle();
  await ui.click("data-japanese-line","b");
  await ui.click("data-pocket","ivy");
  assert.equal(ui.calls.at(-1)[1], "one" + endpoint + "/preview?line=a&role_id=role");
  assert.equal(ui.control("data-pocket-line","a")["aria-pressed"], true);
});

test("Kokoro stays opt-in, preserves speed for comparisons and only applies the selected role's voice", async () => {
  const ui = panel({enabled: false, role_id: "bat", kokoro_voices: kokoro});
  await ui.settle();
  assert.equal(ui.calls.length, 1);
  assert.match(ui.text(), /仅字幕/);
  await ui.click("data-provider", "kokoro");
  assert.equal(ui.control("data-kokoro", "midnight")["aria-pressed"], true);
  assert.equal(ui.control("data-kokoro", "sol").disabled, true);
  assert.equal(ui.calls.length, 1);
  await ui.change("type", "range", "1.2");
  await ui.click("data-kokoro", "vale");
  assert.equal(ui.calls.at(-1)[1], "one" + endpoint + "/preview?role_id=bat");
  assert.equal(ui.payloads[0].provider, "kokoro");
  assert.equal(ui.payloads[0].language, "en");
  assert.equal(ui.payloads[0].voice, "vale");
  assert.equal(ui.payloads[0].speed, 1.2);
  assert.equal(ui.played, 1);
  assert.match(ui.text(), /仅字幕/);
  await ui.click("data-kokoro", "midnight");
  assert.equal(ui.played, 2);
  assert.equal(ui.paused, 1);
  await ui.click("className", "primary-btn voice-apply");
  assert.equal(ui.calls.at(-1)[1], "one" + endpoint + "?role_id=bat");
  assert.equal(ui.initial.current.voice, "midnight");
  assert.equal(ui.initial.current.speed, 1.2);
  assert.match(ui.text(), /已启用 · Kokoro · 英语Midnight/);
  assert.ok(!ui.calls.some(([,url]) => url.includes("catalog")));
});

test("a stale voice preview cannot apply to or play for the next character", async () => {
  const ui = panel({enabled: true, role_id: "bat", current: english, kokoro_voices: kokoro});
  await ui.settle();
  assert.match(ui.text(), /Midnight/);
  assert.equal(ui.control("type","range").value, 1.05);
  ui.conflict = {enabled: false, role_id: "cat"};
  await ui.click("data-kokoro", "vale");
  assert.equal(ui.played, 0);
  assert.equal(ui.payloads.length, 1);
  assert.deepEqual(ui.calls.at(-1), ["GET", "one" + endpoint]);
  assert.equal(ui.control("data-voice-role", "cat")["data-voice-role"], "cat");
  assert.match(ui.text(), /当前角色已切换/);
  assert.doesNotMatch(ui.text(), /Midnight|Vale|Kokoro/);
  assert.match(ui.text(), /仅字幕/);
});

test("a previous role's delayed speech is discarded on reload", async () => {
  const ui = panel({enabled: true, role_id: "bat", current: english, kokoro_voices: kokoro});
  await ui.settle();
  ui.hold = true;
  await ui.click("data-kokoro","midnight");
  ui.initial = {enabled: false, role_id: "cat"};
  await ui.switchBase("two");
  ui.release();
  await ui.settle();
  assert.equal(ui.played, 0);
  assert.match(ui.text(), /仅字幕/);
  assert.doesNotMatch(ui.text(), /Midnight/);
});

test("Japanese samples preserve both their line number and character scope", async () => {
  const current = {...draft, provider: "japanese", voice: "alpha"};
  const ui = panel({current, role_id: "original role", enabled: true, kokoro_voices: kokoro,
    japanese_voices: [{id:"alpha", installed:true, language:"ja", label:"Alpha", style:"a", terms:"b"}]});
  await ui.settle();
  await ui.click("data-japanese-line", "b");
  assert.equal(ui.calls.at(-1)[1], "one" + endpoint + "/preview?line=b&role_id=original%20role");
  assert.equal(ui.payloads[0].provider, "japanese");
  assert.equal(ui.played, 1);
  ui.conflict = {role_id: "bat", enabled: true, current: english, kokoro_voices: kokoro};
  await ui.click("className", "primary-btn voice-apply");
  assert.equal(ui.payloads.length, 2);
  assert.deepEqual(ui.calls.at(-1), ["GET", "one" + endpoint]);
  assert.equal(ui.paused, 1);
  assert.match(ui.text(), /Midnight/);
  assert.doesNotMatch(ui.text(), /Alpha/);
});

test("reply language belongs to the active character and stale choices refresh without a second write", async () => {
  const ui = panel({role_id: "bat", language: "en"}, true);
  await ui.settle();
  assert.equal(ui.control("data-reply-language", true).value, "en");
  assert.match(ui.text(), /当前角色的回复语言/);
  ui.conflict = {role_id: "cat", language: "default"};
  await ui.change("data-reply-language", true, "ja");
  assert.deepEqual(ui.payloads, [{role_id: "bat", language: "ja"}]);
  assert.match(ui.text(), /角色已切换/);
  assert.equal(ui.control("data-reply-language", true).value, "zh");
  assert.equal(ui.control("data-reply-translation", true).value, "ja");
  assert.deepEqual(ui.calls.at(-1), ["GET", "one/api/jkm/conversation-language"]);
  await ui.change("data-reply-language", true, "ko");
  assert.deepEqual(ui.payloads.at(-1), {role_id: "cat", language: "ko-ja"});
  assert.equal(ui.control("data-reply-language", true).value, "ko");
});

test("the legacy default shows Chinese above Japanese and remains distinct from both explicit orders", async () => {
  const ui = panel({language: "default"}, true);
  await ui.settle();
  assert.equal(ui.payloads.length, 0);
  assert.equal(ui.control("data-reply-language", true).value, "zh");
  assert.equal(ui.control("data-reply-translation", true).value, "ja");
  assert.match(ui.text(), /中文翻译和日语原文/);
  await ui.click("data-swap-languages", true);
  assert.equal(ui.control("data-reply-language", true).value, "ja");
  assert.equal(ui.control("data-reply-translation", true).value, "zh");
  assert.match(ui.text(), /优先读第一行/);
  await ui.click("data-swap-languages", true);
  assert.equal(ui.control("data-reply-language", true).value, "zh");
  assert.equal(ui.control("data-reply-translation", true).value, "ja");
  assert.match(ui.text(), /优先读第一行/);
  await ui.change("data-reply-translation", true, "");
  await ui.change("data-reply-language", true, "en");
  await ui.change("data-reply-language", true, "ja");
  await ui.change("data-reply-translation", true, "zh");
  await ui.click("data-reply-default", true);
  assert.match(ui.text(), /中文翻译和日语原文/);
  assert.deepEqual(ui.payloads, ["ja-zh", "zh-ja", "zh", "en", "ja", "ja-zh", "default"].map(language => ({language})));
});

test("restoring reply languages uses each character's installation preset", async () => {
  for (const [role_id, default_language, main, second] of [
    ["cat", "ja-en", "ja", "en"], ["grok", "en", "en", ""],
    ["cat", "ja", "ja", ""], ["grok", "en-ko", "en", "ko"],
    ["cat", "ja-ko", "ja", "ko"], ["grok", "en-ja", "en", "ja"],
    ["cat", "default", "zh", "ja"], ["grok", "en-zh", "en", "zh"],
  ]) {
    const ui = panel({role_id, language: "ko-en", default_language}, true);
    await ui.settle();
    assert.match(ui.text(), /恢复角色默认/);
    await ui.click("data-reply-default", true);
    assert.deepEqual(ui.payloads, [{role_id, language: default_language}]);
    assert.equal(ui.control("data-reply-language", true).value, main);
    assert.equal(ui.control("data-reply-translation", true).value, second);
    assert.equal(ui.control("data-reply-default", true), undefined);
    await ui.change("data-reply-language", true, "ko");
    await ui.click("data-reply-default", true);
    assert.deepEqual(ui.payloads.at(-1), {role_id, language: default_language});
  }
});

test("all 12 language orders round trip, swap and return to one language", async () => {
  const languages = ["en", "ja", "zh", "ko"];
  const pair = (a,b) => a + "-" + b;
  for (const a of languages) for (const b of languages) {
    if (a === b) continue;
    const ui = panel({role_id:"current", language:a}, true);
    await ui.settle();
    const main = () => ui.control("data-reply-language", true);
    const sub = () => ui.control("data-reply-translation", true);
    assert.equal(sub().value, "");
    assert.ok(ui.control("data-swap-languages", true).disabled);
    assert.deepEqual(Array.from(sub().children[1], o => o.props.value).sort(), languages.filter(l => l !== a).sort());
    await ui.change("data-reply-translation", true, a);
    assert.equal(ui.payloads.length, 0);
    await ui.change("data-reply-translation", true, b);
    assert.deepEqual([main().value, sub().value], [a,b]);
    await ui.click("data-swap-languages", true);
    assert.deepEqual([main().value, sub().value], [b,a]);
    await ui.change("data-reply-translation", true, "");
    assert.deepEqual([main().value, sub().value], [b,""]);
    assert.deepEqual(ui.payloads, [pair(a,b), pair(b,a), b].map(language => ({role_id:"current", language})));
  }
});

test("choosing the subtitle as primary swaps it once, without sending duplicate languages", async () => {
  const ui = panel({role_id:"one", language:"ja-zh"}, true);
  await ui.settle();
  ui.hold = true;
  await ui.change("data-reply-language", true, "zh");
  for (const prop of ["data-reply-language", "data-reply-translation", "data-swap-languages", "data-reply-default"])
    assert.equal(ui.control(prop, true).disabled, true);
  assert.deepEqual(ui.payloads, [{role_id:"one",language:"zh-ja"}]);
  ui.initial = {role_id:"two",language:"ko-en"};
  await ui.switchBase("another");
  ui.release();
  await ui.settle();
  assert.equal(ui.control("data-reply-language", true).value, "ko");
  assert.equal(ui.control("data-reply-translation", true).value, "en");
  assert.equal(ui.payloads.length, 1);
});

test("a rejected pair keeps the saved values, invalid pair responses cannot be edited", async () => {
  const ui = panel({role_id:"one", language:"en-ko"}, true);
  await ui.settle();
  ui.fail = true;
  await ui.change("data-reply-translation", true, "zh");
  assert.equal(ui.control("data-reply-translation", true).value, "ko");
  assert.match(ui.text(), /无法确认回复语言/);
  for (const language of ["en-en", "ja-default", "zh-ko-en", "en-", "-ja", "xx", "constructor", 123]) {
    ui.initial = {role_id:"new", language};
    await ui.switchBase("other-" + language);
    assert.ok(ui.control("data-reply-language", true).disabled);
    assert.ok(ui.control("data-reply-translation", true).disabled);
    assert.match(ui.text(), /无法确认回复语言/);
  }
});

test("opening a cold portable panel reads settings only, with Windows and VOICEVOX available", async () => {
  const ui = panel({ enabled: false });
  await ui.settle();
  assert.deepEqual(ui.calls, [["GET", "one" + endpoint]]);
  assert.match(ui.text(), /仅字幕/);
  assert.match(ui.text(), /Windows/);
  assert.match(ui.text(), /VOICEVOX/);
  assert.equal(ui.played, 0);
  await ui.click("data-provider", "voicevox");
  assert.deepEqual(ui.calls.slice(1), [["GET", "one" + endpoint + "/catalog?provider=voicevox"]]);
  assert.match(ui.text(), /仅字幕/);
  assert.equal(ui.played, 0);
});

test("preview and failed apply keep captions, successful Windows choice is reflected on reload", async () => {
  const ui = panel({ enabled: false });
  await ui.settle();
  await ui.click("data-provider", "windows");
  await ui.click("className", "ghost-btn");
  assert.equal(ui.played, 1);
  assert.match(ui.text(), /仅字幕/);
  ui.fail = true;
  await ui.click("className", "primary-btn voice-apply");
  assert.match(ui.text(), /测试验证失败/);
  assert.match(ui.text(), /仅字幕/);
  ui.fail = false;
  await ui.click("className", "primary-btn voice-apply");
  assert.match(ui.text(), /已启用/);
  assert.doesNotMatch(ui.text(), /仅字幕/);
  assert.equal(ui.initial.current.provider, "windows");
  assert.equal(ui.initial.current.voice, "local-zh");
  const restart = panel(ui.initial);
  await restart.settle();
  assert.match(restart.text(), /晴天/);
  assert.ok([...ui.calls, ...restart.calls].every(([, url]) => !url.includes("voicevox")));
});

test("existing settings without the flag remain enabled, switching to a fresh backend does not probe it", async () => {
  const ui = panel({});
  await ui.settle();
  assert.match(ui.text(), /已启用/);
  assert.ok(ui.calls[1][1].endsWith("provider=voicevox"));
  ui.initial = { enabled: false };
  await ui.switchBase("two");
  assert.deepEqual(ui.calls.slice(2), [["GET", "two" + endpoint]]);
  assert.match(ui.text(), /仅字幕/);
});

const systemVoices = ["en", "ja", "ko", "zh"].map(language => ({
  id: "installed-" + language, label: "System-" + language, language,
}));
const silent = {role_id:"pet", enabled:false, muted:false};

const bundled = [
  {id:"jf_alpha", label:"Alpha", language:"ja", installed:true},
  {id:"jf_missing", label:"Unavailable", language:"ja", installed:false},
  {id:"af_bella", label:"Bella", language:"en", installed:true},
  {id:"zf_xiaoxiao", label:"Xiaoxiao", language:"zh", installed:true},
];
const bundledJa = {...draft, provider:"bundled", voice:"jf_alpha"};
const bundledEn = {...bundledJa, voice:"af_bella", language:"en"};
const starter = {...silent, enabled:true, builtin_default:true, current:bundledJa, bundled, reply_language:"default"};
const brat = {...bundledEn, voice:"qwen_brat"};
const bii = {...bundledJa, voice:"vv_bii_58", speed:1.05};
const included = [
  ...bundled,
  {id:"qwen_brat", label:"美式 · 娇蛮傲气", language:"en", installed:true},
  {id:"vv_bii_58", label:"VOICEVOX:猫使ビィ", language:"ja", installed:true},
];
const fixedVoice = {...starter, bundled:included, builtin_default:false, automatic_voice:bii};

test("only a matching role with a valid installed automatic voice can restore it", async () => {
  for (const [initial, role] of [
    [fixedVoice, undefined],
    [{...fixedVoice, automatic_voice:undefined}, "pet"],
    [{...fixedVoice, automatic_voice:null, reply_language:"ko"}, "pet"],
    [{...fixedVoice, automatic_voice:brat, reply_language:"ja"}, "pet"],
    [{...fixedVoice, automatic_voice:wry}, "pet"],
    [{...fixedVoice, automatic_voice:{...bii, speed:"fast"}}, "pet"],
    [{...fixedVoice, automatic_voice:{...bii, voice:"jf_missing"}}, "pet"],
    [{...fixedVoice, bundled:[]}, "pet"],
    [{...fixedVoice, builtin_default:true, current:bii}, "pet"],
  ]) {
    const ui = panel(initial, false, role);
    await ui.settle();
    assert.equal(ui.control("data-automatic-voice",true), undefined);
    assert.equal(ui.payloads.length,0);
  }
});

test("restore is one empty, role-scoped POST and releases the playing preview without applying the draft", async () => {
  const role = "日语 / A";
  const ui = panel({...fixedVoice, role_id:role}, false, role);
  await ui.settle();
  await ui.click("data-bundled","af_bella");
  assert.equal(ui.played,1);
  assert.equal(ui.guard().unsaved,true);
  ui.hold = true;
  const restore = ui.control("data-automatic-voice",true);
  restore.onClick();
  restore.onClick();
  await ui.settle();
  assert.deepEqual(ui.guard(),{unsaved:true, writing:true});
  assert.equal(ui.control("data-automatic-voice",true).disabled,true);
  assert.equal(ui.control("data-captions-only",true).disabled,true);
  assert.equal(ui.control("className","primary-btn voice-apply").disabled,true);
  assert.equal(ui.paused,1);
  assert.deepEqual(ui.revoked,["mock"]);
  assert.equal(ui.payloads.length,2);
  assert.equal(ui.payloads[1],undefined);
  assert.deepEqual(ui.calls.at(-1),["POST","one"+endpoint+"/automatic?role_id="+encodeURIComponent(role)]);
  ui.release();
  await ui.settle();
  assert.deepEqual(ui.guard(),{unsaved:false, writing:false});
  assert.equal(ui.control("type","range").value,1.05);
  assert.equal(ui.control("data-bundled","vv_bii_58")["aria-pressed"],true);
  assert.match(ui.text(),/角色默认 · 内置声线 · 日语VOICEVOX:猫使ビィ/);
  assert.equal(ui.control("data-automatic-voice",true), undefined);
  assert.equal(ui.played,1);
  assert.equal(ui.deadlines.size,0);
});

test("automatic mode can be restored after muting or pinning the very same voice", async () => {
  const ui = panel({...fixedVoice, current:brat, automatic_voice:brat, reply_language:"en-zh", builtin_default:true},false,"pet");
  await ui.settle();
  assert.match(ui.text(),/英语娇蛮傲气/);
  assert.match(ui.text(),/CPU 朗读，无需显卡/);
  assert.match(ui.text(),/试试 Bella/);
  assert.doesNotMatch(ui.text(),/美式 · 娇蛮傲气|可用显存|GB 显存/);
  assert.equal(ui.control("data-automatic-voice",true),undefined);
  await ui.click("className","primary-btn voice-apply");
  await ui.click("data-automatic-voice",true);
  assert.equal(ui.initial.builtin_default,true);
  await ui.click("data-captions-only",true);
  assert.equal(ui.initial.enabled,false);
  assert.ok(ui.control("data-restore-voice",true));
  await ui.click("data-automatic-voice",true);
  assert.equal(ui.initial.enabled,true);
  assert.equal(ui.initial.muted,false);
  assert.equal(ui.control("data-restore-voice",true),undefined);
  assert.equal(ui.control("data-automatic-voice",true),undefined);
  assert.equal(ui.control("data-bundled","qwen_brat")["aria-pressed"],true);
  assert.deepEqual(ui.payloads,[brat,undefined,brat,undefined]);
  assert.equal(ui.played,0);
});

test("a pending restoration is cancelled across roles, and a conflicting confirmation never applies", async () => {
  const ui = panel(fixedVoice,false,"pet");
  await ui.settle();
  ui.hold = true;
  await ui.click("data-automatic-voice",true);
  const pending = ui.signal;
  ui.initial = {...fixedVoice,role_id:"bat",current:bundledEn,automatic_voice:brat,reply_language:"en"};
  await ui.switchRole("bat");
  assert.equal(pending.aborted,true);
  ui.release();
  await ui.settle();
  assert.match(ui.text(),/当前角色已启用 · 内置声线 · 英语Bella/);
  assert.equal(ui.guard().writing,false);
  assert.equal(ui.deadlines.size,0);
  ui.hold = false;
  ui.headerRole = "pet";
  await ui.click("data-automatic-voice",true);
  assert.equal(ui.changes,1);
  assert.match(ui.text(),/当前角色已切换/);
  assert.equal(ui.control("data-automatic-voice",true),undefined);
  assert.equal(ui.played,0);
});

test("unknown failures keep the selected voice, while missing or inconsistent confirmations allow rechecking", async () => {
  const ui = panel(fixedVoice,false,"pet");
  await ui.settle();
  ui.fail = true;
  await ui.click("data-automatic-voice",true);
  assert.match(ui.text(),/未能恢复自动选声，请重试/);
  assert.doesNotMatch(ui.text(),/测试验证失败/);
  ui.failureDetail = "内置声线暂时无法朗读。请重试，或重新安装完整的 Windows 版。";
  await ui.click("data-automatic-voice",true);
  assert.ok(ui.text().includes(ui.failureDetail));
  ui.fail = false;
  for (const invalid of [{enabled:true,muted:false,current:bii}, {enabled:true,muted:false,builtin_default:true,current:brat}]) {
    ui.invalidConfirmation = invalid;
    await ui.click("data-automatic-voice",true);
    assert.match(ui.text(),/还不能确认/);
    assert.match(ui.text(),/当前角色已启用 · 内置声线 · 日语Alpha/);
    assert.ok(ui.control("data-refresh-settings",true));
    assert.deepEqual(ui.guard(),{unsaved:false,writing:false});
  }
  assert.equal(ui.played,0);
});

test("a disconnected or timed-out restore from captions can be checked even without a draft", async () => {
  for (const timeout of [false,true]) {
    const ui = panel({...fixedVoice,enabled:false,muted:true},false,"pet");
    await ui.settle();
    ui.offline = !timeout;
    ui.hold = timeout;
    await ui.click("data-automatic-voice",true);
    if (timeout) {
      assert.deepEqual([...ui.deadlines.values()],[15000]);
      [...ui.deadlines.keys()][0]();
      ui.release();
      await ui.settle();
      assert.equal(ui.signal.aborted,true);
    }
    assert.match(ui.text(),/还不能确认/);
    assert.equal(ui.guard().writing,false);
    assert.equal(ui.control("type","range"),undefined);
    ui.initial = {...fixedVoice,current:bii,builtin_default:true};
    await ui.click("data-refresh-settings",true);
    assert.equal(ui.control("data-automatic-voice",true),undefined);
    assert.match(ui.text(),/角色默认/);
    assert.deepEqual(ui.payloads,[undefined]);
    assert.equal(ui.played,0);
    assert.equal(ui.deadlines.size,0);
  }
});

test("losing the installed default leaves the old provider intact and offers a read-only catalog refresh", async () => {
  const ui = panel({...fixedVoice,current:ivy,pocket_voices:pocket,automatic_voice:brat,reply_language:"en"},false,"pet");
  await ui.settle();
  ui.staleVoice = true;
  ui.failureDetail = "内置声线暂时无法朗读。请重试，或重新安装完整的 Windows 版。";
  await ui.click("data-automatic-voice",true);
  assert.ok(ui.text().includes(ui.failureDetail));
  assert.equal(ui.control("data-automatic-voice",true),undefined);
  assert.equal(ui.control("data-pocket","ivy")["aria-pressed"],true);
  ui.initial = {...ui.initial,automatic_voice:bundledEn,bundled};
  ui.staleVoice = false;
  await ui.click("data-refresh-settings",true);
  assert.equal(ui.payloads.length,1);
  await ui.click("data-automatic-voice",true);
  assert.equal(ui.control("data-bundled","af_bella")["aria-pressed"],true);
  assert.equal(ui.control("data-pocket","ivy"),undefined);
  assert.deepEqual(ui.guard(),{unsaved:false,writing:false});
  assert.equal(ui.played,0);
});

test("the bundled role default is active immediately, without looking up an engine or playing a sample", async () => {
  for (const [current, reply_language, label] of [[bundledJa,"default","Alpha"], [bundledEn,"en-zh","Bella"], [bundledEn,"ko-en","Bella"]]) {
    const ui = panel({...starter, current, reply_language}, false, "pet");
    await ui.settle();
    assert.deepEqual(ui.calls, [["GET", "one" + endpoint + "?role_id=pet"]]);
    assert.ok(ui.text().includes("角色默认 · 内置声线 · " + (current === bundledJa ? "日语" : "英语") + label));
    assert.match(ui.text(), /默认跟随主语言/);
    assert.doesNotMatch(ui.text(), /仅字幕|尚未启用|只显示字幕|先试试 Windows/);
    assert.equal(ui.control("data-provider","bundled")["aria-pressed"], true);
    assert.equal(ui.control("data-bundled",current.voice)["aria-pressed"], true);
    assert.equal(ui.control("data-bundled","jf_missing").disabled, true);
    assert.equal(ui.control("data-captions-only",true).disabled, false);
    assert.equal(ui.played, 0);
    assert.deepEqual(ui.guard(), {unsaved:false,writing:false});
  }
});

test("a built-in preview stays local, uses the correct language and speed, and only Apply changes this role", async () => {
  const uid = "角色 A";
  const ui = panel({...starter, role_id:uid}, false, uid);
  await ui.settle();
  await ui.change("type","range","1.15");
  await ui.click("data-bundled","af_bella");
  const path = "one" + endpoint;
  const role = "?role_id=" + encodeURIComponent(uid);
  assert.deepEqual(ui.calls.at(-1), ["POST",path + "/preview" + role]);
  assert.deepEqual(ui.payloads[0], {...bundledEn, speed:1.15, cat:false, expressive:false, conversational:false});
  assert.equal(ui.played,1);
  assert.equal(ui.initial.current.voice,"jf_alpha");
  assert.match(ui.text(), /角色默认 · 内置声线 · 日语Alpha/);
  assert.match(ui.text(), /聊天时只显示字幕/);
  await ui.click("data-bundled","af_bella");
  assert.equal(ui.paused,1);
  assert.equal(ui.payloads.length,1);
  await ui.click("data-bundled","zf_xiaoxiao");
  assert.equal(ui.payloads.at(-1).language,"zh");
  assert.equal(ui.payloads.at(-1).speed,1.15);
  assert.doesNotMatch(ui.text(),/聊天时只显示字幕/);
  await ui.click("className","primary-btn voice-apply");
  assert.deepEqual(ui.calls.at(-1), ["POST",path + role]);
  assert.equal(ui.initial.current.voice,"zf_xiaoxiao");
  assert.equal(ui.initial.current.speed,1.15);
  assert.match(ui.text(),/已启用 · 内置声线 · 中文Xiaoxiao/);
  assert.doesNotMatch(ui.text(),/角色默认|默认跟随主语言/);
  assert.ok(!ui.calls.some(([,url]) => url.includes("catalog")));
  assert.deepEqual(ui.guard(), {unsaved:false,writing:false});
});

test("built-in voices respect an explicit mute, and old backends without a bundle keep their original choices", async () => {
  for (const bank of [undefined, [], [null, {}, {...bundled[0],language:"xx"}, bundled[1]]]) {
    const ui = panel({...silent,bundled:bank},false,"pet");
    await ui.settle();
    assert.equal(ui.control("data-provider","bundled"),undefined);
    assert.match(ui.text(), /仅字幕.*先试试 Windows/);
    assert.equal(ui.calls.length,1);
  }
  const ui = panel(starter,false,"pet");
  await ui.settle();
  await ui.click("data-captions-only",true);
  assert.deepEqual(ui.payloads.at(-1),bundledJa);
  assert.deepEqual(ui.calls.at(-1),["POST","one" + endpoint + "/captions?role_id=pet"]);
  const restart = panel(ui.initial,false,"pet");
  await restart.settle();
  assert.match(restart.text(),/仅字幕/);
  assert.doesNotMatch(restart.text(),/角色默认|先试试 Windows/);
  assert.equal(restart.calls.length,1);
  await restart.click("data-restore-voice",true);
  assert.equal(restart.control("data-bundled","jf_alpha")["aria-pressed"],true);
  assert.equal(restart.played,0);
  assert.equal(restart.payloads.length,0);
  await restart.click("className","primary-btn voice-apply");
  assert.match(restart.text(), /已启用 · 内置声线 · 日语Alpha/);
});

test("a manual choice, an incompatible reply, or missing assets never trigger another voice", async () => {
  const ui = panel({...starter, builtin_default:false, current:bundledEn, reply_language:"ko"},false,"pet");
  await ui.settle();
  assert.match(ui.text(),/仅字幕 · 内置声线 · 英语Bella/);
  assert.match(ui.text(),/聊天时只显示字幕/);
  await ui.click("data-bundled","jf_alpha");
  await ui.click("className","primary-btn voice-apply");
  assert.match(ui.text(),/已保存声线。请在「回复语言」/);
  assert.doesNotMatch(ui.text(),/语音已启用并保存/);
  await ui.click("data-voice-language",true);
  assert.equal(ui.languages,1);
  const missing = panel({...starter,bundled:bundled.slice(1)}, false,"pet");
  await missing.settle();
  assert.match(missing.text(),/内置声线不可用/);
  assert.equal(missing.control("className","primary-btn voice-apply").disabled,true);
  assert.equal(missing.calls.length,1);
  const old = panel({...starter, builtin_default:false, current:english, kokoro_voices:kokoro, reply_language:"en"},false,"pet");
  await old.settle();
  assert.equal(old.control("data-kokoro","midnight")["aria-pressed"],true);
  await old.click("data-provider","bundled");
  assert.equal(old.control("data-bundled","af_bella")["aria-pressed"],true);
  assert.equal(old.calls.length,1);
  assert.equal(old.played,0);
  assert.equal(old.initial.current.provider,"kokoro");
});

test("a Korean default stays silent without probing online voices and can preview the matching translation", async () => {
  for (const reply_language of ["ko", "ko-en"]) {
    const ui = panel({...silent,bundled,builtin_default:true,reply_language,online_providers:["edge"]},false,"pet");
    await ui.settle();
    assert.equal(ui.calls.length,1);
    assert.equal(ui.played,0);
    assert.match(ui.text(),/仅字幕/);
    assert.doesNotMatch(ui.text(),/已启用|默认跟随主语言/);
    if (reply_language === "ko") {
      assert.match(ui.text(),/没有匹配当前回复语言的内置声线/);
    } else {
      assert.match(ui.text(),/双语回复时，可以选一行来朗读/);
      await ui.click("data-provider","bundled");
      assert.equal(ui.control("data-bundled","af_bella")["aria-pressed"],true);
      await ui.click("data-bundled","af_bella");
      assert.equal(ui.played,1);
      assert.equal(ui.initial.enabled,false);
      assert.equal(ui.payloads[0].provider,"bundled");
      assert.equal(ui.payloads[0].language,"en");
      assert.doesNotMatch(ui.text(),/聊天时只显示字幕/);
    }
    assert.ok(!ui.calls.some(([,url]) => url.includes("catalog")));
  }
});

test("a failed built-in apply keeps the original role voice, and stale previews are stopped at role changes", async () => {
  const ui = panel(starter,false,"pet");
  await ui.settle();
  await ui.click("data-bundled","zf_xiaoxiao");
  ui.fail = true;
  ui.failureDetail = "未更改声线。内置声线暂时无法朗读。请重试，或重新安装完整的 Windows 版。";
  await ui.click("className","primary-btn voice-apply");
  assert.match(ui.text(),/未更改声线。内置声线暂时无法朗读/);
  assert.match(ui.text(),/角色默认 · 内置声线 · 日语Alpha/);
  ui.fail = false;
  ui.hold = true;
  await ui.click("data-bundled","af_bella");
  const pending = ui.signal;
  ui.initial = {...starter,role_id:"bat",current:bundledEn,reply_language:"en-zh"};
  await ui.switchRole("bat");
  assert.equal(pending.aborted,true);
  ui.release();
  await ui.settle();
  assert.equal(ui.played,1);
  assert.match(ui.text(),/角色默认 · 内置声线 · 英语Bella/);
  assert.deepEqual(ui.guard(), {unsaved:false,writing:false});
  assert.deepEqual(ui.calls.at(-1),["GET","one"+endpoint+"?role_id=bat"]);
});

test("Windows can use an English, Japanese or Korean voice on an otherwise empty PC", async () => {
  for (const voice of systemVoices.slice(0, 3)) {
    const ui = panel({...silent, reply_language: "zh"}, false, "pet");
    ui.windows = [voice];
    await ui.settle();
    assert.equal(ui.calls.length, 1);
    await ui.click("data-provider", "windows");
    assert.equal(ui.control("aria-label", "朗读语言").value, voice.language);
    assert.equal(ui.control("aria-label", "声线").value, voice.id);
    assert.match(ui.text(), /聊天时只显示字幕/);
    assert.equal(ui.control("className", "primary-btn voice-apply").disabled, false);
    await ui.click("data-voice-language", true);
    assert.equal(ui.languages, 1);
    assert.equal(ui.played, 0);
    assert.equal(ui.payloads.length, 0);
    assert.equal(ui.calls.length, 2);
  }
});

test("Windows drafts prefer the character's reply rows and switch languages without extra probes", async () => {
  for (const [pair, expected] of [["ko-en","ko"], ["ja-zh","ja"], ["en","en"], ["default","zh"]]) {
    const ui = panel({...silent, reply_language: pair}, false, "pet");
    ui.windows = systemVoices;
    await ui.settle();
    await ui.click("data-provider", "windows");
    assert.equal(ui.control("aria-label", "朗读语言").value, expected);
    assert.equal(ui.control("aria-label", "声线").value, "installed-" + expected);
    assert.doesNotMatch(ui.text(), /聊天时只显示字幕/);
    await ui.change("aria-label", "朗读语言", "en");
    assert.equal(ui.control("aria-label", "声线").value, "installed-en");
    assert.equal(ui.calls.length, 2);
    assert.equal(ui.played, 0);
    await ui.click("className", "ghost-btn");
    assert.equal(ui.payloads[0].language, "en");
    assert.equal(ui.payloads[0].voice, "installed-en");
    assert.equal(ui.initial.enabled, false);
    await ui.click("className", "voice-reset");
    assert.equal(ui.paused, 1);
    assert.equal(ui.control("aria-label", "朗读语言"), undefined);
  }
});

test("a missing first reply language uses the second row and an empty catalog can recover on refresh", async () => {
  const ui = panel({...silent, reply_language:"ko-ja"}, false, "pet");
  ui.windows = [{id:"other", label:"Unsupported", language:"fr"}];
  await ui.settle();
  await ui.click("data-provider", "windows");
  assert.match(ui.text(), /找不到可用的系统音色/);
  assert.doesNotMatch(ui.text(), /Unsupported/);
  assert.equal(ui.control("className", "primary-btn voice-apply").disabled, true);
  ui.windows = systemVoices.slice(0, 2);
  await ui.click("aria-label", "刷新音色");
  assert.equal(ui.control("aria-label", "声线").value, "installed-ja");
  assert.doesNotMatch(ui.text(), /聊天时只显示字幕/);
  assert.equal(ui.payloads.length, 0);
});

test("saved Windows voice survives a different reply language and missing packs require an explicit choice", async () => {
  const current = {...draft, provider:"windows", voice:"installed-en", language:"en", speed:0.85};
  const ui = panel({...silent, enabled:true, current, reply_language:"ja"}, false, "pet");
  ui.windows = systemVoices;
  await ui.settle();
  assert.equal(ui.control("aria-label", "声线").value, "installed-en");
  assert.match(ui.text(), /聊天时只显示字幕/);
  for (const replacement of [[systemVoices[1]], [{...systemVoices[0], id:"new-en"}]]) {
    ui.windows = replacement;
    await ui.click("aria-label", "刷新音色");
    assert.equal(ui.control("aria-label", "声线").value, "");
    assert.match(ui.text(), /上次选择的系统音色已不可用/);
    assert.equal(ui.control("className", "primary-btn voice-apply").disabled, true);
  }
  await ui.change("aria-label", "声线", "new-en");
  assert.equal(ui.control("type","range").value, 0.85);
  assert.equal(ui.control("className", "primary-btn voice-apply").disabled, false);
  assert.equal(ui.initial.current.voice, "installed-en");
  assert.equal(ui.payloads.length, 0);
});

test("caption mode is scoped, mutes the applied voice, and restores its settings only on explicit apply", async () => {
  const ui = panel({...silent, enabled:true, current:ivy, pocket_voices:pocket, reply_language:"en"}, false, "pet");
  await ui.settle();
  await ui.click("data-pocket", "blair");
  assert.equal(ui.played, 1);
  await ui.click("data-captions-only", true);
  assert.equal(ui.paused, 1);
  assert.deepEqual(ui.calls.at(-1), ["POST", "one" + endpoint + "/captions?role_id=pet"]);
  assert.deepEqual(ui.payloads.at(-1), ivy);
  assert.equal(ui.control("data-captions-only",true), undefined);
  assert.match(ui.text(), /仅字幕/);
  const restarted = panel(ui.initial, false, "pet");
  await restarted.settle();
  assert.equal(restarted.calls.length, 1);
  await restarted.click("data-restore-voice",true);
  assert.equal(restarted.calls.length, 1);
  assert.equal(restarted.control("type","range").value, ivy.speed);
  assert.equal(restarted.control("data-pocket","ivy")["aria-pressed"], true);
  assert.equal(restarted.played, 0);
  restarted.fail = true;
  await restarted.click("className","primary-btn voice-apply");
  assert.match(restarted.text(), /仅字幕/);
  assert.equal(restarted.initial.muted, true);
  restarted.fail = false;
  await restarted.click("className","primary-btn voice-apply");
  assert.equal(restarted.initial.enabled, true);
  assert.equal(restarted.initial.muted, false);
  assert.deepEqual(restarted.initial.current, ivy);
  assert.equal(restarted.played, 0);
});

test("muted online voice is not probed on load and multilingual Edge choices stay available", async () => {
  const current = {...draft,provider:"edge", language:"multi",voice:"multi",speed:1.15};
  const ui = panel({...silent, muted:true, current, reply_language:"ja-en", online_providers:["edge"]}, false, "pet");
  ui.edge = [...systemVoices, {id:"multi", label:"Ava", language:"multi"}];
  await ui.settle();
  assert.equal(ui.calls.length, 1);
  await ui.click("data-restore-voice", true);
  assert.ok(ui.calls.at(-1)[1].endsWith("provider=edge&role_id=pet"));
  assert.equal(ui.control("data-voice", "multi")["aria-pressed"], true);
  assert.doesNotMatch(ui.text(), /聊天时只显示字幕/);
  assert.equal(ui.played, 0);
  assert.equal(ui.payloads.length, 0);
  assert.match(ui.text(), /微软/);
});

test("a failed mute keeps the current voice and a pet switch aborts an in-flight mute", async () => {
  const ui = panel({...silent, enabled:true, current:ivy, pocket_voices:pocket}, false, "pet");
  await ui.settle();
  ui.fail = true;
  await ui.click("data-captions-only", true);
  assert.match(ui.text(), /已启用/);
  assert.match(ui.text(), /测试验证失败/);
  ui.fail = false;
  ui.hold = true;
  await ui.click("data-captions-only", true);
  ui.initial = {...silent, role_id:"other"};
  await ui.switchRole("other");
  assert.equal(ui.signal.aborted, true);
  ui.release();
  await ui.settle();
  assert.doesNotMatch(ui.text(), /Pocket|Ivy|上次/);
  assert.equal(ui.played, 0);
});

test("caption writes require support, a matching role and the same role in the response", async () => {
  for (const [initial, expected] of [[{role_id:"pet"},"pet"],[{role_id:"pet",muted:false},undefined]]) {
    const old = panel(initial, false, expected);
    await old.settle();
    assert.equal(old.control("data-captions-only",true), undefined);
  }
  const ui = panel({...silent, enabled:true, current:ivy, pocket_voices:pocket}, false, "pet");
  await ui.settle();
  ui.headerRole = "wrong role";
  await ui.click("data-captions-only", true);
  assert.match(ui.text(), /当前角色已切换/);
  assert.doesNotMatch(ui.text(), /Pocket|Ivy|上次/);
  assert.equal(ui.changes, 1);
});

test("a voice changed in another panel can be reloaded without another write or switching pets", async () => {
  const ui = panel({...silent, enabled:true, current:ivy, pocket_voices:pocket}, false, "pet");
  await ui.settle();
  ui.staleVoice = true;
  ui.initial = {...ui.initial, current:{...ivy, voice:"blair"}};
  await ui.click("data-captions-only", true);
  assert.match(ui.text(), /声线已在别处修改/);
  assert.doesNotMatch(ui.text(), /当前角色已切换/);
  await ui.click("data-refresh-settings", true);
  assert.equal(ui.control("data-pocket", "blair")["aria-pressed"], true);
  assert.equal(ui.payloads.length, 1);
  assert.equal(ui.changes, undefined);
  assert.equal(ui.played, 0);
});

test("changing a custom service language preserves the model, voice and port without calling the service", async () => {
  const current = {...draft, provider:"local",model:"sample-model",voice:"sample-voice",port:9850};
  const ui = panel({...silent, enabled:true, current}, false, "pet");
  await ui.settle();
  await ui.change("aria-label", "朗读语言", "ko");
  assert.equal(ui.calls.length,1);
  assert.equal(ui.control("type", "number").value, 9850);
  assert.equal(ui.control("placeholder", "服务提供的音色 ID").value, "sample-voice");
  assert.equal(ui.control("placeholder", "服务提供的模型名称").value, "sample-model");
  assert.equal(ui.control("className", "primary-btn voice-apply").disabled, false);
  await ui.click("className","voice-reset");
  assert.equal(ui.control("aria-label", "朗读语言").value, "ja");
  assert.equal(ui.payloads.length,0);
});

test("the panel guards changed speed, voice and partial local settings, but not an empty catalog", async () => {
  const ui = panel({...silent, enabled:true, current:ivy, pocket_voices:pocket}, false, "pet");
  await ui.settle();
  assert.deepEqual(ui.guard(), {unsaved:false, writing:false});
  await ui.change("type", "range", "1.25");
  assert.deepEqual(ui.guard(), {unsaved:true, writing:false});
  await ui.change("type", "range", String(ivy.speed));
  assert.equal(ui.guard().unsaved, false);
  await ui.click("data-pocket", "blair");
  assert.deepEqual(ui.guard(), {unsaved:true, writing:false});
  await ui.click("className", "voice-reset");
  assert.deepEqual(ui.guard(), {unsaved:false, writing:false});
  ui.windows = [];
  await ui.click("data-provider", "windows");
  assert.equal(ui.guard().unsaved, false);
  await ui.click("data-provider", "local");
  await ui.change("placeholder", "服务提供的模型名称", "local-1");
  assert.equal(ui.guard().unsaved, true);
  assert.equal(ui.control("className","primary-btn voice-apply").disabled, true);
  assert.equal(ui.payloads.length, 1);
});

test("only writes lock navigation, failed saves preserve the draft and successful retry releases it", async () => {
  const ui = panel({...silent, enabled:true, current:ivy, pocket_voices:pocket}, false, "pet");
  await ui.settle();
  ui.hold = true;
  await ui.click("data-pocket", "blair");
  assert.deepEqual(ui.guard(), {unsaved:true, writing:false});
  ui.release();
  await ui.settle();
  ui.fail = true;
  await ui.click("className", "primary-btn voice-apply");
  assert.deepEqual(ui.guard(), {unsaved:true, writing:true});
  assert.equal(ui.control("data-captions-only", true).disabled, true);
  ui.release();
  await ui.settle();
  assert.deepEqual(ui.guard(), {unsaved:true, writing:false});
  assert.match(ui.text(), /测试验证失败/);
  assert.equal(ui.initial.current.voice, "ivy");
  ui.hold = ui.fail = false;
  await ui.click("className", "primary-btn voice-apply");
  assert.deepEqual(ui.guard(), {unsaved:false, writing:false});
  assert.equal(ui.initial.current.voice, "blair");
  assert.equal(ui.deadlines.size, 0);
});

test("muting the applied voice retains a different speed draft, discarding it stays silent", async () => {
  const ui = panel({...silent, enabled:true, current:ivy, pocket_voices:pocket}, false, "pet");
  await ui.settle();
  await ui.change("type", "range", "1.3");
  ui.hold = true;
  await ui.click("data-captions-only", true);
  assert.deepEqual(ui.guard(), {unsaved:true, writing:true});
  ui.release();
  await ui.settle();
  assert.equal(ui.initial.enabled, false);
  assert.equal(ui.initial.current.speed, ivy.speed);
  assert.equal(ui.control("type", "range").value, 1.3);
  assert.deepEqual(ui.guard(), {unsaved:true, writing:false});
  await ui.click("className", "voice-reset");
  assert.deepEqual(ui.guard(), {unsaved:false, writing:false});
  assert.match(ui.text(), /仅字幕/);
  assert.equal(ui.payloads.length, 1);
  assert.equal(ui.played, 0);
  assert.equal(ui.deadlines.size, 0);
});

test("a stuck apply or captions write unlocks on timeout, then reloading checks the same role without reapplying", async () => {
  for (const mute of [false,true]) {
    const ui = panel({...silent, enabled:true, current:ivy, pocket_voices:pocket}, false, "pet");
    await ui.settle();
    await ui.change("type", "range", "1.2");
    ui.hold = true;
    if (mute) await ui.click("data-captions-only", true);
    else await ui.click("className", "primary-btn voice-apply");
    assert.equal(ui.guard().writing, true);
    assert.deepEqual([...ui.deadlines.values()], [mute ? 15000 : 120000]);
    const [expire] = ui.deadlines.keys();
    expire();
    await ui.settle();
    assert.equal(ui.signal.aborted, true);
    assert.equal(ui.deadlines.size, 0);
    assert.deepEqual(ui.guard(), {unsaved:true, writing:false});
    assert.match(ui.text(), /还不能确认/);
    ui.release();
    await ui.settle();
    // The local service might actually have committed before it lost our response.
    ui.initial = mute ? {...ui.initial, enabled:false, muted:true} : {...ui.initial, current:ui.payloads[0]};
    await ui.click("data-refresh-settings",true);
    assert.equal(ui.payloads.length, 1);
    assert.deepEqual(ui.calls.at(-1), ["GET", "one" + endpoint + "?role_id=pet"]);
    assert.equal(ui.control("type", "range").value, 1.2);
    assert.deepEqual(ui.guard(), {unsaved:mute, writing:false});
    assert.doesNotMatch(ui.text(), /还不能确认/);
    assert.match(ui.text(), mute ? /仅字幕/ : /正在使用/);
  }
});

test("an unexpected confirmation cannot replace the current voice or claim success", async () => {
  const ui = panel({...silent, enabled:true, current:ivy, pocket_voices:pocket}, false, "pet");
  await ui.settle();
  await ui.change("type", "range", "1.25");
  ui.invalidConfirmation = {...ivy, provider:"invalid"};
  await ui.click("className", "primary-btn voice-apply");
  assert.deepEqual(ui.guard(), {unsaved:true, writing:false});
  assert.match(ui.text(), /还不能确认/);
  assert.doesNotMatch(ui.text(), /语音已启用并保存/);
  assert.equal(ui.control("type", "range").value, 1.25);
});

test("a late metadata request cannot replace another role's voice and an initial timeout is retryable", async () => {
  const ui = panel({...silent, enabled:true, current:ivy, pocket_voices:pocket}, false, "pet");
  ui.holdRead = true;
  await ui.settle();
  const [expire] = ui.deadlines.keys();
  expire();
  await ui.settle();
  assert.equal(ui.readSignal.aborted, true);
  assert.match(ui.text(), /无法读取当前声线/);
  ui.holdRead = false;
  await ui.click("className", "ghost-btn");
  assert.match(ui.text(), /Pocket/);
  ui.initial = {...silent, role_id:"other"};
  await ui.switchRole("other");
  ui.releaseRead();
  await ui.settle();
  assert.equal(ui.deadlines.size, 0);
  assert.deepEqual(ui.guard(), {unsaved:false,writing:false});
  assert.doesNotMatch(ui.text(), /Pocket|Ivy|上次|当前角色已切换/);
});

test("a failed reload keeps the draft, a role switch cancels a pending recheck and forgets it", async () => {
  const ui = panel({...silent, enabled:true, current:ivy, pocket_voices:pocket}, false, "pet");
  await ui.settle();
  await ui.change("type", "range", "1.25");
  ui.staleVoice = true;
  await ui.click("data-captions-only",true);
  ui.getStatus = 503;
  await ui.click("data-refresh-settings",true);
  assert.deepEqual(ui.guard(), {unsaved:true,writing:false});
  assert.match(ui.text(), /还不能确认/);
  assert.equal(ui.control("type", "range").value, 1.25);
  ui.getStatus = undefined;
  ui.holdRead = true;
  await ui.click("data-refresh-settings",true);
  assert.equal(ui.control("className", "primary-btn voice-apply").disabled, true);
  ui.holdRead = false;
  ui.initial = {...silent, role_id:"second"};
  await ui.switchRole("second");
  assert.ok(ui.readSignal.aborted);
  ui.releaseRead();
  await ui.settle();
  assert.deepEqual(ui.guard(), {unsaved:false,writing:false});
  assert.equal(ui.control("type", "range"), undefined);
  assert.doesNotMatch(ui.text(), /Pocket|Ivy|上次|当前角色已切换/);
  assert.equal(ui.payloads.length, 1);
});

test("a stalled Windows list can be refreshed without playing a sample or replacing the current voice", async () => {
  const ui = panel({...silent, enabled:true, current:ivy, pocket_voices:pocket}, false, "pet");
  await ui.settle();
  ui.holdRead = true;
  await ui.click("data-provider", "windows");
  assert.equal(ui.control("aria-label", "刷新音色").disabled, true);
  assert.deepEqual([...ui.deadlines.values()], [20000]);
  const [expire] = ui.deadlines.keys();
  expire();
  await ui.settle();
  assert.ok(ui.readSignal.aborted);
  assert.match(ui.text(), /无法读取音色/);
  assert.equal(ui.control("aria-label", "刷新音色").disabled, false);
  assert.equal(ui.guard().unsaved, false);
  ui.holdRead = false;
  await ui.click("aria-label", "刷新音色");
  ui.releaseRead();
  await ui.settle();
  assert.equal(ui.control("aria-label", "声线").value, "local-zh");
  assert.equal(ui.guard().unsaved, true);
  assert.equal(ui.initial.current.voice, "ivy");
  assert.equal(ui.played, 0);
  assert.equal(ui.payloads.length, 0);
  assert.equal(ui.deadlines.size, 0);
});

test("bad voice settings or an unreadable list offer retry rather than a broken panel", async () => {
  for (const current of [null, {...draft, provider:"not-present"}, {...draft, speed:null}]) {
    const ui = panel({...silent, enabled:true, current}, false, "pet");
    await ui.settle();
    assert.match(ui.text(), /无法读取当前声线/);
    assert.equal(ui.calls.length,1);
    ui.initial = silent;
    await ui.click("className","ghost-btn");
    assert.match(ui.text(), /仅字幕/);
    ui.windows = [{id:"bad",language:"zh",label:{}}];
    await ui.click("data-provider","windows");
    assert.match(ui.text(), /无法读取音色/);
    assert.deepEqual(ui.guard(), {unsaved:false,writing:false});
    assert.equal(ui.payloads.length,0);
  }
});
