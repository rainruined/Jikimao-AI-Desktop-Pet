"""Hidden Electron regression for role portraits and damaged Live2D recovery.

Only the reviewed public rigs are served from loopback. The renderer has a
temporary profile, simulated sockets, no credentials, no audio and no devices.
"""
import argparse
import json
from pathlib import Path
import tempfile

import check_desktop_session as smoke
import check_release
import check_starcat


FIXTURE = check_starcat.FIXTURE + r"""
window.petApi.updateModelRect = box => { window.hasPetBounds = !!box };
// Cubism defers most of these fetches until the first interaction.
window.checkBindings = async () => {
  const {settings, motionManager: manager, physics} = rig.internalModel;
  const expressions = await Promise.all(settings.expressions.map((_, i) =>
    manager.expressionManager.loadExpression(i)));
  const motions = await Promise.all(Object.entries(settings.motions).flatMap(([group, items]) =>
    items.map((_, i) => manager.loadMotion(group, i))));
  return {expressions: expressions.length, motions: motions.length,
    groups: Object.keys(settings.motions), bound: !!physics && expressions.every(Boolean) && motions.every(Boolean)};
};
const pose = () => JSON.stringify({
  position: [rig.x, rig.y], scale: [rig.scale.x, rig.scale.y], anchor: [rig.anchor.x, rig.anchor.y],
  world: rig.worldTransform, draw: rig.internalModel.drawingMatrix, viewport: rig.internalModel.viewport,
  time: [rig.deltaTime, rig.elapsedTime], stage: [pixi.stage.x, pixi.stage.y], crop: pixi.view.style.clipPath,
  screen: pixi.renderer.objectRenderer.renderingToScreen, target: !!pixi.renderer.renderTexture.current,
  framebuffer: !!pixi.renderer.gl.getParameter(pixi.renderer.gl.FRAMEBUFFER_BINDING),
});
window.inspectPortrait = async () => {
  const renderer = pixi.renderer;
  rig.deltaTime = 17;
  const before = pose();
  const png = stage.portrait();
  const unchanged = before === pose();
  if (!png?.startsWith("data:image/png;base64,")) return {empty: true};
  // Put this model completely outside the window and change its pivot.
  pixi.stage.position.set(-299, -343);
  rig.position.set(1700, 507);
  rig.scale.set(.03);
  rig.anchor.set(.73, .22);
  rig.deltaTime = 0;
  pixi.render();
  const shifted = pose();
  const same = png === stage.portrait() && shifted === pose();
  const extract = renderer.extract.pixels;
  renderer.extract.pixels = () => { throw Error("readback failed") };
  let recovered;
  try { recovered = stage.portrait() === undefined && shifted === pose() }
  finally { renderer.extract.pixels = extract }
  pixi.stage.position.set(0, 0);
  rig.position.set(250, 380);
  rig.anchor.set(.5, .5);
  rig.scale.set(.15);
  pixi.render();
  const live = pixi.view.toDataURL().length > 14000 && renderer.gl.getError() === 0;
  const image = new Image();
  image.src = png;
  await image.decode();
  const canvas = document.createElement("canvas");
  const width = canvas.width = image.width, height = canvas.height = image.height;
  const ctx = canvas.getContext("2d");
  ctx.drawImage(image, 0, 0);
  const pixels = ctx.getImageData(0, 0, width, height).data;
  let transparent = 0, solid = 0;
  for (let i = 3; i < pixels.length; i += 4) {
    transparent += pixels[i] === 0;
    solid += pixels[i] >= 240;
  }
  const valid = width > 300 && width <= 720 && height > 800 && height <= 1080 &&
    transparent > 15000 && solid > 50000;
  return {width, height, valid, unchanged, same, recovered, live};
};
"""


PROGRAM = r"""
const {app, BrowserWindow} = require("electron");
const fs = require("node:fs"), path = require("node:path"), http = require("node:http");
app.setPath("userData", process.cwd());
const models = __MODELS__, files = __FILES__;
const result = {errors: [], frames: {}};
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
function done(code) {
  fs.writeFileSync("result.json", JSON.stringify(result));
  app.exit(code);
}
const server = http.createServer((req, res) => {
  const file = files[decodeURI(req.url.split("?")[0])];
  if (typeof file !== "string") { res.writeHead(404); res.end(); return }
  res.writeHead(200, {"Access-Control-Allow-Origin": "*", "Content-Type":
    file.endsWith(".png") ? "image/png" : file.endsWith(".json") ? "application/json" : "application/octet-stream"});
  fs.createReadStream(file).pipe(res);
});
app.whenReady().then(async () => {
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  const origin = "http://127.0.0.1:" + server.address().port;
  const index = path.join(__dirname, "dist/index.html");
  fs.writeFileSync(index, fs.readFileSync(index, "utf8").replace("__ORIGIN__", origin));
  const win = new BrowserWindow({show: false, width: 500, height: 760, useContentSize: true,
    webPreferences: {sandbox: true, contextIsolation: true, backgroundThrottling: false}});
  const wc = win.webContents;
  wc.setAudioMuted(true);
  wc.session.setPermissionCheckHandler(() => false);
  wc.session.setPermissionRequestHandler((_wc, _permission, cb) => cb(false));
  wc.session.webRequest.onBeforeRequest((d, cb) => cb({
    cancel: /^(?:https?|wss?):/.test(d.url) && !d.url.startsWith(origin + "/")
  }));
  const js = code => wc.executeJavaScript(code);
  const wait = async code => {
    for (let i = 0; i < 100; ++i) { if (await js(code)) return; await delay(100) }
    throw Error("Timed out waiting for " + code);
  };
  await win.loadFile(index);
  await wait("!!window.ws");
  await js("window.catalog=" + JSON.stringify(models) +
    ";localStorage.setItem('jikimao-frame:StarCat_Reactions', 'half');true");
  const select = async model => {
    const event = {type: "set-model-and-conf", model_info: model, conf_uid: "fixture", conf_name: "Test"};
    await js("window.previousRig=window.rig;window.rig=null;window.pixi=null;ws.emit(" + JSON.stringify(event) + ");true");
  };
  const verifyFallback = async (url = "/missing/model.model3.json") => {
    await select({name: "broken", url, imported: true, kScale: .2});
    await wait("!!document.querySelector('.orbit-missing') && !!document.querySelector('.orbit-pet')");
    await delay(200);
    await js("modelRefs();true");
    if (!await js("hasPetBounds && stage.fallbackReason==='model' && !!stage.portrait() && " +
        "document.querySelectorAll('.live2d-stage').length===1")) result.errors.push("fallback bounds or appearance");
    if (!await js("stage.resetPosition(); !localStorage.getItem('jikimao-pos:broken') && " +
        "!localStorage.getItem('jikimao-pos:jikimao_orbit')")) result.errors.push("saved a temporary position");
  };
  await verifyFallback("");
  for (const model of models) {
    await select(model);
    await wait("modelRefs() && rig!==window.previousRig && !!window.pixi");
    if (!await js("rig.automator.autoUpdate") || await js("!!pixi.view.style.clipPath") !== (model.name==="StarCat_Reactions"))
      result.errors.push("motion or framing: " + model.name);
    await js("pixi.stop();rig.automator.autoUpdate=false;advance(360).then(()=>true)");
    const shot = result.frames[model.name] = await js("inspectPortrait()");
    Object.assign(shot, await js("checkBindings()"));
    if (!shot.bound || Object.values(model.emotionMap).some(i => !Number.isInteger(i) || i < 0 || i >= shot.expressions) ||
        model.motionGroups?.some(name => !shot.groups.includes(name))) result.errors.push("bindings: " + model.name);
    if (!shot.valid || !shot.unchanged || !shot.same || !shot.recovered || !shot.live)
      result.errors.push("portrait: " + model.name);
  }
  await verifyFallback();
  await select(models[0]);
  await wait("modelRefs() && rig!==window.previousRig && !!window.pixi");
  if (!await js("!document.querySelector('.orbit-missing') && !stage.fallbackReason && " +
      "document.querySelectorAll('.live2d-stage').length===1 && !!stage.portrait()")) result.errors.push("restoring model");
  if (!await js("!stats.audio && !stats.screen && !stats.prompts")) result.errors.push("unexpected capture or prompt");
  done(result.errors.length ? 3 : 0);
}).catch(error => { result.failure = String(error).slice(0, 180); done(4) });
setTimeout(() => done(5), 45000);
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path)
    parser.add_argument("--temp", type=Path, default=Path(tempfile.gettempdir()))
    parser.add_argument("--client", type=Path)
    args = parser.parse_args()
    catalog = check_release.public_catalog()
    files = {}
    for name, digest in catalog["files"].items():
        path = smoke.ROOT / check_release.PUBLIC_MODEL_DIR / name
        if path.resolve() != path:
            raise ValueError("Unexpected link in the model directory")
        check_release.check_live2d_digest(name, path.read_bytes(), digest)
        files["/live2d-models/" + name] = str(path)
    script = PROGRAM.replace("__FILES__", json.dumps(files)).replace("__MODELS__", json.dumps(catalog["models"]))
    return smoke.main(startup=True, fixture=FIXTURE, program=script, timeout=55,
                      dist=args.dist, staging_root=args.temp, client=args.client)


if __name__ == "__main__":
    raise SystemExit(main())
