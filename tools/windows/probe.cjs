"use strict";
// This harness is only installed in a disposable test extraction. Deny real
// capture, block renderer internet access and use no personal settings.
const {app} = require("electron");
const fs = require("node:fs");
const path = require("node:path");
const root = path.resolve(__dirname, "../../..");
const result={problems:[]};
const sleep=ms=>new Promise(done=>setTimeout(done,ms));
const output=path.join(root,".runtime","probe.json");
function finish(status) {
  if(result.finished) return;
  result.finished=true;
  result.status=status;
  fs.writeFileSync(output, JSON.stringify(result));
  app.quit();
}
function check(value,key) {
  result[key]=Boolean(value);
  if(!value) throw Error(key);
}
function fail(err) {result.problems.push(String(err).slice(0,160));finish(1)}

// Executed in the renderer. A mounted but empty canvas must not count as
// a successful launch when a sprite failed to load from the installer.
function lightweightVisible() {
  const actor = document.querySelector(".orbit-pet canvas.orbit-art[data-frame]");
  if (!actor?.dataset.frame || !actor.clientWidth || !actor.clientHeight) return false;
  const sample = document.createElement("canvas");
  sample.width = sample.height = 24;
  const ctx = sample.getContext("2d");
  ctx.drawImage(actor, 0, 0, 24, 24);
  const rgba = ctx.getImageData(0, 0, 24, 24).data;
  let painted = 0;
  for (let i = 3; i < rgba.length; i += 4) if (rgba[i] >= 128) painted++;
  return painted > 24 && painted < 24 * 23;
}

// Exercise the same controls a new owner sees. Use native setters to deliver
// input events to React without touching the clipboard or the OS keyboard.
function setupControls(js, until) {
  const el = selector => "document.querySelector(" + JSON.stringify(selector) + ")";
  const click = async selector => {
    const ready = el(selector + ":enabled");
    if (!await until("!!" + ready)) throw Error("Missing control " + selector);
    await js(ready + ".click();true");
  };
  const fill = async (selector, value) => {
    await js(`(() => {
      const input = ${el(selector)};
      const select = input instanceof HTMLSelectElement;
      const prototype = select ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
      Object.getOwnPropertyDescriptor(prototype, "value").set.call(input, ${JSON.stringify(value)});
      input.dispatchEvent(new Event(select ? "change" : "input", {bubbles:true}));
      return true;
    })()`);
  };
  const languages = async (firstRun, expectedMicCalls) => {
    const scope = firstRun ? ".setup-shell[data-step=voice]" : ".glass-panel";
    const picker = scope + " select[data-ui-language]";
    const key = firstRun ? "voiceLanguage" : "settingsLanguage";
    const select = el(picker);
    check(await until(`${select}?.value === 'zh' &&
      Array.from(${select}.options, o => o.value).sort().join(',') === 'en,ja,ko,zh'`), key + "Choices");
    // Verify visible instructions as well as the selected and persisted values.
    const copy = [
      ["en", "Optional", "Skip recording", "Reopen setup"],
      ["ja", "任意", "録音をスキップ", "セットアップを開く"],
      ["ko", "선택", "녹음 건너뛰기", "설정 마법사 다시 열기"],
      ["zh", "可选", "跳过录制", "重新打开设置向导"],
    ];
    for (const [code, optional, skip, reopen] of copy) {
      await fill(picker, code);
      const label = el(scope + (firstRun ? " #setup-title small" : " [data-voice-optional]"));
      const action = el(scope + (firstRun ? " [data-voice-skip]:enabled" : " [data-open-setup]:enabled"));
      check(await until(`${select}?.value === '${code}' &&
        localStorage.getItem('jikimao.uiLanguage.v1') === '${code}' &&
        ${label}?.innerText.toLowerCase().includes(${JSON.stringify(optional.toLowerCase())}) &&
        ${action}?.innerText.trim() === ${JSON.stringify(firstRun ? skip : reopen)}`), key + "_" + code);
      check(await js(`window.__captureCalls===${expectedMicCalls} && !window.__earlyMic &&
        window.__screenCalls===0`), key + "_" + code + "_noMedia");
    }
  };
  const choose = async kind => {
    await click("[data-setup-kind=" + kind + "]");
    check(await until("!!document.querySelector('.setup-shell[data-step=connect] [data-setup-key]')"), kind + "Form");
  };
  const reopen = async () => {
    await click("[data-open-setup]");
    check(await until("!!document.querySelector('.setup-shell[open][data-step=choose]')"), "setupReopened");
  };
  const defaults = async key => {
    check(await until("!!document.querySelector('.setup-shell[data-step=role] [data-setup-address]:enabled')"), key + "Role");
    check(await js(`!document.querySelector('[data-setup-address]').value &&
      document.querySelector('[data-setup-address]').placeholder.includes('ご主人様') &&
      document.querySelector('[data-setup-persona]').value === ''`), key + "Empty");
    await click("[data-setup-next]");
    check(await until("!document.querySelector('.setup-shell') && !!document.querySelector('[data-open-setup]')"), key + "Done");
  };
  return {click, fill, languages, choose, reopen, defaults};
}

process.on("unhandledRejection", fail);
process.on("uncaughtException", fail);
app.commandLine.appendSwitch("use-angle","swiftshader");
app.commandLine.appendSwitch("use-fake-device-for-media-stream");
app.on("browser-window-created",(_,win)=>{
  const wc=win.webContents;
  let enrollmentWrite=false;
  wc.setAudioMuted(true);
  wc.session.setPermissionCheckHandler(()=>false);
  wc.session.setPermissionRequestHandler((_,p,cb)=>cb(false));
  wc.session.webRequest.onBeforeRequest((details,cb)=>{
    const url=new URL(details.url);
    // Status reads are expected. Even starting an enrollment session is a
    // regression when the user skipped enrollment and never pressed Record.
    const write=details.method==="POST" && url.pathname.startsWith("/api/jkm/voice/enrollment/");
    if(write) enrollmentWrite=true;
    cb({cancel:write || (/^(?:https?|wss?):$/.test(url.protocol)&&url.hostname!=="127.0.0.1")});
  });
  wc.on("did-finish-load",async()=>{
    const js=code=>wc.executeJavaScript(code);
    const until=async(query,n=90)=>{
      for(let i=0;i<n;i++){
        if(await js(query))return true;
        await sleep(120);
      }
      return false;
    };
    result.port=await js("window.petApi?.localPort");
    check(result.port>=18000 && result.port<48000,"dedicatedPort");
    const testModel=process.env.JKM_CHECK_VARIANT==="personal"
      ? "!!document.querySelector('.live2d-stage canvas')&&!document.querySelector('.orbit-pet')"
      : "("+lightweightVisible.toString()+")()";
    const rendered=await until("!document.querySelector('.boot-splash') && "+testModel,280);
    if(!rendered){
      result.view=await js("document.body.innerText.slice(0,140)");
      result.boot=await js("window.petApi.getBootStatus()");
    }
    check(rendered,"model");
    const base="http://127.0.0.1:"+result.port+"/api/jkm";
    const request=async route=>js("fetch("+JSON.stringify(base+route)+",{cache:'no-store'}).then(r=>r.ok?r.json():null)");
    const withoutSession=await new Promise(resolve=>{require("node:http").get(base+"/models",res=>{res.resume();resolve(res.statusCode)}).on("error",()=>resolve(0))});
    check(withoutSession===403,"desktopOnly");
    const models=await request("/models");
    result.skins=models?.models?.map(m=>m.name);
    check(result.skins?.length===(process.env.JKM_CHECK_VARIANT==="personal"?2:1),"wardrobe");
    const config=await request("/llm-config");
    check(config && !config.api_key_masked && config.base_url.includes("googleapis.com"),"noCredentials");
    check(config.use_for_background===false,"backgroundOptIn");
    const studio=await request("/studio");
    check(studio?.default_address==="ご主人様" && studio?.default_persona?.includes("jikimao")
      && studio?.roles?.length===1 && !studio.roles[0].address_as && !studio.roles[0].persona,"publicPersona");
    const voice=await request("/voice");
    check(voice?.enabled===false,"subtitlesFirst");
    const autoMic=process.env.JKM_CHECK_MIC==="1";
    const failure=process.env.JKM_CHECK_FAULT==="1";
    check(await js("window.petApi.micAtStart")===autoMic,"installMicPreference");
    check((await request("/voice/enrollment"))?.registered===false,"noVoiceprint");
    const days=await request("/watch/calendar?start=2001-03-01&end=2001-03-31");
    check(days?.available&&days?.days?.length===0,"cleanCalendar");
    const fake="qa-temporary-"+require("node:crypto").randomBytes(16).toString("hex");
    fs.writeFileSync(path.join(root,".runtime","probe-marker.txt"),fake);
    const setup=setupControls(js, until);
    check(await until(`document.querySelector('.setup-shell[open][data-step=voice]')?.matches(':modal') &&
      !!document.querySelector('.setup-shell [data-voice-skip]:enabled') && !document.querySelector('[data-setup-kind]')`),"firstRunVoice");
    await setup.languages(true,0);
    // The normal auto-start timer must not run while any first-run step is open.
    if(autoMic) await sleep(800);
    check(!enrollmentWrite && await js("window.__captureCalls===0"),"firstRunVoiceNoRecording");
    await setup.click(".setup-shell [data-voice-skip]");
    check(await until(`document.querySelector('.setup-shell[open][data-step=choose]')?.matches(':modal') &&
      document.querySelectorAll('[data-setup-kind]').length === 3`),"firstRunChoices");
    await setup.choose("api");
    check(await js(`document.querySelector('[data-setup-key]').type === 'password' &&
      !document.querySelector('[data-setup-key]').value`), "apiKeyEmpty");
    await setup.fill("[data-setup-key]", fake);
    await setup.click("[data-setup-back]");
    await setup.choose("cliproxy");
    const blocked=`document.querySelector('.setup-warning')?.innerText.includes('免责声明') &&
      !document.querySelector('.setup-ack input').checked &&
      document.querySelector('[data-setup-next]').disabled &&
      document.querySelector('[data-setup-key]').value === ''`;
    check(await js(blocked),"proxyFreshConsent");
    await setup.click(".setup-ack input");
    check(await until("!!document.querySelector('[data-setup-next]:enabled')"),"proxyOptIn");
    // Do not submit, even to a loopback proxy. Revisit to check that consent
    // and the cloud credential are never reused between provider choices.
    await setup.click("[data-setup-back]");
    await setup.choose("cliproxy");
    check(await js(blocked),"proxyConsentReset");
    check(!enrollmentWrite && await js("window.__captureCalls===0"),"setupNoRecording");
    await setup.click("[data-setup-skip]");
    check(await until("!document.querySelector('.setup-shell') && localStorage.getItem('jikimao.welcome.v1')==='done'"),"setupSkipped");
    const skipped=await request("/llm-config");
    check(skipped?.base_url===config.base_url && !skipped.api_key_masked && !skipped.use_for_background,"skipNoWrite");
    const mic=".floating-pill:not(.disconnected) .pill-btn.muted[title=开启麦克风]";
    const startupCalls=autoMic && !failure ? 1 : 0;
    const expectedMicCalls=failure ? 0 : startupCalls+1;
    check(await until(`window.__captureCalls===${startupCalls} && !window.__earlyMic &&
      !!document.querySelector('${mic}')`),"micPreferenceAfterSetup");
    await setup.click(mic);
    if(failure){
      await sleep(250);
      check(await js(`!document.querySelector('.setup-shell') && !!document.querySelector('${mic}') &&
        document.body.innerText.includes('Microsoft Visual C++ x64')`),"asrFailureStillMuted");
    }else{
      check(await until(`window.__captureCalls===${expectedMicCalls} && !document.querySelector('.setup-shell') &&
        !!document.querySelector('${mic}')`),"micWithoutVoiceprint");
    }
    wc.send("jkm-pet-action","open-panel");
    check(await until("!!document.querySelector('.local-welcome')"),"onboarding");
    const hasFault=await js("document.body.innerText.includes('Microsoft Visual C++ x64')");
    check(hasFault===failure,"voiceRecognitionState");
    await setup.languages(false,expectedMicCalls);
    // Reply language, voice and menu preferences are independent. No provider
    // key or online request is needed for changing any language preference.
    const replyPicker=".glass-panel [data-reply-language]";
    check(await until("document.querySelector('.glass-panel [data-reply-language]:enabled')?.value==='default'"),
      "bilingualDefault");
    for(const language of ["en","ko","ja","zh","default"]) {
      await setup.fill(replyPicker,language);
      check(await until("document.querySelector('.glass-panel [data-reply-language]:enabled')?.value==='"+
        language+"' && document.querySelector('.glass-panel [data-ui-language]')?.value==='zh'"),"reply_"+language);
      check((await request("/conversation-language"))?.language===language,"replyRead_"+language);
    }
    check((await request("/voice"))?.enabled===false,"voiceStillOptIn");
    // The ordinary settings page must enforce fresh proxy consent as well.
    const settingsBlocked=`document.querySelector('.connection-warning')?.innerText.includes('免责声明') &&
      !document.querySelector('[data-proxy-consent]').checked &&
      document.querySelector('[data-apply-connection]').disabled`;
    await setup.fill("[data-connection-kind]","cliproxy");
    check(await until(settingsBlocked), "settingsProxyConsent");
    await setup.click("[data-proxy-consent]");
    check(await until("!!document.querySelector('[data-apply-connection]:enabled')"),"settingsProxyOptIn");
    await setup.fill("[data-connection-kind]","gemini");
    await setup.fill("[data-connection-kind]","cliproxy");
    check(await until(settingsBlocked), "settingsProxyConsentReset");
    await setup.fill("[data-connection-kind]","gemini");
    await setup.reopen();
    await setup.click(".setup-link");
    await setup.defaults("offline");
    const unchanged=await request("/studio");
    check(unchanged?.default_address===studio.default_address && unchanged.default_persona===studio.default_persona &&
      unchanged.roles.length===1 && !unchanged.roles[0].address_as && !unchanged.roles[0].persona, "blankPreservesDefaults");
    await js("document.querySelector('[data-watch-tab]').click();true");
    check(await until("!!document.querySelector('.wc-empty strong,.wc-entry')"),"calendarUI");
    check(await until("!!document.querySelector('.diary-note textarea') && !!document.querySelector('.studio-entry') && !document.querySelector('.studio-shade')"),"diaryEditor");
    const yesterday=await js("new Date().getDate()===1");
    if(yesterday)await js("document.querySelector('.wc-month button:first-child').click();true");
    check(await until("!!document.querySelector('.wc-grid button[title*=风铃岛]')"),"diaryDays");
    await js("document.querySelector('.wc-grid button[title*=风铃岛]').click();true");
    check(await until("document.querySelector('.wc-entry')?.innerText?.includes('风铃岛便利店')"),"diaryDetails");
    wc.send("jkm-pet-action","toggle-input");
    check(await until("!!document.querySelector('.bar-input')"),"input");
    await js("(()=>{const el=document.querySelector('.bar-input');Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(el,'现在几点了？');el.dispatchEvent(new Event('input',{bubbles:true}));return true})()");
    await sleep(280);
    await js("document.querySelector('.bar-icon-btn.send').click();true");
    check(await until("/现在是 [0-9]+:[0-9]{2}/.test(document.querySelector('.comic-bubble')?.innerText||'')",135),"localClock");
    check(await js("/時/.test(document.querySelector('.comic-bubble')?.innerText)"),"bilingual");
    const local=require("node:http").createServer((req,res)=>{
      if(req.url==="/v1/models" && req.method==="GET" && !req.headers.authorization) {
        res.writeHead(200,{"Content-Type":"application/json"});
        res.end(JSON.stringify({data:[{id:"synthetic"}]}));return;
      }
      if(req.url!=="/v1/chat/completions" || req.method!=="POST"
          || req.headers.authorization!=="Bearer "+fake) {
        res.writeHead(403);res.end();return;
      }
      let incoming="";
      req.setEncoding("utf8");
      req.on("data",d=>{incoming+=d;});
      req.on("end",()=>{
        try {
          const request=JSON.parse(incoming);
          result.apiRequests=(result.apiRequests||0)+1;
          const content=JSON.stringify(request.messages);
          result.syntheticModel=request.model==="synthetic";
          result.correctWork=content.includes("风铃岛便利店") && content.includes("【共同观看回忆】");
          result.correctTime=content.includes("【本机时间】");
          const followup=result.apiRequests===2;
          result.isolatedDays=!content.includes("青椒三明治计划") && !content.includes("另一场的对白") &&
              (followup ? content.includes("想给她一把伞") : !content.includes("想给她一把伞"));
          result.noTools=!request.tools?.length;
          const chunk=(delta,finish_reason=null)=>"data: "+JSON.stringify({
            object:"chat.completion.chunk",created:Math.floor(Date.now()/1000),id:"synthetic",
            model:"synthetic",choices:[{index:0,delta,finish_reason}]
          })+"\n\n";
          res.writeHead(200,{"content-type":"text/event-stream; charset=utf-8"});
          res.write(chunk({role:"assistant",content:followup ? "【日】傘を貸したいって言ってたよ。\n" : "【日】昨日は風鈴島のコンビニを見たよ。\n"}));
          setTimeout(()=>res.end(chunk({content:followup ? "【中】你说想给她一把伞。" : "【中】昨天我们看了《风铃岛便利店》。"})+
                      chunk({},"stop")+"data: [DONE]\n\n"),45);
        } catch(e) { res.writeHead(500);res.end(); }
      });
    });
    await new Promise((resolve,reject)=>{local.once("error",reject);local.listen(0,"127.0.0.1",resolve)});
    const body={base_url:"http://127.0.0.1:"+local.address().port+"/v1",api_key:fake,model:"synthetic",use_for_background:false,temperature:.6};
    const discover=await js("fetch("+JSON.stringify(base+"/local-models")+",{method:'POST',headers:{'Content-Type':'application/json'},body:"+JSON.stringify(JSON.stringify({base_url:body.base_url}))+"}).then(r=>r.json())");
    check(discover?.models?.[0]==="synthetic","localDiscovery");
    wc.send("jkm-pet-action","open-panel");
    await setup.click("[data-settings-tab]");
    check(await until("!!document.querySelector('.local-welcome')"),"settingsBeforeLocalModel");
    await setup.reopen();
    await setup.choose("local");
    await setup.fill("[data-setup-endpoint]",body.base_url);
    await setup.click("[data-setup-scan]");
    check(await until("document.querySelector('[data-setup-model]')?.value==='synthetic'"),"localWizardDiscovery");
    await setup.fill("[data-setup-key]",fake);
    await setup.click("[data-setup-next]");
    await setup.defaults("connected");
    const connected=await request("/llm-config");
    check(connected?.local_model && connected.base_url===body.base_url && connected.model==="synthetic" &&
      !!connected.api_key_masked && !connected.use_for_background, "localWizardApplied");
    check(await js(`![localStorage,sessionStorage].some(s => JSON.stringify(s).includes(${JSON.stringify(fake)}))`),
          "noStoredWizardKey");
    body.local_model=true;
    const applied=await js("fetch("+JSON.stringify(base+"/llm-config")+",{method:'POST',headers:{'Content-Type':'application/json'},body:"+JSON.stringify(JSON.stringify(body))+"}).then(r=>r.status)");
    result.applyStatus=applied;
    check(applied===200,"apiApplied");
    const after=await request("/llm-config");
    check(after?.local_model && after?.model==="synthetic" && !!after?.api_key_masked,"apiInMemory");

    await sleep(350);
    if(!await js("!!document.querySelector('.bar-input')")){
      wc.send("jkm-pet-action","toggle-input");
    }
    check(await until("!!document.querySelector('.bar-input')"),"chatInput");
    await js("(()=>{const el=document.querySelector('.bar-input');Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(el,'昨天我们一起看了什么番？');el.dispatchEvent(new Event('input',{bubbles:true}));return true})()");
    await sleep(170);
    await js("document.querySelector('.bar-icon-btn.send').click();true");
    const response=await until("document.querySelector('.comic-bubble')?.innerText?.includes('风铃岛便利店')",120);
    check(response,"memoryReply");
    check(await js("document.querySelector('.comic-bubble')?.innerText.includes('風鈴島')"),"streamBilingual");
    check(result.apiRequests===1 && result.correctTime && result.isolatedDays &&
      result.noTools && result.syntheticModel && result.correctWork,"requestScope");
    await sleep(400);
    if(!await js("!!document.querySelector('.bar-input')")){
      wc.send("jkm-pet-action","toggle-input");
    }
    check(await until("!!document.querySelector('.bar-input')"),"followupInput");
    await js("(()=>{const el=document.querySelector('.bar-input');Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(el,'那天我怎么吐槽的？');el.dispatchEvent(new Event('input',{bubbles:true}));return true})()");
    await sleep(180);
    await js("document.querySelector('.bar-icon-btn.send').click();true");
    check(await until("document.querySelector('.comic-bubble')?.innerText?.includes('想给她一把伞')",120),"followupReply");
    local.close();
    check(result.apiRequests===2 && result.correctTime && result.isolatedDays &&
      result.noTools && result.correctWork, "followupScope");
    result.blockedMicCalls=await js("window.__captureCalls");
    check(result.blockedMicCalls===expectedMicCalls && !globalThis.__probeSources &&
      await js("window.__screenCalls===0 && !window.__earlyMic"), "noCaptureThroughout");
    check(!enrollmentWrite && (await request("/voice/enrollment"))?.registered===false,"noEnrollmentThroughout");
    check(!win.isVisible(),"hidden");
    finish(0);
  });
});
setTimeout(()=>finish(2),68000);
