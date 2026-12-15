"use strict";

// After npm ci in frontend-app, run node tools/check_voice_setup.cjs <stock Electron executable>.
// Mount WelcomeSetup and VoiceSetup with the actual voiceInput service. The renderer has
// no preload, no backend, no real socket, and no permission to use a recording device.
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

function launch() {
  const electron = process.argv[2];
  if (!electron || !fs.statSync(electron, { throwIfNoEntry: false })?.isFile()) {
    throw Error("Pass the path to a stock Electron executable as the only argument.");
  }
  const session = fs.mkdtempSync(path.join(os.tmpdir(), "voice-setup-"));
  try {
    const env = { ...process.env, APPDATA: session, LOCALAPPDATA: session };
    delete env.ELECTRON_RUN_AS_NODE;
    const child = require("node:child_process").spawnSync(path.resolve(electron), [
      __filename, session, "--disable-background-networking", "--user-data-dir=" + session,
    ], { cwd: session, env, windowsHide: true, stdio: "inherit", timeout: 45000 });
    if (child.error) throw child.error;
    process.exitCode = child.status ?? 1;
  } finally {
    fs.rmSync(session, { recursive: true, force: true, maxRetries: 3 });
  }
}

async function render() {
  const { app, BrowserWindow, session } = require("electron");
  app.setPath("userData", process.argv[2]);
  app.disableHardwareAcceleration();
  await app.whenReady();
  const isolated = session.fromPartition("voice-test");
  let denied = 0;
  isolated.setPermissionCheckHandler(() => false);
  isolated.setPermissionRequestHandler((_, _permission, answer) => { denied++; answer(false); });
  isolated.webRequest.onBeforeRequest({ urls: ["http://*/*", "https://*/*", "ws://*/*", "wss://*/*"] },
    (_request, answer) => { denied++; answer({ cancel: true }); });
  const win = new BrowserWindow({ show: false, focusable: false, skipTaskbar: true,
    width: 1120, height: 680, useContentSize: true,
    webPreferences: { session: isolated, sandbox: true, nodeIntegration: false, contextIsolation: true,
      backgroundThrottling: false } });
  win.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  const html = '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; img-src data:"><div id="root"></div>';
  // Use a fresh file origin so the real language picker can persist its selection.
  const page = path.join(app.getPath("userData"), "setup.html");
  fs.writeFileSync(page, html);
  await win.loadFile(page);

  const frontend = path.join(__dirname, "..", "frontend-app");
  const build = require(require.resolve("esbuild", { paths: [frontend] }));
  const source = [
    'import React from "react";',
    'import { createRoot } from "react-dom/client";',
    'import "./styles.css";',
    'import { useUiLanguage } from "./LanguagePicker";',
    'import { VoiceSetup } from "./components/VoiceSetup";',
    'import { WelcomeSetup } from "./components/WelcomeSetup";',
    'import { voiceInput } from "./services/voiceInput";',
    "window.checkVoiceSetup = () => (" + suite.toString() + ")(React, createRoot, VoiceSetup, WelcomeSetup, voiceInput, useUiLanguage);",
  ].join("\n");
  const bundle = build.buildSync({
    stdin: { contents: source, resolveDir: path.join(frontend, "src"), loader: "js" },
    bundle: true, write: false, outfile: "test.js", platform: "browser", jsx: "automatic", loader: { ".png": "dataurl" },
    define: { "process.env.NODE_ENV": '"development"' },
  });
  const output = suffix => bundle.outputFiles.find(file => file.path.endsWith(suffix)).text;
  await win.webContents.insertCSS(output(".css"));
  const report = await win.webContents.executeJavaScript(output(".js") +
    "\nwindow.checkVoiceSetup().catch(error => ({ error: error.stack || String(error) }))");
  if (report.error) throw Error(report.error);
  if (denied) throw Error("Unexpected network or permission requests: " + denied);
  console.log(report.join("\n") + "\nPassed " + report.length + " offline voice setup checks.");
}

async function suite(React, createRoot, VoiceSetup, WelcomeSetup, voiceInput, useUiLanguage) {
  window.IS_REACT_ACT_ENVIRONMENT = true;
  const { act } = React;
  const base = "http://127.0.0.1:12393";
  const endpoint = base + "/api/jkm/voice/enrollment";
  const sample = "e".repeat(48);
  const info = { registered: false, available: true, required: 2, minimum_seconds: 2, expires_seconds: 90 };
  const ready = { phase: "ready", count: info.required };
  const report = [];
  const query = selector => document.querySelector(selector);
  const select = key => document.querySelector("[data-voice-" + key + "]");
  const check = (condition, message) => { if (!condition) throw Error(message); };
  async function click(selector) {
    const button = query(selector);
    check(button && !button.disabled, "Expected available " + selector);
    await act(async () => { button.click(); });
  }
  async function language(code) {
    const picker = query("select[data-ui-language]");
    check(picker, "Missing language picker");
    await act(async () => {
      picker.value = code;
      picker.dispatchEvent(new Event("change", { bubbles: true }));
    });
    check(query("dialog").lang === code && query("select[data-ui-language]").value === code &&
      localStorage.getItem("jikimao.uiLanguage.v1") === code, "Language did not persist: " + code);
  }
  function layout(step) {
    const dialog = query("dialog[open]");
    check(dialog?.dataset.step === step, "Expected wizard step " + step);
    for (const part of ["section", "header", "main"]) {
      const node = dialog.querySelector(part);
      check(node.clientWidth && node.scrollWidth <= node.clientWidth + 1, "Overflow in " + step + " " + part);
    }
  }
  function pending() {
    let finish;
    const promise = new Promise(resolve => { finish = resolve; });
    return { promise, finish };
  }

  async function run(name, test, options = {}) {
    const root = createRoot(document.getElementById("root"));
    const events = [], mistakes = [], timers = new Map();
    const state = {
      responses: { info, start: { token: sample }, progress: ready, cancel: {}, commit: { registered: true } },
      starts: 0, stops: 0, saved: 0, done: [], issue: "", socket: null, finished: [],
      calls: method => events.filter(op => op === method).length,
    };
    const unbind = voiceInput.bind(() => state.socket, () => state.saved++);
    const originalSet = window.setTimeout, originalClear = window.clearTimeout;
    let id = 0;
    // Drive component polling, request timeouts and expiration deterministically.
    window.setTimeout = (fn, ms, ...args) => {
      if (!(ms >= 100)) return originalSet(fn, ms, ...args);
      timers.set(--id, { fn: () => fn(...args), ms });
      return id;
    };
    window.clearTimeout = key => { if (!timers.delete(key)) originalClear(key); };
    state.fire = async ms => {
      const entry = [...timers].find(([, timer]) => timer.ms === ms);
      check(entry, "Expected " + ms + "ms timer");
      timers.delete(entry[0]);
      await act(async () => { entry[1].fn(); });
    };
    window.fetch = async (url, init) => {
      if (options.walkthrough) {
        const respond = data => ({ ok: true, json: async () => data });
        if (url === base + "/api/jkm/studio" && !init.method) {
          return respond({ active: "demo", owner: "demo", default_address: "ご主人様",
            roles: [{ id: "demo", name: "demo", persona: "", address_as: "" }] });
        }
        if (url === base + "/api/jkm/local-models" && init.method === "POST") {
          return respond({ models: ["local-demo"] });
        }
        if (url === base + "/api/jkm/llm-config" && init.method === "POST") {
          state.connection = JSON.parse(init.body);
          return respond({});
        }
      }
      const op = url === endpoint ? "info" : url.slice(endpoint.length + 1);
      const expected = {
        info: undefined, start: { confirmed: true, replace: false },
        progress: { token: sample }, cancel: { token: sample }, commit: { token: sample, confirmed: true },
      };
      const body = init.body ? JSON.parse(init.body) : undefined;
      if (!Object.hasOwn(expected, op) || url !== endpoint + (op === "info" ? "" : "/" + op) ||
          (init.method || "GET") !== (op === "info" ? "GET" : "POST") || init.redirect !== "error" ||
          JSON.stringify(body) !== JSON.stringify(expected[op])) mistakes.push("Unexpected enrollment request");
      events.push(op);
      const value = state.responses[op];
      if (value instanceof Error) throw value;
      const response = await Promise.race([value, new Promise((_, reject) => {
        init.signal.addEventListener("abort", () => reject(Error("aborted")), { once: true });
      })]);
      return { ok: !response?.failure, json: async () => response };
    };
    function Wizard() {
      useUiLanguage();
      const [showVoice, setShowVoice] = React.useState(true);
      const voice = showVoice && React.createElement(VoiceSetup, {
        base: options.base || base, voiceOnly: !!options.voiceOnly,
        startMic: async () => {
          state.starts++;
          const issue = await state.issue;
          if (!issue && state.starts > state.stops) state.socket = { url: "ws://127.0.0.1:12393/client-ws" };
          return issue;
        },
        stopMic: () => { state.stops++; state.socket = null; },
        onDone: saved => { state.done.push(saved); setShowVoice(false); },
      });
      return React.createElement(WelcomeSetup, {
        base, voice, voiceOnly: options.voiceOnly,
        onFinish: (...args) => state.finished.push(args),
      });
    }
    state.mount = () => act(async () => { root.render(React.createElement(Wizard)); });
    state.expect = expected => {
      const actual = select("state")?.dataset.voiceState;
      check(actual === expected, "Expected " + expected + ", got " + actual);
    };
    state.click = key => click("[data-voice-" + key + "]");
    state.record = async () => {
      await state.mount();
      state.expect("intro");
      check(!state.starts, "Opening the page started the microphone");
      await state.click("start");
      state.expect("recording");
      check(voiceInput.beginUtterance() && voiceInput.endUtterance() === sample, "Sample not armed");
    };
    try {
      await test(state);
      if (!options.walkthrough) check(!state.finished.length, "Voice setup closed the whole wizard");
      if (state.done.length && !options.walkthrough) {
        const dialog = document.querySelector("dialog[open]");
        check(options.voiceOnly ? !dialog : dialog?.dataset.step === "choose",
          "Expected the model selection step only on first run");
      }
      await act(async () => { root.unmount(); });
      check(!state.socket && !voiceInput.beginUtterance(), "Microphone or enrollment reservation leaked");
      check(!timers.size, "Enrollment timer leaked");
      check(!mistakes.length, mistakes[0]);
      report.push("ok - " + name);
    } catch (error) {
      throw Error(name + ": " + error.message);
    } finally {
      window.setTimeout = originalSet;
      window.clearTimeout = originalClear;
      unbind();
    }
  }

  const languages = ["en", "ja", "ko", "zh"];
  await run("fresh install follows the system language until changed", async s => {
    await s.mount();
    const locale = navigator.language.split(/[-_]/)[0].toLowerCase();
    const expected = languages.includes(locale) ? locale : "en";
    check(query("select[data-ui-language]").value === expected, "Initial language mismatch");
    await language("zh");
    check(query("#setup-title small").textContent === "可选" && select("skip").textContent === "跳过录制",
      "Voice enrollment should be visibly optional");
  });
  await run("existing voiceprint skips recording", async s => {
    s.responses.info = { registered: true };
    await s.mount();
    check(s.done.length === 1 && s.done[0] && !s.starts && !s.calls("start"), "Unexpected recording");
  });
  await run("skip optional voiceprint without opening the mic", async s => {
    await s.mount();
    const dialog = document.querySelector("dialog[open]");
    check(dialog?.dataset.step === "voice" && !dialog.querySelector("[data-setup-skip]"),
      "First run should open directly on the voice step");
    await s.click("skip");
    check(s.done[0] === false && !s.starts, "Skip should never ask for a microphone");
  });
  await run("cancel setup while the registration check is pending", async s => {
    const late = pending();
    s.responses.info = late.promise;
    await s.mount();
    s.expect("checking");
    await s.click("skip");
    await act(async () => { late.finish({ registered: true }); });
    check(s.done.length === 1 && !s.done[0] && !s.starts, "Re-entered after a late response");
  });
  await run("remote endpoint rejected before fetch", async s => {
    await s.mount();
    s.expect("error");
    check(!s.calls("info") && !s.starts, "Enrollment escaped the local service");
  }, { base: "https://example.invalid" });
  await run("missing local model", async s => {
    s.responses.info = { ...info, available: false };
    await s.mount();
    s.expect("error");
    check(!s.starts && !select("start"), "Recording offered without a local model");
  });
  await run("network error, retry, missing microphone and denied permission", async s => {
    s.responses.info = Error("offline");
    await s.mount();
    s.expect("error");
    s.responses.info = info;
    for (const issue of ["没有找到麦克风", "麦克风权限被拒绝"]) {
      s.issue = issue;
      await s.click("retry");
      s.expect("intro");
      await s.click("start");
      s.expect("error");
      check(document.body.textContent.includes(issue) && !s.calls("start"), "Lost microphone error");
    }
    s.issue = "";
    await s.click("retry");
    await s.click("start");
    s.expect("recording");
    await s.click("cancel");
    check(s.calls("cancel") === 1 && !s.saved, "Retry did not release enrollment");
  });
  for (const timeout of [false, true]) {
    await run(timeout ? "permission timeout" : "cancel pending permission", async s => {
      const device = pending();
      s.issue = device.promise;
      await s.mount();
      await s.click("start");
      s.expect("starting");
      if (timeout) { await s.fire(30000); s.expect("error"); }
      else await s.click("cancel");
      await act(async () => { device.finish(""); });
      check(s.stops && !s.calls("start") && !s.saved, "Late device access started enrollment");
    });
  }
  await run("cancel while server issues token", async s => {
    const start = pending();
    s.responses.start = start.promise;
    await s.mount();
    await s.click("start");
    await s.click("cancel");
    await act(async () => { start.finish({ token: sample }); });
    check(s.calls("cancel") === 1 && !s.calls("progress"), "Late token was not discarded");
  });
  await run("server timeout", async s => {
    s.responses.start = pending().promise;
    await s.mount();
    await s.click("start");
    await s.fire(8000);
    s.expect("error");
    check(!s.socket && !s.saved, "Timeout left mic enabled");
  });
  await run("cancel in the middle of an utterance", async s => {
    await s.record();
    voiceInput.beginUtterance();
    await s.click("cancel");
    check(voiceInput.endUtterance() === null && s.calls("cancel") === 1 && !s.saved, "Sample leaked");
  });
  await run("dismiss a late progress response after cancellation", async s => {
    const late = pending();
    await s.record();
    s.responses.progress = late.promise;
    await s.fire(450);
    await s.click("cancel");
    await act(async () => { late.finish(ready); });
    check(!select("save") && !s.calls("commit") && s.calls("cancel") === 1, "Late save was offered");
  });
  await run("enrollment expires", async s => {
    await s.record();
    await s.fire(info.expires_seconds * 1000);
    s.expect("error");
    check(s.calls("cancel") === 1 && !s.socket && !s.saved, "Expired enrollment retained");
  });
  for (const progress of [{ failure: true }, { phase: "failed" }, { phase: "ready", count: 1 }]) {
    await run("reject invalid progress " + (progress.phase || "HTTP error"), async s => {
      await s.record();
      s.responses.progress = progress;
      await s.fire(450);
      s.expect("error");
      check(!s.socket && s.calls("cancel") === 1 && !select("save"), "Failure left recording active");
    });
  }
  await run("disconnect or socket replacement", async s => {
    await s.record();
    s.socket = { url: s.socket.url };
    await s.fire(450);
    s.expect("error");
    check(!s.calls("progress") && s.calls("cancel") === 1, "Switched to a new socket");
  });
  await run("page closes while recording", async s => {
    await s.record();
    await act(async () => { window.dispatchEvent(new Event("pagehide")); });
    check(!s.socket && s.calls("cancel") === 1, "Page cleanup missing");
  });
  await run("cancel after all phrases", async s => {
    await s.record();
    await s.fire(450);
    s.expect("ready");
    await s.click("cancel");
    check(s.done[0] === false && s.calls("cancel") === 1 && !s.calls("commit"), "Auto-saved");
  }, { voiceOnly: true });
  await run("lost save acknowledgment rechecks registration", async s => {
    await s.record();
    await s.fire(450);
    s.responses.commit = Error("offline");
    await s.click("save");
    s.expect("error");
    check(!s.saved && !s.done.length, "Claimed success without confirmation");
    s.responses.info = { registered: true };
    await s.click("retry");
    check(s.done[0] && s.starts === 1 && s.calls("commit") === 1, "Repeated recording or save");
  });
  await run("record, stop, confirm save, continue", async s => {
    await s.record();
    const meter = () => document.querySelector('[role="progressbar"]').getAttribute("aria-valuenow");
    check(meter() === "0" && !select("save"), "Save shown before recording");
    s.responses.progress = { phase: "recording", count: 1, hint: "short" };
    await s.fire(450);
    check(meter() === "1" && !select("save"), "Unexpected phrase count");
    s.responses.progress = ready;
    voiceInput.beginUtterance();
    await s.fire(550);
    s.expect("ready");
    check(!s.socket && s.stops && !s.calls("commit") && !s.done.length, "Mic stayed active or auto-saved");
    check(voiceInput.endUtterance() === null, "Late sample accepted");
    check(voiceInput.beginUtterance() && voiceInput.endUtterance() === null, "Ready state forwarded audio");
    const commit = pending();
    s.responses.commit = commit.promise;
    await s.click("save");
    s.expect("saving");
    check(!s.saved && select("save").disabled && select("cancel").disabled, "Double submit possible");
    await act(async () => { commit.finish({ registered: true }); });
    s.expect("saved");
    check(s.saved === 1 && s.calls("commit") === 1 && !s.calls("cancel") && !s.done.length, "Save failed");
    await s.click("next");
    check(s.done.length === 1 && s.done[0] === true, "Did not continue");
  });

  const labels = new Map();
  function remember(selector) {
    const text = query(selector)?.textContent.trim();
    check(text && !/\{\d+\}/.test(text), "Missing translated text in " + selector);
    if (!labels.has(selector)) labels.set(selector, new Set());
    labels.get(selector).add(text);
  }
  await run("saving from settings returns to settings without reopening the mic", async s => {
    await s.record();
    await s.fire(450);
    await s.click("save");
    s.expect("saved");
    for (const code of languages) {
      await language(code);
      remember("[data-voice-next]");
    }
    check(select("next").textContent === "返回设置", "Wrong destination after enrollment");
    await s.click("next");
    check(s.done.length === 1 && s.done[0] && s.starts === 1 && !s.socket, "Unexpected extra recording");
  }, { voiceOnly: true });
  await run("skip both optional steps without connecting or changing the profile", async s => {
    await s.mount();
    await s.click("skip");
    await click(".setup-link");
    layout("role");
    await click("[data-setup-next]");
    check(!s.connection && !s.starts && s.finished.length === 1 && !s.finished[0][0] && !s.finished[0][1],
      "Unexpected credential, profile or microphone operation");
  }, { walkthrough: true });
  await run("live language changes preserve the enrollment session", async s => {
    await s.record();
    for (const code of languages) {
      await language(code);
      s.expect("recording");
      layout("voice");
      remember("[data-voice-cancel]");
      check(voiceInput.beginUtterance() && voiceInput.endUtterance() === sample, "Lost active enrollment");
    }
    await s.click("cancel");
    check(s.calls("start") === 1 && s.calls("cancel") === 1 && s.stops === 1, "Unexpected mic restart");
  });
  await run("microphone permission errors can be translated and skipped", async s => {
    s.issue = "麦克风未能启动，请检查输入设备和系统麦克风权限。";
    await s.mount();
    await s.click("start");
    for (const code of languages) {
      await language(code);
      s.expect("error");
      layout("voice");
      remember(".vs-card p");
      remember("[data-voice-retry]");
    }
    await s.click("skip");
    check(!s.calls("start") && !s.calls("commit"), "Recording started without permission");
  });
  for (const code of languages) {
    await run("optional voice, disclaimer, local connection and default profile in " + code, async s => {
      await s.mount();
      await language(code);
      layout("voice");
      remember("#setup-title small");
      remember("[data-voice-skip]");
      remember(".vs-card strong");
      remember(".vs-privacy");
      await s.click("skip");
      layout("choose");
      check(!s.starts && s.done[0] === false, "Skipping recording requested the microphone");
      remember(".setup-link");
      await click("[data-setup-kind=api]");
      layout("connect");
      const key = query("[data-setup-key]");
      check(key.type === "password" && !key.value, "Unexpected key in cloud settings");
      await click("[data-setup-back]");
      for (let visit = 0; visit < 2; visit++) {
        await click("[data-setup-kind=cliproxy]");
        layout("connect");
        remember(".setup-warning strong");
        remember(".setup-ack");
        const ack = ".setup-ack input[type=checkbox]";
        const next = query("[data-setup-next]");
        check(query(".setup-warning").textContent.includes("CLIProxy") && !query(ack).checked && next.disabled,
          "Proxy is missing its disclaimer or explicit acknowledgment");
        await click(ack);
        check(!next.disabled, "Acknowledgment did not enable the next step");
        await click("[data-setup-back]");
      }
      await click("[data-setup-kind=local]");
      layout("connect");
      remember("[data-setup-scan]");
      await click("[data-setup-scan]");
      check(query("[data-setup-model]").value === "local-demo", "Local model was not selected");
      await click("[data-setup-next]");
      check(s.connection?.local_model && !s.connection.use_for_background && !s.connection.api_key,
        "Unexpected local connection settings");
      layout("role");
      remember("[data-setup-next]");
      const address = query("[data-setup-address]");
      check(!address.value && address.placeholder === "ご主人様" && !query("[data-setup-persona]").value,
        "First run did not start with the default profile");
      await click("[data-setup-next]");
      check(s.finished.length === 1 && s.finished[0][0] && !s.finished[0][1], "Empty profile triggered a write");
    }, { walkthrough: true });
  }
  for (const [selector, seen] of labels) {
    check(seen.size === languages.length, "Missing distinct translations for " + selector);
  }
  return report;
}

if (process.versions.electron) {
  render().then(() => require("electron").app.exit(0), error => {
    console.error(error.message);
    require("electron").app.exit(1);
  });
} else {
  launch();
}
