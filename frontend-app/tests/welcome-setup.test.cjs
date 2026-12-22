"use strict";
// Compile the actual onboarding decisions with no browser, backend, network or account.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const test = require("node:test");
const ts = require("typescript");
const vm = require("node:vm");

function load(name, modules = {}, context = {}) {
  const input = fs.readFileSync(require.resolve("../src/services/" + name + ".ts"), "utf8");
  const { outputText } = ts.transpileModule(input, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
  });
  const exports = {};
  vm.runInNewContext(outputText, { exports, URL, setTimeout, clearTimeout, ...context, require: id => modules[id] });
  return exports;
}

const providers = load("modelConnection");
const { awaitSetup, SetupTimeout, hasSetupConnection, setupConnection, setupPayload, setupProvider,
  validateConnection, mainRole, sameSetupProfile, setupRole, newSetupProfile, setupNameTaken, suggestSetupName } =
  load("welcomeSetup", { "./modelConnection": providers, "./studio": load("studio") });

test("new characters use editable filenames and a distinct name even for an existing model", () => {
  const existing = [{ name: "Mio" }, { name: "MIO 2" }];
  assert.equal(suggestSetupName("Mio.model3.json", existing, "New"), "Mio 3");
  assert.equal(suggestSetupName("\u200f \n", existing, "New"), "New");
  assert.equal(suggestSetupName("雪🌙", existing, "New"), "雪🌙");
  assert.equal(setupNameTaken("  mio ", existing), true);
  const long = "雨".repeat(31) + "🌙";
  assert.equal(suggestSetupName(long, [], "New"), "雨".repeat(31));
  assert.equal(suggestSetupName(long, [{ name: "雨".repeat(31) }], "New"), "雨".repeat(30) + " 2");
});

test("the welcome draft never edits another profile or carries over its outfits", () => {
  const built = newSetupProfile("  Mio ", "\n  ", "import-1", "A friend on the desktop.");
  assert.deepEqual(JSON.parse(JSON.stringify(built)), {
    id: "", name: "Mio", address_as: "", persona: "A friend on the desktop.",
    models: ["import-1"], selected: "import-1",
  });
  built.models.push("unrelated");
  const next = newSetupProfile("Rain", "  A DJ.\n", "import-2", "Fallback");
  assert.equal(next.persona, "A DJ.");
  assert.equal(next.models.join(), "import-2");
});

test("the shared picker sends only an explicit file or folder selection to local import", async () => {
  const choices = [null, "D:/example/Sample.model3.json", "D:/example/One.zip", "D:/example/Rig"];
  const seen = [], requests = [];
  const { pickLive2D } = load("studio", {}, {
    window: { petApi: { async selectLive2D(folder) { seen.push(folder); return choices.shift(); } } },
    fetch: async (url, options) => {
      requests.push({ url, body: JSON.parse(options.body) });
      return { ok: true, json: () => ({ item: { name: "sample" }, reused: true }) };
    },
  });
  const base = "http://127.0.0.1:2010";
  assert.equal(await pickLive2D(base, false), undefined);
  assert.equal(requests.length, 0);
  for (const folder of [false, false, true]) assert.equal((await pickLive2D(base, folder)).item.name, "sample");
  assert.deepEqual(seen, [false, false, false, true]);
  assert.deepEqual(requests.map(r => r.body), [{path:"D:/example/Sample.model3.json"}, {path:"D:/example/One.zip"}, {path:"D:/example/Rig"}]);
  assert.ok(requests.every(r => r.url === base + "/api/jkm/studio/import"));
});

test("the DeepSeek wizard uses the declared provider and keeps an older /v1 endpoint intact", () => {
  const current = {role_id:"user", active_role_id:"user",connection_revision:"v1",
    base_url:providers.deepseekBase+"/v1", model:"deepseek-v4-pro",api_key_masked:"configured"};
  assert.equal(setupProvider(current), "deepseek");
  const draft=setupConnection("deepseek",undefined,current);
  assert.equal(draft.api_key,"");
  assert.ok(validateConnection(draft));
  assert.equal(setupPayload({...draft,api_key:"fixture"}).base_url,current.base_url);
  assert.equal(setupPayload({...draft,api_key:"fixture"}).model,current.model);
  assert.ok(validateConnection({...draft,api_key:"fixture",base_url:providers.grokBase}));
});

test("a returning character can keep a usable connection without replacing settings or guessing a key", () => {
  const current = Object.freeze({
    role_id: "bat", active_role_id: "bat", connection_revision: "v1",
    base_url: providers.grokBase, model: "grok-4.7", api_key_masked: "configured",
    remember_key: true, use_for_background: true, grok_voice: true,
  });
  assert.equal(hasSetupConnection(current), true);
  assert.equal(hasSetupConnection(undefined), false);
  for (const change of [
    { needs_key: true }, { invalid_connection: true }, { active_role_id: "cat" },
    { base_url: "" }, { model: " " }, { api_key_masked: "" }, { needs_proxy_ack: true },
  ]) assert.equal(hasSetupConnection({ ...current, ...change }), false);
  const replacement = setupConnection("gemini", undefined, current);
  const payload = setupPayload({ ...replacement, api_key: "new" });
  assert.equal(payload.role_id, "bat");
  assert.equal(payload.active_role_id, "bat");
  assert.equal(payload.connection_revision, "v1");
  assert.equal(payload.remember_key, false);
  assert.equal(payload.use_for_background, false);
  assert.equal(Object.hasOwn(payload, "grok_voice"), false);
});

test("a local service can run keyless, while a paused proxy needs a fresh decision", () => {
  const local = { local_model: true, base_url: providers.localPresets[0].url, model: "on-device" };
  assert.equal(hasSetupConnection(local), true);
  assert.equal(hasSetupConnection({ ...local, needs_key: true }), false);
  const proxy = { base_url: providers.cliProxyBase, model: providers.cliProxyModel };
  assert.equal(hasSetupConnection(proxy), false);
  assert.equal(hasSetupConnection({ ...proxy, needs_proxy_ack: true }), false);
  assert.equal(hasSetupConnection({ ...proxy, needs_proxy_ack: false }), true);
});

test("profile save checks the latest role, wardrobe, address and persona before reactivating it", () => {
  const owner = { id: "cat", name: "Cat", selected: "normal", models: ["normal", "small"], persona: "" };
  const fresh = { owner: "cat", active: "cat", roles: [{...owner, address_as: "", models: [...owner.models]}] };
  assert.equal(sameSetupProfile(owner, fresh), true);
  assert.equal(sameSetupProfile(owner, { ...fresh, active: "bat" }), false);
  assert.equal(sameSetupProfile(owner, { ...fresh, roles: [] }), false);
  for (const change of [
    { id: "alternate" }, { name: "Different" }, { address_as: "buddy" }, { persona: "new" },
    { selected: "small" }, { models: ["normal"] }, { models: ["small", "normal"] },
  ]) assert.equal(sameSetupProfile(owner, { ...fresh, roles: [{ ...owner, ...change }] }), false);
});

test("the setup wizard keeps the active character's provider and requires fresh proxy consent", () => {
  const config = {
    role_id: "bat", base_url: providers.grokBase, model: "grok-4.6", can_remember_key: true,
    api_key_masked: "configured", remember_key: true, use_for_background: true,
  };
  assert.equal(setupProvider(config), "grok");
  const draft = setupConnection("grok", undefined, config);
  assert.equal(draft.role_id, "bat");
  assert.equal(draft.model, "grok-4.6");
  assert.equal(draft.api_key, "");
  assert.equal(draft.remember_key, false);
  const payload = setupPayload({...draft, api_key: "fixture", remember_key: true});
  assert.equal(payload.role_id, "bat");
  assert.equal(payload.remember_key, true);
  assert.equal(payload.use_for_background, false);
  const proxy = setupConnection("cliproxy", undefined, config);
  assert.throws(() => setupPayload(proxy));
  const confirmed = setupPayload({...proxy, remember_key: true, acknowledged: true});
  assert.equal(confirmed.role_id, "bat");
  assert.equal(confirmed.remember_key, false);
  assert.equal(setupProvider({...config, base_url: providers.cliProxyBase}), "gemini");
  assert.equal(setupConnection("grok").model, "grok-4.7");
});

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

test("setup preserves the character's Grok dual preference without sharing it across services", () => {
  const fresh = setupConnection("grok");
  assert.equal(setupPayload({...fresh, api_key:"fixture"}).grok_dual, true);
  const saved = setupConnection("grok", undefined, {...fresh, role_id:"bat", grok_dual:false});
  assert.equal(setupPayload({...saved, api_key:"fixture"}).grok_dual, false);
  assert.equal(Object.hasOwn(setupPayload({...saved, api_key:"fixture", model:"grok-other"}), "grok_dual"), false);
});

test("setup never opts in to Grok Voice and retains a saved choice only on xAI", () => {
  const fresh = setupConnection("grok");
  assert.equal(setupPayload({...fresh, api_key:"fixture"}).grok_voice, false);
  const config = {...fresh, role_id:"bat", grok_voice:true};
  const saved = setupConnection("grok", undefined, config);
  assert.equal(setupPayload({...saved, api_key:"fixture"}).grok_voice, true);
  const other = setupConnection("gemini", undefined, config);
  assert.equal(Object.hasOwn(setupPayload({...other, api_key:"fixture"}), "grok_voice"), false);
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
