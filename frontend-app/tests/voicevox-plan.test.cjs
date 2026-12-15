const test = require("node:test");
const assert = require("node:assert/strict");
const { plans, environmentForVoice, startVoice } = require("../electron/voicevox-plan.cjs");
const svc = { id: "voicevox", args: ["--host", "127.0.0.1", "--port", "50021", "--cpu_num_threads", "5"],
  port: 50021, timeoutSec: 90, preferGPU: true };
const opt = { env: {}, checkPort: async () => false, closing: () => false };

test("VOICEVOX tries DirectML before CPU, preserving voice settings and input spec", async () => {
  const [accelerated, cpu] = plans(svc, {});
  assert.deepEqual(accelerated.args, [...svc.args, "--use_gpu"]);
  assert.deepEqual(cpu.args, svc.args);
  assert.deepEqual(plans(svc, { JIKIMAO_VOICEVOX_GPU: "0" }), [cpu]);
  assert.equal(plans({ ...svc, preferGPU: false }, {}).length, 1);
  const log = [];
  const result = await startVoice(svc, { ...opt, tryLaunch: async (a, timeout) => {
    log.push([a.id, timeout, a.args.includes("--use_gpu")]);
    return log.length === 2;
  }});
  assert.equal(result.ok, true);
  assert.deepEqual(log, [["voicevox", 15, true], ["voicevox", 90, false]]);
});

test("Never launch another engine over an occupied port or during shutdown", async () => {
  assert.equal((await startVoice(svc, { ...opt, checkPort: async () => true })).skipped, true);
  let closing = false;
  let calls = 0;
  await startVoice(svc, { ...opt, closing: () => closing, tryLaunch: async () => {
    closing = true; calls++; return false;
  }});
  assert.equal(calls, 1);
});

test("No foreground credentials, provider settings or old profile inherited", () => {
  const env = environmentForVoice({ Path: "tools", GEMINI_API_KEY: "unused", JIKIMAO_KEY: "test",
    OPENAI_API_KEY: "test", userprofile: "other", XAI_API_KEY: "test", TEMP: "temp" }, "runtime");
  assert.equal(env.Path, "tools");
  assert.equal(env.TEMP, "temp");
  assert.ok(env.USERPROFILE.startsWith("runtime"));
  assert.ok(!JSON.stringify(env).match(/unused|other|API_KEY|JIKIMAO_KEY/));
});
