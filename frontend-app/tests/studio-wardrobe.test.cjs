"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const test = require("node:test");
const ts = require("typescript");

const lib = {};
vm.runInNewContext(ts.transpileModule(fs.readFileSync(require.resolve("../src/services/studio.ts"), "utf8"), {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
}).outputText, { exports: lib });

const cat = { id: "cat", models: ["normal", "chibi"], selected: "normal" };
const grok = { id: "grok", models: ["dress"], selected: "dress" };
const models = ["dress", "chibi", "spare", "normal"].map(name => ({ name }));
const catalog = { active: cat.id, owner: cat.id, roles: [cat, grok], models };
const names = items => Array.from(items, m => m.name);

test("address placeholders use the edited character's language without saving the fallback", () => {
  const data = { ...catalog, default_address: "ご主人様", default_addresses: { cat: "ご主人様", grok: "Master" } };
  assert.equal(lib.defaultAddressFor(data, grok.id), "Master");
  assert.equal(lib.defaultAddressFor({ ...data, active: grok.id, default_address: "Master" }, cat.id), "ご主人様");
  assert.equal(lib.defaultAddressFor(data, lib.newRole().id), "");
  assert.equal(lib.defaultAddressFor(data, "unknown"), "");
  assert.equal(lib.defaultAddressFor(data, "constructor"), "");
  assert.equal(lib.defaultAddressFor({ ...catalog, default_address: "ご主人様" }, grok.id), "");
  assert.equal(lib.defaultAddressFor({ ...catalog, default_address: "ご主人様" }, cat.id), "ご主人様");
  const blank = { ...grok, address_as: "", persona: "fixture" };
  assert.equal(lib.roleForSave(data, lib.roleDraft(data, blank)).address_as, "");
});

test("the preview and carousel follow the edited character, not global install order or active character", () => {
  assert.deepEqual(names(lib.wardrobeFor(models, grok.models)), ["dress"]);
  assert.deepEqual(names(lib.wardrobeFor(models, cat.models)), ["normal", "chibi"]);
  assert.deepEqual(names(lib.wardrobeFor(models, ["missing", "dress", "dress"])), ["dress"]);
  assert.deepEqual(names(lib.wardrobeFor(models, ["missing"])), []);
  assert.deepEqual(names(lib.unassignedOutfits(catalog, grok)), ["spare"]);
});

test("a new character starts empty, can claim an unassigned outfit and only sees its own imports", () => {
  const draft = lib.newRole();
  assert.equal(draft.selected, "");
  assert.deepEqual(names(lib.wardrobeFor(models, draft.models)), []);
  assert.deepEqual(names(lib.unassignedOutfits(catalog, draft)), ["spare"]);
  const linked = lib.moveTo(draft, "spare");
  const imported = lib.moveTo(linked, "new");
  const updated = { ...catalog, models: [...models, {name: "new"}] };
  assert.deepEqual(names(lib.wardrobeFor(updated.models, imported.models)), ["spare", "new"]);
  assert.equal(imported.selected, "new");
  assert.deepEqual(names(lib.unassignedOutfits(updated, imported)), []);
  assert.deepEqual(names(lib.unassignedOutfits(updated, cat)), ["spare", "new"]);
});

test("explicitly shared outfits remain linked to each saved character until removed separately", () => {
  const shared = { ...grok, models: ["dress", "chibi", "spare"] };
  const db = { ...catalog, roles: [cat, shared] };
  assert.deepEqual(names(lib.wardrobeFor(models, shared.models)), ["dress", "chibi", "spare"]);
  assert.deepEqual(names(lib.unassignedOutfits(db, grok)), ["spare"]);
  assert.deepEqual(names(lib.unassignedOutfits(db, lib.newRole())), []);
  assert.deepEqual(names(lib.wardrobeFor(models, cat.models)), ["normal", "chibi"]);
});

test("the starter picker accepts only the installed public runtime paths and the packaged lightweight renderer", () => {
  const stock = require("../../tools/public_live2d.json").models;
  const orbit = { name: "jikimao_orbit", url: "builtin:orbit" };
  const all = [...stock, orbit, ...models];
  const draft = lib.newRole();
  assert.deepEqual(names(lib.starterOutfits(all, draft, true)), ["StarCat_Reactions", "jikimao", "jikimao_orbit"]);
  assert.deepEqual(names(lib.starterOutfits(all, draft, false)), ["jikimao_orbit"]);
  assert.deepEqual(names(lib.starterOutfits(stock, draft, false)), []);
  for (const item of [...stock, orbit]) {
    const custom = { ...item, imported: true };
    for (const rows of [[custom], [{ ...item, imported: null }], [{ ...item, imported: 0 }],
        [{ ...item, url: "/live2d-models/local/profile.model3.json" }],
        [{ ...item, name: "private" }], [item, custom], [custom, item]]) {
      assert.deepEqual(names(lib.starterOutfits(rows, draft, true)), []);
    }
  }
  assert.deepEqual(names(lib.starterOutfits(all, cat, true)), []);
  assert.deepEqual(names(lib.starterOutfits(all, grok, true)), []);
  assert.deepEqual(names(lib.starterOutfits(all, lib.moveTo(draft, "spare"), true)), []);
  assert.deepEqual(names(lib.starterOutfits(all, lib.moveTo(draft, stock[0].name), true)),
    ["StarCat_Reactions", "jikimao", "jikimao_orbit"]);
  assert.deepEqual(names(lib.starterOutfits(all, lib.moveTo(lib.moveTo(draft, stock[0].name), "spare"), true)), []);
  assert.deepEqual(names(lib.wardrobeFor(all, draft.models)), []);
});
