"""Offline Electron smoke test. Uses a temporary app and a loopback mock only."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CLIENT = ROOT / "client"
JS = r"""
const { app, BrowserWindow } = require("electron");
const http = require("node:http");
const fs = require("node:fs");
const path = require("node:path");
const crypto = require("node:crypto");
const auth = require("./electron/desktop-session.cjs");
const base = process.cwd();
app.setPath("userData", base);
app.disableHardwareAcceleration();
const secret = auth.readDesktopSecret(base);
const state = {};
function done(code) {
  fs.writeFileSync(path.join(base, "result.json"), JSON.stringify(state));
  app.exit(code);
}
const server = http.createServer((req, res) => {
  // The console's previews and a page nobody vouched for ask from other windows.
  state[req.url === "/api/jkm/models" ? "http" : req.url.slice(1)] = req.headers["x-jikimao-desktop"] === secret;
  res.writeHead(200, {"Access-Control-Allow-Origin":"*"});
  res.end("ok");
});
server.on("upgrade", (req, socket) => {
  state.ws = req.headers["x-jikimao-desktop"] === secret;
  const accept = crypto.createHash("sha1").update(req.headers["sec-websocket-key"]+
    "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest("base64");
  socket.write("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: "+accept+"\r\n\r\n");
  setTimeout(() => done(state.http && state.ws && state.preview && state.stranger === false ? 0 : 3), 350);
});
server.on("error", () => done(5));
app.whenReady().then(() => {
  // Any free port. The installed app may be running on its own at the moment.
  server.listen(0,"127.0.0.1",async () => {
    const port=server.address().port, file=path.join(__dirname, "dist/index.html");
    const create=()=>new BrowserWindow({show:false, webPreferences:{sandbox:true,contextIsolation:true}});
    const win=create(), room=create(), stranger=create();
    auth.installSession(win,secret,port,()=>room.webContents.id);
    const ask=(from,name)=>from.webContents.executeJavaScript("fetch('http://127.0.0.1:"+port+"/"+name+"').then(r=>r.text())");
    await Promise.all([win.loadFile(file),room.loadFile(file),stranger.loadFile(file)]);
    await ask(win,"api/jkm/models");
    await ask(room,"preview");
    await ask(stranger,"stranger");
    await win.webContents.executeJavaScript("window.testWs=new WebSocket('ws://127.0.0.1:"+port+"/client-ws'); true");
  });
});
setTimeout(() => done(4), 9000);
"""


def main(*, startup=False, fixture=None, program=None, timeout=25,
         dist=None, staging_root=None, stage_app=None, client=None):
    runtime = Path(client) if client else CLIENT
    base = Path(staging_root) if staging_root else ROOT / ".runtime/temp"
    base.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=base, ignore_cleanup_errors=True) as staging:
        path = Path(staging)
        app = path / "resources/app"
        (app / "dist").mkdir(parents=True)
        (app / "electron").mkdir()
        for src in runtime.iterdir():
            if src.is_file() and src.suffix.lower() in {".exe", ".bin", ".dat", ".dll", ".pak"}:
                shutil.copyfile(src, path / src.name)
        if startup:
            shutil.copyfile(runtime / "vk_swiftshader_icd.json", path / "vk_swiftshader_icd.json")
        shutil.copytree(runtime / "locales", path / "locales")
        shutil.copyfile(ROOT / "frontend-app/electron/desktop-session.cjs", app / "electron/desktop-session.cjs")
        (app / "package.json").write_text(json.dumps(dict(name="session-smoke", main="main.cjs")))
        if startup:
            shutil.copytree(dist or runtime / "resources/app/dist", app / "dist", dirs_exist_ok=True)
            index = app / "dist/index.html"
            index.write_text(index.read_text("utf8").replace("<head>", "<head><script>" + (fixture or FIXTURE) + "</script>"), encoding="utf8")
        else:
            (app / "dist/index.html").write_text("<!doctype html><title>Offline check</title>")
        (app / "main.cjs").write_text(program or (STARTUP if startup else JS), encoding="utf8")
        env = {**os.environ, "APPDATA": staging, "LOCALAPPDATA": staging, "TEMP": staging, "TMP": staging}
        for key in ("ELECTRON_RUN_AS_NODE", "PET_LAUNCHER_CONFIG", "PET_TOP_GUARD_SCRIPT",
                    "VITE_DEV_SERVER_URL", "JIKIMAO_AGY_ONLY", "JIKIMAO_DEV_PREVIEW", "JIKIMAO_BRAIN"):
            env.pop(key, None)
        if stage_app is not None:
            stage_app(app)
        graphics = ["--use-gl=angle", "--use-angle=swiftshader"] if startup else ["--disable-gpu"]
        exe = path / "jikimao-pet.exe"
        if not exe.is_file():
            exe = path / "electron.exe"
        proc = subprocess.run([str(exe), *graphics, "--disable-background-networking",
                               "--user-data-dir=" + staging], cwd=path, timeout=timeout, env=env,
                              creationflags=subprocess.CREATE_NO_WINDOW)
        result = path / "result.json"
        print("Electron startup" if startup else "Electron HTTP/WS check", result.read_text() if result.exists() else "no result")
        return proc.returncode


STARTUP = r"""
const {app, BrowserWindow} = require("electron");
const path = require("node:path");
const fs = require("node:fs");
app.setPath("userData",process.cwd());
app.commandLine.appendSwitch("autoplay-policy","no-user-gesture-required");
const result = {errors:[]};
function finish(exitCode) {
  fs.writeFileSync(path.join(process.cwd(),"result.json"), JSON.stringify(result));
  app.exit(exitCode);
}
const delay = n => new Promise(r => setTimeout(r,n));
let win;
app.whenReady().then(async () => {
  win = new BrowserWindow({show:false,webPreferences:{sandbox:true,contextIsolation:true,backgroundThrottling:false}});
  const wc = win.webContents;
  wc.session.setPermissionCheckHandler(()=>false);
  wc.session.setPermissionRequestHandler((_wc,_permission,respond)=>respond(false));
  wc.session.webRequest.onBeforeRequest((details, cb)=>cb({cancel:/^(?:https?|wss?):/.test(details.url)}));
  wc.on("console-message", (_ev, level, msg) => {
    if(level===3 && result.errors.length<4) result.errors.push(String(msg).slice(0,160));
  });
  await win.loadFile(path.join(__dirname,"dist/index.html"));
  const js = code=>wc.executeJavaScript(code);
  const until = async code => {
    for (let i=0;i<90;i++) {
      if(await js(code)) return true;
      await delay(100);
    }
    return false;
  };
  result.micOn = await until('!!document.querySelector("[title=关闭麦克风]")');
  result.calls = await js("({...window.stats})");
  if (!result.micOn) return finish(2);
  await js('window.petApi={getScreenSourceId:async()=>"screen:fixture",updateComponentHover(){},clearHover(){},setOverlayOpen(){}};'+
    'ws.emit({type:"jikimao-screen",on:true,request_id:"watch-check"})');
  result.watching = await until('!!document.querySelector("[title=停止观看屏幕]")');
  result.firstFrame = await until('stats.firstFrame===true');
  await js('ws.emit({type:"jikimao-screen",on:false,request_id:"stop-check"});document.querySelector("[title=关闭麦克风]").click()');
  await delay(100);
  await js('ws.close()');
  await delay(3600);
  result.muted = await js('!!document.querySelector("[title=开启麦克风]") && track.readyState==="ended"');
  result.end = await js("({...window.stats})");
  finish(result.watching && result.firstFrame && result.end.stopConfirmed && !result.end.sharing && result.muted && !result.end.prompts && result.end.audio===1 &&
    !result.calls.screen && result.end.screen===1 && result.end.connections>=2 ? 0 : 3);
}).catch(error=>{result.failure=String(error).slice(0,200);finish(4)});
setTimeout(()=>finish(5),20500);
"""

FIXTURE = r"""
window.stats = {connections:0, prompts:0, audio:0, screen:0};
window.confirm=()=>{stats.prompts++;return false};
localStorage.setItem("jikimao-pet-settings-v1",JSON.stringify({autoStartMic:false,voiceMargin:0.05}));
window.WebSocket=class FakeSocket {
  static OPEN=1;
  constructor(){
    this.readyState=0;
    setTimeout(()=>{
      if (this.readyState===3) return;
      window.ws=this;
      stats.connections++;
      this.readyState=1;
      this.onopen?.();
      this.emit({type:"control", text:"start-mic"});
    },50);
  }
  emit(data){this.onmessage?.({data:JSON.stringify(data)})}
  send(s){
    const msg=JSON.parse(s);
    if(msg.type==="jikimao-watch-state") {
      stats.sharing=msg.on;
      if(msg.request_id==="stop-check") stats.stopConfirmed=msg.on===false && window.testTrack?.readyState==="ended";
    }
    if(msg.type==="jikimao-watch-frame" && msg.request_id==="watch-check") {
      stats.firstFrame=stats.sharing && msg.image?.startsWith("data:image/jpeg;base64,") && msg.image.length>200;
    }
  }
  close(){this.readyState=3; this.onclose?.();}
};
navigator.mediaDevices.getUserMedia=async constraints=>{
  if (constraints.video?.mandatory?.chromeMediaSourceId==="screen:fixture") {
    stats.screen++;
    const canvas=document.createElement("canvas");
    canvas.width=640;
    canvas.height=360;
    const ctx=canvas.getContext("2d");
    const fake=canvas.captureStream(12);
    window.testTrack=fake.getVideoTracks()[0];
    const timer=setInterval(()=>{
      if (fake.getVideoTracks()[0].readyState!=="live") return clearInterval(timer);
      ctx.fillStyle="#5f69b1";
      ctx.fillRect(0,0,canvas.width,canvas.height);
    },70);
    return fake;
  }
  stats.audio++;
  window.context=new AudioContext();
  const fake=context.createMediaStreamDestination().stream;
  window.track=fake.getAudioTracks()[0];
  return fake;
};
navigator.mediaDevices.getDisplayMedia=async()=>{
  stats.screen++;
  return document.createElement("canvas").captureStream(1);
};
"""


if __name__ == "__main__":
    import sys
    raise SystemExit(main(startup="--startup" in sys.argv))
