"use strict";
const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const { pathToFileURL } = require("node:url");

// Shared by local windows and a still-running backend after a UI restart.
// Never expose this value on window, in the URL, or to unrelated origins.
function readDesktopSecret(profile) {
  const file = path.join(profile, "desktop-session");
  try {
    fs.writeFileSync(file, crypto.randomBytes(32).toString("hex"), { mode: 0o600, flag: "wx" });
  } catch (err) {
    if (err.code !== "EEXIST") throw err;
  }
  const value = fs.readFileSync(file, "utf8");
  if (!/^[a-f0-9]{64}$/.test(value)) throw new Error("Invalid desktop session");
  return value;
}

function installSession(win, secret, port = 12493, consoleId = () => null) {
  const wc = win.webContents;
  const file = pathToFileURL(path.join(__dirname, "..", "dist", "index.html")).href;
  wc.setWindowOpenHandler(() => ({ action: "deny" }));
  wc.on("will-navigate", (event, next) => { if (next !== file) event.preventDefault(); });
  wc.session.webRequest.onBeforeSendHeaders((details, callback) => {
    const url = new URL(details.url);
    const headers = details.requestHeaders;
    const local = (url.protocol === "ws:" || url.protocol === "http:") &&
      (url.hostname === "127.0.0.1" || url.hostname === "localhost") && url.port === String(port);
    // The console is a second window drawn by the same page. Its previews load there.
    const ours = details.webContentsId != null && [wc.id, consoleId()].includes(details.webContentsId);
    if (local && !wc.isDestroyed() && ours && wc.getURL().split("#")[0] === file) {
      headers["X-Jikimao-Desktop"] = secret;
    }
    callback({ requestHeaders: headers });
  });
}
module.exports = { readDesktopSecret, installSession };
