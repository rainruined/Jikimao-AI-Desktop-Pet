const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const ts = require("typescript");
const vm = require("node:vm");

const { outputText } = ts.transpileModule(fs.readFileSync(require.resolve("../src/services/api.ts"), "utf8"), {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
});

for (const [name, route, key] of [
  ["fetchGallery", "gallery", "images"],
  ["fetchRecentMessages", "recent-messages", "messages"],
]) {
  test(name + " sends the expected character and rejects stale or unowned data", async () => {
    const api = {}, calls = [];
    const data = { [key]: [{ name: "fixture" }] };
    let status = 200;
    vm.runInNewContext(outputText, { exports: api, fetch: async (url, options) => {
      calls.push({ url, cache: options.cache });
      return { status, ok: status === 200, json: async () => data };
    } });
    assert.equal(await api[name]("/local"), data[key]);
    assert.deepEqual(calls[0], { url: "/local/api/jkm/" + route + "?limit=60", cache: "no-store" });
    await assert.rejects(api[name]("/local", 15, "second role"), api.RoleChanged);
    assert.equal(calls[1].url, "/local/api/jkm/" + route + "?limit=15&role_id=second%20role");
    data.role_id = "second role";
    assert.equal(await api[name]("/local", 15, "second role"), data[key]);
    await assert.rejects(api[name]("/local", 15, "first"), api.RoleChanged);
    status = 409;
    await assert.rejects(api[name]("/local"), api.RoleChanged);
  });
}
