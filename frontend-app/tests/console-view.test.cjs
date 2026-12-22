"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const ts = require("typescript");

const view = {};
vm.runInNewContext(ts.transpileModule(fs.readFileSync(require.resolve("../src/services/consoleView.ts"), "utf8"), {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
}).outputText, { exports: view });

test("settings are split by whom they affect, with nothing listed twice", () => {
  const hers = Array.from(view.herSections), shared = Array.from(view.sharedSections);
  assert.deepEqual([hers, shared], [["model", "language", "companion", "tools"], ["owner", "audio"]]);
});

test("search and shortcuts land on the right page and the last section is kept", () => {
  const { firstView, viewFor } = view;
  for (const id of [...view.herSections, ...view.sharedSections])
    assert.deepEqual({ ...viewFor(id, firstView) }, { page: "settings", section: id, chat: false });
  const audio = viewFor("audio", firstView);
  for (const page of ["home", "studio", "memory", "watch", "feed", "voice", "skins"]) {
    const next = viewFor(page, audio);
    assert.deepEqual({ ...next }, { page, section: "audio", chat: false });
  }
  // The rail lists the home page and the conversation side by side. Each entry
  // always leads to the page it names, whatever was open before.
  const chat = viewFor("chat", audio);
  assert.deepEqual({ ...chat }, { page: "home", section: "audio", chat: true });
  assert.deepEqual({ ...viewFor("home", chat) }, { page: "home", section: "audio", chat: false });
  assert.deepEqual({ ...viewFor("chat", viewFor("voice", chat)) }, { ...chat });
});
