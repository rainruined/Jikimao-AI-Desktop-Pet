"""Hidden Windows integration check for the native pet viewport. No screen capture or service startup."""
import argparse
import os
import json
from pathlib import Path
import shutil
import sys

import check_starcat as rig
from check_starcat import skins, smoke

FIXTURE = rig.FIXTURE[:rig.FIXTURE.index("window.petApi =")] + rig.FIXTURE[rig.FIXTURE.index("const originalFetch="):]
FIXTURE = FIXTURE.replace("showFloatingPill:false", "showFloatingPill:true")
FIXTURE += r"""
const realFetch=window.fetch;
window.fetch=async(url,options={})=>{
  if(typeof url==="string" && url.includes("/api/jkm/")){
    const path=new URL(url,location.href).pathname;
    if(path.endsWith("/background")){
      if(options.body){
        window.testSavedOptions=JSON.parse(options.body);
        const {watch_facts, watch_reply}=window.testSavedOptions;
        Object.assign(window.testPanel,{watch_facts,watch_reply});
      }
      return Response.json(window.testPanel);
    }
    if(path.endsWith("/llm-config")) return Response.json({
        base_url:"https://example.invalid",model:"test",temperature:0.4,use_for_background:true});
    if(!path.endsWith("/models")&&!path.endsWith("/switch-model"))
      return Response.json({items:[],images:[],messages:[],rows:[],window:4});
  }
  return realFetch(url,options);
};
"""
PROGRAM = rig.PROGRAM.split("  const win=new BrowserWindow(")[0] + r"""
  const appMain=require("./electron/main.cjs");
  appMain.start();
  const win=appMain.window(), wc=win.webContents;
  let focusRequests=0;
  // Even if there is a regression, never activate a test window on the user's desktop.
  win.focus=()=>{focusRequests++};
  wc.setAudioMuted(true);
  wc.setBackgroundThrottling(false);
  wc.session.setPermissionCheckHandler(()=>false);
  wc.session.setPermissionRequestHandler((_wc,_permission,respond)=>respond(false));
  wc.session.webRequest.onBeforeRequest((d,cb)=>cb({cancel:/^(?:https?|wss?):/.test(d.url)&&!d.url.startsWith(origin+"/")}));
  wc.on("console-message",(_e,level,msg)=>{
    if (level===3 && result.errors.length<4) result.errors.push(String(msg).slice(0,180));
  });
  const js=code=>wc.executeJavaScript(code);
  const wait=async code=>{
    for(let i=0;i<150;i++){if(await js(code))return; await delay(100)}
    throw Error("Timeout "+code);
  };
  const check=(valid,label)=>{if(!valid)result.errors.push(label)};
  await new Promise(resolve=>wc.once("did-finish-load",resolve));
  await wait("!!window.ws && !!window.petApi?.initialViewport");
  await js("window.catalog="+JSON.stringify(models)+";true");
  await js("window.testPanel="+JSON.stringify(__PANEL__)+";true");
  const area=require("electron").screen.getPrimaryDisplay().workArea;
  const footprint=()=>{
    const b=win.getBounds();
    return {width:b.width,height:b.height,portion:Math.round(100*b.width*b.height/(area.width*area.height))};
  };
  const nativeStyle=()=> {
    const handle=win.getNativeWindowHandle();
    // Read only this disposable BrowserWindow, never the user's foreground window.
    const hwnd=handle.length>=8?handle.readBigUInt64LE(0).toString():String(handle.readUInt32LE(0));
    const code="import ctypes as c,sys; u=c.windll.user32; h=c.c_void_p(int(sys.argv[1])); assert u.IsWindow(h); print(u.GetWindowLongW(h,-20) & 0xffffffff)";
    return Number(require("node:child_process").execFileSync(__PYTHON__,["-B","-c",code,hwnd],
        {windowsHide:true,encoding:"utf8",timeout:5000}));
  };
  const noActivate=0x08000000;
  const world=async()=>js("({x:rig.x,y:rig.y,scale:rig.scale.x,b:rig.getBounds().x,w:rig.getBounds().width,h:rig.getBounds().height,top:rig.getBounds().y,stageX:pixi.stage.x,stageY:pixi.stage.y})");
  async function stable(label) {
    await delay(250);
    // Chromium publishes the final CSS viewport asynchronously on hidden windows.
    await wait("Math.abs(pixi.renderer.screen.width-innerWidth)<1.1 && Math.abs(pixi.renderer.screen.height-innerHeight)<1.1");
    const b=win.getBounds(), w=await world();
    check(Math.abs(b.x-area.x+w.stageX)<=1 && Math.abs(b.y-area.y+w.stageY)<=1,label+" offset");
    check(Math.abs(b.x-area.x+w.b+w.w/2-w.x)<=2,label+" model x");
    check(Math.abs(b.y-area.y+w.top+w.h/2-w.y)<=2,label+" model y");
    check(b.width<area.width && b.height<area.height,label+" native size");
    check(!win.isFocusable()&&!win.isFocused(),label+" passive");
    const size=await js("[pixi.renderer.screen.width,pixi.renderer.screen.height,innerWidth,innerHeight,devicePixelRatio,pixi.view.width,pixi.view.height]");
    check(Math.abs(size[0] - b.width) < 1.1 && Math.abs(size[1] - b.height) < 1.1,label+" native/render size");
    check(Math.abs(size[0]-size[2])<1.1&&Math.abs(size[1]-size[3])<1.1,label+" render size");
    result.frames[label]={...footprint(),size};
    return w;
  }
  async function swap(i){
    await js("window.rig=null;ws.emit("+JSON.stringify({type:"set-model-and-conf",model_info:models[i]})+");true");
    await wait("modelRefs() && !!window.pixi");
    await wait("!!document.querySelector('.floating-pill')");
  }
  await swap(0);
  const first=await stable("normal");
  const movePet=async(type,x,y,buttons)=>{
    const b=win.getBounds(), sx=Math.round(area.x+x), sy=Math.round(area.y+y);
    await js("document.body.dispatchEvent(new MouseEvent('"+type+"',"+
      JSON.stringify({button:0,bubbles:true,clientX:sx-b.x,clientY:sy-b.y,screenX:sx,screenY:sy,buttons})+"));true");
  };
  // Cubism restores base parameters after evaluating the mesh. Sample in
  // the model-update hook and separately check the visible drawn hands.
  await js("((m)=>m.on('beforeModelUpdate',()=>{const c=m.coreModel;window.hem=c.getParameterValueById('ParamHemLift');window.testPose=['ParamGuardL','ParamGuardR','ParamSkirtPress','ParamCheek'].map(k=>Math.round(100*c.getParameterValueById(k)))}))(rig.internalModel);true");
  const pose=async()=>js("advance(48).then(()=>window.testPose)");
  const headX=first.x, headY=first.y-first.h*.34;
  await movePet("mousedown",headX,headY,1);
  await movePet("mousemove",headX-2,headY,1);
  await delay(180);
  const still=await pose();
  check(still[0]===0&&still[1]===0,"click incorrectly triggered a hold");
  await movePet("mousemove",headX-24,headY-5,1);
  await delay(360);
  const held=await pose();
  check(await js("Math.abs(window.hem)<.01"),"hem still raised during drag");
  const draws=await js("state().visible.filter(id=>/GuardPress/.test(id))");
  check(held.every(v=>v>=90) && ["GuardPressL","GuardPressR"].every(id=>draws.includes(id)),"guard not visible");
  check(await js("state().visible.includes('Mouth_Sad')"),"guard expression");
  await js("stage.speak(10,'我生气了',true,false);stage.setLipSync(.6);true");
  await delay(4900);
  const sustained=await pose();
  check(sustained.every(v=>v>=90),"guard expired or speech replaced it");
  check(await js("state().visible.filter(id=>id.startsWith('Mouth_')).length===1 && !state().visible.includes('Mouth_Sad')"),"lip sync while held");
  await js("stage.quiet();true");
  await movePet("mouseup",headX-24,headY-5,0);
  await delay(430);
  const released=await pose();
  check(await js("Math.abs(window.hem)<.01"),"hem left raised on release");
  check(released.every(v=>v<5),"guard did not release");
  await movePet("mousedown",headX-24,headY-5,1);
  await movePet("mousemove",headX,headY,1);
  await delay(320);
  check((await pose())[0]>90,"guard cannot re-engage");
  await js("window.dispatchEvent(new PointerEvent('pointercancel',{pointerId:1}));true");
  await delay(420);
  check((await pose()).every(v=>v<5) && !await js("stage.isDragging()"),"guard left active on cancel");
  result.hold={held,draws,sustained,released};
  const counts=result.stability={bounds:0,resize:0,pin:0};
  const place=win.setBounds.bind(win),pin=win.setAlwaysOnTop.bind(win);
  win.setBounds=(...args)=>{counts.bounds++;return place(...args)};
  win.setAlwaysOnTop=(...args)=>{counts.pin++;return pin(...args)};
  await js("(()=>{const r=pixi.renderer,resize=r.resize.bind(r);window.resizes=0;r.resize=(...a)=>{window.resizes++;return resize(...a)};return true})()");
  for(const line of ["嗯。","あ、待って。\n啊，等等。","これ、前にもあったよね？\n这场景咱们以前也见过吧？","喵","少し休もうか。\n一起歇一会儿吧，刚才好紧张。"]){
    await js("ws.emit("+JSON.stringify({type:"audio",audio:"",display_text:{text:line}})+");true");
    await delay(180);
  }
  await js("petApi.updateBubbleRect(null);true");
  await delay(160);
  counts.resize=await js("window.resizes");
  win.setBounds=place;win.setAlwaysOnTop=pin;
  check(counts.bounds===0 && counts.resize===0 && counts.pin===0,"speech churned the transparent window");
  result.noActivate={idle:!!(nativeStyle()&noActivate)};
  check(result.noActivate.idle,"native WS_EX_NOACTIVATE missing");
  check(first.w>60 && first.h>120,"normal model size");
  await js("window.petApi.updateComponentHover('input-bar',true);window.petApi.updateComponentHover('live2d-model',true);true");
  await delay(120);
  check(!win.isFocusable()&&focusRequests===0,"hover stole keyboard");
  if(appMain.mousePolicy()==="modifier"){
    // Inspect WS_EX_NOACTIVATE plus WS_EX_TRANSPARENT on this test HWND.
    const transparent=0x20;
    result.passive=[nativeStyle()];
    appMain.interact(true);
    result.passive.push(nativeStyle());
    appMain.interact(false);
    result.passive.push(nativeStyle());
    check(result.passive.every(v=>v&noActivate),"interaction allowed keyboard activation");
    check(result.passive.map(v=>Number(!!(v&transparent))).join("")==="101","click-through not restored");
    check(focusRequests===0,"modifier grabbed focus");
  }
  await js("ws.emit({type:'audio',audio:'',display_text:{text:'あの子、前は隠れてたね。\\n她以前总躲在队友身后，这次却第一个站了出来。'}});true");
  await wait("!!document.querySelector('.comic-bubble.show')");
  const talk=await stable("speech");
  const bubble=await js("(()=>{const b=document.querySelector('.comic-bubble.show').getBoundingClientRect();return [b.left,b.top,innerWidth-b.right,innerHeight-b.bottom]})()");
  result.bubbleMargins=bubble.map(Math.round);
  check(bubble.every(v=>v>=-1),"bubble clipped");
  check(Math.abs(talk.x-first.x)<1 && Math.abs(talk.y-first.y)<1,"model jumped during speech");
  await js("petApi.setOverlayOpen(true,'error');true");
  await delay(180);
  check(!win.isFocusable()&&focusRequests===0,"automatic error stole keyboard");
  await js("petApi.setOverlayOpen(false,'error');true");
  await stable("afterError");
  wc.send("jkm-pet-action","toggle-input");
  await wait("!!document.querySelector('.bar-input')");
  await delay(240);
  check(win.isFocusable() && focusRequests===1,"no input focus");
  result.noActivate.input=!!(nativeStyle()&noActivate);
  check(!result.noActivate.input,"input cannot receive keyboard");
  await js("for(let i=0;i<4;i++){petApi.updateComponentHover('input-bar',true);petApi.updateComponentHover('input-bar',false)};true");
  await delay(200);
  check(focusRequests===1,"repeated keyboard capture");
  wc.send("jkm-pet-action","toggle-input");
  await wait("!document.querySelector('.bar-input')");
  await stable("afterInput");
  wc.send("jkm-pet-action","open-panel");
  await wait("!!document.querySelector('.glass-panel')");
  await delay(230);
  result.panel=footprint();
  const pet=await world();
  const panel=await js("(()=>{const p=document.querySelector('.glass-panel').getBoundingClientRect(); return [p.left,p.right]})()");
  check(panel[1] <= pet.b + 1 || panel[0] >= pet.b + pet.w - 1,"panel obscures expression preview");
  check(win.isFocusable() && focusRequests===2,"panel focus");
  check(await js("!!document.querySelector('.panel-tabs .studio-entry')"),"studio accessible from console");
  await js("document.querySelector('.panel-tabs button:last-child').click();true");
  await wait("!!document.querySelector('.bg-settings [name=watch_reply]')");
  await js("document.querySelector('[name=watch_reply]').closest('.bg-settings').open=true;document.querySelector('[name=watch_reply]').closest('.bg-settings').scrollIntoView();true");
  await delay(1350);
  result.options=await js("(()=>{const box=document.querySelector('.glass-panel'),bg=document.querySelector('[name=watch_reply]').closest('.bg-settings'),p=box.getBoundingClientRect(); return {noOverflow:bg.scrollWidth<=bg.clientWidth+1,visible:p.left>=0&&p.top>=0&&p.right<=innerWidth+1&&p.bottom<=innerHeight+1,model:bg.innerText.includes('gemini-4-hydrogen'),hasBudget:bg.innerText.includes('视频陪看用量'), parallels:bg.innerText.includes('跨作品联想')};})()");
  check(Object.values(result.options).every(Boolean),"watch settings layout");
  const clear=await js("(()=>{const rect=sel=>document.querySelector(sel)?.getBoundingClientRect(),p=rect('.glass-panel'),b=rect('.comic-bubble.show');return !b || p.right<=b.left+1 || p.left>=b.right-1})()");
  check(clear,"panel obscures speech");
  if(__SNAPSHOT__){
    // A hidden Windows compositor may keep the last visible frame until a
    // capture subscriber is present. Prime it, then let the actual UI repaint.
    await wc.capturePage();
    wc.invalidate();
    await delay(640);
    const page=await wc.capturePage();
    fs.writeFileSync(__SNAPSHOT__,page.toPNG());
  }
  await js("document.querySelector('.watch-usage button').click();true");
  await wait("document.querySelector('[name=watch-limit]').closest('details').open");
  check(await js("document.activeElement.name === 'watch-limit'"),"usage limit shortcut");
  for (const [key,title] of [["watch","视频观察与吐槽"],["anime_summary","长期观看记忆"]]) {
    const label=await js("(()=>{const field=document.querySelector('[name="+key+"]'),l=field.closest('label');return [l.innerText,l.offsetHeight,field.ariaLabel]})()");
    check(label[0].startsWith(title) && label[1]>0 && label[2]===title+"模型","task label "+key);
  }
  await js("document.querySelector('[name=watch_facts]').click();document.querySelector('[name=watch_reply]').value='observe';document.querySelector('[name=watch_reply]').form.requestSubmit();true");
  await wait('!!window.testSavedOptions');
  await delay(100);
  result.saved = await js("({facts:window.testSavedOptions?.watch_facts, model:window.testSavedOptions?.watch_reply, form:document.querySelector('.bg-settings form [name=watch_reply]')?.value})");
  check(result.saved.facts === true && result.saved.model === "observe" && result.saved.form === "observe","settings save");
  check(focusRequests===2,"keyboard focus requested by automatic update");
  await js("window.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape'}));true");
  await wait("!document.querySelector('.glass-panel')");
  await stable("afterPanel");
  result.noActivate.returned=!!(nativeStyle()&noActivate);
  check(result.noActivate.returned,"WS_EX_NOACTIVATE lost after closing settings");
  await swap(1);
  const chibi=await stable("q");
  // Exercise real mouse handlers using the Q form's rectangular hit target.
  await js("((m)=>m.on('beforeModelUpdate',()=>{window.qCheek=m.coreModel.getParameterValueById('ParamCheek')}))(rig.internalModel);true");
  const [fromX,fromY]=[chibi.x+area.x,chibi.y+area.y];
  const toX=Math.round(area.x+area.width*.23),toY=Math.round(area.y+area.height*.56);
  const pointer=async(type,sx,sy,buttons)=>{
    const b=win.getBounds();
    await js("document.querySelector('.live2d-stage').dispatchEvent(new MouseEvent('"+type+"',"+
      JSON.stringify({button:0,bubbles:true,clientX:sx-b.x,clientY:sy-b.y,screenX:sx,screenY:sy,buttons})+"));true");
  };
  const dragStart=win.getContentBounds(), resizesAtStart=await js("window.resizes");
  const moveWindow=win.setPosition.bind(win);
  const moves=result.drag={positions:0,bounds:0,resize:0,nativeResizes:0};
  const surfaceSizes=new Set();
  const onNativeResize=()=>moves.nativeResizes++;
  win.on("resize",onNativeResize);
  win.setPosition=(...args)=>{moves.positions++;return moveWindow(...args)};
  win.setBounds=(...args)=>{
    moves.bounds++;
    const size=require("electron").screen.dipToScreenRect(win,args[0]);
    surfaceSizes.add(size.width+"x"+size.height);
    return place(...args);
  };
  await pointer("mousedown",fromX,fromY,1);
  for(let i=1;i<=16;i++){
    await pointer("mousemove",Math.round(fromX+(toX-fromX)*i/16),Math.round(fromY+(toY-fromY)*i/16),1);
    await delay(25);
  }
  await delay(230);
  const dragging=await world(), nativeRect=win.getContentBounds();
  win.off("resize",onNativeResize);
  moves.surfaces=Array.from(surfaceSizes);
  moves.resize=await js("window.resizes")-resizesAtStart;
  moves.surface=[nativeRect.width,nativeRect.height];
  moves.canvasShift=[dragging.b-chibi.b,dragging.top-chibi.top];
  check(moves.positions+moves.bounds>0 && (nativeRect.x!==dragStart.x || nativeRect.y!==dragStart.y),"drag did not move window");
  check(moves.surfaces.length<=1 && moves.nativeResizes===0 && moves.resize===0,"drag resized transparent window");
  check(nativeRect.width===dragStart.width && nativeRect.height===dragStart.height,"drag changed surface size");
  check(moves.canvasShift.every(n=>Math.abs(n)<1),"renderer double-applied drag");
  check(!win.isFocusable() && focusRequests===2 && !!(nativeStyle()&noActivate),"drag keyboard focus");
  win.setPosition=moveWindow;
  win.setBounds=place;
  result.qHold=await js("advance(36).then(()=>window.qCheek)");
  check(result.qHold>.95,"Q form blush missing");
  await pointer("mouseup",toX,toY,0);
  await delay(320);
  check(await js("advance(36).then(()=>window.qCheek<.1)"),"Q form blush stuck");
  const moved=await stable("drag");
  check(Math.abs(moved.x+area.x-toX)<=2 && Math.abs(moved.y+area.y-toY)<=2,"drag lost position");
  await pointer("contextmenu",area.x+area.width-4,area.y+2,0);
  await pointer("mousedown",toX,toY,1);
  check(await js("stage.isDragging()"),"drag start");
  await js("window.dispatchEvent(new PointerEvent('pointercancel',{pointerId:1}));true");
  check(!await js("stage.isDragging()"),"cancelled pointer left drag active");
  await js("stage.applyLiveTransform(1.5,0,0);true");
  const zoom=await stable("maximumZoom");
  check(zoom.w < area.width*.59 && zoom.h < area.height*.96, "oversized zoom");
  await js("stage.resetPosition();true");
  await stable("reset");
  const stats=await js("window.stats");
  check(!stats.screen&&!stats.audio,"unexpected capture");
  check(!win.isVisible() && !win.isFocused(),"hidden test isolation");
  result.electron=process.versions.electron;
  result.workArea=[area.width,area.height];
  result.focusRequests=focusRequests;
  done(result.errors.length?3:0);
}).catch(e=>{result.failure=String(e).slice(0,220);done(4)});
setTimeout(()=>done(5),56000);
"""


def stage(app):
    src = smoke.ROOT / "frontend-app/electron"
    for file in src.glob("*.cjs"):
        shutil.copyfile(file, app / "electron" / file.name)
    entry = app / "electron/main.cjs"
    code = entry.read_text("utf8")
    # Only instrument the temporary copy: no real services, top guard or tray.
    code = code[:code.index("app.whenReady().then(")]
    # Match the desktop renderer's tabs without using the user's actual profile.
    flag = '...(previewMode ? ["--jikimao-preview"] : []),'
    assert flag in code
    code = code.replace(flag, '"--jikimao-preview",')
    assert "win.showInactive()" in code
    code = code.replace("win.showInactive()", "void 0")
    code = code.replace("function startOptionalTopGuard() {", "function startOptionalTopGuard() { return;")
    entry.write_text(code + """
module.exports = {
  start(){emitBootStatus({phase:"ready",progress:100});setupIPC();createPetWindow()},
  window:()=>mainWindow,
  mousePolicy:()=>inputPolicy,
  interact:on=>{modifierHeld=on; applyHoverState()}
};
""", encoding="utf8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path)
    parser.add_argument("--temp", type=Path)
    parser.add_argument("--dpi", type=float, default=1)
    parser.add_argument("--snapshot", type=Path, help="Optional PNG of the isolated settings fixture")
    args = parser.parse_args()
    known = {r["name"]: r for r in skins.read(skins.MANIFEST)}
    models = [known[rig.NAME], known["jikimao"]]
    files = {}
    for row in models:
        model = skins.manifest_path(skins.SERVER, row)
        row["expressions"] = [{"index": i, "name": exp["Name"]} for i, exp in enumerate(
            skins.read(model)["FileReferences"].get("Expressions", []))]
        for file in skins.files(model):
            files["/" + file.relative_to(skins.SERVER).as_posix()] = str(file)
    program = PROGRAM.replace("__PYTHON__", json.dumps(sys.executable)).replace("__OUTPUT__", '""').replace("__FILES__", json.dumps(files)).replace(
        "__MODELS__", json.dumps(models)).replace('"force-device-scale-factor","1"', f'"force-device-scale-factor","{args.dpi}"')
    if args.snapshot and (args.snapshot.suffix.lower() != ".png" or args.snapshot.exists()):
        parser.error("--snapshot must be a new PNG file")
    from tempfile import TemporaryDirectory
    from unittest.mock import patch

    sys.path.insert(0, str(skins.SERVER / "src"))
    with TemporaryDirectory(dir=args.temp) as temp, patch.dict(os.environ):
        for key in list(os.environ):
            if key.startswith("JIKIMAO_"):
                os.environ.pop(key)
        os.environ["JIKIMAO_BUDGET_DB"] = str(Path(temp) / "test.sqlite3")
        from jikimao_server import backend_api, background_settings
        from jikimao_server.model_policy import GEMINI_API, GEMINI_FLASH
        backend_api.configure_backend(GEMINI_API, "fixture", GEMINI_FLASH, background=True)
        panel = background_settings.panel_state()
    program = program.replace("__PANEL__", json.dumps(panel)).replace(
        "__SNAPSHOT__", json.dumps(str(args.snapshot.resolve()) if args.snapshot else None))
    return smoke.main(startup=True, fixture=FIXTURE, program=program, timeout=70,
                      dist=args.dist, staging_root=args.temp, stage_app=stage)


if __name__ == "__main__":
    raise SystemExit(main())
