"use strict";

const fs = require("node:fs");
const path = require("node:path");
const os = require("node:os");
const { pathToFileURL } = require("node:url");
const { t } = require("./ui-language.cjs");

const page = pathToFileURL(path.join(__dirname, "..", "dist", "index.html")).href;
const modelBase = "jkm-model://local/";

function modelPath() {
  const override = process.env.JIKIMAO_AGY_MODEL;
  if (override) {
    return path.resolve(override, /\.model3\.json$/i.test(override) ? "" : "Gemini_Chan.model3.json");
  }
  const roots = [path.resolve(path.dirname(process.execPath), ".."), path.resolve(__dirname, "../..")];
  const files = roots.map((root) => path.join(root, "body", "jikimao-server",
    "live2d-models", "jikimao", "Gemini_Chan.model3.json"));
  return files.find((file) => fs.existsSync(file)) || files[0];
}

function modelHandler(model) {
  const root = path.dirname(model);
  return async (request) => {
    try {
      const url = new URL(request.url);
      const name = decodeURIComponent(url.pathname.slice(1));
      if (request.method !== "GET" || !request.url.startsWith(modelBase) ||
          !name || name.startsWith("/") || /[\\:\0]/.test(name) || name.split("/").includes("..") ||
          !/\.(?:moc3|png|(?:model3|physics3|pose3|motion3|exp3|cdi3|userdata3)\.json)$/i.test(name)) {
        return new Response(null, { status: 403 });
      }
      const file = await fs.promises.realpath(path.resolve(root, name));
      const rel = path.relative(await fs.promises.realpath(root), file);
      if (path.isAbsolute(rel) || rel.startsWith("..")) return new Response(null, { status: 403 });
      const mime = { ".json": "application/json", ".png": "image/png" };
      return new Response(await fs.promises.readFile(file), {
        headers: {
          "Content-Type": mime[path.extname(file).toLowerCase()] || "application/octet-stream",
          "Access-Control-Allow-Origin": "*",
          "X-Content-Type-Options": "nosniff",
        },
      });
    } catch {
      return new Response(null, { status: 404 });
    }
  };
}

function setupAgy({ ipcMain, protocol, win, Session = require("./agy-acp.cjs").AgySession }) {
  const model = modelPath();
  protocol.handle("jkm-model", modelHandler(model));
  const wc = win.webContents;
  wc.setWindowOpenHandler(() => ({ action: "deny" }));
  for (const event of ["will-navigate", "will-frame-navigate", "will-redirect", "will-attach-webview"]) {
    wc.on(event, (ev) => ev.preventDefault());
  }
  wc.session.setPermissionRequestHandler((_wc, _permission, reply) => reply(false));
  wc.session.setPermissionCheckHandler(() => false);

  function handle(channel, fn) {
    ipcMain.handle(channel, (event, ...args) => {
      if (wc.isDestroyed() || event.sender !== wc || event.senderFrame !== wc.mainFrame ||
          event.senderFrame?.url !== page || wc.getURL() !== page) {
        throw new Error("Unauthorized sender");
      }
      return fn(...args);
    });
  }

  let session, cwd;
  function close() {
    session?.close();
    session = null;
    // Retain any files the user generated. This only removes an empty directory.
    if (cwd) fs.rmdir(cwd, () => {});
    cwd = null;
  }
  function notify(channel, value) {
    if (!wc.isDestroyed() && wc.getURL() === page && typeof value === "string") {
      wc.send(channel, value);
    }
  }
  handle("agy:model", () => modelBase + encodeURIComponent(path.basename(model)));
  handle("agy:cancel", () => session?.cancel());
  handle("agy:send", async (text) => {
    if (typeof text !== "string" || !text.trim() || text.length > 32768) {
      return { ok: false, error: t("INPUT") };
    }
    try {
      if (!session) {
        cwd = fs.mkdtempSync(path.join(os.tmpdir(), "jikimao-agy-"));
        session = new Session({
          cwd,
          onText: (delta) => notify("agy:text", delta),
          onStatus: (status) => notify("agy:status", status),
        });
      }
      await session.send(text);
      return { ok: true };
    } catch (error) {
      if (error?.code === "CANCELLED") return { ok: false, cancelled: true };
      if (!session) {
        close();
        return { ok: false, error: t("agyFolder") };
      }
      return { ok: false, error: error.message };
    }
  });
  wc.on("render-process-gone", close);
  win.once("closed", close);
  return { close, refreshStatus: () => session?.refreshStatus() };
}

module.exports = { setupAgy, modelHandler, page };
