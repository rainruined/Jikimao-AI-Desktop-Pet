"use strict";

const path = require("node:path");

// One launcher process owns only the service it started. A pre-existing engine
// is always reused as-is. GPUs are attempted once before the CPU path.
function plans(spec, environment = process.env) {
  const cpu = { ...spec, args: (spec.args || []).filter((arg) => arg !== "--use_gpu") };
  const override = (environment.JIKIMAO_VOICEVOX_GPU || "").trim();
  const preferGPU = override ? override === "1" : spec.preferGPU === true;
  if (!preferGPU) return [cpu];
  return [
    { ...cpu, args: [...cpu.args, "--use_gpu"], timeoutSec: Math.min(15, cpu.timeoutSec || 90) },
    cpu,
  ];
}

function environmentForVoice(source, base) {
  // Keep credentials and cloud/CLI settings out of the synthesis process.
  const allowed = new Set([
    "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "PATH", "WINDIR", "PUBLIC", "COMSPEC",
    "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "PROGRAMFILES", "PROGRAMDATA",
    "SYSTEMDRIVE", "PATHEXT", "CUDA_PATH",
  ]);
  const env = Object.fromEntries(Object.entries(source).filter(([key]) => allowed.has(key.toUpperCase())));
  for (const key of ["APPDATA", "LOCALAPPDATA", "USERPROFILE", "HOME", "XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME"]) {
    env[key] = path.join(base, key);
  }
  return env;
}

async function startVoice(spec, { checkPort, tryLaunch, closing, env = process.env }) {
  for (const plan of plans(spec, env)) {
    if (closing()) return { ok: false };
    if (await checkPort(spec.port)) return { ok: true, skipped: true };
    if (closing()) return { ok: false };
    if (await tryLaunch(plan, plan.timeoutSec || 90)) return { ok: true };
  }
  return { ok: false };
}

module.exports = { plans, environmentForVoice, startVoice };
