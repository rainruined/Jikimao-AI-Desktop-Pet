"use strict";
// Compile the actual onboarding decisions with no browser, backend, network or account.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const test = require("node:test");
const ts = require("typescript");
const vm = require("node:vm");

function load(name, modules = {}) {
  const input = fs.readFileSync(require.resolve("../src/services/" + name + ".ts"), "utf8");
  const { outputText } = ts.transpileModule(input, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
  });
  const exports = {};
  vm.runInNewContext(outputText, { exports, URL, setTimeout, clearTimeout, require: id => modules[id] });
  return exports;
}

const providers = load("modelConnection");
const { awaitSetup, SetupTimeout, setupConnection, setupPayload, validateConnection, mainRole, setupRole } =
  load("welcomeSetup", { "./modelConnection": providers });

test("a hung backend releases the wizard, late replies cannot finish a newer step", async () => {
  let resolve;
  const hanging = new Promise(done => { resolve = done; });
  const result = awaitSetup(hanging, 10);
  await assert.rejects(result, SetupTimeout);
  resolve("old response");
  assert.equal(await awaitSetup(Promise.resolve("new response")), "new response");
  await assert.rejects(result, SetupTimeout);
  await assert.rejects(awaitSetup(Promise.reject(new Error("offline"))), /offline/);
});

test("API presets have a fixed destination and never grant background access", () => {
  for (const service of ["gemini", "grok"]) {
    const draft = setupConnection(service, "https://other.example.org/v1");
    assert.equal(draft.base_url, providers[service + "Base"]);
    assert.ok(validateConnection(draft));
    draft.api_key = "  fixture  ";
    draft.use_for_background = true;
    const payload = setupPayload(draft);
    assert.equal(payload.api_key, "fixture");
    assert.equal(payload.local_model, false);
    assert.equal(payload.use_for_background, false);
    assert.equal(Object.hasOwn(payload, "cliproxy_acknowledged"), false);
    assert.throws(() => setupPayload({ ...draft, base_url: "https://other.example.org/v1" }));
  }
});

test("custom cloud requests cannot be used to submit keys to a local proxy or a URL with credentials", () => {
  const custom = setupConnection("custom", "https://chat.example.org/v1");
  const draft = { ...custom, api_key: "fixture", model: "example" };
  assert.equal(setupPayload(draft).base_url, custom.base_url);
  for (const base_url of [
    providers.cliProxyBase, "https://localhost:1234/v1", "https://[::1]:1234/v1",
    "https://example.org:8317/v1", "https://example.org/v1?key=fixture",
    "https://user@example.org/v1", "http://example.org/v1", "https://other.example.org/../v1",
  ]) assert.throws(() => setupPayload({ ...draft, base_url }), base_url);
});

test("fresh CLIProxy selection always requires a separate risk confirmation", () => {
  const proxy = setupConnection("cliproxy", "https://other.example.org");
  assert.equal(proxy.base_url, providers.cliProxyBase);
  assert.equal(proxy.acknowledged, false);
  assert.throws(() => setupPayload(proxy), /风险/);
  proxy.acknowledged = true;
  proxy.api_key = "fixture";
  const payload = setupPayload(proxy);
  assert.equal(payload.cliproxy_acknowledged, true);
  assert.equal(payload.use_for_background, false);
  assert.equal(payload.local_model, false);
  assert.throws(() => setupPayload({ ...proxy, base_url: "http://127.0.0.1:8317/other" }));
  for (const service of ["cliproxy", "gemini", "custom", "local"]) {
    const fresh = setupConnection(service);
    assert.equal(fresh.acknowledged, false);
    assert.equal(fresh.api_key, "");
    assert.equal(fresh.use_for_background, false);
  }
});

test("local model selection requires a model name and only accepts the loopback computer", () => {
  for (const { url } of providers.localPresets) {
    const draft = setupConnection("local", url);
    assert.throws(() => setupPayload(draft), /模型/);
    draft.model = " local:demo ";
    const payload = setupPayload(draft);
    assert.equal(payload.model, "local:demo");
    assert.equal(payload.local_model, true);
    assert.equal(payload.api_key, undefined);
    assert.equal(payload.use_for_background, false);
    for (const base_url of [providers.cliProxyBase, "https://other.example.org/v1"])
      assert.throws(() => setupPayload({ ...draft, base_url }));
  }
});

test("a blank first profile uses the template and reopening cannot edit a secondary role", () => {
  const role = { id: "cat", name: "猫", selected: "orbit", models: ["orbit"], persona: "" };
  const catalog = { owner: "cat", active: "cat", roles: [role], default_address: "ご主人様" };
  assert.equal(mainRole(catalog), role);
  assert.equal(setupRole(role, " ", "\n"), undefined);
  assert.equal(mainRole({ ...catalog, active: "other" }), undefined);
  assert.equal(mainRole({ ...catalog, roles: [] }), undefined);
  const changed = setupRole(role, " 伙伴 ", " 熟悉天文 ");
  assert.equal(changed.address_as, "伙伴");
  assert.equal(changed.persona, "熟悉天文");
  assert.equal(changed.selected, role.selected);
  assert.equal(changed.models, role.models);
  assert.equal(setupRole(changed, "伙伴", "熟悉天文"), undefined);
  assert.equal(setupRole(changed, "", "").address_as, "");
  assert.equal(role.persona, "");
  assert.throws(() => setupRole(role, "称\n呼", ""));
  assert.throws(() => setupRole(role, "称".repeat(25), ""));
  assert.throws(() => setupRole(role, "", "字".repeat(6001)));
});
