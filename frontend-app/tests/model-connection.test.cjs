"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const ts = require("typescript");
const vm = require("node:vm");

function load(service, context = {}) {
  const src = fs.readFileSync(require.resolve("../src/services/" + service + ".ts"), "utf8");
  const { outputText } = ts.transpileModule(src, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
  });
  const exports = {};
  vm.runInNewContext(outputText, { exports, URL, ...context });
  return exports;
}

const ui = load("modelConnection");
test("provider switches keep the chosen model but clear credentials and consent", () => {
  const local = { local_model: true, base_url: "http://localhost:13000/v1", model: "my-model:4b",
    api_key: "typed", api_key_masked: "configured", use_for_background: true };
  for (const kind of ["local", "gemini", "grok", "deepseek", "custom", "cliproxy"]) {
    const next = ui.newConnection(kind, local);
    assert.equal(next.api_key, "");
    assert.equal(next.use_for_background, false);
    assert.equal(next.local_model, kind === "local");
    assert.equal(ui.connectionKind(next.base_url, next.local_model), kind);
    assert.equal(next.model === local.model, kind === "local");
  }
  assert.equal(ui.newConnection("local", local, ui.localPresets[1].url).model, "");
  assert.equal(ui.newConnection("local", { base_url: ui.geminiBase }).base_url, ui.localPresets[0].url);
});

test("a typed proxy URL also triggers the separate risk screen", () => {
  const c = ui.newConnection("cliproxy", {base_url: ui.geminiBase, api_key: "example"});
  assert.equal(c.base_url, ui.cliProxyBase);
  assert.equal(ui.connectionKind(c.base_url + "/", false), "cliproxy");
  assert.equal(c.model, ui.cliProxyModel);
  assert.equal(c.api_key, "");
  assert.equal(c.use_for_background, false);
  assert.ok(!c.cliproxy_acknowledged);
});

test("DeepSeek accepts its two official roots without inheriting keys, tools or voice", () => {
  const before = { role_id:"sample", active_role_id:"sample",connection_revision:"old", base_url:ui.grokBase,
    grok_dual:true,grok_voice:true,local_model:false,model:"grok-4.7",api_key_masked:"configured",use_for_background:true };
  const choice = ui.changeDestination(ui.editConnection(before), before, "deepseek");
  assert.equal(choice.base_url,"https://api.deepseek.com");
  assert.equal(choice.model,"deepseek-flash");
  assert.equal(choice.use_for_background,false);
  assert.ok(ui.validateModelSettings(choice,before,true));
  assert.equal(ui.validateModelSettings({...choice,api_key:"fixture"},before,true),"");
  const body = ui.modelPayload(choice);
  assert.equal(body.role_id, "sample");
  assert.ok(!body.api_key && !("grok_voice" in body) && !("grok_dual" in body));
  for (const base_url of [choice.base_url, choice.base_url+"/v1"]) {
    const saved = {...before,base_url, model:"custom-version"};
    const current = ui.editConnection(saved);
    assert.equal(ui.connectionKind(base_url+"/",false),"deepseek");
    assert.equal(current.model,"custom-version");
    assert.equal(ui.matchesKey(current,saved),true);
    assert.equal(ui.modelPayload(current).base_url,base_url);
  }
  assert.equal(ui.connectionKind(choice.base_url+".example.org",false),"custom");
});

const configured = {
  base_url: ui.geminiBase, model: "test-model", local_model: false,
  api_key_masked: "configured", temperature: 0.6, use_for_background: true,
};

test("Gemini shortcuts preserve custom model names, keys and active character until explicitly changed", () => {
  const current = {...configured, role_id: "cat"};
  const draft = {...ui.editConnection(current), api_key: "fixture"};
  assert.equal(ui.newConnection("gemini", current).model, "test-model");
  assert.equal(ui.newConnection("gemini", null).model, "gemini-3.8-flash");
  assert.equal(ui.geminiPresets.map(x => x.id).join(","), "gemini-3.8-flash,gemini-helium");
  for (const model of [...ui.geminiPresets.map(x => x.id), "gemini-manual"]) {
    const payload = ui.modelPayload({...draft, model});
    assert.equal(payload.base_url, ui.geminiBase);
    assert.equal(payload.role_id, "cat");
    assert.equal(payload.model, model);
    assert.equal(payload.api_key, "fixture");
  }
  assert.equal(draft.model, "test-model");
});

test("a newly saved character gets a usable draft but no inherited connection", () => {
  const fresh = {base_url:ui.geminiBase, model:"", role_id:"new-role", local_model:false, active_role_id:"cat",
    api_key_masked:"", connection_revision:"new-1", grok_dual:false, needs_key:true};
  const draft = ui.editConnection(fresh);
  assert.equal(fresh.model, "");
  assert.equal(draft.model, ui.geminiPresets[0].id);
  assert.equal(draft.api_key, "");
  assert.equal(draft.remember_key, false);
  assert.match(ui.validateModelSettings(draft, fresh, true), /密钥/);
  const grok = ui.changeDestination(draft, fresh, "grok");
  const payload = ui.modelPayload({...grok, api_key:"fixture"});
  assert.equal(payload.role_id, "new-role");
  assert.equal(payload.active_role_id, "cat");
  assert.equal(payload.connection_revision, "new-1");
  assert.equal(payload.model, "grok-4.7");
  assert.equal(payload.grok_dual, true);
  assert.equal(payload.grok_voice, false);
});

test("dual Grok mode follows one role and only applies to xAI 4.7", () => {
  for (const model of ["grok-4.7", "grok-4.7-latest"]) {
    const saved = {...configured, base_url:ui.grokBase, model, role_id:"bat", grok_dual:false};
    const draft = ui.editConnection(saved);
    assert.equal(ui.modelPayload(draft).grok_dual, false);
    assert.equal(ui.modelPayload({...draft, grok_dual:true}).grok_dual, true);
    const other = ui.editConnection({...saved, role_id:"bat2", grok_dual:undefined});
    assert.equal(ui.modelPayload(other).grok_dual, true);
    assert.equal(ui.modelPayload(draft).grok_dual, false);
    const changed = ui.changeDestination({...draft, api_key:"discard"}, saved, "gemini");
    assert.equal(changed.api_key, "");
    assert.equal(ui.changeDestination(changed, saved, "grok").grok_dual, false);
    for (const obj of [changed, {...draft, model:"grok-4.3"}, {...draft, model:"grok-4.7-beta"},
      {...draft, local_model:true}, {...draft, base_url:"https://other.example.org/v1"}]) {
      assert.equal(ui.supportsGrokDual(obj), false);
      assert.equal(Object.hasOwn(ui.modelPayload(obj), "grok_dual"), false);
    }
  }
});

test("Grok Voice is opt-in for every role and independent of model, dual mode and background access", () => {
  for (const model of ["grok-4.7", "grok-4.7-latest", "grok-4.3", "manual"]) {
    for (const role_id of ["cat", "bat"]) {
      const config = {...configured, base_url:ui.grokBase, model, role_id, active_role_id:"cat",
        connection_revision:"saved-" + role_id, grok_dual:false, use_for_background:false};
      const draft = ui.editConnection(config);
      assert.equal(draft.grok_voice, false);
      assert.equal(ui.editConnection({...config, grok_voice:"true"}).grok_voice, false);
      const payload = ui.modelPayload({...draft, grok_voice:true});
      assert.equal(payload.grok_voice, true);
      assert.equal(payload.role_id, role_id);
      assert.equal(payload.active_role_id, "cat");
      assert.equal(payload.connection_revision, config.connection_revision);
      assert.equal(payload.use_for_background, false);
      assert.equal(payload.grok_dual, ui.supportsGrokDual(draft) ? false : undefined);
      const saved = ui.editConnection({...config, grok_voice:true});
      assert.equal(saved.grok_voice, true);
      assert.equal(ui.modelPayload({...saved, grok_voice:false, grok_dual:true}).grok_voice, false);
    }
  }
});

test("only the official xAI destination can submit the Grok Voice preference", () => {
  const current = {...configured, base_url:ui.grokBase, model:"grok-4.3", grok_voice:true};
  const draft = ui.editConnection(current);
  assert.equal(ui.newConnection("grok", null).grok_voice, false);
  assert.equal(ui.editConnection({...current, model:""}).grok_voice, false);
  for (const kind of ["gemini", "local", "cliproxy", "custom"]) {
    const next = ui.changeDestination(draft, current, kind);
    assert.equal(next.grok_voice, false);
    const payload = ui.modelPayload({...next, grok_voice:true, cliproxy_acknowledged:true});
    assert.equal(Object.hasOwn(payload, "grok_voice"), false);
  }
  for (const obj of [{...draft, local_model:true}, {...draft, base_url:ui.grokBase + "/other"}]) {
    assert.equal(Object.hasOwn(ui.modelPayload(obj), "grok_voice"), false);
  }
});

test("separate character drafts keep their own model, storage choice and masked key", () => {
  const cat = {...configured, role_id: "cat", can_remember_key: true, remember_key: true};
  const bat = {...cat, role_id: "bat", model: "custom-model", api_key_masked: "", remember_key: false};
  const draft = ui.editConnection(cat);
  assert.equal(draft.api_key, "");
  assert.equal(ui.modelPayload(draft).role_id, "cat");
  assert.equal(ui.modelPayload(draft).remember_key, true);
  assert.equal(ui.modelPayload({...draft, remember_key: false}).remember_key, false);
  assert.match(ui.validateModelSettings(draft, {...cat, invalid_connection: true}, true), /connections\.local\.json/);
  assert.equal(ui.matchesKey(draft, {...bat, api_key_masked: "configured"}), false);
  assert.match(ui.validateModelSettings({...draft, api_key: "fixture"}, bat, true), /角色/);
  const other = ui.editConnection(bat);
  assert.equal(other.model, "custom-model");
  assert.equal(other.remember_key, false);
  assert.equal(other.api_key, "");
  assert.match(ui.validateModelSettings(other, bat, true), /密钥/);
  const disabled = ui.editConnection({...cat, can_remember_key: false});
  assert.equal(disabled.remember_key, false);
  const custom = {...draft, base_url: "https://example.org/v1"};
  assert.match(ui.validateModelSettings(custom, cat, false), /密钥/);
  assert.match(ui.validateModelSettings({...custom, base_url: "http://example.org/v1"}, cat, false), /HTTPS/);
  const legacy = ui.modelPayload(ui.editConnection(configured));
  assert.equal("role_id" in legacy, false);
  assert.equal("remember_key" in legacy, false);
});

test("provider changes stay bound to the same role but reset keys and storage", () => {
  const current = {...configured, role_id: "grokchan", remember_key: true, can_remember_key: true};
  const draft = {...ui.editConnection(current), api_key: "fixture"};
  for (const kind of ["grok", "cliproxy", "custom", "local", "gemini"]) {
    const fresh = ui.changeDestination(draft, current, kind);
    assert.equal(fresh.role_id, current.role_id);
    assert.equal(fresh.remember_key, false);
    assert.equal(fresh.api_key, "");
    assert.equal(fresh.use_for_background, false);
    if (kind === "cliproxy") {
      assert.throws(() => ui.modelPayload(fresh));
      const confirmed = ui.modelPayload({...fresh, cliproxy_acknowledged: true, remember_key: true});
      assert.equal(confirmed.remember_key, false);
      assert.equal(confirmed.role_id, current.role_id);
    }
  }
  assert.equal(ui.newConnection("grok", current).model, "grok-4.7");
  assert.equal(ui.newConnection("grok", {...current, base_url: ui.grokBase, model: "grok-4.6"}).model, "grok-4.6");
});

test("local model discovery and saves reject stale roles without a retry", async () => {
  const bodies = [];
  const api = load("api", {fetch: async (_url, init) => {
    bodies.push(JSON.parse(init.body));
    if (bodies.length < 3) return {ok: false, status: 409};
    return {ok: true, status: 200, json: async () => ({role_id: "cat"})};
  }});
  const base = "http://127.0.0.1:12493";
  const role = {...configured, role_id: "bat"};
  const payload = ui.modelPayload(ui.editConnection(role));
  await assert.rejects(api.fetchLocalModels(base, ui.localPresets[0].url, "", new AbortController().signal, role.role_id),
    api.RoleChanged);
  await assert.rejects(api.updateLLMConfig(base, payload), api.RoleChanged);
  await assert.rejects(api.updateLLMConfig(base, payload), api.RoleChanged);
  assert.deepEqual(bodies.map(x => x.role_id), ["bat", "bat", "bat"]);
});

test("an inactive pet keeps its target, desktop owner and revision when changing providers", async () => {
  const role = {...configured, role_id: "bat", active_role_id: "cat", connection_revision: "batch-7",
    key_storage: "protected", can_remember_key: true, remember_key: true};
  const before = {...ui.editConnection(role), api_key: "discard-me", use_for_background: true};
  const next = ui.changeDestination(before, role, "local");
  const payload = ui.modelPayload({...next, model:"fixture"});
  assert.equal(payload.api_key, undefined);
  assert.equal(payload.remember_key, false);
  assert.equal(payload.use_for_background, false);
  assert.equal(payload.role_id, "bat");
  assert.equal(payload.active_role_id, "cat");
  assert.equal(payload.connection_revision, "batch-7");
  assert.match(ui.validateModelSettings(before, {...role, connection_revision:"batch-8"}, false), /切换/);
  const seen = [];
  const api = load("api", {fetch: async (url, init) => {
    seen.push([url,init.body && JSON.parse(init.body)]);
    return {ok:true, status:200, json:async()=>({...role, models:["fixture"]})};
  }});
  const base="http://127.0.0.1:12493";
  await api.fetchLLMConfig(base, undefined, "bat", "cat");
  assert.ok(seen[0][0].endsWith("/llm-config?role_id=bat"));
  await api.fetchLocalModels(base, next.base_url, "", new AbortController().signal, next.role_id, before);
  assert.equal(seen[1][1].connection_revision, "batch-7");
  assert.equal(seen[1][1].active_role_id, "cat");
  assert.equal(seen[1][1].role_id, "bat");
  assert.equal(JSON.stringify(seen).includes("discard-me"), false);
  await assert.rejects(api.fetchLLMConfig(base, undefined, "cat", "cat"), api.RoleChanged);
  await assert.rejects(api.fetchLLMConfig(base, undefined, "bat", "dog"), api.RoleChanged);
  await assert.rejects(api.updateLLMConfig(base,{...payload, active_role_id:"dog"}), api.RoleChanged);
});

test("switching services or editing an address always discards typed keys and grants", () => {
  const edited = {...ui.editConnection(configured), api_key: "typed", cliproxy_acknowledged: true};
  for (const [kind, url] of [["custom", "https://example.org/v1"], ["custom", "https://other.example.org/v1"],
    ["local", ui.localPresets[1].url], ["gemini"], ["cliproxy"], ["grok"]]) {
    const draft = ui.changeDestination(edited, configured, kind, url);
    assert.equal(draft.api_key, "");
    assert.equal(draft.use_for_background, false);
    assert.equal(draft.cliproxy_acknowledged, false);
    assert.equal(ui.matchesKey(draft, configured), kind === "gemini");
    assert.equal(draft.temperature, 0.6);
  }
});

test("a proxy requires fresh acknowledgement and never receives a background grant", () => {
  const current = {...configured, base_url: ui.cliProxyBase, cliproxy_acknowledged: true};
  const draft = ui.editConnection(current);
  assert.equal(draft.use_for_background, false);
  assert.match(ui.validateModelSettings(draft, current, true), /风险/);
  assert.throws(() => ui.modelPayload(draft), /风险/);
  const consent = {...draft, cliproxy_acknowledged: true, use_for_background: true};
  assert.equal(ui.validateModelSettings(consent, current, true), "");
  const payload = ui.modelPayload(consent);
  assert.equal(payload.use_for_background, false);
  assert.equal(payload.cliproxy_acknowledged, true);
  assert.equal(payload.local_model, false);
  assert.equal(payload.api_key, undefined);
  const switched = ui.changeDestination(consent, current, "local");
  assert.equal("cliproxy_acknowledged" in ui.modelPayload(switched), false);
});

test("portable cloud settings require a safe URL and a key belonging to that service", () => {
  const draft = ui.editConnection(configured);
  assert.equal(ui.validateModelSettings(draft, configured, true), "");
  assert.equal(ui.modelPayload(draft).api_key, undefined);
  const other = {...draft, base_url: "https://chat.example.org/v1"};
  assert.match(ui.validateModelSettings(other, configured, true), /密钥/);
  const ready = {...other, api_key: "  example  "};
  assert.equal(ui.validateModelSettings(ready, configured, true), "");
  assert.equal(ui.modelPayload(ready).api_key, "example");
  for (const base_url of ["http://chat.example.org/v1", "https://a.invalid/v1?x=value",
    "https://user@a.invalid/v1", "https://a.invalid/v1#fragment", "https://localhost:1234/v1",
    "https://127.1:11434/v1", "https://[::1]:11434/v1", "http://localhost:8317/v1",
    "https://chat.example.org/../v1", "https://chat.example.org:0/v1", "https://chat.example.org:8317/"]) {
    assert.ok(ui.validateModelSettings({...ready, base_url}, configured, true), base_url);
  }
});

test("service error bodies are never displayed as configuration hints", async () => {
  const api = load("api", {fetch: async () => ({
    ok: false, status: 502, json: async () => ({detail: "sensitive-example"}),
  })});
  await assert.rejects(api.fetchLocalModels("http://127.0.0.1:1234", ui.localPresets[1].url, "example",
    new AbortController().signal), error => !error.message.includes("sensitive-example"));
  await assert.rejects(api.updateLLMConfig("http://127.0.0.1:1234", ui.editConnection(configured)),
    error => !error.message.includes("sensitive-example"));
});

test("local selection accepts loopback only and reserves CLIProxy", () => {
  for (const {url} of ui.localPresets) assert.equal(ui.localAddressError(url), "");
  for (const url of ["https://localhost:1234", "http://[::1]:4444/v1", "http://127.0.0.1:8080/api/v1/"]) {
    assert.equal(ui.localAddressError(url), "");
  }
  for (const url of [ui.geminiBase, "http://localhost", "http://localhost:65536",
    "http://127.0.0.1:1200@other:1234", "http://localhost:1234/../v1", "http://[::1]:1234/v1?key=1"]) {
    assert.ok(ui.localAddressError(url));
  }
  assert.match(ui.localAddressError("http://127.0.0.1:8317/v1"), /CLIProxy/);
});

test("catalog and configuration go through the application backend", async () => {
  const requests = [];
  const api = load("api", {fetch: async (url, init) => {
    requests.push({url, body: JSON.parse(init.body), signal: init.signal});
    return { ok: true, json: async () => ({models: ["a", 42, "b"]}) };
  }});
  const host = "http://127.0.0.1:12493";
  const signal = new AbortController().signal;
  const local = ui.newConnection("local", null);
  const names = await api.fetchLocalModels(host, local.base_url, "", signal);
  assert.equal(names.join(","), "a,b");
  assert.equal(requests[0].url, host + "/api/jkm/local-models");
  assert.equal(requests[0].signal, signal);
  assert.deepEqual(requests[0].body, {base_url: local.base_url});
  await api.updateLLMConfig(host, {...local, model: "manual:latest"});
  await api.updateLLMConfig(host, ui.newConnection("gemini", null));
  assert.equal(requests[1].url, host + "/api/jkm/llm-config");
  assert.equal(requests[1].body.local_model, true);
  assert.equal(requests[1].body.model, "manual:latest");
  assert.equal(requests[2].body.local_model, false);
});
