import fs from "fs";
import path from "path";
import { execFileSync, execSync, spawnSync } from "child_process";
import { fileURLToPath } from "url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const APP_DIR = path.resolve(__dirname, "..");
const ROOT_DIR = path.resolve(APP_DIR, "..");
const DIST_DIR = path.join(APP_DIR, "dist");
const STAGE_DIR = path.join(APP_DIR, ".asar-stage");
const OUT_ASAR = path.join(APP_DIR, "app-new.asar");

const CLIENT_DIR = process.env.PET_CLIENT_DIR || path.join(ROOT_DIR, "client");
const TARGET_ASAR = path.join(CLIENT_DIR, "resources", "app.asar");
const BACKEND_FRONTEND =
  process.env.PET_BACKEND_FRONTEND ||
  path.join(ROOT_DIR, "body", "jikimao-server", "frontend");

function copyDir(src, dst) {
  fs.mkdirSync(dst, { recursive: true });
  for (const entry of fs.readdirSync(src, { withFileTypes: true })) {
    const s = path.join(src, entry.name);
    const d = path.join(dst, entry.name);
    if (entry.isDirectory()) copyDir(s, d);
    else fs.copyFileSync(s, d);
  }
}

if (!fs.existsSync(path.join(DIST_DIR, "index.html"))) {
  console.error("dist/index.html not found. Run `npm run build` first.");
  process.exit(1);
}

// 1. Stage minimal Electron app (zero node_modules bloat!)
fs.rmSync(STAGE_DIR, { recursive: true, force: true });
fs.mkdirSync(STAGE_DIR, { recursive: true });

const pkg = JSON.parse(fs.readFileSync(path.join(APP_DIR, "package.json"), "utf8"));
const runtimePkg = {
  name: pkg.name,
  version: pkg.version,
  main: pkg.main,
};
fs.writeFileSync(path.join(STAGE_DIR, "package.json"), JSON.stringify(runtimePkg, null, 2));
copyDir(path.join(APP_DIR, "electron"), path.join(STAGE_DIR, "electron"));
copyDir(DIST_DIR, path.join(STAGE_DIR, "dist"));
if (fs.existsSync(path.join(APP_DIR, "resources"))) {
  copyDir(path.join(APP_DIR, "resources"), path.join(STAGE_DIR, "resources"));
}

// 2. Pack app.asar
if (fs.existsSync(OUT_ASAR)) fs.unlinkSync(OUT_ASAR);
console.log("> Packing app.asar...");
const asarArgs = ["--yes", "@electron/asar", "pack", STAGE_DIR, OUT_ASAR];
if (process.platform === "win32") {
  const quote = (s) => `"${String(s).replace(/"/g, '\\"')}"`;
  execSync(`npx ${asarArgs.map(quote).join(" ")}`, {
    cwd: APP_DIR,
    stdio: "inherit",
    env: process.env,
  });
} else {
  execFileSync("npx", asarArgs, {
    cwd: APP_DIR,
    stdio: "inherit",
    env: process.env,
  });
}
fs.rmSync(STAGE_DIR, { recursive: true, force: true });

// 3. Replace standalone client app.asar
if (fs.existsSync(CLIENT_DIR)) {
  if (process.platform === "win32") {
    spawnSync("taskkill", ["/IM", "jikimao-pet.exe", "/F"], { stdio: "ignore" });
  }
  fs.mkdirSync(path.dirname(TARGET_ASAR), { recursive: true });
  fs.copyFileSync(OUT_ASAR, TARGET_ASAR);
  console.log("> Deployed client app.asar:", TARGET_ASAR);
}

// 4. Sync static build to backend frontend/ (browser mode fallback)
if (fs.existsSync(path.dirname(BACKEND_FRONTEND))) {
  fs.rmSync(BACKEND_FRONTEND, { recursive: true, force: true });
  copyDir(DIST_DIR, BACKEND_FRONTEND);
  console.log("> Synced static frontend:", BACKEND_FRONTEND);
}

console.log("> Deploy complete!");
