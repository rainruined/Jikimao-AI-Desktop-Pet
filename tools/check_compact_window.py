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
let batRevision=1;
window.fetch=async(url,options={})=>{
  if(typeof url==="string" && url.includes("/api/jkm/")){
    const target=new URL(url,location.href), path=target.pathname;
    const role_id=window.testPanel?.role_id;
    if(role_id)window.homeRole??=role_id;
    if(path.endsWith("/studio/switch")){
      const wanted=JSON.parse(options.body);
      if(wanted.active_role_id!==role_id)return Response.json({}, {status:409});
      window.testPanel.role_id=wanted.role_id;
      return Response.json({active:wanted.role_id});
    }
    if(["/models","/background","/performance","/tool-permissions"].some(route=>path.endsWith(route)) &&
       target.searchParams.get("role_id")!==role_id) return Response.json({}, {status:409});
    if(path.endsWith("/models")||path.endsWith("/switch-model")){
      if(path.endsWith("/switch-model") && JSON.parse(options.body).role_id!==role_id)
        return Response.json({}, {status:409});
      const result=await realFetch(path,options);
      return Response.json({...await result.json(),role_id});
    }
    if(path.endsWith("/background")){
      if(options.body){
        window.testSavedOptions=JSON.parse(options.body);
        const {watch_facts, watch_reply}=window.testSavedOptions;
        Object.assign(window.testPanel,{watch_facts,watch_reply});
      }
      return Response.json(window.testPanel);
    }
    if(path.endsWith("/studio")){
      const profile=(id,name)=>({id,name,models:[],selected:"",persona:"Fixture",address_as:""});
      return Response.json({owner:role_id,active:role_id,models:[],default_persona:"Fixture",default_address:"",
        roles:[profile(window.homeRole,"Fixture"),profile("bat","Grok 酱"),profile("fresh","新角色")]});
    }
    if(path.endsWith("/llm-config")) {
      const payload=options.body && JSON.parse(options.body);
      const id=payload?.role_id || target.searchParams.get("role_id") || role_id;
      if(window.connectionReads && !payload) window.connectionReads.push(id);
      const remote=id==="bat";
      const fresh=id==="fresh";
      if(payload){
        if(!remote || payload.active_role_id!==role_id || payload.connection_revision!=="bat-"+batRevision || payload.api_key)
          return Response.json({}, {status:409});
        window.savedBat=payload;
        batRevision++;
      }
      const model=window.savedBat?.model || "grok-4.7";
      const dual=window.savedBat?.grok_dual ?? true;
      return Response.json({
        role_id:id,active_role_id:role_id,role_name:remote?"Grok 酱":fresh?"新角色":"Fixture",
        connection_revision:remote?"bat-"+batRevision:"fixture-1",
        connection_roles:[{id:window.homeRole,name:"Fixture",model:window.testPanel.foreground_model},
          {id:"bat",name:"Grok 酱",model,grok_dual:dual},{id:"fresh",name:"新角色",model:""}],
        base_url:remote?"https://api.x.ai/v1":window.testPanel.foreground_endpoint,
        model:remote?model:fresh?"":window.testPanel.foreground_model, grok_dual:remote&&dual,
        grok_voice:remote&&(window.savedBat?.grok_voice ?? true),
        local_model:false, can_remember_key:true,needs_key:fresh,
        temperature:0.4,use_for_background:!remote&&!fresh,api_key_masked:fresh?"":"configured",remember_key:!fresh});
    }
    if(path.endsWith("/conversation-language")) return Response.json({role_id,language:"default"});
    if(path.endsWith("/tool-permissions")) {
      if(options.body) window.toolWrite=true;
      return Response.json({role_id,role_name:"Fixture",research:false,media:false,windows:false,
        clipboard:false,keyboard:false,mouse:false,vision:false});
    }
    return Response.json({role_id,items:[],images:[],messages:[],rows:[],window:4});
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
  // The console has a native window of its own. Whatever is looked up there is
  // looked up in that window, while the page and its state stay the pet's.
  let room=null, roomFocus=0, roomShown=0;
  wc.on("did-create-window",created=>{
    room=created;
    created.show=()=>{roomShown++};
    created.focus=()=>{roomFocus++;created.emit("focus")};
    created.on("closed",()=>{if(room===created)room=null});
  });
  const js=code=>wc.executeJavaScript("(()=>{const view=window.consoleView&&!consoleView.closed&&consoleView.document.querySelector('.console-shell')?consoleView:window;"+
    "const {document,innerWidth,innerHeight}=view;return eval("+JSON.stringify(code)+")})()");
  const wait=async code=>{
    for(let i=0;i<150;i++){if(await js(code))return; await delay(100)}
    throw Error("Timeout "+code);
  };
  const check=(valid,label)=>{if(!valid)result.errors.push(label)};
  const click=async selector=>{
    const control="document.querySelector("+JSON.stringify(selector+":enabled")+")";
    await wait("!!"+control);
    await js(control+".click();true");
  };
  const sections={
    model:"[data-role-connection]",language:"[data-reply-language]",companion:"[data-background-role]",
    tools:"[data-tool-role]",audio:"[data-voice-optional]"
  };
  const section=async id=>{
    const tab="[data-settings-section="+id+"]";
    await click(tab);
    await wait("!!document.querySelector('.settings-content[data-section="+id+"] "+sections[id]+"')");
    const others=Object.entries(sections).filter(([key])=>key!==id).map(([,control])=>control).join(",");
    check(await js("document.querySelector('"+tab+"').ariaPressed==='true' && "+
      "document.querySelectorAll('[data-settings-section][aria-pressed=true]').length===1 && "+
      "document.querySelectorAll('.settings-content').length===1 && !document.querySelector('"+others+"')"),
      "settings sections mixed in "+id);
  };
  await new Promise(resolve=>wc.once("did-finish-load",resolve));
  await wait("!!window.ws && !!window.petApi?.initialViewport");
  await js("window.catalog="+JSON.stringify(models)+";const open=window.open.bind(window);window.open=(...a)=>window.consoleView=open(...a);window.overlayless=()=>!window.document.querySelector('.pet-root:not(.console-root) > .console-shell');true");
  await js("window.testPanel="+JSON.stringify(__PANEL__)+";true");
  const area=require("electron").screen.getPrimaryDisplay().workArea;
  check(app.getPath("userData")===path.join(process.cwd(),"isolated-profile") && fs.existsSync(path.join(app.getPath("userData"),"desktop-session")),"not isolated, or no local session");
  const footprint=()=>{
    const b=win.getBounds();
    return {width:b.width,height:b.height,portion:Math.round(100*b.width*b.height/(area.width*area.height))};
  };
  const nativeStyle=(target=win)=> {
    const handle=target.getNativeWindowHandle();
    // Read only this disposable BrowserWindow, never the user's foreground window.
    const hwnd=handle.length>=8?handle.readBigUInt64LE(0).toString():String(handle.readUInt32LE(0));
    const code="import ctypes as c,sys; u=c.windll.user32; h=c.c_void_p(int(sys.argv[1])); assert u.IsWindow(h); print(u.GetWindowLongW(h,-20) & 0xffffffff)";
    return Number(require("node:child_process").execFileSync(__PYTHON__,["-B","-c",code,hwnd],
        {windowsHide:true,encoding:"utf8",timeout:5000}));
  };
  const noActivate=0x08000000;
  const world=async()=>js("({x:rig.x,y:rig.y,scale:rig.scale.x,anchor:rig.anchor.y,b:rig.getBounds().x,w:rig.getBounds().width,h:rig.getBounds().height,top:rig.getBounds().y,stageX:pixi.stage.x,stageY:pixi.stage.y})");
  async function stable(label) {
    await delay(250);
    // Chromium publishes the final CSS viewport asynchronously on hidden windows.
    await wait("Math.abs(pixi.renderer.screen.width-innerWidth)<1.1 && Math.abs(pixi.renderer.screen.height-innerHeight)<1.1");
    const b=win.getBounds(), w=await world();
    check(Math.abs(b.x-area.x+w.stageX)<=1 && Math.abs(b.y-area.y+w.stageY)<=1,label+" offset");
    check(Math.abs(b.x-area.x+w.b+w.w/2-w.x)<=2,label+" model x");
    check(Math.abs(b.y-area.y+w.top+w.h*w.anchor-w.y)<=2,label+" model y");
    check(b.width<area.width && b.height<area.height,label+" native size");
    check(!win.isFocusable()&&!win.isFocused(),label+" passive");
    const size=await js("[pixi.renderer.screen.width,pixi.renderer.screen.height,innerWidth,innerHeight,devicePixelRatio,pixi.view.width,pixi.view.height]");
    check(Math.abs(size[0] - b.width) < 1.1 && Math.abs(size[1] - b.height) < 1.1,label+" native/render size");
    check(Math.abs(size[0]-size[2])<1.1&&Math.abs(size[1]-size[3])<1.1,label+" render size");
    result.frames[label]={...footprint(),size};
    return w;
  }
  async function swap(i){
    await js("window.rig=null;ws.emit({conf_uid:window.testPanel.role_id,conf_name:'Fixture',..."+
        JSON.stringify({type:"set-model-and-conf",model_info:models[i]})+"});true");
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
  const countResizes=()=>js("(()=>{const r=pixi.renderer,resize=r.resize.bind(r);window.resizes=0;r.resize=(...a)=>{window.resizes++;return resize(...a)};return true})()");
  await countResizes();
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
  await wait("!!document.querySelector('.glass-panel[data-page=home] [data-companion-home] [data-home-chat]:enabled')");
  for(let i=0;i<40 && !roomShown;i++)await delay(50);
  const pet=await world(), at=room.getBounds(), petLeft=win.getBounds().x+pet.b;
  result.console={bounds:at,shown:roomShown,style:nativeStyle(room)};
  check(at.x+at.width<=petLeft+1 || at.x>=petLeft+pet.w-1,"the console covers the pet");
  // An ordinary window: a taskbar button, no place above other programs, and
  // the pet's own window stays as small and passive as before.
  check(!(result.console.style&0x8) && !room.isAlwaysOnTop(),"the console stays on top of other programs");
  check(!(result.console.style&(noActivate|0x80)) && room.isFocusable() && room.isMinimizable() && room.isResizable(),"the console is not an ordinary window");
  check(roomShown>0 && roomFocus>0 && !win.isFocusable() && focusRequests===1,"opening the console moved the focus to the pet");
  check(win.isAlwaysOnTop() && !!(nativeStyle()&0x8),"the pet lost her place above other programs");
  const gone=()=>js("window.document.querySelector('.pet-root').dataset.away==='true'");
  const untouchable=()=>!!(nativeStyle()&0x20);
  await wait("window.document.querySelector('.pet-root').dataset.away==='true'");
  check(untouchable(),"an invisible pet catches the mouse");
  room.emit("blur");
  await wait("!window.document.querySelector('.pet-root').dataset.away");
  room.emit("focus");
  await wait("window.document.querySelector('.pet-root').dataset.away==='true'");
  // The taskbar and Alt+F4 ask first. With nothing unsaved the window just goes.
  room.close();
  await wait("consoleView.closed");
  check(!room && !await gone(),"closing from the taskbar");
  wc.send("jkm-pet-action","open-panel");
  await wait("!!document.querySelector('.glass-panel[data-page=home] [data-companion-home] [data-home-chat]:enabled')");
  // Closing and opening in one breath must end with one usable window.
  const previous=room;
  room.close();
  wc.send("jkm-pet-action","open-panel");
  await wait("!!document.querySelector('.glass-panel[data-page=home] [data-companion-home] [data-home-chat]:enabled')");
  for(let i=0;i<40 && (!room || room===previous);i++)await delay(50);
  await delay(400);
  check(room && !room.isDestroyed() && await js("!consoleView.closed && !!consoleView.document.querySelector('.console-shell') && overlayless()"),"reopened at once");
  check(await js("!!document.querySelector('.panel-tabs .studio-entry')"),"studio accessible from console");
  check(await js("!!document.querySelector('[data-home-tab].active') && !!document.querySelector('[data-home-mic]:enabled') && !document.querySelector('.settings-content')"),"companion home controls missing");
  await click("[data-settings-tab]");
  await wait("!window.document.querySelector('.pet-root').dataset.away");
  await section("model");
  const home=await js("testPanel.role_id");
  check(await js("document.querySelectorAll('[data-role-picker]').length===1 && !document.querySelector('[data-edit-role],.cs-picker')"),"more than one place to choose a character");
  check(await js("document.querySelector('[data-role-connection]').dataset.roleConnection===testPanel.role_id && !document.querySelector('[data-grok-dual],[data-grok-voice]')"),"xAI controls on desktop Gemini role");
  // Choosing someone brings her to the desktop. The page stays open and becomes hers.
  const tile=id=>"Array.from(document.querySelectorAll('[data-switch-role]')).find(b=>b.dataset.switchRole==="+JSON.stringify(id)+")";
  const pick=async id=>{
    await click("[data-role-picker]");
    await wait("!!"+tile(id));
    await js(tile(id)+".click();true");
  };
  const arrive=async(id,name,discard=false)=>{
    const count=await js("stats.connections");
    await pick(id);
    if(discard)await click("dialog[role=alertdialog] [data-discard]");
    await wait("stats.connections>"+count+" && testPanel.role_id==="+JSON.stringify(id));
    await js("window.rig=null;window.pixi=null;ws.emit("+JSON.stringify({type:"set-model-and-conf",model_info:models[0],conf_uid:id,conf_name:name})+");true");
    await wait("modelRefs() && !!window.pixi && !document.querySelector('.arrival')");
    await wait("document.querySelector('.settings-content[data-section=model] [data-role-connection]')?.dataset.roleConnection==="+JSON.stringify(id));
  };
  await click("[data-role-picker]");
  await wait("!!document.querySelector('.role-drawer:modal [data-switch-role=fresh]')");
  check(await js("document.querySelector('[data-switch-role=fresh]').innerText.includes('未设置模型') && document.querySelector('[data-switch-role=bat]').innerText.includes('4.3 + 4.7')"),"new role shown as connected");
  await click(".role-drawer .panel-icon-btn");
  await js("window.connectionReads=[];true");
  await arrive("fresh","新角色");
  check(await js("connectionReads.length>0 && connectionReads.every(x=>x==='fresh')"),"opened another character's connection while switching");
  check(await js("!document.querySelector('[data-remember-key]').checked && document.querySelector('[data-role-connection] input[type=password]').value==='' && document.querySelector('[data-chat-model]').value==='gemini-3.8-flash'"),"fresh character inherited credentials or no model draft");
  check(await js("!document.querySelector('[data-grok-voice]')"),"xAI microphone control before provider selection");
  const chooseProvider=kind=>js("(()=>{const select=document.querySelector('[data-connection-kind]');select.value="+JSON.stringify(kind)+";select.dispatchEvent(new Event('change',{bubbles:true}))})();true");
  await chooseProvider("grok");
  await wait("!!document.querySelector('[data-grok-dual]')?.checked");
  check(await js("document.querySelector('[data-grok-voice]')?.checked===false"),"fresh xAI role must opt in to microphone uploads");
  await js("document.querySelector('[data-grok-voice]').click();true");
  await wait("document.querySelector('[data-grok-voice]').checked");
  await chooseProvider("local");
  await wait("document.querySelector('[data-connection-kind]').value==='local' && !document.querySelector('[data-grok-voice]')");
  await chooseProvider("grok");
  await wait("!!document.querySelector('[data-grok-dual]')?.checked");
  check(await js("document.querySelector('[data-grok-voice]')?.checked===false"),"unsaved voice consent survived a change of provider");
  // An unsaved connection is a draft like any other. Switching asks first.
  await pick("bat");
  await wait("!!document.querySelector('dialog[role=alertdialog]:modal [data-discard]')");
  check(await js("document.activeElement?.matches('dialog [data-initial-focus]') && testPanel.role_id==='fresh'"),"switching skipped an unsaved connection");
  await click("dialog[role=alertdialog] [data-initial-focus]");
  await wait("!document.querySelector('[data-discard]')");
  check(await js("document.querySelector('[data-role-connection=fresh] [data-connection-kind]')?.value==='grok'"),"staying lost the connection draft");
  await arrive("bat","Grok 酱",true);
  check(await js("document.querySelector('[data-chat-model]').value==='grok-4.7' && document.querySelector('[data-grok-dual]').checked"),"Grok dual option missing");
  check(await js("document.querySelector('[data-grok-voice]')?.checked===true"),"saved xAI voice preference missing");
  await js("(()=>{const el=document.querySelector('[data-role-connection=bat] input[type=password]');Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(el,'unsaved-fixture');el.dispatchEvent(new Event('input',{bubbles:true}))})()");
  await wait("!!document.querySelector('[data-role-connection=bat][data-unsaved=true]')");
  await click("[data-settings-section=language]");
  await wait("!!document.querySelector('dialog[role=alertdialog]:modal [data-discard]')");
  check(await js("document.activeElement?.matches('dialog [data-initial-focus]') && !document.querySelector('[data-reply-language]')"),"discard was default or draft was bypassed");
  await click("dialog[role=alertdialog] [data-initial-focus]");
  await wait("!document.querySelector('[data-discard]')");
  check(await js("document.querySelector('[data-role-connection=bat] input[type=password]')?.value==='unsaved-fixture' && !window.savedBat"),"continue editing lost or saved a private draft");
  await arrive(home,"Fixture",true);
  check(await js("document.querySelector('[data-role-connection] input[type=password]').value===''"),"typed key leaked into another character");
  check(await js("!document.querySelector('[data-grok-voice]') && !window.savedBat"),"switching characters leaked or saved voice preferences");
  await arrive("bat","Grok 酱");
  // Save voice alone and reopen the editor before changing the dual-model setting.
  await js("document.querySelector('[data-grok-voice]').click();true");
  await wait("!document.querySelector('[data-grok-voice]').checked");
  await js("document.querySelector('[data-apply-connection]').click();true");
  await wait("window.savedBat?.connection_revision==='bat-1' && !!document.querySelector('.connection-saved')");
  check(await js("savedBat.grok_voice===false && savedBat.grok_dual===true && savedBat.model==='grok-4.7' && savedBat.base_url==='https://api.x.ai/v1'"),"voice opt-out changed dual model or endpoint");
  check(await js("savedBat.role_id==='bat' && savedBat.active_role_id==='bat' && savedBat.use_for_background===false"),"voice opt-out targeted another role or changed background consent");
  await click("[data-home-tab]");
  await click("[data-settings-tab]");
  await wait("!!document.querySelector('[data-role-connection=bat]')");
  check(await js("document.querySelector('[data-grok-voice]')?.checked===false && document.querySelector('[data-grok-dual]').checked"),"reopened xAI role lost voice opt-out");
  await js("document.querySelector('[data-grok-dual]').click();true");
  await wait("!document.querySelector('[data-grok-dual]').checked");
  await js("document.querySelector('[data-apply-connection]').click();true");
  await wait("window.savedBat?.connection_revision==='bat-2' && !!document.querySelector('.connection-saved')");
  check(await js("savedBat.grok_voice===false && savedBat.model==='grok-4.7'"),"changing dual model reset voice consent or model");
  check(await js("window.savedBat.use_for_background===false && testPanel.foreground_model!==savedBat.model"),"saving one character changed another connection");
  if(__SNAPSHOT__){
    await room.webContents.capturePage();
    room.webContents.invalidate();
    await delay(640);
    const page=await room.webContents.capturePage();
    fs.writeFileSync(__SNAPSHOT__,page.toPNG());
  }
  await arrive(home,"Fixture");
  result.independentConnections=true;
  result.independentGrokVoice=true;
  check(await js("document.querySelector('[data-chat-model]')?.value===testPanel.foreground_model && !document.querySelector('[data-grok-voice]')"),"another character's connection leaked back");
  await click("[data-role-picker]");
  await wait("!!document.querySelector('[data-switch-role=bat]')");
  check(await js("savedBat.grok_dual===false && !document.querySelector('[data-switch-role=bat]').innerText.includes('4.3')"),"Grok dual opt-out lost on save");
  await click(".role-drawer .panel-icon-btn");
  await section("language");
  await wait("!!document.querySelector('[data-reply-language]:enabled')");
  check(await js("document.querySelector('[data-reply-language]')?.value==='zh' && document.querySelector('[data-reply-translation]')?.value==='ja'"),"default reply languages missing");
  await section("tools");
  check(await js("document.querySelector('[data-tool-role]').dataset.toolRole===testPanel.role_id && !document.querySelector('[data-tool-role] input:checked') && !window.toolWrite"),"opening tools changed permissions or targeted another role");
  await click("[data-tool-role] input[aria-describedby=tool-detail-media]");
  await wait("!!document.querySelector('[data-unsaved=true] [data-tool-role] input:checked')");
  await click("[data-settings-section=audio]");
  await wait("!!document.querySelector('dialog[role=alertdialog]:modal [data-discard]')");
  check(await js("!document.querySelector('[data-voice-optional]') && !window.toolWrite"),"settings navigation saved permissions");
  await click("dialog[role=alertdialog] [data-discard]");
  await wait("!!document.querySelector('.settings-content[data-section=audio] [data-voice-optional]')");
  await section("audio");
  check(await js("!window.toolWrite"),"discarding a permission draft committed it");
  await section("companion");
  await wait("!!document.querySelector('.bg-settings [name=watch_reply]')");
  check(await js("document.querySelector('[data-background-role]').dataset.backgroundRole===testPanel.role_id"),"watch settings targeted the inactive character");
  await js("document.querySelector('[name=watch_reply]').closest('.bg-settings').open=true;document.querySelector('[name=watch_reply]').closest('.bg-settings').scrollIntoView();true");
  await delay(1350);
  result.options=await js("(()=>{const box=document.querySelector('.glass-panel'),bg=document.querySelector('[name=watch_reply]').closest('.bg-settings'),p=box.getBoundingClientRect(); return {noOverflow:bg.scrollWidth<=bg.clientWidth+1,visible:p.left>=0&&p.top>=0&&p.right<=innerWidth+1&&p.bottom<=innerHeight+1,model:bg.innerText.includes('gemini-helium'),hasBudget:bg.innerText.includes('视频陪看用量'), parallels:bg.innerText.includes('跨作品联想')};})()");
  check(Object.values(result.options).every(Boolean),"watch settings layout");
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
  check(focusRequests===1,"keyboard focus requested by automatic update");
  // An unsaved form keeps the window, whoever asks for it to close.
  await click("[data-settings-tab]");
  await section("tools");
  await click("[data-tool-role] input[aria-describedby=tool-detail-media]");
  await wait("!!document.querySelector('[data-unsaved=true]')");
  room.close();
  await wait("!!document.querySelector('dialog[role=alertdialog]:modal [data-discard]')");
  check(!!room && !room.isDestroyed(),"the taskbar closed an unsaved form");
  await click("dialog[role=alertdialog] [data-discard]");
  await wait("consoleView.closed");
  wc.send("jkm-pet-action","open-panel");
  await click("[data-skins-tab]");
  await wait("document.querySelectorAll('[data-frame]').length===2");
  await click("[data-frame=half]");
  await wait("rig.anchor.y<.5 && !!pixi.view.style.clipPath");
  const half=await world();
  check(Math.abs(half.h*half.anchor*2-first.h)<2 && Math.abs(half.y-first.y)<1,"half view changed position or visible height");
  await js("view.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape'}));true");
  await wait("!document.querySelector('.glass-panel')");
  check(!room,"the console window outlived the console");
  const portrait=await stable("afterPanel");
  check(portrait.anchor===half.anchor,"half view lost after closing panel");
  await movePet("mousedown",portrait.x,portrait.y+portrait.h*portrait.anchor+8,1);
  check(!await js("stage.isDragging()"),"hidden lower body intercepted a click");
  await movePet("mouseup",portrait.x,portrait.y+portrait.h*portrait.anchor+8,0);
  result.noActivate.returned=!!(nativeStyle()&noActivate);
  check(result.noActivate.returned,"WS_EX_NOACTIVATE lost after closing settings");
  await swap(1);
  const chibi=await stable("q");
  check(chibi.anchor===.5 && !await js("!!pixi.view.style.clipPath"),"chibi inherited a crop");
  // Exercise real mouse handlers using the Q form's rectangular hit target.
  await js("((m)=>m.on('beforeModelUpdate',()=>{window.qCheek=m.coreModel.getParameterValueById('ParamCheek')}))(rig.internalModel);true");
  const [fromX,fromY]=[chibi.x+area.x,chibi.y+area.y];
  const toX=Math.round(area.x+area.width*.23),toY=Math.round(area.y+area.height*.56);
  const pointer=async(type,sx,sy,buttons)=>{
    const b=win.getBounds();
    await js("document.querySelector('.live2d-stage').dispatchEvent(new MouseEvent('"+type+"',"+
      JSON.stringify({button:0,bubbles:true,clientX:sx-b.x,clientY:sy-b.y,screenX:sx,screenY:sy,buttons})+"));true");
  };
  await countResizes();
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
  check(!win.isFocusable() && focusRequests===1 && !!(nativeStyle()&noActivate),"drag keyboard focus");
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
  await swap(0);
  const restored=await stable("restoredHalf");
  check(restored.anchor===half.anchor && Math.abs(restored.scale-half.scale)<.001,"framing not restored");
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
    # Start like the installed app, with its session rules and its console window,
    # but in a throwaway profile instead of the user's own.
    for old, new in (('process.env.JIKIMAO_DEV_PREVIEW === "1"', "true"),
                     ('path.resolve(path.dirname(process.execPath), "..", ".runtime", "profile")',
                      'path.join(process.cwd(), "isolated-profile")')):
        assert code.count(old) == 1
        code = code.replace(old, new)
    assert "win.showInactive()" in code
    code = code.replace("win.showInactive()", "void 0")
    code = code.replace("function startOptionalTopGuard() {", "function startOptionalTopGuard() { return;")
    entry.write_text(code + """
module.exports = {
  start(){emitBootStatus({phase:"ready",progress:100,items:[]});setupIPC();createPetWindow()},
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
        os.environ["JIKIMAO_MEMORY_DIR"] = str(Path(temp) / "memory")
        os.environ["JIKIMAO_SETTINGS_FILE"] = str(Path(temp) / "background.json")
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
