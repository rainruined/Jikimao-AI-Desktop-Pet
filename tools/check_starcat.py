"""Offline Gemini Chan outfit QA on the installed Electron renderer. No desktop, microphone or API access."""
import json
import sys

import check_desktop_session as smoke
from import_starcat import NAME, skins

FIXTURE = smoke.FIXTURE.replace("autoStartMic:false", "autoStartMic:false,micStartupVersion:2,showFloatingPill:false,backendHttpUrl:'__ORIGIN__'").replace(
    'this.emit({type:"control", text:"start-mic"});', ""
) + r"""
window.petApi = {
  updateComponentHover(){}, setOverlayOpen(){}, clearHover(){},
  onPetAction(cb){ window.action=cb; return ()=>{window.action=null} },
  showPetContextMenu(state){ window.outfitMenu=state.outfits }
};
const originalFetch=window.fetch.bind(window);
window.changed=[];
window.fetch=async (url,opts)=>{
  if(typeof url==="string" && url.endsWith("/api/jkm/models"))
    return Response.json({models:window.catalog});
  if(typeof url==="string" && url.endsWith("/api/jkm/switch-model")){
    const req=JSON.parse(opts.body);
    const row=catalog.find(m=>m.name===req.name);
    if(!req.persist || !row) throw Error("Unknown outfit");
    changed.push(row.name);
    return Response.json({ok:true,model_info:row,expressions:row.expressions});
  }
  return originalFetch(url,opts);
};
window.modelRefs = function () {
  const el = document.querySelector(".live2d-stage");
  if (!el) return false;
  let fiber = el[Object.keys(el).find(k=>k.startsWith("__reactFiber$"))];
  for (;fiber;fiber=fiber.return) {
    for (let hook=fiber.memoizedState;hook;hook=hook.next) {
      const v = hook.memoizedState?.current;
      if (v?.internalModel?.coreModel) window.rig=v;
      if (v?.stage && v?.renderer?.render) window.pixi=v;
      if (typeof v?.setExpression==="function") window.stage=v;
    }
  }
  return !!(window.rig && !rig.destroyed && window.stage && !document.querySelector(".boot-splash"));
};
// Drive the actual Pixi/Cubism updates explicitly. Hidden windows can be throttled
// to one compositor frame per second, so capture directly after render.
window.advance = async ms => {
  for (let remaining=ms;remaining>0;remaining-=32) {
    const dt=Math.min(32,remaining);
    rig.elapsedTime+=dt;
    rig.internalModel.update(dt,rig.elapsedTime);
    if (remaining===ms) await new Promise(r=>setTimeout(r,70));
  }
  rig.deltaTime=0;
  pixi.render();
  return pixi.view.toDataURL().split(",")[1];
};
window.touch = (u,v) => {
  const b = rig.getBounds();
  for(const ev of ["mousemove","mousedown","mouseup"]) {
    document.querySelector(".live2d-stage").dispatchEvent(new MouseEvent(ev,{
      bubbles:true,clientX:b.x+u*b.width,clientY:b.y+v*b.height,button:0
    }));
  }
};
window.tapMesh = id => {
  const core=rig.internalModel.coreModel, {drawables:d,canvasinfo:c}=core.getModel();
  const i=d.ids.indexOf(id), ps=d.vertexPositions[i], idx=d.indices[i];
  let x=0,y=0,area=0;
  for (let n=0;n<idx.length;n+=3) {
    const a=2*idx[n],b=2*idx[n+1],z=2*idx[n+2];
    const at=Math.abs((ps[b]-ps[a])*(ps[z+1]-ps[a+1])-(ps[z]-ps[a])*(ps[b+1]-ps[a+1]));
    if(at<=area) continue;
    area=at; x=(ps[a]+ps[b]+ps[z])/3;y=(ps[a+1]+ps[b+1]+ps[z+1])/3;
  }
  touch((x*c.PixelsPerUnit+c.CanvasOriginX)/c.CanvasWidth,(c.CanvasOriginY-y*c.PixelsPerUnit)/c.CanvasHeight);
};
window.state = () => {
  const m = rig.internalModel, c = m.coreModel, d = c.getModel().drawables;
  return {motion:m.motionManager.state.currentGroup, physics:!!m.physics,
    visible:d.ids.filter((id,i)=>c.getDrawableDynamicFlagIsVisible(i) && c.getDrawableOpacity(i)>.45 &&
      /^(Mouth_|Eye[LR]_(?:Star|Iris|Happy|Stunned|Crying|Sleepy)|PatHeart|TearL|Face_Jeal|Fist|ArmL_Pose|GuardPress|PokeHand)/.test(id))};
};
"""

PROGRAM = r"""
const {app,BrowserWindow}=require("electron");
const fs=require("node:fs"), path=require("node:path"), http=require("node:http");
app.setPath("userData",process.cwd());
app.commandLine.appendSwitch("force-device-scale-factor","1");
const root=__OUTPUT__, files=__FILES__, models=__MODELS__;
const result={errors:[],frames:{}};
const delay=n=>new Promise(r=>setTimeout(r,n));
function done(code){
  fs.writeFileSync("result.json",JSON.stringify(result));
  app.exit(code);
}
const server=http.createServer((req,res)=>{
  const file=files[decodeURI(req.url.split("?")[0])];
  if(typeof file!=="string"){res.writeHead(404);res.end();return}
  res.writeHead(200,{"Access-Control-Allow-Origin":"*","Content-Type":file.endsWith(".png")?"image/png":
      file.endsWith(".json")?"application/json":"application/octet-stream"});
  fs.createReadStream(file).pipe(res);
});
app.whenReady().then(async()=>{
  await new Promise(r=>server.listen(0,"127.0.0.1",r));
  const origin="http://127.0.0.1:"+server.address().port;
  const index=path.join(__dirname,"dist/index.html");
  fs.writeFileSync(index,fs.readFileSync(index,"utf8").replace("__ORIGIN__",origin));
  const win=new BrowserWindow({show:false,width:500,height:760,useContentSize:true,backgroundColor:"#e7edf6",
    webPreferences:{sandbox:true,contextIsolation:true,backgroundThrottling:false}});
  const wc=win.webContents;
  wc.session.setPermissionCheckHandler(()=>false);
  wc.session.setPermissionRequestHandler((_wc,_permission,respond)=>respond(false));
  wc.session.webRequest.onBeforeRequest((d,cb)=>cb({cancel:/^(?:https?|wss?):/.test(d.url)&&!d.url.startsWith(origin+"/")}));
  wc.on("console-message",(_e,level,msg)=>{
    if ((level===3 || /Error|Failed|WebGL: INVALID/i.test(msg))&&result.errors.length<5)
      result.errors.push(String(msg).slice(0,210));
  });
  const js=code=>wc.executeJavaScript(code);
  const wait=async code=>{
    for(let i=0;i<100;i++){if(await js(code))return; await delay(100)}
    throw Error("Timeout "+code);
  };
  await win.loadFile(index);
  await wait("!!window.ws");
  await js("window.catalog="+JSON.stringify(models)+";"+
    "ws.send=s=>{if(JSON.parse(s).type==='switch-config')stats.configSwitch=true};true");
  const swap=async (model,scale)=>{
    await js("localStorage.setItem('jikimao-pos:"+model.name+"', JSON.stringify({x:250,y:380,scale:"+scale+"}));"+
      "window.rig=null;ws.emit("+JSON.stringify({type:"set-model-and-conf",model_info:model})+");true");
    await delay(250);
    await wait("modelRefs() && !!window.pixi");
    await js("pixi.stop();rig.autoUpdate=false;true");
  };
  await swap(models[0],.236);
  await delay(550);
  const shot=async(name,cmd="",ms=430)=>{
    if(cmd)await js(cmd+";true");
    await delay(180);
    const png=await js("advance("+ms+")");
    const s=await js("state()");
    if(png.length < 22000) result.errors.push(name+": empty canvas");
    result.frames[name]=[s.motion,...s.visible];
    fs.writeFileSync(path.join(root,name+".png"),Buffer.from(png,'base64'));
    return s;
  };
  result.version=await js("Live2DCubismCore.Version.csmGetLatestMocVersion()");
  result.physics=await js("!!rig.internalModel.physics");
  result.bounds=await js("(()=>{const b=rig.getBounds();return [b.x,b.y,b.width,b.height]})()");
  await shot("idle");
  await shot("hand","touch(.805,.49)",1200);
  await shot("head","touch(.5,.105)",1200);
  await shot("reaching","touch(.54,.19)",1420);
  await shot("cheek","",490);
  await delay(410);
  await shot("cheekWink","touch(.54,.19)",2390);
  await shot("raisedHand","touch(.875,.335)",1260);
  await shot("released","",5500);
  // Older exports have no separate hem control. On newer exports verify
  // that the original transient movement still plays before the hold.
  await js("((m)=>{const c=m.coreModel;if(!c.getModel().parameters.ids.includes('ParamHemLift'))return;window.hem={peak:0,last:0};m.on('beforeModelUpdate',()=>{hem.last=c.getParameterValueById('ParamHemLift');hem.peak=Math.max(hem.peak,hem.last)})})(rig.internalModel);true");
  await shot("body","touch(.50,.33)",800);
  result.hem=await js("window.hem || null");
  if(result.hem && (result.hem.peak<.5 || result.hem.last>.15)) result.errors.push("TapBody hem timing");
  await delay(410);
  await shot("pout","touch(.50,.33)",1300);
  if (models[0].motionGroups?.includes("Pastime")) {
    await shot("think","stage.playMotion('Think')",2560);
    await shot("skirt","tapMesh('Skirt_Front')",2380);
    await shot("stretch","stage.playMotion('Stretch')",2810);
    await shot("beat","tapMesh('FloatStarR')",1580);
    await shot("pastime","stage.playMotion('Pastime')",10700);
    await shot("fromRest","stage.playMotion('Idle')",1350);
    for(const [key,group] of Object.entries({think:"Think",skirt:"SmoothSkirt",stretch:"Stretch",beat:"StarBeat",pastime:"Pastime",fromRest:"Idle"}))
      if(result.frames[key][0]!==group) result.errors.push(key+" did not play "+group);
  }
  await shot("combo","stage.playMotion('Transitions')",3100);
  await shot("showcase","stage.playMotion('Showcase')",2200);
  const faces=["normal","smile","grin","surprise","happy","sleepy","star","tears","sad","stunned","jealous","wink","left","signature"];
  for (let i=1;i<=faces.length;i++) {
    await shot(faces[i%14],"stage.setExpression("+(i%14)+",true)",240);
  }
  await delay(1500);
  await shot("talk","stage.speak(1,'',true,false);stage.setLipSync(.48)");
  await shot("pause","stage.setLipSync(0)");
  await js("stage.quiet();true");
  await shot("greeting","ws.emit({type:'audio',audio:null,display_text:{text:'おかえり！'},actions:{expressions:[1]}})",1840);
  // Exercise both real entry points while keeping the original WebSocket session.
  win.setContentSize(900,890);
  await js("action('open-panel');true");
  await wait("!!document.querySelector('.panel-tabs [title=桌面外观]')");
  await js("document.querySelector('.panel-tabs [title=桌面外观]').click();true");
  await wait("document.querySelectorAll('.outfit-choice').length===2");
  await js("rig.autoUpdate=true;pixi.start();true");
  await delay(2300);
  fs.writeFileSync(path.join(root,"outfits.png"),(await wc.capturePage()).toPNG());
  const choices=await js("Array.from(document.querySelectorAll('.outfit-choice'),b=>b.textContent).join('/')");
  if(choices!=="常态/Q 版" || !(await js("document.querySelector('.outfit-title').textContent==='jikimao'")))
    result.errors.push("wardrobe headings");
  await js("pixi.stop();localStorage.setItem('jikimao-pos:jikimao',JSON.stringify({x:250,y:380,scale:.15}));"+
    "document.querySelectorAll('.outfit-choice')[1].click();true");
  await wait("modelRefs() && Math.abs(rig.scale.x-.15)<.001");
  await js("pixi.stop();rig.autoUpdate=false;true");
  await shot("original");
  await js("document.querySelector('.glass-panel [title=关闭]').click();"+
    "const p=rig.getBounds();document.querySelector('.live2d-stage').dispatchEvent(new MouseEvent('contextmenu',{bubbles:true,clientX:p.x+p.width/2,clientY:p.y+p.height/2}));true");
  const {outfitMenus}=require(path.resolve(root,"../../client/resources/app/electron/outfit-menu.cjs"));
  const {Menu}=require("electron");
  let action;
  const template=outfitMenus(await js("window.outfitMenu"),a=>{action=a});
  const menu=Menu.buildFromTemplate(template);
  const entry=menu.items.find(m=>m.label==="jikimao");
  if(!entry || entry.submenu.items.map(item=>item.label).join("/")!==choices || !entry.submenu.items[1].checked)
    throw Error("incorrect outfit submenu");
  entry.submenu.items[0].click();
  await js("action("+JSON.stringify(action)+");true");
  await wait("modelRefs() && Math.abs(rig.scale.x-.236)<.001");
  await js("pixi.stop();rig.autoUpdate=false;true");
  await shot("restored");
  result.wardrobe=await js("changed.join(',')===catalog[1].name+','+catalog[0].name && stats.connections===1 && !stats.configSwitch");
  if(!result.wardrobe) result.errors.push("character switch or lost session");
  result.stats=await js("({...stats})");
  const expected={
    idle:["Idle","Mouth_Open_A"], hand:["Wave"], head:["TapHead","PatHeart1L","Mouth_Closed"],
    reaching:["Reach","PokeHandL"],cheek:["Reach","ArmL_Pose_CheekPoke"],cheekWink:["ReachWink","ArmL_Pose_CheekPoke","EyeL_Happy_Closed"],raisedHand:["Wave"],released:["Idle"],
    body:["TapBody","GuardPressL"],pout:["Jealous","Mouth_Pout","FistR"],combo:["Transitions"],showcase:["Showcase"],
    smile:["Mouth_Closed"],grin:["Mouth_Grin"],surprise:["Mouth_O"],happy:["EyeL_Happy_Closed"],
    sleepy:["EyeL_Sleepy_Closed"],star:["EyeL_Star","EyeR_Star"],tears:["TearL","Mouth_Sad"],
    sad:["Mouth_Sad"],stunned:["EyeR_Stunned"],jealous:["Mouth_Pout"],
    wink:["EyeR_Happy_Closed"],left:["EyeL_Happy_Closed"],signature:["ArmL_Pose_CheekPoke"],
    normal:["Mouth_Open_A"],talk:["Mouth_Open_A"],pause:["Mouth_Closed"],greeting:["Wave"],
    restored:["Idle","Mouth_Open_A"]
  };
  for (const [name,ids] of Object.entries(expected)){
    const frame=result.frames[name];
    for(const id of ids) if(!frame.includes(id)) result.errors.push(name+" missing "+id);
    if(frame.filter(k=>k?.startsWith("Mouth_")).length>1) result.errors.push(name+" doubled mouth");
  }
  if(result.frames.released.some(id=>/^(PatHeart|PokeHand|GuardPress|Fist)/.test(id))) result.errors.push("stuck pose");
  if(!result.physics || result.stats.audio || result.stats.screen || result.version<6) result.errors.push("environment");
  if(!result.errors.length) result.frames=Object.keys(result.frames).length;
  win.setContentSize(1200,800);
  await win.loadFile(path.join(root,"index.html"),{hash:models[0].motionGroups?.includes("Pastime")?"updated":"legacy"});
  result.gallery=await js("Promise.all([...document.images].map(i=>i.decode())).then(()=>document.querySelectorAll('button').length)");
  if(result.gallery!==20+(models[0].motionGroups?.includes("Pastime")?5:0)) result.errors.push("gallery");
  await delay(1100);
  const preview=await wc.capturePage();
  fs.writeFileSync(path.join(root,"gallery.png"),preview.toPNG());
  done(result.errors.length ? 3 : 0);
}).catch(e=>{result.failure=String(e).slice(0,290);done(4)});
setTimeout(()=>done(5),66000);
"""


def main():
    output = smoke.ROOT / ".runtime/starcat-preview"
    output.mkdir(parents=True, exist_ok=True)
    (output / "index.html").write_bytes((smoke.ROOT / "tools/starcat_preview.html").read_bytes())
    entries = {row["name"]: row for row in skins.read(skins.MANIFEST)}
    models = [entries[NAME], entries["jikimao"]]
    files = {}
    for row in models:
        model = skins.manifest_path(skins.SERVER, row)
        row["expressions"] = [{"index": i, "name": exp["Name"]} for i, exp in enumerate(
            skins.read(model)["FileReferences"].get("Expressions", []))]
        for file in skins.files(model):
            files["/" + file.relative_to(skins.SERVER).as_posix()] = str(file)
    program = PROGRAM.replace("__OUTPUT__", json.dumps(str(output))).replace(
        "__FILES__", json.dumps(files)).replace("__MODELS__", json.dumps(models))
    return smoke.main(startup=True, fixture=FIXTURE, program=program, timeout=75)


if __name__ == "__main__":
    sys.exit(main())
