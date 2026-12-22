"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const ts = require("typescript");

function load(name, context = {}) {
  const file = path.join(__dirname, "../src/services", name + ".ts");
  const { outputText } = ts.transpileModule(fs.readFileSync(file, "utf8"), {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
  });
  const exports = {};
  vm.runInNewContext(outputText, { exports, require: () => ({}), Math, ...context });
  return exports;
}
function browser(entries = [], broken = false) {
  const data = new Map(entries);
  return { data, window: { localStorage: {
    getItem: key => data.get(key) ?? null, removeItem: key => { data.delete(key); },
    setItem: (key, value) => { if (broken) throw Error("full"); data.set(key, value); },
  } } };
}

test("every surface hears one shared choice, stored per character", () => {
  const { data, window } = browser();
  const ui = load("companion", { window });
  const heard = [];
  const off = ui.subscribeThemes(() => heard.push([ui.paletteFor("jikimao_001"), ui.paletteFor("grokchan")]));
  assert.deepEqual([ui.paletteFor("jikimao_001"), ui.paletteFor("grokchan")], ["iris", "garnet"]);
  assert.equal(ui.chooseTheme("jikimao_001", "lagoon"), true);
  assert.equal(ui.chooseTheme("jikimao_001", "auto"), true);
  assert.deepEqual(heard, [["lagoon", "garnet"], ["iris", "garnet"]]);
  assert.equal(data.size, 0);
  off();
  ui.chooseTheme("grokchan", "amber");
  assert.equal(heard.length, 2);
  assert.equal(load("companion", { window }).paletteFor("grokchan"), "amber");
  assert.equal(ui.chooseTheme("", "amber"), false);
});

test("a colour still applies for the session when it cannot be saved", () => {
  const ui = load("companion", browser([], true));
  assert.equal(ui.chooseTheme("cat", "azure"), false);
  assert.equal(ui.paletteFor("cat"), "azure");
});

test("a new character is offered a colour nobody else wears", () => {
  const ui = load("companion", browser([["jikimao.theme.v1.sora", "lagoon"]]));
  assert.equal(ui.spareTheme(["jikimao_001", "grokchan"]), "lagoon");
  assert.equal(ui.spareTheme(["jikimao_001", "grokchan", "sora"]), "azure");
  assert.ok(ui.palettes.some(p => p.id === ui.spareTheme(ui.palettes.map(p => p.id).concat("jikimao_001", "grokchan", "sora"))));
});

test("only a well-formed last character is remembered", () => {
  const { data, window } = browser();
  const ui = load("companion", { window });
  ui.rememberRole({ id: "", name: "Nobody" });
  assert.equal(ui.rememberedRole(), undefined);
  ui.rememberRole({ id: "cat", name: "Cat", persona: "private" });
  assert.deepEqual({ ...ui.rememberedRole() }, { id: "cat", name: "Cat" });
  assert.doesNotMatch(data.get("jikimao.lastRole.v1"), /private/);
  for (const bad of ["null", "[]", "{", '{"id":3,"name":"x"}', '{"id":"x"}']) {
    data.set("jikimao.lastRole.v1", bad);
    assert.equal(ui.rememberedRole(), undefined);
  }
});

test("text stays readable in every colour, by day and by night", () => {
  const css = fs.readFileSync(path.join(__dirname, "../src/components/Theme.css"), "utf8");
  const light = value => {
    const [r, g, b] = [1, 3, 5].map(i => parseInt(value.slice(i, i + 2), 16) / 255)
      .map(v => v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4);
    return .2126 * r + .7152 * g + .0722 * b;
  };
  const contrast = (a, b) => { const [x, y] = [light(a), light(b)].sort((p, q) => q - p); return (x + .05) / (y + .05); };
  const { palettes } = load("companion", browser());
  for (const { id } of palettes) for (const dark of [false, true]) {
    const selector = dark ? `[data-mode=dark] [data-theme=${id}],[data-mode=dark][data-theme=${id}] {` : `\n[data-theme=${id}] {`;
    const at = css.indexOf(selector);
    assert.ok(at >= 0, id);
    const colours = Object.fromEntries(Array.from(css.slice(at, css.indexOf("}", at)).matchAll(/--([\w-]+):(#[0-9a-f]{6})/g), m => [m[1], m[2]]));
    for (const [ink, paper, least] of [["ui-text", "ui-canvas", 7], ["ui-text", "ui-surface", 7], ["ui-muted", "ui-canvas", 4.5],
        ["ui-muted", "ui-surface", 4.5], ["ui-muted", "ui-field", 4.5], ["ui-ink", "ui-surface", 4.5], ["ui-ink", "ui-canvas", 4.5],
        ["ui-on-accent", "ui-accent", 4.5]])
      assert.ok(contrast(colours[ink], colours[paper]) >= least, `${id} ${dark ? "dark" : "light"}: ${ink} on ${paper}`);
  }
});
