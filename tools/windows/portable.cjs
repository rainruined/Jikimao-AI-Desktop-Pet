"use strict";
// Entry only for the downloadable application. No external runtime, command
// prompt, inherited provider, local reverse proxy or developer launch config.
const crypto = require("node:crypto");
const path = require("node:path");
const fs = require("node:fs");
const { app, dialog } = require("electron");

const root = path.resolve(path.dirname(process.execPath), "..");
const home = path.join(root, ".runtime");
const python = path.join(root, "python", "python.exe");
const tools = path.join(root, "tools");
const backend = path.join(root, "body", "jikimao-server");

function installerLanguage() {
  const marker = path.join(tools, "ui-language.txt");
  try {
    if (fs.statSync(marker).size <= 16) return fs.readFileSync(marker, "utf8").trim();
  } catch { /* Silent and older installations have no language marker. */ }
}

function start() {
  if (![python, path.join(backend, "conf.yaml"), path.join(tools, "serve.py")].every(file => fs.statSync(file).isFile()))
    throw new Error("incomplete");
  const tmp = path.join(home, "temp");
  fs.mkdirSync(tmp, { recursive: true });
  for (const key of Object.keys(process.env)) {
    if (/^(?:JIKIMAO_|PYTHON|PET_|VITE_|GEMINI_API_KEY$|OPENAI_|XAI_API_KEY$|NODE_OPTIONS$|ELECTRON_RUN_AS_NODE$)/i.test(key))
      delete process.env[key];
  }
  Object.assign(process.env, {
    TEMP: tmp, TMP: tmp, TMPDIR: tmp,
    XDG_CACHE_HOME: path.join(home, "cache"),
    JIKIMAO_DEV_PREVIEW: "1", JIKIMAO_PORTABLE: "1",
  });
  app.commandLine.appendSwitch("disable-background-networking");
  app.setPath("temp", tmp);
  const port = crypto.randomInt(18000, 48000);
  module.exports = {
    uiLanguage: installerLanguage(),
    micAtStart: fs.existsSync(path.join(tools, "start-mic.flag")),
    port, topGuard: { python, script: path.join(tools, "keep_on_top.py") },
    services: [{
      id: "backend", exe: python, cwd: backend, port, timeoutSec: 90,
      args: ["-B", "-X", "utf8", path.join(tools, "serve.py")],
      env: { JIKIMAO_DESKTOP_PORT: String(port) },
    }],
  };
  require("./electron/main.cjs");
}
try {
  start();
} catch {
  let saved;
  try {
    saved = JSON.parse(fs.readFileSync(path.join(home, "profile", "ui-prefs.json"), "utf8")).uiLanguage;
  } catch { /* New or unreadable profile. */ }
  try {
    const ui = require("./electron/ui-language.cjs");
    ui.setLanguage(ui.initialLanguage(app, saved, installerLanguage()));
    dialog.showErrorBox(ui.t("name"), ui.t("incomplete"));
  } catch {
    // A damaged installation can also be missing the translations themselves.
    dialog.showErrorBox("Gemini-chan", "Please reinstall Gemini-chan in a writable local folder.");
  }
  app.exit(1);
}
