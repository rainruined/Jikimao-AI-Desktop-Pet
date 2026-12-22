"use strict";

// After npm ci in frontend-app, run node tools/check_voice_setup.cjs <stock Electron executable>.
// Mount the settings card and both setup flows with the actual voiceInput service. The renderer has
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
    'import { VoiceEnrollment } from "./components/VoiceEnrollment";',
    'import { WelcomeSetup } from "./components/WelcomeSetup";',
    'import { voiceInput } from "./services/voiceInput";',
    "window.checkVoiceSetup = compact => (" + suite.toString() +
      ")(React, createRoot, VoiceSetup, VoiceEnrollment, WelcomeSetup, voiceInput, useUiLanguage, compact);",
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
  win.setContentSize(370, 560);
  const compact = await win.webContents.executeJavaScript(
    "window.checkVoiceSetup(true).catch(error => ({ error: error.stack || String(error) }))");
  if (compact.error) throw Error(compact.error);
  report.push(...compact);
  if (denied) throw Error("Unexpected network or permission requests: " + denied);
  console.log(report.join("\n") + "\nPassed " + report.length + " offline voice setup checks.");
}

async function suite(React, createRoot, VoiceSetup, VoiceEnrollment, WelcomeSetup, voiceInput, useUiLanguage, compact) {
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
  async function cancelDialog() {
    // Native dialogs receive a cancel event on Escape.
    const event = new Event("cancel", { cancelable: true });
    await act(async () => { query("dialog[open]").dispatchEvent(event); });
    check(event.defaultPrevented, "Escape bypassed wizard cleanup");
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
    const config = {
      role_id: "demo", role_name: "Demo", active_role_id: "demo", connection_revision: "revision-1",
      base_url: "https://generativelanguage.googleapis.com/v1beta/openai", model: "gemini-3.8-flash",
      local_model: false, can_remember_key: true, needs_proxy_ack: false, needs_key: !options.configured,
      api_key_masked: options.configured ? "configured" : "", remember_key: !!options.configured,
    };
    const state = {
      responses: { info: { ...info, registered: !!options.registered }, start: { token: sample },
        progress: ready, cancel: { cancelled: true }, commit: { registered: true } },
      starts: 0, stops: 0, saved: 0, done: [], issue: "", socket: null, finished: [],
      active: false, guideRequests: 0, replace: !!options.registered, registration: undefined,
      voiceMounts: 0, configReads: 0, catalogReads: 0, configWrites: 0, scans: 0,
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
    window.fetch = async (url, init = {}) => {
      const respond = data => ({ ok: true, json: async () => data });
      if (url === base + "/api/jkm/llm-config" && !init.method) {
        state.configReads++;
        if (init.cache !== "no-store" || init.body) mistakes.push("Unexpected connection read");
        return respond({ ...config });
      }
      if (options.walkthrough) {
        if (url === base + "/api/jkm/studio" && !init.method) {
          state.catalogReads++;
          const demo = { id: "demo", name: "Demo", persona: "", address_as: "", models: ["normal"], selected: "normal" };
          const owner = { ...demo, id: "owner", name: "Owner", persona: "Owner profile" };
          return respond({ active: "demo", owner: options.otherOwner ? owner.id : demo.id, default_address: "ご主人様",
            roles: options.otherOwner ? [owner, demo] : [demo] });
        }
        const scan = url === base + "/api/jkm/local-models";
        if ((scan || url === base + "/api/jkm/llm-config") && init.method === "POST") {
          const request = JSON.parse(init.body);
          if (request.role_id !== config.role_id || request.active_role_id !== config.active_role_id ||
              request.connection_revision !== config.connection_revision || request.api_key)
            mistakes.push("Missing role guard or unexpected key");
          if (scan) {
            state.scans++;
            return respond({ models: ["local-demo"] });
          }
          state.configWrites++;
          if (options.roleChanged) {
            config.active_role_id = config.role_id = "other";
            config.connection_revision = "revision-other";
            return { ok: false, status: 409 };
          }
          state.connection = request;
          return respond({ ...config, ...request, connection_revision: "revision-2", needs_key: false });
        }
      }
      const op = url === endpoint ? "info" : url.slice(endpoint.length + 1);
      const expected = {
        info: undefined, start: { confirmed: true, replace: state.replace },
        progress: { token: sample }, cancel: { token: sample }, commit: { token: sample, confirmed: true },
      };
      const body = init.body ? JSON.parse(init.body) : undefined;
      if (!Object.hasOwn(expected, op) || url !== endpoint + (op === "info" ? "" : "/" + op) ||
          (init.method || "GET") !== (op === "info" ? "GET" : "POST") || init.redirect !== "error" ||
          init.cache !== "no-store" || !init.signal || (op === "cancel" && !init.keepalive) ||
          JSON.stringify(body) !== JSON.stringify(expected[op])) mistakes.push("Unexpected enrollment request");
      events.push(op);
      const value = state.responses[op];
      if (value instanceof Error) throw value;
      const response = await Promise.race([value, new Promise((_, reject) => {
        init.signal.addEventListener("abort", () => reject(Error("aborted")), { once: true });
      })]);
      if (op === "commit" && response?.registered === true) state.responses.info = { ...info, registered: true };
      return { ok: !response?.failure, json: async () => response };
    };
    function Enrollment(props) {
      React.useEffect(() => { state.voiceMounts++; }, []);
      return React.createElement(VoiceSetup, props);
    }
    function Wizard() {
      useUiLanguage();
      const [showVoice, setShowVoice] = React.useState(!options.card);
      const [micOn, setMicOn] = React.useState(!!options.micOn);
      const [disabled, setDisabled] = React.useState(!!options.disabled);
      state.connect = connected => act(async () => setDisabled(!connected));
      if (options.card && !showVoice) return React.createElement(VoiceEnrollment, {
        base: options.base || base, disabled, micOn,
        onActive: active => { state.active = active; },
        onRegistration: registered => { state.registration = registered; },
        onVoiceSetup: options.inline ? undefined : () => {
          state.guideRequests++;
          setMicOn(false);
          setShowVoice(true);
        },
      });
      const voice = showVoice && React.createElement(Enrollment, {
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
        base, expectedRoleId: "demo", voice, voiceOnly: options.voiceOnly,
        onFinish: (...args) => state.finished.push(args),
      });
    }
    state.open = async () => {
      await act(async () => { root.render(React.createElement(Wizard)); });
      if (options.card) {
        check(query("[data-voiceprint]") && !state.voiceMounts && !state.configReads && !state.starts &&
          !state.calls("start") && !state.calls("commit"), "Settings status check started enrollment");
        return;
      }
      if (options.voiceOnly) {
        check(!state.configReads && state.voiceMounts === 1, "Settings should go straight to enrollment");
        return;
      }
      layout("welcome");
      check(query("[data-setup-voice]") && query("[data-setup-connect]") &&
        query(options.configured ? "[data-setup-keep]" : "[data-setup-quick]"), "Missing welcome action");
      check(!state.voiceMounts && !select("state") && !events.length && !state.starts && !state.done.length,
        "Welcome mounted enrollment or accessed the microphone");
      check(state.configReads === 1 && !state.catalogReads && !state.configWrites && !state.scans,
        "Welcome should only read the current connection");
    };
    state.mount = async () => {
      await state.open();
      if (options.card) await click("[data-voiceprint-open]");
      else if (!options.voiceOnly) await click("[data-setup-voice]");
      check(state.voiceMounts === 1, "Expected one explicit enrollment");
    };
    state.expectFinish = (configured, intent) => {
      check(JSON.stringify(state.finished) === JSON.stringify([[configured, false, intent]]),
        "Unexpected finish action or profile write");
    };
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
        check(options.voiceOnly ? !dialog : dialog?.dataset.step === "welcome" && !select("state"),
          "Expected to leave settings enrollment or return to the welcome page");
      }
      if (options.voiceOnly) check(!state.configReads, "Settings enrollment read chat credentials");
      await act(async () => { root.unmount(); });
      check(!state.socket && !state.active && !voiceInput.beginUtterance(), "Microphone or enrollment reservation leaked");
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
  const settings = { card: true, voiceOnly: true };
  const replacement = { ...settings, registered: true };
  if (compact) {
    check(window.innerWidth <= 400, "Expected a narrow window");
    await run("replacement prompts and actions fit a narrow four-language settings window", async s => {
      await s.mount();
      for (const phase of ["intro", "recording", "ready", "saved"]) {
        s.expect(phase);
        for (const code of languages) {
          await language(code);
          layout("voice");
          const actions = [...document.querySelectorAll(".vs-actions button")];
          const bounds = query("dialog main").getBoundingClientRect();
          for (const button of actions) {
            const rect = button.getBoundingClientRect();
            check(rect.left >= bounds.left && rect.right <= bounds.right + 1 &&
              rect.top >= bounds.top - 1 && rect.bottom <= bounds.bottom + 1 &&
              button.scrollWidth <= button.clientWidth + 1, "Clipped " + phase + " action in " + code);
          }
          check(query(".vs-card").scrollWidth <= query(".vs-card").clientWidth + 1,
            "Overflowing " + phase + " prompt in " + code);
        }
        if (phase === "intro") await s.click("start");
        if (phase === "recording") await s.fire(450);
        if (phase === "ready") await s.click("save");
      }
      await s.click("next");
      check(query("[data-voiceprint][data-registered=true]") && s.starts === 1 &&
        s.saved === 1 && s.calls("commit") === 1, "Unexpected compact save side effect");
    }, replacement);
    return report;
  }
  await run("fresh install follows the system language until changed", async s => {
    await s.open();
    const locale = navigator.language.split(/[-_]/)[0].toLowerCase();
    const expected = languages.includes(locale) ? locale : "en";
    check(query("select[data-ui-language]").value === expected, "Initial language mismatch");
    await language("zh");
    await click("[data-setup-voice]");
    check(query("#setup-title small").textContent === "可选" && select("skip").textContent === "跳过录制",
      "Voice enrollment should be visibly optional");
  });
  await run("one click starts the local experience without credentials or voice", async s => {
    await s.open();
    await click("[data-setup-quick]");
    s.expectFinish(false, "try");
    check(!s.voiceMounts && !s.starts && !s.calls("info") && !s.scans && !s.catalogReads && !s.configWrites,
      "Quick start requested voice access or touched the connection or profile");
  }, { walkthrough: true });
  await run("returning users can keep the current role's connection without resubmitting", async s => {
    await s.open();
    check(!query("[data-setup-quick]") && query(".setup-greeting").textContent.includes("Demo"),
      "Saved connection was not shown");
    await click("[data-setup-connect]");
    await click("[data-setup-kind=api]");
    check(query("[data-setup-replace]") && !query("[data-setup-key]").value,
      "Missing replacement notice or prefilled credentials");
    await click("[data-setup-back]");
    await click("[data-setup-back]");
    layout("welcome");
    await click("[data-setup-keep]");
    s.expectFinish(true, "chat");
    check(!s.voiceMounts && !s.configWrites && !s.catalogReads && !s.scans, "Changed saved configuration");
  }, { walkthrough: true, configured: true });
  await run("close welcome without entering chat or voice setup", async s => {
    await s.open();
    await click("[data-setup-skip]");
    s.expectFinish(false, "dismiss");
    check(!s.voiceMounts && !s.configWrites && !s.catalogReads && !s.scans, "Dismissal changed configuration");
  }, { walkthrough: true });
  await run("dialog cancellation preserves a saved connection and does not start chat", async s => {
    await s.open();
    await click("[data-setup-connect]");
    await cancelDialog();
    s.expectFinish(true, "dismiss");
    check(!s.voiceMounts && !s.configWrites && !s.catalogReads && !s.scans, "Cancellation changed configuration");
  }, { walkthrough: true, configured: true });
  await run("a changed active role blocks stale connection edits without retrying the write", async s => {
    await s.open();
    await click("[data-setup-connect]");
    await click("[data-setup-kind=local]");
    await click("[data-setup-scan]");
    await click("[data-setup-next]");
    layout("choose");
    check(query('[role="alert"]') && query("[data-setup-kind=local]").disabled &&
      !s.finished.length && !s.connection && s.configWrites === 1 && !s.catalogReads && !s.voiceMounts,
      "Stale connection was retried or accepted");
  }, { walkthrough: true, roleChanged: true });
  await run("secondary role never edits the owner's profile", async s => {
    await s.open();
    await click("[data-setup-connect]");
    await click("[data-setup-profile]");
    layout("role");
    check(!query("[data-setup-address]") && !query("[data-setup-persona]"), "Exposed the owner editor");
    await click("[data-setup-next]");
    s.expectFinish(true, "chat");
    check(!s.configWrites && !s.voiceMounts && s.catalogReads === 1, "Changed secondary role");
  }, { walkthrough: true, configured: true, otherOwner: true });
  await run("existing voiceprint skips recording", async s => {
    s.responses.info = { registered: true };
    await s.mount();
    check(s.done.length === 1 && s.done[0] && !s.starts && !s.calls("start"), "Unexpected recording");
  });
  await run("the presence of a voiceprint alone cannot enable a missing verification model", async s => {
    s.responses.info = { ...info, registered: true, available: false };
    await s.mount();
    s.expect("error");
    check(!s.done.length && !s.starts && !select("start") && !s.saved, "Unavailable model reported ready");
    await s.click("skip");
    check(!s.done[0] && !s.calls("start"), "Failed to skip unavailable verification");
  });
  await run("a failed status read keeps a visible, retryable settings card", async s => {
    s.responses.info = Error("unavailable");
    await s.open();
    check(query("[data-voiceprint-retry]") && !query("[data-voiceprint-open]") &&
      s.registration === undefined, "Missing status recovery");
    s.responses.info = { ...info, available: false };
    await click("[data-voiceprint-retry]");
    check(!query("[data-voiceprint-open]") && s.calls("info") === 2 && s.registration === undefined,
      "Missing local model accepted");
    s.responses.info = { ...info, registered: true };
    await click("[data-voiceprint-retry]");
    check(query("[data-voiceprint][data-registered=true]") && s.calls("info") === 3 && s.registration === true &&
      !s.starts && !s.guideRequests, "Recovery opened the mic or lost existing registration");
  }, replacement);
  await run("backend reconnect refreshes the status without re-entering setup", async s => {
    await s.open();
    check(!s.calls("info") && !query("[data-voiceprint-open]"), "Offered enrollment while disconnected");
    await s.connect(true);
    check(s.calls("info") === 1 && query("[data-registered=false]") && s.registration === false,
      "First connection did not fetch status");
    await s.connect(false);
    s.responses.info = { ...info, registered: true };
    check(!query("[data-voiceprint-open]") && s.registration === undefined, "Stale registration control exposed");
    await s.connect(true);
    check(s.calls("info") === 2 && query("[data-registered=true]") && s.registration === true && !s.starts && !s.guideRequests,
      "Reconnect used stale status or opened recording");
  }, { ...settings, disabled: true });
  await run("a remote service cannot check, record or replace a voiceprint", async s => {
    await s.open();
    check(!s.calls("info") && !query("[data-voiceprint-open]") && !s.starts, "Nonlocal request allowed");
  }, { ...replacement, base: "https://127.0.0.1.example.invalid" });
  await run("a late registration discovered by the wizard needs an explicit replacement", async s => {
    await s.open();
    check(query("[data-voiceprint][data-registered=false]"), "Expected a blank installation");
    s.responses.info = { ...info, registered: true };
    s.replace = true;
    await click("[data-voiceprint-open]");
    s.expect("intro");
    check(!s.starts && query("[data-replacing=true] .vs-replace"), "Replacement was hidden");
    await s.click("cancel");
    check(!s.starts && !s.calls("start") && !s.calls("commit") && query("[data-registered=true]"),
      "Cancel before recording touched an existing voiceprint");
  }, settings);
  for (const micOn of [false, true]) {
    await run("existing voiceprint opens a muted replacement preview and cancels with mic " +
      (micOn ? "on" : "off"), async s => {
      await s.open();
      const action = query("[data-voiceprint-open]");
      check(query("[data-voiceprint-mic=" + (micOn ? "on" : "off") + "]") &&
        action.textContent.includes("重新录制声纹"), "Missing replacement or mic warning");
      await click("[data-voiceprint-open]");
      s.expect("intro");
      check(s.guideRequests === 1 && s.voiceMounts === 1 && !s.starts && !s.calls("start") && !s.saved,
        "Setup skipped replacement preview or asked for access");
      await s.click("start");
      s.expect("recording");
      await s.fire(450);
      s.expect("ready");
      check(!s.socket && !s.calls("commit") && select("save").textContent.includes("保存并替换声纹"),
        "Confirmation or stop missing");
      await s.click("cancel");
      check(!s.saved && !s.calls("commit") && s.calls("cancel") === 1 && !s.done[0] &&
        query("[data-registered=true] [data-voiceprint-mic=off]"), "Cancel did not preserve registration or mute");
    }, { ...replacement, micOn });
  }
  await run("denied microphone in settings returns to the existing registration and can retry", async s => {
    await s.mount();
    s.issue = "麦克风未能启动，请检查输入设备和系统麦克风权限。";
    await s.click("start");
    s.expect("error");
    check(query("[data-voice-permission]") && !s.socket && !s.calls("start") && !s.calls("commit"),
      "No permissions guidance or capture while denied");
    s.issue = "";
    await s.click("retry");
    s.expect("intro");
    check(s.starts === 1 && query("[data-replacing=true]"), "Recheck restarted the microphone");
    await s.click("start");
    s.expect("recording");
    await s.click("cancel");
    check(s.calls("cancel") === 1 && !s.calls("commit") && query("[data-registered=true]"), "Old voiceprint lost");
  }, replacement);
  await run("settings registration stays muted until permission and refreshes after save", async s => {
    await s.record();
    await s.fire(450);
    check(!query("[data-replacing]") && !s.calls("commit") && !s.socket, "Accidental replacement");
    await s.click("save");
    await s.click("next");
    check(s.saved === 1 && s.calls("commit") === 1 && query("[data-registered=true]") && s.registration === true &&
      query("[data-voiceprint-mic=off]"), "Status stayed stale after registration");
  }, settings);
  await run("retake waits for cancellation and the next explicit microphone start", async s => {
    await s.record();
    await s.fire(450);
    const late = pending();
    s.responses.cancel = late.promise;
    await s.click("retake");
    s.expect("checking");
    check(!s.socket && !s.calls("commit") && s.calls("cancel") === 1 &&
      !select("start") && !select("save"), "Retake leaked the previous session");
    await act(async () => late.finish({ cancelled: true }));
    s.expect("intro");
    check(!s.socket && s.starts === 1 && !select("save") && query("[data-replacing]"), "Retake started capture");
    await s.click("start");
    s.expect("recording");
    check(query('[role="progressbar"]').getAttribute("aria-valuenow") === "0", "Retained previous count");
    await s.fire(450);
    await s.click("save");
    s.expect("saved");
    await s.click("next");
    check(s.starts === 2 && s.saved === 1 && s.calls("commit") === 1 && s.calls("cancel") === 1 &&
      s.done[0] && query("[data-registered=true]"), "Unexpected restart or duplicate save");
  }, replacement);
  await run("leaving while retaking never reopens the old session", async s => {
    await s.record();
    await s.fire(450);
    const late = pending();
    s.responses.cancel = late.promise;
    await s.click("retake");
    await s.click("cancel");
    await act(async () => late.finish({ cancelled: true }));
    check(!s.calls("commit") && !s.saved && s.done.length === 1 && !s.done[0] &&
      query("[data-registered=true]") && !s.socket && s.starts === 1, "Retake replaced the old registration");
  }, replacement);
  await run("lost replacement acknowledgment never treats a pre-existing voiceprint as proof of save", async s => {
    await s.record();
    await s.fire(450);
    s.responses.commit = { registered: false };
    await s.click("save");
    s.expect("error");
    await s.click("retry");
    s.expect("intro");
    check(s.calls("commit") === 1 && !s.done.length && !s.saved && !s.socket && s.starts === 1,
      "Reported a save or automatically retried the write");
    await s.click("cancel");
    check(query("[data-registered=true]"), "Current state was not visible");
  }, replacement);
  await run("web fallback cannot commit an incomplete sequence", async s => {
    await s.open();
    s.socket = { url: "ws://127.0.0.1:12393/client-ws" };
    await click("[data-voiceprint-open]");
    check(s.active && s.calls("start") === 1, "Inline input was not reserved");
    s.responses.progress = { phase: "ready", count: 1 };
    await s.fire(450);
    check(!s.active && !query("[data-voiceprint-save]") && !s.calls("commit") && s.calls("cancel") === 1,
      "Incomplete candidate reached save");
    s.socket = null;
  }, { ...replacement, inline: true });
  await run("web fallback replaces only after an explicit save with a confirmed response", async s => {
    await s.open();
    s.socket = { url: "ws://127.0.0.1:12393/client-ws" };
    await click("[data-voiceprint-open]");
    await s.fire(450);
    check(s.active && !s.calls("commit") && query("[data-voiceprint-save]"), "Inline confirmation missing");
    await click("[data-voiceprint-save]");
    check(!s.active && s.calls("commit") === 1 && !s.calls("cancel") && s.saved === 1 &&
      s.registration === true, "Inline save was not acknowledged");
    s.socket = null;
  }, { ...replacement, inline: true });
  await run("web fallback can cancel while waiting for the one-time token", async s => {
    await s.open();
    s.socket = { url: "ws://127.0.0.1:12393/client-ws" };
    const late = pending();
    s.responses.start = late.promise;
    await click("[data-voiceprint-open]");
    await click("[data-voiceprint-cancel]");
    await act(async () => late.finish({ token: sample }));
    check(!s.active && !s.calls("progress") && !s.calls("commit") && s.calls("cancel") === 1,
      "Unexpected enrollment after cancellation");
    s.socket = null;
  }, { ...replacement, inline: true });
  await run("skip optional voiceprint without opening the mic", async s => {
    await s.mount();
    const dialog = document.querySelector("dialog[open]");
    check(dialog?.dataset.step === "voice" && !dialog.querySelector("[data-setup-skip]"),
      "Voice step should only offer the enrollment controls");
    await s.click("skip");
    layout("welcome");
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
    await cancelDialog();
    s.expect("recording");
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
    check(select("next").textContent === "返回欢迎页", "Wrong destination after first-run enrollment");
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
  await run("replacement warnings and save controls localize while recording stays muted", async s => {
    await s.mount();
    for (const code of languages) {
      await language(code);
      remember(".vs-replace");
      check(!s.socket && !s.starts, "Language switch opened the mic");
    }
    await s.click("start");
    await s.fire(450);
    for (const code of languages) {
      await language(code);
      remember("[data-voice-save]");
      remember("[data-voice-retake]");
      remember("[data-replacing] .vs-card strong");
      remember("[data-replacing] .vs-card p");
      check(!s.socket && !s.saved, "Language switch reopened the mic or saved");
    }
    const late = pending();
    s.responses.commit = late.promise;
    await s.click("save");
    check(select("save").disabled && select("cancel").disabled && select("retake").disabled,
      "Saving allowed retakes, duplicates or cancellation");
    await act(async () => late.finish({ registered: true }));
    s.expect("saved");
    await s.click("next");
    check(s.saved === 1 && s.starts === 1 && s.calls("commit") === 1, "Unexpected mic start or write");
  }, replacement);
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
    layout("welcome");
    await click("[data-setup-connect]");
    layout("choose");
    await click("[data-setup-profile]");
    layout("role");
    await click("[data-setup-next]");
    s.expectFinish(false, "try");
    check(!s.configWrites && !s.starts && !s.scans && s.catalogReads === 1,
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
      await s.open();
      await language(code);
      layout("welcome");
      remember("[data-setup-quick]");
      remember("[data-setup-connect]");
      remember("[data-setup-voice]");
      check(!s.voiceMounts && !s.calls("info"), "Language selection mounted enrollment");
      await click("[data-setup-voice]");
      layout("voice");
      remember("#setup-title small");
      remember("[data-voice-skip]");
      remember(".vs-card strong");
      remember(".vs-privacy");
      await s.click("skip");
      layout("welcome");
      check(!select("state") && !s.finished.length && !s.starts && s.done[0] === false,
        "Skipping recording requested the microphone or closed the wizard");
      await click("[data-setup-connect]");
      layout("choose");
      remember("[data-setup-profile]");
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
      check(s.scans === 1 && s.configWrites === 1 && s.connection?.local_model &&
        s.connection.model === "local-demo" && !s.connection.use_for_background &&
        !s.connection.api_key && !s.connection.remember_key,
        "Unexpected local connection settings");
      layout("role");
      remember("[data-setup-next]");
      const address = query("[data-setup-address]");
      check(!address.value && address.placeholder === "ご主人様" && !query("[data-setup-persona]").value,
        "First run did not start with the default profile");
      await click("[data-setup-next]");
      s.expectFinish(true, "chat");
      check(s.catalogReads === 1 && !s.starts && s.voiceMounts === 1, "Unexpected profile write or mic restart");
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
