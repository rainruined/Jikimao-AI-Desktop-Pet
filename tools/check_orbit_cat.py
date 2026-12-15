"""离线验收极其猫轻量版。仅启动隔离的测试窗口，不读取用户角色或启动本机服务。"""
import argparse
import json
from pathlib import Path
import re
import shutil
import sys

import check_desktop_session as smoke


FIXTURE = r"""
if (window === window.parent) {
  const cat = __MODEL__;
  const item = __STUDIO_ITEM__;
  const role = {id:"fixture", name:"极其猫", persona:"", selected:cat.name, models:[cat.name]};
  window.fixture = {cat, taps:[], hover:{}, capture:0, menus:0};
  window.petApi = {
    previewMode:true, // tools/windows/portable.cjs enables the local desktop session
    initialViewport:{area:{x:0,y:0,width:1000,height:600},left:0,top:0,width:1000,height:600},
    onViewport(cb){ fixture.viewport=cb; return ()=>{} },
    setOverlayOpen(open, mode){fixture.mode=open?mode:"pet"},
    updateComponentHover(key,on){fixture.hover[key]=on},
    clearHover(){fixture.hover={}},
    updateModelRect(rect,mesh){fixture.rect=rect;fixture.mesh=mesh},
    updateBubbleRect(rect){fixture.bubble=rect},
    onPetAction(cb){fixture.action=cb;return ()=>{}},
    onGaze(cb){fixture.gaze=cb;return ()=>{}},
    showPetContextMenu(){fixture.menus++}
  };
  localStorage.setItem("jikimao-pet-settings-v1",JSON.stringify({
    micStartupVersion:2,autoStartMic:false,showFloatingPill:false,backendHttpUrl:"http://127.0.0.1:17777"
  }));
  window.WebSocket=class {
    static OPEN=1;
    constructor(){
      this.readyState=0;
      setTimeout(()=>{
        if (this.readyState===3) return;
        fixture.socket=this;
        this.readyState=1;
        this.onopen?.();
        this.model(cat);
      },40);
    }
    close(){this.readyState=3;this.onclose?.()}
    emit(data){this.onmessage?.({data:JSON.stringify(data)})}
    model(model_info){this.emit({type:"set-model-and-conf",model_info})}
    send(raw){const m=JSON.parse(raw);if(m.type==="jikimao-tap")fixture.taps.push(m)}
  };
  navigator.mediaDevices.getUserMedia=navigator.mediaDevices.getDisplayMedia=async()=>{
    fixture.capture++;throw Error("无采集权限")
  };
  window.fetch=async url=>{
    const p=new URL(url,location.href).pathname;
    const data=p.endsWith("/studio")?{active:role.id,owner:role.id,models:[item],roles:[role]}:
      p.endsWith("/models")?{current:cat.name,models:[item]}:{};
    return new Response(JSON.stringify(data),{headers:{"Content-Type":"application/json"}});
  };
}
"""

PROGRAM = r"""
const {app,BrowserWindow}=require("electron"),fs=require("node:fs"),path=require("node:path");
app.setPath("userData",process.cwd());
app.setPath("sessionData",process.cwd());
app.setPath("crashDumps",process.cwd());
app.commandLine.appendSwitch("force-device-scale-factor",__SNAPSHOT__ ? "2" : "1");
const wait=ms=>new Promise(r=>setTimeout(r,ms));
let win;
const result={errors:[],checks:0};
// Check the rendered pixels as well as the selected animation state. Hash a
// small copy so the test never changes the actor's own drawing context.
function readFrame(container) {
  const art=document.querySelector(container+" canvas.orbit-art[data-frame]");
  if(!art?.dataset.frame || !art.clientWidth || !art.clientHeight)return null;
  const sample=document.createElement("canvas");
  sample.width=sample.height=96;
  const ctx=sample.getContext("2d");
  ctx.drawImage(art,0,0,96,96);
  const data=ctx.getImageData(0,0,96,96).data;
  let hash=2166136261, painted=0;
  for(let i=0;i<data.length;i++){
    if(i%4===3 && data[i]>=128)painted++;
    hash=Math.imul(hash^data[i],16777619);
  }
  if(painted<384 || painted>96*92)return null;
  return {name:art.dataset.frame,hash};
}
function finish(code){
  fs.writeFileSync(path.join(process.cwd(),"result.json"),JSON.stringify(result));
  app.exit(code);
}
app.whenReady().then(async()=>{
  win=new BrowserWindow({width:1000,height:600,show:false,frame:false,transparent:true,focusable:false,
    webPreferences:{offscreen:true,sandbox:true,contextIsolation:true,backgroundThrottling:false}});
  const wc=win.webContents;
  wc.session.setPermissionRequestHandler((_wc,_p,respond)=>respond(false));
  wc.session.setPermissionCheckHandler(()=>false);
  wc.session.webRequest.onBeforeRequest((d,cb)=>{
    const blocked=/^(?:https?|wss?):/.test(d.url);
    if(blocked)result.errors.push("unexpected request");
    cb({cancel:blocked});
  });
  wc.on("console-message", (_ev,level,msg)=>{
    if(level===3 && result.errors.length<4)result.errors.push(String(msg).slice(0,190));
  });
  const js=s=>wc.executeJavaScript(s);
  const check=(ok,label)=>{result.checks++;if(!ok)throw Error(label)};
  const until=async(s,label,attempts=85)=>{
    for(let i=0;i<attempts;i++){
      if(await js("Boolean("+s+")"))return check(true,label);
      await wait(45);
    }
    check(false,label);
  };
  await win.loadFile(path.join(__dirname,"dist/index.html"));
  await js("window.readFrame=("+readFrame.toString()+");true");
  await until("window.fixture?.rect && fixture.mesh && readFrame('.orbit-pet')","no visible lightweight actor");
  await wait(480);
  check(await js("!window.Live2DCubismCore && !window.Live2D && !document.querySelector('.live2d-stage canvas:not(.orbit-art)')"),"core dependency");
  check(await js('fixture.cat.outfit.label==="轻量版"'),"outfit name");
  await js('window.art=()=>document.querySelector(".orbit-pet canvas.orbit-art[data-frame]");'+
    'window.box=()=>document.querySelector(".orbit-pet").getBoundingClientRect();'+
    'window.xy=(u,v)=>{const b=box();return {x:b.left+u*b.width,y:b.top+v*b.height}};'+
    'window.fire=(kind,x,y,extra={})=>{const C=kind==="wheel"?WheelEvent:kind.startsWith("pointer")?PointerEvent:MouseEvent;'+
    'const t=document.elementFromPoint(x,y)||document.body;t.dispatchEvent(new C(kind,{bubbles:true,cancelable:true,pointerType:"mouse",isPrimary:true,pointerId:9,clientX:x,clientY:y,screenX:x,screenY:y,...extra}))};'+
    'window.at=(type,u,v,extra)=>{const {x,y}=xy(u,v);fire(type,x,y,extra)};'+
    'window.tap=(u,v)=>{at("pointerdown",u,v,{buttons:1});at("pointerup",u,v)};true');
  await js(`
    window.seen={poses:new Map(),lips:false,movement:new Set()};
    window.changed=pose=>seen.poses.has("idle") && seen.poses.has(pose) &&
      seen.poses.get(pose)!==seen.poses.get("idle");
    window.observe=()=>{
      const canvas=art();
      if(!canvas)return;
      const pose=canvas.dataset.frame;
      if(!seen.poses.has(pose)){
        const frame=readFrame(".orbit-pet");
        if(frame)seen.poses.set(frame.name,frame.hash);
      }
      if(canvas.style.transform)seen.movement.add(canvas.style.transform);
      if((pose==="talk" || pose==="talkSmall") && changed(pose) && document.querySelector(".comic-bubble"))seen.lips=true;
    };
    window.observer=new MutationObserver(observe);
    observer.observe(document.querySelector(".orbit-pet"),{attributes:true,childList:true,subtree:true});
    observe();true`);
  await until('seen.poses.has("idle")',"idle portrait");
  await js('fixture.viewport({...petApi.initialViewport,left:134,top:83})');
  check(await js('Math.abs(box().left+134-fixture.rect.left)<1.1 && Math.abs(box().top+83-fixture.rect.top)<1.1'),"viewport shift");
  await js('fixture.viewport(petApi.initialViewport)');
  await js('at("mousemove",.4,.43)');
  check(await js('fixture.hover["live2d-model"]===true'),"head hit");
  await js('at("mousemove",.98,.02)');
  check(await js('!fixture.hover["live2d-model"]'),"transparent corner hit");
  await js('fixture.gaze({x:40,y:xy(.45,.41).y,active:true})');
  await until('changed("gazeLeft")',"gaze left");
  await js('fixture.gaze({...xy(.45,.41),active:true})');
  await js('tap(.40,.42)');
  await until('fixture.taps.length===1 && fixture.taps[0].part==="head" && changed("joy")',"petting");
  const before=await js('({left:box().left,top:box().top,width:box().width})');
  await js('(()=>{const {x,y}=xy(.4,.42);fire("pointerdown",x,y,{buttons:1});fire("pointermove",x-98,y-66,{buttons:1});fire("pointerup",x-98,y-66)})()');
  const after=await js('({left:box().left,top:box().top,width:box().width})');
  check(Math.abs(after.left-before.left+98)<2&&Math.abs(after.top-before.top+66)<2,"drag");
  check(await js('fixture.taps.length===1 && !fixture.hover["live2d-drag"]'),"drag triggered tap");
  await js('at("wheel",.40,.42,{deltaY:-110})');
  check(await js("box().width")>after.width,"wheel");
  await js('at("contextmenu",.4,.42,{button:2})');
  check(await js("fixture.menus===1"),"context menu");
  await js('fixture.action("reset-pos")');
  await wait(80);
  check(Math.abs((await js("box().width"))-before.width)<2,"reset");
  // App throttles tap messages for 1500 ms. Exercise the body and tail
  // outside that window so a suppressed notification cannot mask a bad hit.
  await wait(1550);
  await js('tap(.49,.59)');
  await until('fixture.taps.some(t=>t.part==="body")',"body touch");
  await wait(1550);
  await js('tap(.727,.755)');
  await until('changed("tail")',"tail touch");
  check(await js('fixture.taps.length===2'),"tail unexpectedly started a conversation");
  await wait(1510);
  await js('fixture.socket.emit({type:"audio",audio:"",display_text:{text:"おかえり、にゃ。\\n欢迎回来，喵。"}})');
  await until('document.querySelector(".comic-bubble")?.textContent.includes("欢迎回来")',"bubble");
  await until("fixture.bubble","compact bubble");
  // The Q portrait has a transparent margin. Project its current rotation
  // into the bubble bounds and verify that no painted part is covered.
  check(await js(`(()=>{
    const b=box(), r=fixture.bubble;
    if(r.right>b.left+b.width*.14 || r.right<=r.left || r.bottom<=r.top)return false;
    const area=document.createElement("canvas");
    area.width=r.right-r.left;
    area.height=r.bottom-r.top;
    const ctx=area.getContext("2d");
    ctx.translate(b.left+b.width/2-r.left,b.top+b.height/2-r.top);
    const m=new DOMMatrix(getComputedStyle(art()).transform);
    ctx.transform(m.a,m.b,m.c,m.d,m.e,m.f);
    ctx.drawImage(art(),-b.width/2,-b.height/2,b.width,b.height);
    const data=ctx.getImageData(0,0,area.width,area.height).data;
    for(let i=3;i<data.length;i+=4)if(data[i]>64)return false;
    return true;
  })()`),"bubble covers portrait");
  const snapshot=__SNAPSHOT__;
  if(snapshot){
    await js('document.body.style.background="linear-gradient(145deg,#fdf4ff,#d8e4ff)";true');
    await wait(465);
    await until('["idle","talk","talkSmall","smile"].includes(art()?.dataset.frame)',"open eyes");
    const png=await wc.capturePage({x:460,y:223,width:540,height:372});
    const bytes=png.toPNG();
    check(bytes.readUInt32BE(16)*372===bytes.readUInt32BE(20)*540,"unexpected snapshot crop");
    fs.writeFileSync(snapshot,bytes,{flag:"wx"});
  }
  await until('seen.movement.size>5 && changed("blink")',"animated portrait and blink",185);
  await until('seen.lips',"text mouth movement");
  await js("observer.disconnect()");
  await js('fixture.action("open-panel")');
  await until('document.querySelector(".studio-entry")',"console studio entry");
  await js('document.querySelector(".studio-entry").click()');
  await until('document.querySelector(".cs-pixi iframe") && document.querySelector(".cs-photo img")?.naturalWidth>0',"studio cover");
  check(await js('document.querySelector(".cs-import").textContent.includes("live2dcubismcore.min.js")'),"core guidance");
  let child, initial;
  const preview="("+readFrame.toString()+")('.orbit-preview')";
  for(let i=0;i<80;i++){
    child=wc.mainFrame.frames.find(frame=>frame.url.endsWith("#studio-preview"));
    if(child)initial=await child.executeJavaScript(preview);
    if(initial?.name==="idle")break;
    await wait(60);
  }
  check(child && initial?.name==="idle","studio actor");
  await js('Array.from(document.querySelectorAll(".cs-editor nav button")).at(-1).click()');
  await until('document.querySelectorAll(".cs-chips button").length===17',"expression and motion count");
  async function applyPose(label,pose){
    await js('Array.from(document.querySelectorAll(".cs-chips button")).find(b=>b.textContent==='+JSON.stringify(label)+').click()');
    for(let i=0;i<45;i++){
      const frame=await child.executeJavaScript(preview);
      if(frame?.name===pose && frame.hash!==initial.hash)return check(true,pose);
      await wait(40);
    }
    check(false,"studio preview "+pose);
  }
  await applyPose("星星眼","star");
  await applyPose("摸摸头","joy");
  await applyPose("打招呼","wave");
  await js('document.querySelector("[aria-label=关闭控制台]").click()');
  await until('!document.querySelector(".glass-panel, .cs-window")',"studio close");
  await js('fixture.socket.model({name:"mock_missing",url:"/live2d-models/example/test.model3.json",imported:true,kScale:.5})');
  await until('document.querySelector(".orbit-missing") && readFrame(".orbit-pet")',"missing Core fallback");
  await js('fixture.socket.model(fixture.cat)');
  await until('!document.querySelector(".orbit-missing") && readFrame(".orbit-pet")',"return to lightweight outfit");
  check(await js('!fixture.capture && !localStorage.getItem("jikimao-pos:mock_missing")'),"fixture isolation");
  check(!win.isVisible()&&!win.isFocused(),"hidden window");
  finish(result.errors.length?2:0);
}).catch(e=>{result.failure=String(e).slice(0,200);finish(3)});
setTimeout(()=>finish(4),30000);
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path, default=smoke.ROOT / "frontend-app/dist")
    parser.add_argument("--temp", type=Path)
    parser.add_argument("--snapshot", type=Path, help="可选，保存隔离窗口中的轻量版角色和虚构气泡。")
    args = parser.parse_args()
    if args.snapshot and (args.snapshot.suffix.lower() != ".png" or args.snapshot.exists()):
        parser.error("请选择新的 PNG 文件。")
    dist = args.dist.resolve()
    sys.path.insert(0, str(smoke.ROOT / "body/jikimao-server/src"))
    from jikimao_server.skin_library import orbit_model
    from jikimao_server.studio_api import describe

    model = orbit_model()
    fixture = FIXTURE.replace("__MODEL__", json.dumps(model, ensure_ascii=True))
    fixture = fixture.replace("__STUDIO_ITEM__", json.dumps(describe(model), ensure_ascii=True))
    output = str(args.snapshot.resolve()) if args.snapshot else None
    program = PROGRAM.replace("__SNAPSHOT__", json.dumps(output))

    def stage(app):
        # Load built JS/CSS in a real, isolated desktop shell, with no Core,
        # personal models, desktop bridge, microphone or live backend.
        target = app / "dist"
        html = (dist / "index.html").read_text("utf-8")
        html = re.sub(r'<script[^>]*src="[^"]*libs/live2d[^"]*"[^>]*></script>', "", html)
        html = html.replace("<head>", "<head><script>" + fixture + "</script>", 1)
        (target / "index.html").write_text(html, "utf-8")
        shutil.copytree(dist / "assets", target / "assets")

    return smoke.main(program=program, stage_app=stage, staging_root=args.temp, timeout=40)


if __name__ == "__main__":
    raise SystemExit(main())
