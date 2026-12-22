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

const catId="jikimao_001", grokId="grokchan";
const catSkins=["StarCat_Reactions","jikimao"];
const grokSkin="GrokChan";
const presetFile=path.join(root,"docs","characters","grok-chan.en.txt");
// A current personal package uses the same stock catalog. Keep compatibility
// only for old personal fixtures that shipped neither Grok asset.
const dual=process.env.JKM_CHECK_VARIANT!=="personal" || fs.existsSync(presetFile) ||
  fs.existsSync(path.join(root,"body","jikimao-server","live2d-models",grokSkin,"GrokChan.model3.json"));
const sameSet=(actual, expected)=>Array.isArray(actual) &&
  actual.length===expected.length && expected.every(name=>actual.includes(name));
const catDefaults=studio=>{
  const cat=studio?.roles?.find(role=>role.id===catId);
  return studio?.owner===catId && studio.active===catId && studio.default_address==="ご主人様" &&
    studio.default_persona?.startsWith("你是极其猫，") && !cat?.address_as && !cat?.persona &&
    sameSet(studio.roles.map(role=>role.id),dual?[catId,grokId]:[catId]) &&
    sameSet(cat.models,catSkins) && catSkins.includes(cat.selected);
};
function wardrobeFor(wardrobe,id,selected,expected){
  return wardrobe?.role_id===id && wardrobe.current===selected &&
    sameSet(wardrobe.models.map(m=>m.name),expected) &&
    sameSet(wardrobe.models.filter(m=>m.active).map(m=>m.name),[selected]);
}
function unusedGrok(config,active){
  return config?.role_id===grokId && config.active_role_id===active &&
    config.base_url==="https://api.x.ai/v1" && config.model==="grok-4.7" &&
    config.grok_dual===true && config.grok_voice===false && config.needs_key===true &&
    !config.api_key_masked && !config.remember_key && !config.local_model && !config.use_for_background;
}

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
    if (!await until("!!" + ready)) {
      // Keep diagnostics structural. Never print input values or message text.
      const view = await js(`({
        page: document.querySelector(".glass-panel")?.dataset.page,
        step: document.querySelector(".setup-shell")?.dataset.step,
        present: !!${el(selector)},
        writing: !!document.querySelector("[data-writing=true]"),
        unsaved: !!document.querySelector("[data-unsaved=true]"),
        dialogs: document.querySelectorAll("dialog[open]").length,
        errors: document.querySelectorAll("[role=alert]").length
      })`);
      throw Error("Missing control " + selector + " " + JSON.stringify(view));
    }
    await js(ready + ".click();true");
  };
  const fill = async (selector, value) => {
    if (!await until("!!" + el(selector + ":enabled"))) throw Error("Missing field " + selector);
    await js(`(() => {
      const input = ${el(selector)};
      const select = input.tagName === "SELECT";
      const prototype = Object.getPrototypeOf(input);
      Object.getOwnPropertyDescriptor(prototype, "value").set.call(input, ${JSON.stringify(value)});
      input.dispatchEvent(new input.ownerDocument.defaultView.Event(select ? "change" : "input", {bubbles:true}));
      return true;
    })()`);
  };
  const sections = {
    model:"[data-role-connection]", language:"[data-reply-language]", companion:"[data-background-role]",
    tools:"[data-tool-role]", owner:".bg-settings form input[maxlength='32']", audio:"[data-voice-optional]",
  };
  const section = async id => {
    const tab = "[data-settings-section=" + id + "]";
    const content = ".settings-content[data-section=" + id + "] " + sections[id];
    const others = Object.entries(sections).filter(([key]) => key !== id).map(([,control]) => control).join(",");
    await click(tab);
    check(await until("!!" + el(content) + " && !!" + el(tab + "[aria-pressed=true]") +
      " && document.querySelectorAll('[data-settings-section][aria-pressed=true]').length===1" +
      " && document.querySelectorAll('.settings-content').length===1 && !" + el(others)),
      "settingsSection_" + id);
  };
  const settings = async () => {
    await click("[data-settings-tab]");
    await section("model");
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
      if (!firstRun) await section("audio");
      await fill(picker, code);
      const label = el(scope + (firstRun ? " #setup-title small" : " [data-voice-optional]"));
      const action = el(scope + (firstRun ? " [data-voice-skip]:enabled" : " [data-open-setup]:enabled"));
      check(await until(`${select}?.value === '${code}' &&
        localStorage.getItem('jikimao.uiLanguage.v1') === '${code}' &&
        ${label}?.innerText.toLowerCase().includes(${JSON.stringify(optional.toLowerCase())})`), key + "_" + code + "_optional");
      if (!firstRun) await section("model");
      check(await until(`${select}?.value === '${code}' &&
        ${action}?.innerText.trim() === ${JSON.stringify(firstRun ? skip : reopen)}`), key + "_" + code);
      check(await js(`window.__captureCalls===${expectedMicCalls} && !window.__earlyMic &&
        window.__screenCalls===0`), key + "_" + code + "_noMedia");
    }
  };
  const welcome = async (key, configured = false) => {
    check(await until(`document.querySelector('.setup-shell[open][data-step=welcome]')?.matches(':modal') &&
      !!document.querySelector('[data-setup-connect]:enabled') &&
      !!document.querySelector('[data-setup-${configured ? "keep" : "quick"}]:enabled') &&
      !document.querySelector('[data-setup-${configured ? "quick" : "keep"}],[data-setup-kind],[data-voice-start],[data-setup-key]')`), key);
  };
  const connect = async (key = "setupChoices") => {
    await click("[data-setup-connect]");
    check(await until(`document.querySelector('.setup-shell[open][data-step=choose]')?.matches(':modal') &&
      document.querySelectorAll('[data-setup-kind]:enabled').length === 3 &&
      !!document.querySelector('[data-setup-profile]:enabled') && !document.querySelector('[data-setup-role]')`), key);
  };
  const choose = async kind => {
    await click("[data-setup-kind=" + kind + "]");
    check(await until("!!document.querySelector('.setup-shell[data-step=connect] [data-setup-key]')"), kind + "Form");
  };
  const activeRole = async (id, key) => {
    check(await until(`!!document.querySelector('.setup-shell[open][data-step=welcome] [data-setup-role=${id}][aria-pressed=true]') &&
      document.querySelectorAll('[data-setup-role]').length===2 &&
      document.querySelectorAll('[data-setup-role][aria-pressed=true]').length===1 &&
      document.querySelector('.setup-portrait img[data-live-portrait][data-portrait-role="${id}"]')?.naturalWidth>200 &&
      document.querySelector('.setup-portrait img').dataset.portraitModel ===
        window.document.querySelector('.live2d-stage')?.dataset.loadedOutfit &&
      !!document.querySelector('[data-setup-role=${id===catId ? grokId : catId}]:enabled') &&
      !!window.document.querySelector('.live2d-stage canvas') && !window.document.querySelector('.orbit-pet')`), key);
  };
  // The button must be usable in the packaged renderer. Do not follow it.
  const keyGuide = async (provider, portal) => {
    const link = el(".setup-shell [data-key-page=" + provider + "]:enabled");
    check(await until(`${link}?.checkVisibility() && ${link}.innerText.includes(${JSON.stringify(portal)}) &&
      document.querySelectorAll('.setup-shell [data-key-page]').length===1 &&
      document.querySelector('.setup-shell fieldset select')?.value===${JSON.stringify(provider)}`),provider+"KeyGuide");
  };
  const reopen = async (configured = false) => {
    await click("[data-open-setup]");
    await welcome(configured ? "setupConfigured" : "setupReopened", configured);
    check(await js("!document.querySelector('[data-setup-role]')"),"settingsWizardKeepsRole");
  };
  const readyToChat = async key => {
    check(await until(`!document.querySelector('.setup-shell,.glass-panel') &&
      document.querySelector('.bar-input:enabled')?.value === ''`), key);
  };
  const defaults = async key => {
    check(await until("!!document.querySelector('.setup-shell[data-step=role] [data-setup-address]:enabled')"), key + "Role");
    check(await js(`!document.querySelector('[data-setup-address]').value &&
      document.querySelector('[data-setup-address]').placeholder.includes('ご主人様') &&
      document.querySelector('[data-setup-persona]').value === ''`), key + "Empty");
    await click("[data-setup-next]");
    await readyToChat(key + "Done");
  };
  return {click, fill, settings, section, languages, welcome, connect, choose, activeRole, keyGuide, reopen, readyToChat, defaults};
}

// Use the installed role editor, not a prepared studio.local.json. At this
// point the cat has an in-memory key and the local model fixture is closed.
async function workshopCheck({wc, js, until, request, setup}) {
  wc.send("jkm-pet-action", "open-panel");
  await setup.click(".studio-entry");
  await setup.click(".cs-create");
  await setup.fill(".cs-names input", "星野");
  await setup.click("[data-persona-example]");
  check(await js("!!document.querySelector('.cs-label textarea')?.value.trim()"), "starterPersona");
  await setup.click("[data-starter=jikimao]");
  await setup.click(".cs-window footer .cs-primary");
  check(await until("!!document.querySelector('.cs-api-link.is-next:enabled') && !document.querySelector('[data-arrival]')", 180), "newRoleApplied");
  const studio = await request("/studio");
  const role = studio?.roles?.find(r => r.name === "星野");
  check(!!role?.id && role.id === studio.active && ![grokId,catId].includes(role.id) &&
    role.selected === "jikimao" && sameSet(role.models,["jikimao"]), "separateStarter");
  await setup.click(".cs-api-link.is-next");
  check(await until("document.querySelector('[data-role-connection]')?.dataset.roleConnection===" +
    JSON.stringify(role.id)), "newRoleApiEditor");
  const config = await request("/llm-config");
  check(config?.role_id === role.id && config.active_role_id === role.id && config.needs_key &&
    !config.api_key_masked && !config.use_for_background && !config.grok_voice && !config.local_model &&
    sameSet(config.connection_roles.map(item => item.id), [catId, grokId, role.id]), "noInheritedConnection");
  check(wardrobeFor(await request("/models"), role.id, "jikimao", ["jikimao"]), "newRoleWardrobe");
  // The console ignores navigation while the new model is arriving.
  check(await until("!document.querySelector('[data-arrival],[data-writing=true]') && !!document.querySelector('[data-role-connection]')"),
    "newRoleReadyForNavigation");
  await setup.click("[data-memory-tab]");
  await setup.click("[data-add-memory]");
  const note = "一起看推理剧的时候，请等我先猜谜底。";
  await setup.fill("[data-memory-text]", note);
  await setup.click("[data-save-memory]");
  check(await until("document.querySelector('.memory-grid')?.innerText.includes(" + JSON.stringify(note) + ")"),
    "newRoleMemory");
  const cards = id => request("/memory/cards?role_id=" + encodeURIComponent(id));
  check((await cards(role.id))?.cards?.some(c => c.text === note) && !(await cards(catId)), "memoryOwnerOnly");
  await setup.click("[data-role-picker]");
  await setup.click("[data-switch-role=grokchan]");
  // Her colours come with the click. The memory page stays open and becomes hers.
  check(await until("document.querySelector('.pet-root').dataset.theme==='garnet' && !document.querySelector('.arrival') && " +
    "document.querySelector('.glass-panel').dataset.page==='memory' && !!document.querySelector('.memory-empty')",180),
    "switchToUnconfiguredGrok");
  check(unusedGrok(await request("/llm-config"), grokId) &&
    !(await cards(grokId))?.cards?.some(c => c.text === note), "noInheritedMemory");
  await setup.click("[data-home-tab]");
  await setup.click("[data-home-chat]");
  await setup.fill(".bar-input", "Hello!");
  await setup.click(".bar-icon-btn.send");
  check(await until("document.querySelector('.comic-bubble')?.innerText.includes('Good to see you') && " +
    "document.querySelector('.comic-bubble')?.innerText.includes('很高兴见到你')"), "offlineBilingualGreeting");
  const recent = await request("/recent-messages?role_id=grokchan");
  check(recent?.role_id === grokId && !recent.messages.length && result.apiRequests === 2, "trialLeavesNoHistory");
}

function mounted(name) {
  return "window.document.querySelector('.live2d-stage')?.dataset.loadedOutfit===" + JSON.stringify(name);
}

// The file picker is stubbed. The import, validation, Live2D frame, save,
// character switch and subsequent restart all use the extracted application.
// Validate the shipped welcome screen, renderer, service, actual trial replies
// and role-scoped reset in a fresh extraction, with no model key or microphone.
async function languageCheck({wc,js,until,request,setup}) {
  const locale = process.env.JKM_CHECK_LANGUAGE;
  const presets = {
    zh: ["default", "en-zh"], en: ["ja-en", "en"], ja: ["ja", "en-ja"], ko: ["ja-ko", "en-ko"],
  };
  const [cat, grok] = presets[locale];
  result.installerLanguage = locale;
  check(await js("window.petApi.uiLanguage") === locale &&
    await js("document.querySelector('.setup-shell select[data-ui-language]')?.value") === locale, "installerMenus");
  const checkPreset = async (id, preset, key) => {
    const config = await request("/conversation-language");
    check(config?.role_id===id && config.language===preset && config.default_language===preset, key);
    const voice = await request("/voice");
    check(voice?.role_id===id && voice.enabled && voice.builtin_default &&
      voice.current?.voice===(id===catId?"vv_bii_58":"qwen_brat"),key+"Voice");
  };
  const checkGreeting = async (spoken,key) => {
    const words = {ja:"会えてうれしいな", en:"Good to see you", zh:"很高兴见到你", ko:"만나서 반가워요"};
    const matches = `(()=>{const text = document.querySelector(".comic-bubble")?.innerText || "";
      return Object.entries(${JSON.stringify(words)}).filter(([,phrase])=>text.includes(phrase)).map(([code])=>code).sort().join("-");})()`;
    const expected = [...new Set([spoken,locale])].sort().join("-");
    await setup.fill(".bar-input","Hello!");
    await setup.click(".bar-icon-btn.send");
    check(await until(matches+"==="+JSON.stringify(expected),150),key);
    result[key+"Languages"] = await js(matches);
  };

  await setup.activeRole(catId,"firstCat");
  if(locale==="zh") check(await js("document.querySelector('[data-setup-role=jikimao_001]').innerText.trim()==='极其猫'"),"localizedName");
  await checkPreset(catId,cat,"firstCatLanguages");
  await setup.click("[data-setup-role=grokchan]");
  await setup.activeRole(grokId,"secondGrok");
  await checkPreset(grokId,grok,"grokLanguages");
  await setup.click("[data-setup-role=jikimao_001]");
  await setup.activeRole(catId,"returnCat");
  await checkPreset(catId,cat,"catLanguages");
  await setup.click("[data-setup-quick]");
  await setup.readyToChat("offlineMode");
  await checkGreeting("ja","catGreeting");
  wc.send("jkm-pet-action","open-panel");
  await setup.settings();
  await setup.section("language");
  const selected = (main,sub) => `document.querySelector('[data-reply-language]:enabled')?.value===${JSON.stringify(main)} &&
    document.querySelector('[data-reply-translation]:enabled')?.value===${JSON.stringify(sub)}`;
  const [primary,translation=""] = cat==="default" ? ["zh","ja"] : cat.split("-");
  check(await until(selected(primary,translation)),"localizedSettings");
  if(translation) await setup.fill("[data-reply-translation]","");
  else await setup.fill("[data-reply-translation]","en");
  check(await until(selected(primary,translation?"":"en")),"manualTranslation");
  await setup.click("[data-reply-default]");
  check(await until(selected(primary,translation)),"restoreRolePreset");
  await checkPreset(catId,cat,"restoredLanguages");
  await setup.click("[data-role-picker]");
  await setup.click("[data-switch-role=grokchan]");
  check(await until("document.querySelector('.pet-root').dataset.theme==='garnet' && !document.querySelector('.arrival')",180),
    "changeCharacter");
  await checkPreset(grokId,grok,"isolatedLanguages");
  await setup.click("[data-home-tab]");
  await setup.click("[data-home-chat]");
  await checkGreeting("en","grokGreeting");
}

async function onboardingCheck({wc, js, until, request, setup, base}) {
  const file = path.join(root, ".runtime", "fixture", "星羽.model3.json");
  const dialog = require("electron").dialog;
  let selections = 0;
  dialog.showOpenDialog = async (_parent, opts) => {
    check(opts.properties.includes("openFile") && fs.statSync(file).isFile(), "nativeFilePicker");
    return ++selections === 1 ? {canceled:true, filePaths:[]} : {canceled:false, filePaths:[file]};
  };
  await setup.click("[data-setup-create]");
  check(await until("!!document.querySelector('.setup-shell[data-step=create] [data-setup-folder]:enabled') && " +
    "!!document.querySelector('[data-setup-create-save]:disabled')"), "importChoice");
  await setup.click("[data-setup-file]");
  check(await until("!!document.querySelector('[data-setup-file]:enabled') && !document.querySelector('[data-setup-preview]')") &&
    selections===1 && catDefaults(await request("/studio")), "cancelPicker");
  await setup.click("[data-setup-file]");
  check(await until("!!document.querySelector('[data-setup-preview=ready]') && " +
    "document.querySelector('[data-setup-name]')?.value === '星羽'", 250), "actualImportedPreview");
  const persona = await js("document.querySelector('[data-setup-persona]').placeholder");
  await setup.fill("[data-setup-name]","夏夜");
  await setup.click("[data-setup-create-save]");
  check(await until("!!document.querySelector('.setup-shell[data-step=welcome] [data-setup-created]')",200), "firstCreated");
  const db = await request("/studio");
  const role = db.roles.find(item => item.name === "夏夜");
  check(!!role?.id && db.active===role.id && !!persona && role.persona===persona &&
    db.models.some(item=>item.imported && item.name===role.selected) &&
    sameSet(role.models,[role.selected]) && await until(mounted(role.selected)) &&
    wardrobeFor(await request("/models"),role.id,role.selected,role.models), "newcomerWearsImport");
  const connection=await request("/llm-config");
  check(connection.role_id===role.id && !connection.api_key_masked && !connection.use_for_background &&
    sameSet(connection.connection_roles.map(r=>r.id), [catId,grokId,role.id]),"newcomerConnection");
  await setup.click("[data-setup-quick]");
  await setup.readyToChat("newcomerQuickStart");
  wc.send("jkm-pet-action","open-panel");
  await setup.click("[data-role-picker]");
  await setup.click("[data-switch-role=jikimao_001]");
  check(await until(mounted(catSkins[0]) + " && !document.querySelector('[data-arrival]')",180), "backToRegular");
  wc.send("jkm-pet-action","close-panel");
  check(await until("!document.querySelector('.glass-panel')"), "backToDesktop");
  const change = async (expected, previous) => {
    wc.send("jkm-pet-action","open-studio");
    await setup.click(".cs-tabs nav button:nth-child(2)");
    await setup.click('.cs-card[data-outfit="' + expected + '"]');
    check(await until("!!document.querySelector('.cs-wearing[data-pending=true]')") &&
      (await request("/models")).current===previous, "outfitPreview_" + expected);
    await setup.click(".cs-editor footer .cs-primary");
    check(await until(mounted(expected) + " && !document.querySelector('.cs-editor')", 160) &&
      (await request("/studio")).roles.find(r=>r.id===catId).selected===expected &&
      wardrobeFor(await request("/models"),catId,expected,catSkins), "outfitApplied_" + expected);
  };
  await change(catSkins[1],catSkins[0]);
  await change(catSkins[0],catSkins[1]);
  wc.send("jkm-pet-action","outfit:"+catSkins[1]);
  check(await until(mounted(catSkins[1])) && (await request("/models")).current===catSkins[1],"menuSwitch");
  wc.send("jkm-pet-action","outfit:"+catSkins[0]);
  check(await until(mounted(catSkins[0])) && (await request("/models")).current===catSkins[0],"menuRestore");
  await change(catSkins[1],catSkins[0]);
  const voice=await request("/voice");
  check(voice?.enabled && voice.role_id===catId,"restoredCatVoice");
  wc.send("jkm-pet-action","open-panel");
  await setup.click("[data-voice-tab]");
  check(await until("document.querySelectorAll('[data-bundled]:enabled').length===12 && " +
    "!!document.querySelector('[data-bundled=vv_bii_58][aria-pressed=true]')"), "installedVoiceButtons");
  await setup.click("[data-captions-only]");
  check(await until("!!document.querySelector('[data-automatic-voice]:enabled')") &&
    (await request("/voice"))?.muted===true, "muteCat");
  await setup.click("[data-automatic-voice]");
  check(await until("!!document.querySelector('[data-captions-only]:enabled') && !document.querySelector('[data-automatic-voice]')") &&
    (await request("/voice"))?.builtin_default===true, "restoreAutomaticVoice");
  await setup.click("[data-captions-only]");
  check(await until("!!document.querySelector('[data-automatic-voice]:enabled')") &&
    (await request("/voice"))?.muted===true, "muteBeforeRestart");
}

// Rendering a WAV exercises the actual child process, DLL search path, text
// conversion and model. Check samples in memory and never play them aloud.
async function previewCheck(js, base, roleId, choice) {
  const endpoint = base + "/voice/preview?role_id=" + encodeURIComponent(roleId);
  const options = {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(choice)};
  const rendered = await js("fetch("+JSON.stringify(endpoint)+","+JSON.stringify(options)+").then(async r=>{"+
    "if(!r.ok || !r.headers.get('Content-Type')?.includes('audio/wav'))return false;"+
    "const audio=await r.arrayBuffer();return audio.byteLength>10000 && new DataView(audio).getUint32(0)===0x52494646 && "+
    "new Int16Array(audio,44).some(x=>Math.abs(x)>1000)})");
  check(rendered, "preview_" + choice.voice);
}

process.on("unhandledRejection", fail);
process.on("uncaughtException", fail);
app.commandLine.appendSwitch("use-angle","swiftshader");
app.commandLine.appendSwitch("use-fake-device-for-media-stream");
let petWindow;
app.on("browser-window-created",(_,win)=>{
  // The setup guide and the control panel open in a second window. The same
  // page runs it, so only keep it out of sight and out of the way.
  if(petWindow){ win.show=()=>{}; win.focus=()=>{}; win.webContents.setAudioMuted(true); return; }
  petWindow=win;
  const wc=win.webContents;
  let enrollmentWrite=false;
  let connectionWrites=0;
  wc.setAudioMuted(true);
  wc.session.setPermissionCheckHandler(()=>false);
  wc.session.setPermissionRequestHandler((_,p,cb)=>cb(false));
  wc.session.webRequest.onBeforeRequest((details,cb)=>{
    const url=new URL(details.url);
    // Status reads are expected. Even starting an enrollment session is a
    // regression when the user skipped enrollment and never pressed Record.
    const write=details.method==="POST" && url.pathname.startsWith("/api/jkm/voice/enrollment/");
    if(write) enrollmentWrite=true;
    if(details.method==="POST" && url.pathname==="/api/jkm/llm-config") connectionWrites++;
    cb({cancel:write || (/^(?:https?|wss?):$/.test(url.protocol)&&url.hostname!=="127.0.0.1")});
  });
  wc.on("did-finish-load",async()=>{
    // Catch even a single commit of the old Q-version placeholder. Reading the
    // final image after loading would miss the flash when changing roles.
    await wc.executeJavaScript(`{
      const open=window.open.bind(window);
      window.__portraitAudit={seen:[],wrong:false};
      const observe = view => {
        const doc=view.document;
        const read=()=>{
          const image=doc.querySelector(".setup-shell[data-step=welcome] .setup-portrait img");
          if(!image)return;
          const expected=doc.querySelector("[data-setup-role][aria-pressed=true]")?.dataset.setupRole;
          const {portraitRole,portraitModel}=image.dataset;
          const audit=window.__portraitAudit;
          if(!image.hasAttribute("data-live-portrait") || !portraitModel ||
             expected && expected!==portraitRole) audit.wrong=true;
          if(portraitModel && audit.seen.at(-1)!==portraitModel) audit.seen.push(portraitModel);
        };
        new MutationObserver(read).observe(doc,{subtree:true,childList:true,attributes:true,
          attributeFilter:["src","data-step","aria-pressed","data-portrait-model"]});
        read();
      };
      observe(window);
      window.open=(...args)=>{
        const view=window.consoleView=open(...args);
        if(view) observe(view);
        return view;
      };
    };true`);
    // Look things up in whichever window is in use. The state is always the pet's.
    const js=code=>wc.executeJavaScript("(()=>{const view=window.consoleView&&!consoleView.closed&&"+
      "consoleView.document.querySelector('.glass-panel,.setup-shell')?consoleView:window;const {document}=view;return eval("+JSON.stringify(code)+")})()");
    const until=async(query,n=90)=>{
      for(let i=0;i<n;i++){
        if(await js(query))return true;
        await sleep(120);
      }
      return false;
    };
    result.port=await js("window.petApi?.localPort");
    check(result.port>=18000 && result.port<48000,"dedicatedPort");
    const testModel="!!window.document.querySelector('.live2d-stage canvas')&&!window.document.querySelector('.orbit-pet')";
    const rendered=await until("!window.document.querySelector('.boot-splash') && "+testModel,280);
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
    const studio=await request("/studio");
    const phase=process.env.JKM_CHECK_FLOW;
    if(phase==="restore"){
      check(studio.active===catId && studio.roles.some(r=>r.name==="夏夜" && r.selected.startsWith("skin_")) &&
        studio.roles.find(r=>r.id===catId)?.selected===catSkins[1] &&
        wardrobeFor(models,catId,catSkins[1],catSkins) && await until(mounted(catSkins[1])), "outfitAfterRestart");
      const saved=await request("/voice");
      check(saved?.muted && !saved.enabled && !saved.builtin_default,"muteAfterRestart");
      check(await js("!document.querySelector('.setup-shell') && !window.__captureCalls && !window.__screenCalls") &&
        !win.isVisible(),"privateRestart");
      finish(0);
      return;
    }
    result.skins=studio?.models?.map(m=>m.name);
    check(sameSet(result.skins,dual?[...catSkins,grokSkin]:catSkins),"installedCatalog");
    check(catDefaults(studio),"publicPersona");
    const selected=studio.roles.find(role=>role.id===catId).selected;
    check(wardrobeFor(models,catId,selected,catSkins),"wardrobe");
    const config=await request("/llm-config");
    check(config?.role_id===catId && config.active_role_id===catId &&
      !config.api_key_masked && config.base_url.includes("googleapis.com"),"noCredentials");
    check(config.use_for_background===false,"backgroundOptIn");
    if(dual){
      const grok=studio.roles.find(role=>role.id===grokId);
      const persona=fs.readFileSync(presetFile,"utf8").replace(/\r\n/g,"\n").trim();
      check(!!persona && grok.persona===persona && grok.selected===grokSkin &&
        sameSet(grok.models,[grokSkin]),"grokPublicPersona");
      check(sameSet(config.connection_roles?.map(r=>r.id),[catId,grokId]) &&
        unusedGrok(await request("/llm-config?role_id="+grokId),catId),"independentPresets");
    }
    const voice=await request("/voice");
    check(voice?.enabled && voice.builtin_default && voice.current.provider==="bundled" &&
      voice.current.language==="ja" && voice.current.speed===1.05 && voice.current.voice==="vv_bii_58" &&
      voice.bundled.length===12 && voice.bundled.every(v=>v.installed),"offlineSpeechFirst");
    if(process.env.JKM_CHECK_VARIANT==="public") {
      check(selected===catSkins[0] && await until(mounted(selected)), "regularFirst");
    }
    const autoMic=process.env.JKM_CHECK_MIC==="1";
    const failure=process.env.JKM_CHECK_FAULT==="1";
    check(await js("window.petApi.micAtStart")===autoMic,"installMicPreference");
    check((await request("/voice/enrollment"))?.registered===false,"noVoiceprint");
    const days=await request("/watch/calendar?start=2001-03-01&end=2001-03-31");
    check(days?.available&&days?.days?.length===0,"cleanCalendar");
    const fake="qa-temporary-"+require("node:crypto").randomBytes(16).toString("hex");
    fs.writeFileSync(path.join(root,".runtime","probe-marker.txt"),fake);
    const setup=setupControls(js, until);
    await setup.welcome("firstRunWelcome");
    check(globalThis.__probeMouseMode()==="fullscreen","fullscreenMouseDefault");
    if(phase==="locale"){
      await languageCheck({wc,js,until,request,setup});
      check(!connectionWrites && !enrollmentWrite && !win.isVisible() && !globalThis.__probeSources &&
        await js("!window.__captureCalls && !window.__screenCalls"),"privateLanguageCheck");
      finish(0);
      return;
    }
    if(phase==="create"){
      await onboardingCheck({wc,js,until,request,setup,base});
      check(!connectionWrites && !enrollmentWrite && !win.isVisible() && !globalThis.__probeSources &&
        await js("!window.__captureCalls && !window.__screenCalls"),"newcomerPrivate");
      finish(0);
      return;
    }
    if(dual){
      await setup.activeRole(catId,"firstCat");
      await setup.click("[data-setup-create]");
      await setup.click("[data-setup-back]");
      await setup.activeRole(catId,"backFromCreate");
      if(!failure) await previewCheck(js,base,catId,voice.current);
      await setup.click("[data-setup-role=grokchan]");
      await setup.activeRole(grokId,"firstSwitchToGrok");
      await setup.welcome("grokWelcome");
      check((await request("/studio"))?.active===grokId &&
        wardrobeFor(await request("/models"),grokId,grokSkin,[grokSkin]),"grokWardrobe");
      check(unusedGrok(await request("/llm-config"),grokId),"grokActiveConnection");
      check((await request("/conversation-language"))?.language==="en-zh","grokLanguage");
      const grokVoice=await request("/voice");
      check(grokVoice?.role_id===grokId && grokVoice.enabled && grokVoice.builtin_default &&
        grokVoice.current.provider==="bundled" && grokVoice.current.language==="en" &&
        grokVoice.current.voice==="qwen_brat" && grokVoice.current.speed===1,"grokOfflineSpeech");
      if(!failure){
        // The stock 1x preview can be pre-rendered. A different rate must
        // exercise the actual CPU voice model and its pipe inside the kit.
        await previewCheck(js,base,grokId,grokVoice.current);
        await previewCheck(js,base,grokId,{...grokVoice.current,speed:1.05});
        result.grokLiveSpeech = true;
      }
      await setup.connect("grokChoices");
      await setup.choose("api");
      await setup.keyGuide("grok","xAI Console");
      check(await js(`document.querySelector('.setup-endpoint')?.innerText.includes("https://api.x.ai/v1") &&
        document.querySelector('[data-setup-model]')?.value==="grok-4.7" &&
        document.querySelector('[data-setup-key]')?.type==="password" &&
        !document.querySelector('[data-setup-key]').value && !document.querySelector('[data-remember-key]:checked')`),
        "grokFirstDraft");
      await setup.fill("[data-setup-key]", fake);
      await setup.click("[data-setup-back]");
      check(await until("!!document.querySelector('.setup-shell[data-step=choose] [data-setup-back]')"),"grokBackToChoices");
      await setup.click("[data-setup-back]");
      await setup.activeRole(grokId,"grokBackToWelcome");
      await setup.click("[data-setup-role=jikimao_001]");
      await setup.activeRole(catId,"firstSwitchBackToCat");
      await setup.welcome("catWelcomeAgain");
      const audit=await js("window.__portraitAudit");
      check(!audit.wrong && JSON.stringify(audit.seen)===JSON.stringify([selected,grokSkin,selected]),
        "noWrongWelcomePortrait");
      const returned=await request("/llm-config");
      check(catDefaults(await request("/studio")) && wardrobeFor(await request("/models"),catId,selected,catSkins),
        "catWardrobeRestored");
      check(returned?.role_id===catId && returned.active_role_id===catId &&
        returned.base_url===config.base_url && returned.model===config.model && !returned.api_key_masked &&
        !returned.use_for_background && !connectionWrites,"catConnectionRestored");
    }
    check(await until(`document.querySelector('.setup-portrait img')?.naturalWidth > 0 &&
      document.querySelector('[data-setup-voice]:enabled small')?.innerText.trim()==='可选' &&
      !document.querySelector('[data-voice-skip],.bar-input,.glass-panel')`), "welcomeArtAndVoice");
    check(!enrollmentWrite && !connectionWrites && await js("!window.__earlyMic && !window.__captureCalls && !window.__screenCalls"),"welcomePrivate");
    await setup.click("[data-setup-voice]");
    check(await until(`document.querySelector('.setup-shell[open][data-step=voice]')?.matches(':modal') &&
      !!document.querySelector('.setup-shell [data-voice-skip]:enabled') && !document.querySelector('[data-setup-kind]')`),"firstRunVoice");
    await setup.languages(true,0);
    // The normal auto-start timer must not run while any first-run step is open.
    if(autoMic) await sleep(800);
    check(!enrollmentWrite && await js("window.__captureCalls===0"),"firstRunVoiceNoRecording");
    await setup.click(".setup-shell [data-voice-skip]");
    await setup.welcome("voiceReturnsToWelcome");
    await setup.connect("firstRunChoices");
    await setup.choose("api");
    await setup.keyGuide("gemini","Google AI Studio");
    check(await js(`document.querySelector('[data-setup-key]').type === 'password' &&
      !document.querySelector('[data-setup-key]').value`), "apiKeyEmpty");
    await setup.fill("[data-setup-key]", fake);
    await setup.fill(".setup-shell fieldset select","deepseek");
    await setup.keyGuide("deepseek","DeepSeek Platform");
    check(await until("document.querySelector('[data-setup-model]')?.value==='deepseek-flash' && " +
      "document.querySelector('[data-setup-key]')?.value==='' && !!document.querySelector('[data-key-page=deepseek]')"),
      "deepseekCleanDraft");
    await setup.fill("[data-setup-key]", fake);
    await setup.click("[data-setup-back]");
    await setup.choose("cliproxy");
    const blocked=`document.querySelector('.setup-warning')?.innerText.includes('免责声明') &&
      !document.querySelector('.setup-shell [data-key-page]') &&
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
    check(!connectionWrites && skipped?.base_url===config.base_url && !skipped.api_key_masked && !skipped.use_for_background,"skipNoWrite");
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
    check(await until(`!!document.querySelector('.glass-panel[data-page=home] [data-companion-home] [data-home-chat]:enabled') &&
      !!document.querySelector('[data-home-tab].active') && !!document.querySelector('[data-home-mic]:enabled') &&
      !document.querySelector('.settings-content')`),"companionHome");
    await setup.settings();
    check(await until("!!document.querySelector('.local-welcome')"),"onboarding");
    await setup.reopen();
    await setup.click("[data-setup-quick]");
    await setup.readyToChat("quickStartInput");
    await setup.click("[data-sample-hello]");
    check(await until("document.querySelector('.bar-input')?.value==='你好！'"),"helloOnlyFillsDraft");
    await setup.fill(".bar-input","");
    await setup.click("[data-sample-time]");
    check(await until("document.querySelector('.bar-input')?.value==='现在几点了？' && !!document.querySelector('[data-input-connect]:enabled')"),"sampleOnlyFillsDraft");
    await setup.fill(".bar-input","");
    check(!connectionWrites && !enrollmentWrite && await js(`window.__captureCalls===${expectedMicCalls} &&
      !window.__earlyMic && !window.__screenCalls && localStorage.getItem('jikimao.welcome.v1')==='done'`), "quickStartPrivate");
    wc.send("jkm-pet-action","open-panel");
    await setup.settings();
    await setup.section("companion");
    check(await js(`document.querySelector('[data-background-role]').dataset.backgroundRole===${JSON.stringify(config.role_id)} &&
      !document.querySelector('[name=watch_reply]')`),"backgroundStillOptIn");
    await setup.section("tools");
    check(await js(`document.querySelector('[data-tool-role]').dataset.toolRole===${JSON.stringify(config.role_id)} &&
      !!document.querySelector('[data-tool-role] input[aria-describedby=tool-detail-keyboard]')`),"toolsForCurrentRole");
    await setup.section("owner");
    await setup.section("audio");
    const hasFault=await js("!!document.querySelector('[data-mic-status]')?.innerText.includes('Microsoft Visual C++ x64')");
    check(hasFault===failure,"voiceRecognitionState");
    check(await until("!!document.querySelector('[data-voiceprint][data-registered=false]') && " +
      "!!document.querySelector('[data-only-owner]:disabled:not(:checked)')"),"unregisteredMicFilter");
    await setup.languages(false,expectedMicCalls);
    // Reply language, voice and menu preferences are independent. No provider
    // key or online request is needed for changing any language preference.
    await setup.section("language");
    const replyPicker=".glass-panel [data-reply-language]";
    const translationPicker=".glass-panel [data-reply-translation]";
    const checkReply=async (primary,translation,language)=>{
      check(await until(`document.querySelector('${replyPicker}:enabled')?.value==='${primary}' &&
        document.querySelector('${translationPicker}:enabled')?.value==='${translation}' &&
        document.querySelector('.glass-panel [data-ui-language]')?.value==='zh'`),"reply_"+language);
      check((await request("/conversation-language"))?.language===language,"replyRead_"+language);
    };
    await checkReply("zh","ja","default");
    check(await js("!!document.querySelector('.glass-panel [data-swap-languages]:enabled')"),"bilingualDefault");
    await setup.click(".glass-panel [data-swap-languages]");
    await checkReply("ja","zh","ja-zh");
    await setup.fill(translationPicker,"");
    await checkReply("ja","","ja");
    for(const language of ["ko","zh","en"]) {
      await setup.fill(replyPicker,language);
      await checkReply(language,"",language);
      const spoken=await request("/voice");
      check(spoken?.builtin_default && (language==="ko" ? !spoken.enabled :
        spoken.enabled && spoken.current?.language===language),"localVoice_"+language);
      if(!failure && language!=="ko") await previewCheck(js,base,catId,spoken.current);
    }
    await setup.fill(translationPicker,"ko");
    await checkReply("en","ko","en-ko");
    await setup.click(".glass-panel [data-swap-languages]");
    await checkReply("ko","en","ko-en");
    await setup.fill(replyPicker,"ja");
    await checkReply("ja","en","ja-en");
    await setup.fill(translationPicker,"zh");
    await checkReply("ja","zh","ja-zh");
    await setup.click(".glass-panel [data-swap-languages]");
    await checkReply("zh","ja","zh-ja");
    await setup.click(".glass-panel [data-reply-default]");
    await checkReply("zh","ja","default");
    check((await request("/voice"))?.current?.voice===voice.current.voice,"catVoiceRestored");
    // The ordinary settings page must enforce fresh proxy consent as well.
    await setup.section("model");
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
    // Reopening the wizard must protect an unsaved model draft.
    await setup.fill("[data-chat-model]","temporary-unsaved-model");
    await setup.click("[data-open-setup]");
    check(await until("!!document.querySelector('dialog[role=alertdialog]:modal [data-discard]') && !document.querySelector('.setup-shell')"),"providerDraftProtected");
    await setup.click("[data-discard]");
    await setup.welcome("setupAfterDiscard");
    await setup.connect();
    await setup.click("[data-setup-profile]");
    await setup.defaults("offline");
    const unchanged=await request("/studio");
    check(catDefaults(unchanged) && unchanged.default_address===studio.default_address &&
      unchanged.default_persona===studio.default_persona, "blankPreservesDefaults");
    check(!connectionWrites, "offlineNoConnectionWrite");
    wc.send("jkm-pet-action","open-panel");
    await setup.click("[data-watch-tab]");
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
          res.write(chunk({role:"assistant",content:followup ? "【日】ボクはjikimao、傘を貸したいって言ってたのを覚えてるよ。\n" : "【日】昨日は風鈴島のコンビニを見たよ。\n"}));
          setTimeout(()=>res.end(chunk({content:followup ? "【中】我是 jikimao，记得你说过想给她一把伞。" : "【中】昨天我们看了《风铃岛便利店》。"})+
                      chunk({},"stop")+"data: [DONE]\n\n"),45);
        } catch(e) { res.writeHead(500);res.end(); }
      });
    });
    await new Promise((resolve,reject)=>{local.once("error",reject);local.listen(0,"127.0.0.1",resolve)});
    const body={role_id:config.role_id,base_url:"http://127.0.0.1:"+local.address().port+"/v1",api_key:fake,model:"synthetic",use_for_background:false,temperature:.6};
    const discover=await js("fetch("+JSON.stringify(base+"/local-models")+",{method:'POST',headers:{'Content-Type':'application/json'},body:"+JSON.stringify(JSON.stringify({role_id:body.role_id,base_url:body.base_url}))+"}).then(r=>r.json())");
    check(discover?.models?.[0]==="synthetic","localDiscovery");
    wc.send("jkm-pet-action","open-panel");
    await setup.settings();
    check(await until("!!document.querySelector('.local-welcome')"),"settingsBeforeLocalModel");
    await setup.reopen();
    await setup.connect();
    await setup.choose("local");
    check(await js("!document.querySelector('.setup-shell [data-key-page]')"),"noLocalKeyPortal");
    await setup.fill("[data-setup-endpoint]",body.base_url);
    await setup.click("[data-setup-scan]");
    check(await until("document.querySelector('[data-setup-model]')?.value==='synthetic'"),"localWizardDiscovery");
    await setup.fill("[data-setup-key]",fake);
    await setup.click("[data-setup-next]");
    await setup.defaults("connected");
    const connected=await request("/llm-config");
    check(connectionWrites===1 && connected?.local_model && connected.base_url===body.base_url && connected.model==="synthetic" &&
      !!connected.api_key_masked && !connected.use_for_background, "localWizardApplied");
    wc.send("jkm-pet-action","open-panel");
    await setup.settings();
    await setup.reopen(true);
    check(await js("document.querySelector('.setup-greeting').innerText.includes('synthetic')"),"configuredGreeting");
    await setup.click("[data-setup-keep]");
    await setup.readyToChat("keepCurrentInput");
    check(connectionWrites===1 && !result.apiRequests && (await request("/llm-config"))?.connection_revision===connected.connection_revision, "keepNoWriteOrMessage");
    check(await js(`![localStorage,sessionStorage].some(s => JSON.stringify(s).includes(${JSON.stringify(fake)}))`),
          "noStoredWizardKey");
    body.local_model=true;
    const applied=await js("fetch("+JSON.stringify(base+"/llm-config")+",{method:'POST',headers:{'Content-Type':'application/json'},body:"+JSON.stringify(JSON.stringify(body))+"}).then(r=>r.status)");
    result.applyStatus=applied;
    check(applied===200,"apiApplied");
    const after=await request("/llm-config");
    check(after?.local_model && after?.model==="synthetic" && !!after?.api_key_masked,"apiInMemory");
    if(dual)check(unusedGrok(await request("/llm-config?role_id="+grokId),catId),"catKeyNotInherited");

    await sleep(350);
    if(!await js("!!document.querySelector('.bar-input')")){
      wc.send("jkm-pet-action","toggle-input");
    }
    check(await until("!!document.querySelector('.bar-input')"),"chatInput");
    await setup.fill(".bar-input","昨天我们一起看了什么番？");
    await setup.click(".bar-icon-btn.send");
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
    await setup.fill(".bar-input","那天我怎么吐槽的？");
    await setup.click(".bar-icon-btn.send");
    check(await until("document.querySelector('.comic-bubble')?.innerText?.includes('想给她一把伞')",120),"followupReply");
    const followupText=await js("document.querySelector('.comic-bubble')?.innerText || ''");
    check(followupText.includes("我是极其猫，") && followupText.includes("ボクはjikimao") &&
      !followupText.includes("我是 jikimao"),"chineseSelfIntroduction");
    local.close();
    check(result.apiRequests===2 && result.correctTime && result.isolatedDays &&
      result.noTools && result.correctWork, "followupScope");
    if (dual && !failure) await workshopCheck({wc,js,until,request,setup});
    result.blockedMicCalls=await js("window.__captureCalls");
    check(result.blockedMicCalls===expectedMicCalls && !globalThis.__probeSources &&
      await js("window.__screenCalls===0 && !window.__earlyMic"), "noCaptureThroughout");
    check(!enrollmentWrite && (await request("/voice/enrollment"))?.registered===false,"noEnrollmentThroughout");
    check(!win.isVisible(),"hidden");
    finish(0);
  });
});
setTimeout(()=>finish(2),215000);
