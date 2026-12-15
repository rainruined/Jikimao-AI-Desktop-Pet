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
  for (const kind of ["local", "gemini", "grok", "custom", "cliproxy"]) {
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

const configured = {
  base_url: ui.geminiBase, model: "test-model", local_model: false,
  api_key_masked: "configured", temperature: 0.6, use_for_background: true,
};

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
