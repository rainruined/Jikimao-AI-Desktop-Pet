"""Run the real console in a hidden Electron window using only public art and synthetic data.

Example: python tools/check_companion_ux.py --dist frontend-app/dist --shots D:/Temp/demo
Run --part flow and --part sizes side by side to finish in about half the time.
--own-window draws the console into a second window, as the installed Windows app does.
"""
import argparse
import json
from pathlib import Path
import re
import tempfile

import check_desktop_session as smoke
import check_model_portrait as portrait
import check_release
import check_starcat


FIXTURE = check_starcat.FIXTURE + r"""
window.petApi.localPort = Number(new URL(JSON.parse(localStorage.getItem("jikimao-pet-settings-v1")).backendHttpUrl).port);
window.petApi.uiLanguage = "zh";
window.petApi.updateModelRect = () => {};
window.petApi.onUiLanguage = cb => { window.changeLanguage = cb; return () => {} };
window.petApi.setOverlayOpen = (open, mode) => window.overlayMode = open ? mode : null;
window.activeId = "jikimao_001";
window.roles = [
  {id:"jikimao_001", name:"jikimao", model:"gemini-3.8-flash", needs_setup:true},
  {id:"grokchan", name:"Grok 酱", model:"grok-4.7", grok_dual:true, needs_setup:true},
  {id:"sample", name:"晴", model:"", needs_setup:true}
];
window.cards = [
  {tier:"core",text:"一起看推理剧时，绝对不许剧透。"},
  {tier:"profile",text:"喜欢燕麦拿铁，冰块少一点。"},
  {tier:"recent",text:"这周开始学吉他，想先弹会一首喜欢的歌。"},
  {tier:"profile",text:"下雨的晚上，喜欢听轻柔的钢琴曲。"}
];
window.requests = [];
window.sent = [];
window.roleEvent = () => {
  const role=roles.find(r=>r.id===activeId);
  ws.emit({type:"set-model-and-conf", model_info:catalog.find(m=>m.name===(role.id==="jikimao_001"?"StarCat_Reactions":"GrokChan")),
    conf_uid:role.id,conf_name:role.name});
  ws.emit({type:"control",text:"start-mic"});
};
const socketSend = WebSocket.prototype.send;
WebSocket.prototype.send = function (s) {
  const event = JSON.parse(s);
  if(event.type === "text-input") {
    if (window.simulateSendError) throw Error("simulated failure");
    sent.push(event.text);
  }
  socketSend.call(this,s);
};
const baseFetch = window.fetch;
window.fetch = async (url, options = {}) => {
  const u = new URL(url, location.href);
  const path = u.pathname;
  if(!path.startsWith("/api/jkm/")) return baseFetch(url, options);
  const body = options.body ? JSON.parse(options.body) : null;
  const role_id = body?.role_id || u.searchParams.get("role_id") || activeId;
  const role = roles.find(r => r.id===role_id);
  requests.push({path, write:!!body, role_id});
  const reply = (data, status=200) => Response.json(data, {status});
  const roster = () => ({active:activeId,owner:"jikimao_001",keep_days:30,deleted:(window.gone||[]).map(({id,name})=>({id,name,days_left:30}))});
  if (path.endsWith("/studio/roster")) return reply(roster());
  if (/\/studio\/(delete|restore|erase)$/.test(path)) {
    window.gone ??= [];
    const action=path.split("/").pop(), id=body?.role_id;
    if(!body || Object.keys(body).sort().join(",")!=="active_role_id,role_id" || body.active_role_id!==activeId) return reply({},409);
    if(window.brokenDelete) return reply({detail:"文件正在使用，请稍后再试。"},409);
    if(action==="delete") {
      const i=roles.findIndex(r=>r.id===id);
      if(i<0 || id==="jikimao_001") return reply({},400);
      gone.unshift(...roles.splice(i,1));
      if(id===activeId) window.activeId="jikimao_001";
      return reply(roster());
    }
    const i=gone.findIndex(r=>r.id===id);
    if(i<0) return reply({},404);
    const [back]=gone.splice(i,1);
    if(action==="restore") roles.push(back);
    return reply({...roster(),name:back.name});
  }
  if (path.endsWith("/studio/switch")) {
    if(!role || !body || Object.keys(body).sort().join(",")!=="active_role_id,role_id" || body.active_role_id!==activeId)
      return reply({},409);
    if(role_id===window.brokenRole) return reply({detail:"角色或立绘不可用，请在角色工坊检查。"},409);
    window.activeId = role_id;
    return reply({active:role_id});
  }
  if (path.endsWith("/llm-config")) {
    if(!role || body) return reply({},409);
    const xai = role.id === "grokchan";
    return reply({role_id,role_name:role.name,active_role_id:activeId,connection_revision:role_id+"-1",
      base_url:xai?"https://api.x.ai/v1":"https://generativelanguage.googleapis.com/v1beta/openai",
      model:role.model,grok_dual:!!role.grok_dual,grok_voice:false,needs_key:role.needs_setup,
      local_model:false,can_remember_key:true,temperature:0.7,api_key_masked:role.needs_setup?"":"configured",
      use_for_background:false,remember_key:!role.needs_setup,connection_roles:roles});
  }
  if (role_id!==activeId) return reply({detail:"role_changed"},409);
  const owned = id => catalog.filter(m=>m.outfit?.group===(id==="grokchan"?"grokchan":"jikimao"));
  if (path.endsWith("/models")) return reply({role_id,models:owned(activeId)});
  if (path.endsWith("/voice/enrollment") && !body)
    return reply({registered:false,available:true,required:6,minimum_seconds:2,expires_seconds:600});
  if (path.endsWith("/studio")) {
    const outfits = catalog.map(m=>({...m, label:m.label || m.outfit?.label}));
    return reply({owner:roles[0].id, active:activeId, models:outfits,
      roles:roles.map((r,i)=>({id:r.id,name:r.name,persona:"",address_as:"",models:i===2?["jikimao"]:owned(r.id).map(m=>m.name),
        selected:["StarCat_Reactions","GrokChan","jikimao"][i]})), default_persona:"",default_address:""});
  }
  if (path.endsWith("/gallery")) return reply({role_id,images:[{name:"fake.png",url:"https://example.invalid/blocked.png"}]});
  if (path.endsWith("/recent-messages")) {
    if (window.failFeed) return reply({},503);
    return reply({role_id,messages:role_id==="grokchan"?
      [{role:"ai",content:"【smirk】\nMy phone? I was just checking the time."}]:
      [{role:"human",content:"吉他和弦终于按对了。",timestamp:"2026-12-20T18:41:00"},
       {role:"ai",content:"【smirk】",timestamp:"2026-12-20T18:41:00"},
       {role:"ai",content:"じゃあ、最初の曲は何にする？\n那你想先弹哪首歌？",timestamp:"2026-12-20T18:41:02"},
       {role:"human",content:"想弹上周一起听的那首。",timestamp:"2026-12-20T18:41:08"},
       {role:"ai",content:"雨の日に聴いた、ピアノで始まる曲？\n下雨那天听的，钢琴开头的那首吗？",timestamp:"2026-12-20T18:41:10"}]});
  }
  if(path.includes("/memory/cards")) {
    if(!body) return reply({role_id, cards:activeId===roles[0].id?cards:[],truncated:false});
    if(Object.keys(body).sort().join(",")!=="role_id,text,tier") return reply({},400);
    const {tier,text} = body;
    if(window.staleMemory) return reply({detail:"role_changed"},409);
    if(path.endsWith("/archive")) {
      const index=cards.findIndex(c=>c.text===text && c.tier===tier);
      if(index<0 || window.cardConflict) return reply({detail:"card_conflict"},409);
      cards.splice(index,1);
      return reply({role_id, tier, archived:true});
    }
    if(window.invalidMemory) return reply({},400);
    const match=cards.find(c=>c.text===text);
    if(!match) cards.unshift({tier,text});
    return reply({role_id,tier:match?.tier || tier,added:!match});
  }
  if(path.endsWith("/conversation-language")) return reply({role_id,language:"default"});
  if(path.endsWith("/owner-identity")) return reply({address_as:"",display_name:""});
  if(path.endsWith("/tool-permissions")) return reply({role_id,role_name:role.name,research:false,media:false,
    windows:false,clipboard:false,keyboard:false,mouse:false,vision:false});
  return reply({role_id,items:[],messages:[],images:[]});
};
window.field = (sel,text) => {
  const own=window.consoleView && !consoleView.closed ? consoleView.document.querySelector(sel) : null;
  const el=own || document.querySelector(sel);
  if (!el) throw Error("Missing field " + sel);
  Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el),"value").set.call(el,text);
  el.dispatchEvent(new Event("input", {bubbles:true}));
};
window.addEventListener("error", e=>{window.runtimeIssue=String(e.message).slice(0,160)});
window.addEventListener("unhandledrejection", e=>{window.runtimeIssue=String(e.reason).slice(0,160)});
"""

# The same page, asked to open its console the way the native app lets it.
OWN_WINDOW = r"""
{
  const open=window.open.bind(window), here=()=>window.consoleView && !consoleView.closed;
  window.open=(...args)=>window.consoleView=open(...args);
  petApi.consoleWindow={show(){if(here())consoleFront(true)},minimize(){consoleFront(false)},
    close(){if(here())consoleView.close();consoleFront(false)},onFront(cb){window.consoleFront=cb;return()=>{}}};
  petApi.setPetAway=on=>{window.petAway=on};
}
"""

PREFIX, MARKER, _ = portrait.PROGRAM.partition("  const win = new BrowserWindow(")
if not MARKER:
    raise RuntimeError("Update the shared hidden-window setup")
PROGRAM = PREFIX + r"""
  const win=new BrowserWindow({show:false, width:1152,height:752,frame:false, useContentSize:true,
    backgroundColor:"#1d1b29",webPreferences:{sandbox:true,contextIsolation:true,backgroundThrottling:false}});
  const wc=win.webContents;
  wc.setAudioMuted(true);
  wc.session.setPermissionCheckHandler(()=>false);
  wc.session.setPermissionRequestHandler((_wc,_permission,cb)=>cb(false));
  wc.session.webRequest.onBeforeRequest((d,cb)=>cb({
    cancel:/^(?:https?|wss?):/.test(d.url) && !d.url.startsWith(origin+"/")
  }));
  const shots=__SHOTS__, own=__OWN__, quiet="* {transition:none !important;animation-duration:0s !important}";
  // Whatever is looked at, clicked or captured belongs to the window that is in use.
  let room=win;
  if(own){
    wc.setWindowOpenHandler(({url,frameName})=>url==="about:blank"&&frameName==="jikimao-console" ? {action:"allow",overrideBrowserWindowOptions:{
      show:false,width:1152,height:752,frame:false,useContentSize:true,webPreferences:{backgroundThrottling:false}}} : {action:"deny"});
    wc.on("did-create-window",child=>{room=child;result.opened=(result.opened||0)+1;
      child.webContents.insertCSS(quiet).catch(()=>{});child.on("closed",()=>{if(room===child)room=win})});
  }
  const js=code=>wc.executeJavaScript(!own?code:"(()=>{const view=window.consoleView&&!consoleView.closed&&consoleView.document.querySelector('.console-shell,.setup-shell')?consoleView:window;"+
    "const {document,innerWidth,innerHeight}=view;return eval("+JSON.stringify(code)+")})()");
  const wait=async code=>{
    for(let i=0;i<100;++i){if(await js(code))return;await delay(90)}
    result.ui=await js("document.body.innerText.slice(0,240)");
    result.runtime=await js("window.runtimeIssue");
    throw Error("Timed out waiting for "+code);
  };
  const select=selector=>"document.querySelector("+JSON.stringify(selector)+")";
  const click=async selector=>{
    await wait("!!"+select(selector)+" && !"+select(selector)+".disabled");
    await js(select(selector)+".click();true");
    await delay(40);
  };
  const check=async (condition,label)=>{
    if(!await js(condition)) result.errors.push(label);
    else result.checked++;
  };
  const scene=async (name,snapshot=true)=>{
    await delay(180);
    const dimensions=await js("Array.from(document.querySelectorAll('.panel-body,.panel-header,.panel-tabs,.setup-shell main,.desk-dialog,.desk-home,.settings-content,.memory-book,.chat-scroll,.composer')).map(n=>[n.className,n.clientWidth,n.scrollWidth,n.clientHeight,n.scrollHeight])");
    for(const [key,w,x,h,y] of dimensions){
      if (x>w+3 && w>0) result.errors.push(name+" "+key+" width "+x+"/"+w);
      if (key==="panel-body" && w>800 && h>640 && name.startsWith("home") && y>h+4)
        result.errors.push(name+" height "+y+"/"+h);
    }
    result.frames[name]=await js("[innerWidth,innerHeight]");
    if(shots && snapshot){
      const page=room.webContents;
      await page.capturePage();
      page.invalidate();
      await delay(360);
      fs.writeFileSync(path.join(shots,name+".png"),(await page.capturePage()).toPNG());
    }
  };
  const size=async(w,h)=>{
    room.setContentSize(w,h);
    // An odd CSS pixel can fall between physical pixels at 125% scale.
    await wait("Math.abs(innerWidth-"+w+")<=1 && Math.abs(innerHeight-"+h+")<=1");
  };
  result.checked=0;
  await win.loadFile(index);
  await wait("!!window.ws");
  await wc.insertCSS(quiet);
  await js("window.catalog="+JSON.stringify(models)+";roleEvent();true");
  await wait("modelRefs() && !!window.pixi && (localStorage.getItem('jikimao.welcome.v1')==='done' || !!document.querySelector('[data-step=welcome] [data-setup-quick]'))");
  await js("pixi.stop();rig.automator.autoUpdate=false;advance(440).then(()=>true)");
  //== flow
  const welcomeRole=async id=>{
    const count=await js("stats.connections");
    await click("[data-setup-role="+id+"]");
    await wait("stats.connections>"+count);
    await js("window.rig=null; window.pixi=null; roleEvent();true");
    await wait("modelRefs() && !!window.pixi");
    await js("pixi.stop();rig.automator.autoUpdate=false;advance(440).then(()=>true)");
    await wait("!!document.querySelector('[data-setup-role="+id+"][aria-pressed=true]') && document.querySelector('[data-live-portrait]')?.naturalWidth>200");
  };
  await wait("!!document.querySelector('[data-setup-role=grokchan]')");
  await scene("welcome");
  await welcomeRole("grokchan");
  await scene("welcome-grok");
  await welcomeRole("jikimao_001");
  await check("requests.filter(r=>r.write).length===2 && requests.filter(r=>r.write).every(r=>r.path.endsWith('/studio/switch')) && activeId==='jikimao_001'", "only two explicit welcome switches");
  await js("roles[1].needs_setup=false;requests.splice(0,requests.length,...requests.filter(r=>!r.write));true");
  await click("[data-setup-connect]");
  await scene("connect");
  await click("[data-setup-kind=api]");
  await scene("cloud");
  await click("[data-setup-back]");
  await click("[data-setup-back]");
  await click("[data-setup-quick]");
  await click("[data-sample-hello]");
  await check("!sent.length && document.querySelector('.bar-input').value==='你好！'","trial greeting");
  await js("field('.bar-input','');true");
  await click("[data-sample-time]");
  await check("!sent.length && document.querySelector('.bar-input').value==='现在几点了？' && !requests.some(r=>r.write)", "trial side effect");
  await js("window.simulateSendError=true;true");
  await click(".bar-icon-btn.send");
  await check("!!document.querySelector('.bar-options[role=status]') && document.querySelector('.bar-input').value==='现在几点了？'", "failed draft");
  await js("window.simulateSendError=false;true");
  await click(".bar-icon-btn.send");
  await check("sent.length===1 && !document.querySelector('.bar-input').value","draft after send");
  await js("field('.bar-input','未发出的草稿');action('open-panel');true");
  await click("[data-home-tab]");
  await wait("document.querySelector('.desk-portrait')?.naturalWidth>250");
  await check("!requests.some(r=>r.path.includes('memory') || /\\/(studio|gallery|recent-messages)$/.test(r.path))", "prefetch private content");
  await check("document.querySelector('[data-chat-input]').value==='未发出的草稿' && document.activeElement?.matches('[data-chat-input]')","the console continues the draft from the desktop bar");
  await scene("home");
  await click("[data-theme-menu]");
  for(const theme of ["lagoon","azure","amber","garnet"]){
    await click("[data-swatch="+theme+"]");
    await check("document.querySelector('.pet-root').dataset.theme==='"+theme+"'",theme);
    await scene("home-"+theme);
  }
  await click("[data-swatch=lagoon]");
  await js("document.querySelector('[data-theme-menu]').dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true,cancelable:true}));true");
  await check("!document.querySelector('.theme-card') && !!document.querySelector('.console-shell')","escape closes the colours, not the console");
  await click("[data-memory-tab]");
  await wait("document.querySelectorAll('[data-card-tier]').length===4");
  await scene("memory");
  await js("field('.memory-toolbar input','拿铁');true");
  await wait("document.querySelectorAll('[data-card-tier]').length===1");
  await js("field('.memory-toolbar input','');true");
  await click("[data-add-memory]");
  await js("window.invalidMemory=true;field('[data-memory-text]','周六早上一起去看海。');true");
  await click("[data-save-memory]");
  await wait("!!document.querySelector('.memory-book [role=alert]')");
  await click("[data-home-tab]");
  await wait("!!document.querySelector('dialog[role=alertdialog]')");
  await click("dialog [data-initial-focus]");
  await check("document.querySelector('[data-memory-text]').value==='周六早上一起去看海。'","preserving memory draft");
  await js("window.invalidMemory=false;true");
  await click("[data-save-memory]");
  await wait("document.querySelectorAll('[data-card-tier=profile]').length===3");
  await click("[data-tier=all]");
  await click("[data-card-tier] .panel-icon-btn");
  await js("window.cardConflict=true;true");
  await click("[data-archive-memory]");
  await wait("!!document.querySelector('dialog [role=alert]')");
  await click("dialog [data-initial-focus]");
  await check("cards.length===5","archive conflict");
  await js("window.cardConflict=false;true");
  await click("[data-card-tier] .panel-icon-btn");
  await click("[data-archive-memory]");
  await wait("document.querySelectorAll('[data-card-tier]').length===4");
  await check("!cards.some(c=>c.text.includes('周六'))","archive scope");
  await js("document.dispatchEvent(new KeyboardEvent('keydown',{bubbles:true,key:'k',ctrlKey:true}));true");
  await wait("!!document.querySelector('dialog [role=combobox]')");
  await scene("finder");
  await js("field('dialog input','DeepSeek');true");
  await check("document.querySelectorAll('[data-jump]').length===1 && !!document.querySelector('[data-jump=model]')","search for provider");
  await js("document.querySelector('dialog input').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}));true");
  await wait("!!document.querySelector('[data-role-connection=jikimao_001]')");
  await scene("model");
  await check("document.querySelector('[data-apply-connection]').getBoundingClientRect().bottom < innerHeight","save reachable");
  await check("document.querySelectorAll('[data-role-picker]').length===1 && !document.querySelector('[data-edit-role],.cs-picker')","one place to choose a character");
  await check("[...document.querySelectorAll('[data-settings-section]')].map(b=>b.dataset.settingsSection).join()==='model,language,companion,tools,owner,audio'","settings grouped by character and computer");
  await click("[data-settings-section=language]");
  await wait("!!document.querySelector('.reply-settings')");
  await scene("language");
  await click("[data-settings-section=tools]");
  await wait("!!document.querySelector('[data-tool-role]')");
  await scene("permissions");
  await click("[data-settings-section=owner]");
  await wait("!!document.querySelector('.settings-content[data-section=owner] input')");
  await scene("owner");
  await click("[data-settings-section=audio]");
  await wait("!!document.querySelector('[data-voiceprint][data-registered=false] [data-voiceprint-open]')");
  await check("document.querySelector('[data-only-owner]').disabled && !document.querySelector('[data-only-owner]').checked","unregistered microphone does not claim speaker filtering");
  await scene("audio");
  await check("document.querySelector('[data-settings-mic]')?.getAttribute('aria-pressed')==='false' && !document.querySelector('.audio-advanced').open", "muted settings default");
  await click(".audio-advanced summary");
  await check("document.querySelector('.audio-advanced').open","advanced audio options");
  // Brightness belongs to the computer. It must not touch anyone's colour.
  await click("[data-color-mode=dark]");
  await check("document.querySelector('.pet-root').dataset.mode==='dark' && document.querySelector('.pet-root').dataset.theme==='lagoon'","dark mode keeps her colour");
  await scene("audio-dark");
  await click("[data-color-mode=light]");
  await check("document.querySelector('.pet-root').dataset.mode==='light'","light mode");
  await js("window.failFeed=true; true");
  await click("[data-feed-tab]");
  await wait("!!document.querySelector('.gallery-empty')");
  await check("!document.querySelector('.gallery-wall img')","filter external picture");
  await scene("gallery");
  // The conversation opens beside her on the home page.
  const emit=(...all)=>js(all.map(m=>"ws.emit("+JSON.stringify(m)+")").join(";")+";true");
  const begin={type:"control",text:"conversation-chain-start"}, line=text=>({type:"audio",audio:"",display_text:{text}});
  const finish=()=>emit({type:"backend-synth-complete"},{type:"control",text:"conversation-chain-end"});
  await click("[data-chat-tab]");
  await wait("!!document.querySelector('.chat-note button')");
  await check("document.querySelector('[data-chat-tab]').ariaCurrent==='page' && !document.querySelector('[data-home-tab]').ariaCurrent && !!document.querySelector('[data-chat-input]')","the conversation has an entry of its own, with a box to write in");
  await js("window.failFeed=false; true");
  await click(".chat-note button");
  // Four from the history, and the question asked from the desktop bar above.
  await wait("document.querySelectorAll('.chat-msg').length===5 && document.querySelector('.chat-row:last-child').innerText.includes('现在几点了')");
  await check("!document.body.innerText.includes('smirk') && document.querySelectorAll('.chat-msg small').length===2 && document.querySelector('.chat-msg.ai p').innerText.startsWith('那你想先弹哪首歌')","stored replies read like the speech bubble");
  await scene("chat-history");
  await click("[data-chat-search]");
  await js("field('.chat > header input','吉他');true");
  await wait("document.querySelectorAll('.chat-msg').length===1");
  await click(".chat > header .desk-filter button");
  await wait("document.querySelectorAll('.chat-msg').length===5");
  await js("field('[data-chat-input]','那首钢琴曲叫什么来着？');true");
  await click("[data-chat-send]");
  await wait("document.querySelectorAll('.chat-msg').length===6 && !document.querySelector('[data-chat-input]').value");
  await check("sent.length===2 && sent[1]==='那首钢琴曲叫什么来着？' && !!document.querySelector('.console-shell')","typing in the console sends without leaving it");
  await emit(begin);
  await wait("!!document.querySelector('.chat-dots') && !!document.querySelector('[data-chat-stop]')");
  await emit({type:"tool_call_status",tool_name:"web_search",status:"running"});
  await wait("document.querySelector('.chat-notice.running')?.innerText.includes('联网')");
  await emit(line("是久石让的《Summer》。\n久石譲の「Summer」だよ。"),line("下雨天听正好。\n雨の日にぴったり。"));
  await wait("document.querySelectorAll('.chat-row:last-child .chat-msg.ai p').length===2 && !document.querySelector('.chat-notice')");
  await finish();
  await wait("document.querySelector('.chat-row:last-child .chat-msg').dataset.state==='done' && !document.querySelector('[data-chat-stop]')");
  await scene("chat");
  await js("document.querySelector('[data-chat-input]').dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true,cancelable:true}));true");
  await wait("!document.querySelector('.chat') && !!document.querySelector('.console-shell .desk-greeting')");
  await check("!!document.querySelector('[data-home-history]')","escape leaves the conversation before the console");
  // Speech opens it again. On another page her words appear beside her picture.
  await emit(begin,{type:"user-input-transcription",text:"好啊，放吧"});
  await wait("document.querySelector('.chat .chat-row:nth-last-child(2)')?.innerText.includes('好啊，放吧') && document.querySelectorAll('.chat-msg').length===9");
  await emit(line("那我放啦。\nじゃあ、流すね。"));await finish();
  await click("[data-voice-tab]");
  await emit(begin,line("好听吗？\nいい曲でしょ？"));
  // Beside a window of its own the pet can be seen, and speaks for herself.
  const said=own?"window.document.querySelector('.comic-bubble.show')?.innerText.includes('好听吗') && !document.querySelector('[data-caption]')"
    :"document.querySelector('[data-caption]')?.innerText.includes('好听吗')";
  await wait(said+" && !!document.querySelector('[data-chat-tab] [data-unread]')");
  if(own)await check("window.petAway===false && !window.document.querySelector('.pet-root').dataset.away","she is on the desktop while another page is open");
  await scene("caption");
  await finish();
  await click("[data-chat-tab]");
  if(own)await check("window.petAway===true && window.document.querySelector('.pet-root').dataset.away==='true'","she is in the console while it shows her");
  await wait("document.querySelector('.chat-row:last-child')?.innerText.includes('好听吗') && !document.querySelector('[data-unread],[data-caption]')");
  await check("document.querySelectorAll('.chat-row').length===10","nothing in the conversation is lost or repeated");
  await click("[data-home-tab]");
  await wait("!document.querySelector('.chat') && !!document.querySelector('.desk-greeting')");
  await js("field('[data-chat-input]','未发出的草稿');true");
  await click("[data-skins-tab]");
  await wait("!!document.querySelector('[data-mini-pet] img')");
  await scene("appearance");
  // What the miniature shows is what the desktop does.
  await js("window.spot=()=>JSON.stringify([Math.round(rig.x),Math.round(rig.y)]);window.before=spot();const pet=document.querySelector('[data-mini-pet]');pet.focus();for(let i=0;i<4;i++)pet.dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowLeft',bubbles:true}));true");
  await wait("spot()!==before");
  await click(".studio-entry");
  await wait("!!document.querySelector('.cs-window')");
  await wait("document.querySelectorAll('.cs-card .cs-photo img').length===2 && [...document.querySelectorAll('.cs-card .cs-photo img')].every(img=>img.naturalWidth>0)");
  await scene("studio");
  await check("document.querySelector('.cs-model-line p').innerText.includes('14 个表情') && document.querySelectorAll('.cs-card').length===2 && !document.querySelector('.cs-cards').innerText.includes('Grok 酱')", "studio catalog count and role filtering");
  await click("[data-home-tab]");
  await wait("!!document.querySelector('.desk-portrait')");
  await click("[data-home-chat]");
  await wait("!!document.querySelector('.bar-input')");
  await check("document.querySelector('.bar-input').value==='未发出的草稿'","draft restored");
  await js("action('open-panel');true");
  const theme=()=>js("document.querySelector('.pet-root').dataset.theme");
  const page=()=>js("document.querySelector('.console-shell').dataset.page");
  const choose=async (id,colour)=>{
    const before=await page(), count=await js("stats.connections");
    await click("[data-role-picker]");
    await click("[data-switch-role="+id+"]");
    // One answer to "whose console is this?" from the click until she stands there.
    const seen=new Set([await theme()]);
    await wait("!!document.querySelector('[data-arrival="+id+"]')");
    await wait("stats.connections>"+count);
    seen.add(await theme());
    await js("window.rig=null; window.pixi=null; roleEvent();true");
    await wait("modelRefs() && !!window.pixi");
    await js("pixi.stop();rig.automator.autoUpdate=false;advance(440).then(()=>true)");
    seen.add(await theme());
    await wait("!document.querySelector('.arrival')");
    seen.add(await theme());
    if([...seen].join()!==colour)result.errors.push("colours while switching to "+id+": "+[...seen]);
    if(await page()!==before)result.errors.push("switching to "+id+" left the page "+before);
    result.checked+=2;
  };
  await click("[data-role-picker]");
  await wait("document.querySelectorAll('.role-drawer .role-face img').length===3 && !document.querySelector('[data-painting]')");
  await check("[...document.querySelectorAll('[data-switch-role]')].map(b=>b.closest('[data-theme]').dataset.theme).slice(0,2).join()==='lagoon,garnet'","each card wears its own colours");
  await scene("switcher");
  // She cannot come. Nobody moves, and the way to help her is one click away.
  await js("window.brokenRole='grokchan';window.connectionsBefore=stats.connections;true");
  await click("[data-switch-role=grokchan]");
  await wait("!!document.querySelector('[data-repair-role]')");
  await check("document.querySelector('.pet-root').dataset.theme==='lagoon' && stats.connections===connectionsBefore && activeId==='jikimao_001' && !document.querySelector('[data-arrival]')","refused switch leaves everything in place");
  await scene("refused");
  await click("[data-repair-role]");
  await wait("document.querySelector('.cs-window')?.dataset.studioRole==='grokchan' && document.querySelector('.cs-window').dataset.kind==='away'");
  await check("document.querySelector('.pet-root').dataset.theme==='garnet' && document.querySelector('.role-card').dataset.kind==='away' && !document.querySelector('[data-studio-connection]')","the whole console follows the character being repaired");
  await scene("repair");
  await js("window.brokenRole='';true");
  await click(".cs-abandon");
  await wait("document.querySelector('.cs-window').dataset.studioRole==='jikimao_001'");
  await check("document.querySelector('.pet-root').dataset.theme==='lagoon' && document.querySelector('.role-card').dataset.kind==='here'","back to the character on the desktop");
  await click(".cs-create");
  await wait("document.querySelector('.cs-window').dataset.kind==='draft'");
  await click(".cs-window [data-swatch=amber]");
  await check("document.querySelector('.pet-root').dataset.theme==='amber' && document.querySelector('.role-card').dataset.kind==='draft'","a new character colours the console with her own choice");
  await click(".cs-window [data-swatch=azure]");
  await scene("draft");
  await click(".cs-abandon");
  await wait("document.querySelector('.cs-window').dataset.studioRole==='jikimao_001'");
  await check("document.querySelector('.pet-root').dataset.theme==='lagoon' && !requests.some(r=>r.path.endsWith('/studio/save'))","leaving a draft restores her colours");
  await choose("grokchan","garnet");
  await check("document.querySelector('.cs-window').dataset.studioRole==='grokchan' && !document.querySelector('.cs-window').dataset.kind","the studio follows the switcher");
  await click("[data-home-tab]");
  await wait("document.querySelector('.desk-portrait')?.naturalWidth>250 && document.querySelector('[data-home-model]').innerText.includes('Grok')");
  await check("document.querySelector('.pet-root').dataset.theme==='garnet' && document.querySelector('[data-home-model]').innerText.includes('Grok 4.3')","secondary theme and model");
  await scene("home-second");
  await click(".studio-entry");
  await wait("document.querySelectorAll('.cs-card').length===1 && document.querySelector('.cs-photo img')?.naturalWidth>0");
  await check("document.querySelector('.cs-model-line p').innerText.includes('18 个表情') && document.querySelector('.cs-model-line p').innerText.includes('7 组动作')", "Grok expressions and role wardrobe");
  await scene("studio-grok");
  await click("[data-home-tab]");
  await click("[data-home-chat]");
  await wait("!!document.querySelector('.bar-input')");
  await check("!document.querySelector('.bar-input').value", "no cross-role draft");
  await js("action('open-panel');true");
  await click("[data-memory-tab]");
  await wait("!!document.querySelector('.memory-empty')");
  await check("!document.body.innerText.includes('拿铁')","memory isolation");
  await click("[data-home-tab]");
  await click("[data-home-history]");
  await wait("!!document.querySelector('.chat-msg')");
  await check("document.querySelector('.chat').dataset.chatFeed==='grokchan' && document.querySelectorAll('.chat-msg').length===1 && !document.body.innerText.includes('smirk') && !document.body.innerText.includes('和弦')","Grok conversation identity");
  await choose("jikimao_001","lagoon");
  await wait("document.querySelector('.chat')?.dataset.chatFeed==='jikimao_001' && document.querySelectorAll('.chat-row').length===10");
  await check("!document.body.innerText.includes('checking the time') && document.body.innerText.includes('好听吗')","the open conversation is hers again, including this session");
  await click("[data-home-tab]");
  await click("[data-theme-menu]");
  await click(".theme-auto");
  await click("[data-theme-menu]");
  await check("document.querySelector('.pet-root').dataset.theme==='iris'","auto palette reset");
  // Deleting is one confirmed click and can be taken back. Erasing is a second one.
  const row=id=>"document.querySelector('[data-switch-role="+id+"]')";
  await js("requests.length=0;true");
  await click("[data-role-picker]");
  await wait("!!document.querySelector('[data-delete-role=sample]')");
  await check("!document.querySelector('[data-delete-role=jikimao_001],[data-role-bin]')","the original character cannot be deleted");
  await click("[data-delete-role=sample]");
  await wait("!!document.querySelector('[data-confirm-delete]') && document.activeElement?.matches('dialog [data-initial-focus]')");
  await scene("delete");
  await click("dialog[role=alertdialog] [data-initial-focus]");
  await check("!!"+row("sample")+" && !requests.some(r=>r.write)","cancelling deletes nobody");
  await click("[data-delete-role=sample]");
  await js("window.brokenDelete=true;true");
  await click("[data-confirm-delete]");
  await wait("document.querySelector('dialog [role=alert]')?.innerText.includes('正在使用')");
  await check("!!"+row("sample")+" && !!document.querySelector('[data-confirm-delete]:enabled')","a failed deletion explains itself and can be repeated");
  await js("window.brokenDelete=false;true");
  await click("[data-confirm-delete]");
  await wait("!"+row("sample")+" && document.querySelector('.role-bin')?.open && !!document.querySelector('[data-restore-role=sample]')");
  await scene("deleted");
  await click("[data-restore-role=sample]");
  await wait("!!"+row("sample")+" && !document.querySelector('.role-bin')");
  await click("[data-delete-role=sample]");
  await click("[data-confirm-delete]");
  await click("[data-erase-role=sample]");
  await wait("!!document.querySelector('[data-confirm-delete]') && document.querySelector('dialog[role=alertdialog]').innerText.includes('无法恢复')");
  await scene("erase");
  await click("[data-confirm-delete]");
  await wait("!document.querySelector('.role-bin') && !document.querySelector('dialog[role=alertdialog]')");
  await check("!gone.length && roles.length===2 && document.querySelectorAll('[data-switch-role]').length===2 && requests.filter(r=>r.write).length===5","deleting and erasing are separate requests");
  await click(".role-drawer .panel-icon-btn");
  // Whoever is on the desktop hands over to the original one, and can come back.
  await choose("grokchan","garnet");
  await click(".studio-entry");
  await wait("document.querySelector('.cs-window')?.dataset.studioRole==='grokchan'");
  await js("[...document.querySelectorAll('.cs-tabs nav button')][0].click();true");
  await click("[data-delete-current]");
  await wait("document.querySelector('dialog[role=alertdialog]')?.innerText.includes('极其猫')");
  const connections=await js("stats.connections");
  await click("[data-confirm-delete]");
  await wait("!!document.querySelector('[data-arrival=jikimao_001]') && stats.connections>"+connections);
  await js("window.rig=null; window.pixi=null; roleEvent();true");
  await wait("modelRefs() && !!window.pixi && !document.querySelector('.arrival')");
  await js("pixi.stop();rig.automator.autoUpdate=false;advance(440).then(()=>true)");
  await check("document.querySelector('.pet-root').dataset.theme==='iris' && document.querySelector('.role-card').innerText.includes('极其猫') && activeId==='jikimao_001'","deleting the current character brings back the original one");
  await click("[data-undo]");
  await wait("roles.some(r=>r.id==='grokchan') && !document.querySelector('[data-undo]')");
  await click("[data-role-picker]");
  await wait("!!"+row("grokchan")+" && !document.querySelector('.role-bin')");
  await click(".role-drawer .panel-icon-btn");
  if(own){
    // Behind another program she is back on the desktop. Closing leaves nothing open.
    await click("[data-home-tab]");
    await check("window.petAway===true","in front");
    await js("consoleFront(false);true");
    await check("window.petAway===false && !!document.querySelector('.console-shell')","covered by another program");
    await js("consoleFront(true);true");
    await click("[data-minimize]");
    await check("window.petAway===false && !document.querySelector('.panel-crash')","minimised");
    await js("document.querySelector('[data-chat-input]').dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true,cancelable:true}));true");
    await wait("consoleView.closed && window.petAway===false && overlayMode===null");
    await js("action('open-panel');true");
    await wait("!!document.querySelector('.console-shell .desk-greeting')");
  }
  //== sizes
  // Every page in four languages and three window sizes. Runs on its own too.
  await js("if(!document.querySelector('.console-shell'))action('open-panel');true");
  await click("[data-home-tab]");
  await wait("document.querySelector('.desk-portrait')?.naturalWidth>250");
  const lines=__SENT__?10:4;
  for (const [w,h] of [[940,660],[620,740],[390,680]]) {
    await size(w,h);
    for(const lang of ["zh","en","ja","ko"]){
      await js("changeLanguage('"+lang+"');true");
      const label=w+"-"+lang;
      await click("[data-home-tab]");
      await scene("home-"+label,lang==="en"||lang==="ja");
      await click("[data-home-history]");
      await wait("document.querySelectorAll('.chat-row').length==="+lines);
      await scene("chat-"+label,lang==="ko");
      await click("[data-memory-tab]");
      await wait("!!document.querySelector('[data-card-tier]')");
      await scene("memory-"+label,lang==="ko");
      await click("[data-settings-tab]");
      await wait("!!document.querySelector('[data-role-connection]')");
      await scene("model-"+label,lang==="en");
      await click("[data-settings-section=audio]");
      await scene("audio-"+label,lang==="ja" && w===390);
      await click("[data-feed-tab]");
      await scene("gallery-"+label,false);
    }
  }
  //== end
  await check("!window.runtimeIssue && !stats.audio && !stats.screen && !stats.prompts && sent.length===__SENT__ && !requests.some(r=>r.write && !r.path.includes('/memory/cards') && !/\\/studio\\/(switch|delete|restore|erase)$/.test(r.path))","unexpected capture, write or error");
  result.runtime=await js("window.runtimeIssue");
  result.views=Object.keys(result.frames).length;
  delete result.frames;
  done(result.errors.length ? 3 : 0);
}).catch(error=>{result.failure=String(error).slice(0,200);done(4)});
setTimeout(()=>done(5),140000);
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path)
    parser.add_argument("--temp", type=Path, default=Path(tempfile.gettempdir()))
    parser.add_argument("--client", type=Path)
    parser.add_argument("--shots", type=Path)
    parser.add_argument("--own-window", action="store_true", help="Draw the console into a second window")
    parser.add_argument("--part", choices=["all", "flow", "sizes"], default="all",
                        help="flow and sizes do not depend on each other and can run at the same time")
    args = parser.parse_args()
    catalog = check_release.public_catalog()
    files = {}
    for name, digest in catalog["files"].items():
        path = smoke.ROOT / check_release.PUBLIC_MODEL_DIR / name
        if path.resolve() != path:
            raise ValueError("Unexpected link in the model directory")
        check_release.check_live2d_digest(name, path.read_bytes(), digest)
        files["/live2d-models/" + name] = str(path)
    if args.shots:
        args.shots.mkdir(parents=True, exist_ok=True)
    for model in catalog["models"]:
        # Derive the visible counts from the already verified model files.
        refs = json.loads(Path(files[model["url"]]).read_text("utf-8-sig"))["FileReferences"]
        model["expressions"] = [{"index": i, "name": e["Name"]} for i, e in enumerate(refs["Expressions"])]
        model["motions"] = list(refs["Motions"])
    start, flow, sizes, end = re.split(r"  //== (?:flow|sizes|end)\n", PROGRAM)
    program = start + (flow if args.part != "sizes" else "") + (sizes if args.part != "flow" else "") + end
    program = program.replace("__SENT__", "0" if args.part == "sizes" else "2")
    fixture = FIXTURE + (OWN_WINDOW if args.own_window else "") + ('localStorage.setItem("jikimao.welcome.v1","done");' if args.part == "sizes" else "")
    script = program.replace("__FILES__", json.dumps(files)).replace("__MODELS__", json.dumps(catalog["models"]))
    script = script.replace("__OWN__", json.dumps(args.own_window)).replace("__SHOTS__", json.dumps(str(args.shots.resolve()) if args.shots else None))
    return smoke.main(startup=True, fixture=fixture, program=script, timeout=150,
                      dist=args.dist, staging_root=args.temp, client=args.client)


if __name__ == "__main__":
    raise SystemExit(main())
