"""Render the studio in an isolated, hidden Electron process. Use Gemini Chan’s two local outfits."""
import json

import check_starcat as rig
from check_starcat import smoke, skins

FIXTURE = rig.FIXTURE + r"""
window.byText=(sel,text)=>Array.from(document.querySelectorAll(sel)).find(b=>b.textContent===text);
window.activeRole="gemini";
petApi.previewMode=true;
petApi.selectLive2D=async folder=>folder?null:'fixture.model3.json';
const petFetch=window.fetch;
window.fetch=async(url,opts)=>{
  if(typeof url==="string" && url.includes("/api/jkm/studio")){
    const other=catalog[2]??{...catalog[1],name:"other",label:"双马尾",imported:true,outfit:undefined};
    const spare={...catalog[1],name:"spare",label:"围巾",imported:true,outfit:undefined};
    if(url.endsWith("/switch")){
      const {role_id,active_role_id}=JSON.parse(opts.body);
      if(active_role_id!==activeRole)return Response.json({},{status:409});
      window.activeRole=role_id;
      return Response.json({active:role_id});
    }
    const db={owner:"gemini",active:activeRole,default_address:"ご主人様",default_persona:"极其猫（Gemini Chan）和你一起看视频。",
      models:[...catalog.slice(0,2),other,spare],roles:[
        {id:"gemini",name:"极其猫",persona:"",address_as:"",models:catalog.slice(0,2).map(x=>x.name),selected:catalog[0].name},
        {id:"other",name:"另一位伙伴",persona:"喜欢夜空",models:[other.name],selected:other.name}
    ]};
    if(url.endsWith("/import"))return Response.json({item:{...catalog[1],name:"fixture",label:"试衣服",imported:true,
      emotionMap:{joy:4},touch:{head:"TapHead",body:"TapBody"},outfit:undefined}});
    if(url.endsWith("/save")){
      window.saved=JSON.parse(opts.body);
      return Response.json({...saved.profile,id:saved.profile.id || "role_1"});
    }
    if(url.endsWith("/bindings")){
      const req=JSON.parse(opts.body);
      window.bindings=req;
      return Response.json({...catalog[1],name:"fixture",imported:true,emotionMap:req.emotions,label:req.label,touch:req.touch});
    }
    return Response.json(db);
  }
  if(typeof url==="string" && url.includes("/api/jkm/llm-config"))
    return Response.json({role_id:activeRole,role_name:activeRole,active_role_id:activeRole,connection_revision:"1",base_url:"",model:"",
      needs_key:true,connection_roles:[{id:"gemini",name:"极其猫",needs_setup:true},{id:"other",name:"另一位伙伴",needs_setup:true}]});
  return petFetch(url,opts);
};
window.input=(sel,val)=>{
  const el=document.querySelector(sel);
  Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el),"value").set.call(el,val);
  el.dispatchEvent(new Event("input",{bubbles:true}));
};
"""

PROGRAM = rig.PROGRAM.split("  await delay(550);")[0] + r"""
  const shot=async name=>{
    await delay(1400);
    await wc.capturePage();
    await delay(620);
    const snap=await wc.capturePage();
    fs.writeFileSync(path.join(root,name+".png"),snap.toPNG());
    result.frames[name]=await js("Array.from(document.querySelectorAll('.cs-scroll,.cs-window')).map(el=>[el.clientWidth,el.scrollWidth,el.clientHeight,el.scrollHeight])");
  };
  win.setContentSize(1120,760);
  const meet=async(id,model)=>{
    await js("window.rig=null;window.pixi=null;ws.emit({type:'set-model-and-conf',conf_uid:'"+id+"',conf_name:'"+id+"',model_info:catalog["+model+"]});true");
    await wait("modelRefs() && !!window.pixi");
  };
  const switchTo=async(id,model)=>{
    const count=await js("stats.connections");
    await js("document.querySelector('[data-role-picker]').click();true");
    await wait("!!document.querySelector('[data-switch-role="+id+"]')");
    await js("document.querySelector('[data-switch-role="+id+"]').click();true");
    await wait("stats.connections>"+count+" && activeRole==='"+id+"'");
    await meet(id,model);
    await wait("!document.querySelector('.arrival') && document.querySelector('.cs-window')?.dataset.studioRole==='"+id+"'");
  };
  await meet("gemini",0);
  await js("rig.autoUpdate=true;pixi.start();action('open-panel');true");
  await wait("!!document.querySelector('.studio-entry')");
  await js("document.querySelector('.studio-entry').click();true");
  await wait("document.querySelectorAll('.cs-card img').length===2");
  await shot("closet");
  await js("window.previousPreview=document.querySelector('.cs-pixi iframe');true");
  if(await js("!!document.querySelector('.cs-window select, .cs-picker')"))result.errors.push("second character picker");
  await switchTo("other",1);
  await wait("!previousPreview.isConnected && document.querySelectorAll('.cs-card img').length===1 && document.querySelector('.cs-row small').textContent==='1' && !document.querySelector('.cs-caption button')");
  await shot("other-role");
  if(await js("!!byText('footer button','仅保存') || !!window.saved"))result.errors.push("saving for later offered to the character on the desktop");
  await js("byText('nav button','表情动作').click();true");
  await wait("!!document.querySelector('.cs-bind-grid') && document.querySelector('.cs-chips').childElementCount===(catalog[2]??catalog[1]).expressions.length");
  await switchTo("gemini",0);
  await js("byText('nav button','表情动作').click();true");
  await wait("!!byText('.cs-chips button','挥手') && !document.querySelector('.cs-bind-grid')");
  await js("byText('nav button','角色设定').click();true");
  await wait("document.querySelector('.cs-label textarea')?.value.includes('Gemini Chan') && document.querySelector('.cs-label input')?.placeholder.includes('ご主人様')");
  await js("input('.cs-label input','队长');input('.cs-label textarea','对风铃的声音很敏锐。');true");
  await wait("document.querySelector('.cs-label textarea').value.includes('风铃') && document.querySelector('.cs-label input').value==='队长'");
  await shot("persona");
  await js("document.querySelector('[data-watch-tab]').click();true");
  await wait("!!document.querySelector('.cs-confirm')");
  await js("byText('.cs-confirm button','继续编辑').click();true");
  await wait("!document.querySelector('.cs-confirm') && document.querySelector('.cs-label input').value==='队长'");
  await js("byText('.cs-profile-head button','恢复默认').click();true");
  await wait("document.querySelector('.cs-label textarea').value.includes('Gemini Chan') && !document.querySelector('.cs-label input').value && !window.saved");
  await js("byText('nav button','表情动作').click();true");
  await wait("!!byText('.cs-chips button','挥手')");
  await js("byText('.cs-chips button','挥手').click();true");
  await shot("reactions");
  await js("document.querySelector('.cs-create').click();true");
  await wait("!!document.querySelector('.cs-label input') && !!document.querySelector('.cs-no-outfit') && !document.querySelector('.cs-pixi iframe')");
  if(!await js("document.querySelector('.cs-window').dataset.kind==='draft' && document.querySelector('.role-card').dataset.kind==='draft'"))result.errors.push("console does not follow the draft");
  await js("input('.cs-label input','小夜');input('.cs-label textarea','喜欢在夜晚看星星的天文社学姐。话不多，但总能发现镜头里藏着的小细节。一起看视频时从不剧透。');true");
  await shot("new-role");
  await wait("!document.querySelector('.cs-preview-state')");
  await js("byText('nav button','立绘衣橱').click();true");
  await wait("!!document.querySelector('.cs-import button') && !document.querySelector('.cs-card') && document.querySelector('.cs-row small').textContent==='0'");
  await wait("document.querySelectorAll('.cs-unassigned button').length===1 && document.querySelector('.cs-unassigned span').textContent==='围巾'");
  await js("document.querySelector('.cs-import button').click();true");
  await wait("document.querySelectorAll('.cs-card img').length===1 && document.querySelector('.cs-caption b').textContent==='试衣服'");
  await js("document.querySelector('.cs-unassigned').open=true;byText('.cs-unassigned button','只绑定').click();true");
  await wait("document.querySelectorAll('.cs-card img').length===2 && !!byText('.cs-model-line button','解绑')");
  await js("byText('.cs-model-line button','解绑').click();true");
  await wait("document.querySelectorAll('.cs-card').length===1 && document.querySelector('.cs-caption b').textContent==='试衣服'");
  await js("byText('nav button','表情动作').click();true");
  await wait("!!document.querySelector('.cs-bind-grid')");
  await js("input('.cs-label input','制服');document.querySelector('.cs-scroll').scrollTop=2000;true");
  await shot("bindings");
  await js("byText('.cs-scroll button','保存立绘绑定').click();true");
  await wait("window.bindings?.label==='制服' && !document.querySelector('.cs-primary').disabled");
  await js("document.querySelector('footer .cs-primary').click();true");
  await wait("window.saved?.activate && saved.profile.name==='小夜' && saved.profile.models.length===1 && saved.profile.selected==='fixture' && stats.connections===4 && !!document.querySelector('[data-arrival=role_1]')");
  // The newcomer arrives with the studio still open, so her model can be connected next.
  await js("window.activeRole='gemini';true");
  await meet("gemini",1);
  await js("action('open-panel');true");
  win.setContentSize(840,610);
  await js("action('open-panel');true");
  await wait("!!document.querySelector('.studio-entry')");
  await js("document.querySelector('.studio-entry').click();true");
  await wait("document.querySelectorAll('.cs-card img').length===2");
  await shot("small");
  await js("window.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',cancelable:true}));true");
  await delay(400);
  result.closed=await js("({studio:!!document.querySelector('.cs-window'),panel:!!document.querySelector('.glass-panel'),discard:!!document.querySelector('.cs-confirm')})");
  await wait("!document.querySelector('.cs-window') && !document.querySelector('.glass-panel')");
  await js("action('open-panel');true");
  await wait("!!document.querySelector('.glass-panel') && !!document.querySelector('.studio-entry')");
  await js("document.querySelector('.studio-entry').click();true");
  await wait("document.querySelectorAll('.cs-card img').length===2");
  await js("document.querySelector('.cs-card[data-outfit=jikimao]').click();true");
  await wait("!!document.querySelector('.cs-card[data-outfit=jikimao][aria-pressed=true]') && !!document.querySelector('.cs-wearing[data-pending=true]') && !!document.querySelector('footer .cs-primary:enabled')");
  await js("byText('nav button','角色设定').click();true");
  await wait("!!document.querySelector('.cs-label textarea')");
  await js("byText('nav button','立绘衣橱').click();true");
  await wait("!!document.querySelector('.cs-card[data-outfit=jikimao][aria-pressed=true]')");
  await js("document.querySelector('footer .cs-primary').click();true");
  await wait("!document.querySelector('.cs-window') && window.saved?.profile.selected==='jikimao'");
  await delay(500);
  result.stats=await js("({...stats})");
  if(result.stats.connections!==4)result.errors.push("hot swap reset session");
  if(result.stats.screen||result.stats.audio)result.errors.push("unexpected capture");
  done(result.errors.length?3:0);
}).catch(e=>{result.failure=String(e).slice(0,290);done(4)});
setTimeout(()=>done(5),84000);
"""


def main():
    output = smoke.ROOT / ".runtime/studio-preview"
    output.mkdir(parents=True, exist_ok=True)
    entries = {m["name"]: m for m in skins.read(skins.MANIFEST)}
    models = [entries[k] for k in (rig.NAME, "jikimao")]
    files = {}
    for row in models:
        model = skins.manifest_path(skins.SERVER, row)
        refs = skins.read(model)["FileReferences"]
        row["expressions"] = [{"index": i, "name": exp["Name"]} for i, exp in enumerate(refs.get("Expressions", []))]
        row["motions"] = list(refs.get("Motions", {}))
        row["label"] = row.get("outfit", {}).get("label", row["name"])
        for file in skins.files(model):
            files["/" + file.relative_to(skins.SERVER).as_posix()] = str(file)
    program = PROGRAM.replace("__OUTPUT__", json.dumps(str(output))).replace(
        "__FILES__", json.dumps(files)).replace("__MODELS__", json.dumps(models))
    return smoke.main(startup=True, fixture=FIXTURE, program=program, timeout=95)


if __name__ == "__main__":
    raise SystemExit(main())
