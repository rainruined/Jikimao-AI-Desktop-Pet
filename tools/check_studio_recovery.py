"""Exercise studio teardown with real Pixi tickers, only local model files and a mock socket."""
import argparse
import json

import check_studio as studio
from check_starcat import smoke, skins

FIXTURE = studio.FIXTURE + r"""
window.faults=[];
window.addEventListener('error',e=>{
  if(faults.length<3)faults.push(String(e.error?.stack||e.message).slice(0,500))
});
window.addEventListener('unhandledrejection',e=>{
  if(faults.length<3)faults.push(String(e.reason?.stack||e.reason).slice(0,500))
});
// Counting ticker invocations alone misses a stale Cubism vertex buffer. Hash
// successive frames of the pet's own WebGL canvas while its idle motion plays.
window.monitor=()=>{
  window.updates=window.draws=0;
  window.signature=[];window.glErrors=[];
  const c=document.createElement("canvas");c.width=160;c.height=120;
  const ctx=c.getContext("2d",{willReadFrequently:true});
  rig.internalModel.on('beforeModelUpdate',()=>updates++);
  pixi.renderer.on('postrender',()=>{
    draws++;
    const gl=pixi.renderer.gl, e=gl.getError(); if(e && glErrors.length<3)glErrors.push(e);
    ctx.clearRect(0,0,c.width,c.height);
    ctx.drawImage(pixi.view,0,0,c.width,c.height);
    const bytes=ctx.getImageData(0,0,c.width,c.height).data;
    let hash=0,n=0;
    for(let i=3;i<bytes.length;i+=4){hash=(Math.imul(hash,31)+bytes[i-1]+bytes[i])|0;if(bytes[i])n++}
    signature.push([hash,n]);
    if(signature.length>3)signature.shift();
  });
  window.sample=()=>({
    updates,draws,hash:signature.slice(-3),glErrors,elapsed:Math.round(rig.elapsedTime),auto:rig.automator.autoUpdate,
    ticker:pixi.ticker.started,shared:PIXI.Ticker.shared.started,count:PIXI.Ticker.shared.count,
    textures:rig.textures.map(t=>t.valid),motion:rig.internalModel.motionManager.state.currentGroup,
    lost:pixi.renderer.gl.isContextLost()
  });
};
"""

PROGRAM = studio.rig.PROGRAM.split("  await delay(550);")[0].replace(
    "pixi.stop();rig.autoUpdate=false;", ""
).replace("app.whenReady()", 'app.commandLine.appendSwitch("autoplay-policy","no-user-gesture-required");app.whenReady()'
).replace("width:500","width:1050").replace("i<100;i++","i<160;i++") + r"""
  // The home page shows a live copy of whoever is on the desktop, so give her an id.
  await js("window.rig=null;window.pixi=null;ws.emit({type:'set-model-and-conf',conf_uid:'gemini',conf_name:'Fixture',model_info:catalog[0]});true");
  await wait("modelRefs() && !!window.pixi");
  await js("monitor();true");
  const check=async key=>{
    const before=await js("sample()");
    for(let i=0;i<50;i++){
      if(await js("updates>"+(before.updates+1)+" && draws>"+(before.draws+1)))break;
      await delay(130);
    }
    const after=await js("sample()");
    result.frames[key]=after;
    result.faults=await js("faults");
    if (after.updates<=before.updates || after.draws<=before.draws ||
        after.elapsed<=before.elapsed || after.lost || !after.hash.at(-1)[1] || new Set(after.hash.map(s=>s[0])).size<2 ||
        after.glErrors.length || !after.textures.every(Boolean) ||
        !after.ticker || !after.auto || !after.shared || result.faults.length) {
      throw Error("desktop rig stalled at "+key+": "+JSON.stringify(before));
    }
  };
  await check("before");
  await js("action('open-panel');true");
  await wait("!!document.querySelector('.live-figure[data-live] iframe')");
  // The pet is covered now, so the copy has to speak for her: play a voiced
  // line and watch its mouth in the isolated document.
  const copy=wc.mainFrame.frames.find(frame=>frame.url.endsWith("#studio-preview"));
  if(!copy)throw Error("Missing live copy");
  const seen=await copy.executeJavaScript(`(()=>{
    const el=document.querySelector(".cs-pixi");
    for(let f=el[Object.keys(el).find(k=>k.startsWith("__reactFiber$"))];f;f=f.return)
      for(let h=f.memoizedState;h;h=h.next)if(h.memoizedState?.current?.internalModel)window.rig=h.memoizedState.current;
    window.open=0;
    rig?.internalModel.on("beforeModelUpdate",()=>{const c=rig.internalModel.coreModel,ids=c.getModel().drawables.ids;
      if(c.getParameterValueById("ParamMouthOpenY")>.3||ids.some((id,i)=>/^Mouth_(?:Open|O)/.test(id)&&c.getDrawableOpacity(i)>.45&&c.getDrawableDynamicFlagIsVisible(i)))window.open++});
    return !!rig})()`);
  if(!seen)throw Error("The live copy has no rig");
  await js(`(()=>{const rate=8000,n=rate*4,b=new DataView(new ArrayBuffer(44+n));
    [["RIFF",0],["WAVEfmt ",8],["data",36]].forEach(([s,at])=>[...s].forEach((c,i)=>b.setUint8(at+i,c.charCodeAt(0))));
    b.setUint32(4,36+n,true);b.setUint32(16,16,true);b.setUint16(20,1,true);b.setUint16(22,1,true);b.setUint32(24,rate,true);b.setUint32(28,rate,true);b.setUint16(32,1,true);b.setUint16(34,8,true);b.setUint32(40,n,true);
    for(let i=0;i<n;i++)b.setUint8(44+i,128);
    ws.emit({type:"control",text:"conversation-chain-start"});
    ws.emit({type:"audio",audio:btoa(String.fromCharCode(...new Uint8Array(b.buffer))),volumes:Array(200).fill(.8),slice_length:20,display_text:{text:"你好。\\nこんにちは。"}});return true})()`);
  let opened=0;
  for(let i=0;i<45&&!opened;i++){await delay(120);opened=await copy.executeJavaScript("window.open")}
  if(!opened)result.errors.push("the live copy did not open its mouth");
  await js("ws.emit({type:'interrupt-signal'});true");
  await check("home");
  await js("document.querySelector('[aria-label=关闭控制台]').click();true");
  await wait("!document.querySelector('.glass-panel')");
  await check("home closed");
  for(const key of ["close","escape","early"]){
    await js("action('open-panel');true");
    await wait("!!document.querySelector('.studio-entry')");
    await js("document.querySelector('.studio-entry').click();true");
    await wait("!!document.querySelector('.cs-window .cs-pixi')");
    if(key!=="early"){
      await wait("document.querySelectorAll('.cs-card img').length===2");
      await delay(350);
    }
    if(key==="close"){
      await check("open");
    }
    if(key==="escape"){
      await js("document.querySelectorAll('.cs-card')[1].click();true");
      await wait("!!document.querySelector('.cs-wearing[data-pending=true]') && !!document.querySelector('footer .cs-primary:enabled')");
      const preview=wc.mainFrame.frames.find(frame=>frame.url.endsWith("#studio-preview"));
      if(!preview)throw Error("Missing isolated preview");
      await preview.executeJavaScript("window.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',cancelable:true}));true");
      await wait("!!document.querySelector('.cs-confirm')");
      await js("document.querySelector('.cs-confirm .cs-primary').click();true");
    }else{
      await js("document.querySelector('[aria-label=关闭控制台]').click();true");
    }
    await wait("!document.querySelector('.cs-window')");
    await check(key);
    if(key==="close"){
      await js("touch(.5,.105);true");
      await wait("sample().motion==='TapHead'");
    }
  }
  result.stats=await js("({...stats})");
  if(result.stats.screen||result.stats.audio||result.stats.connections!==1)result.errors.push("unexpected capture or reconnect");
  done(result.errors.length?3:0);
}).catch(e=>{result.failure=String(e).slice(0,400);done(4)});
setTimeout(()=>done(5),78000);
"""


def main(chibi=False):
    entries = {m["name"]: m for m in skins.read(skins.MANIFEST)}
    models = [entries[k] for k in (studio.rig.NAME, "jikimao")]
    if chibi:
        models.reverse()
    files = {}
    for row in models:
        model = skins.manifest_path(skins.SERVER, row)
        refs = skins.read(model)["FileReferences"]
        row["expressions"] = [{"index": i, "name": exp["Name"]} for i, exp in enumerate(refs.get("Expressions", []))]
        row["motions"] = list(refs.get("Motions", {}))
        row["label"] = row.get("outfit", {}).get("label", row["name"])
        for file in skins.files(model):
            files["/" + file.relative_to(skins.SERVER).as_posix()] = str(file)
    program = PROGRAM.replace("__OUTPUT__", "process.cwd()").replace(
        "__FILES__", json.dumps(files)).replace("__MODELS__", json.dumps(models))
    return smoke.main(startup=True, fixture=FIXTURE, program=program, timeout=90)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chibi", action="store_true", help="Use the chibi outfit on the desktop")
    raise SystemExit(main(parser.parse_args().chibi))
