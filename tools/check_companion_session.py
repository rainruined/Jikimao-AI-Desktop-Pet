"""Hidden Electron check using a generated speech sample, fake mic and mock identity verdict."""
import json
from pathlib import Path
import sys

import check_starcat as rig
from check_starcat import smoke, skins

FIXTURE = rig.FIXTURE.replace("autoStartMic:false", "autoStartMic:true").replace(
    "const fake=context.createMediaStreamDestination().stream;",
    "window.dest=context.createMediaStreamDestination();const fake=dest.stream;",
) + r"""
window.petApi.previewMode = true;
const originalAudio=Audio;
window.Audio=class extends originalAudio {
  constructor(src){super(src);window.playing=this}
};
const baseFetch=window.fetch;
const fixtureRole="角色 1";
const roleHeaders={"X-Jikimao-Role-Id":encodeURIComponent(fixtureRole)};
const catalogResponse=items=>Response.json(items,{headers:roleHeaders});
const vv={provider:"voicevox",voice:"58",language:"ja",speed:1,model:"",port:8880};
window.fetch=async(url,opts)=>{
  if(typeof url==="string" && url.includes("/api/jkm/")){
    const {pathname,searchParams}=new URL(url,location.href);
    if(pathname.endsWith("/llm-config") && !opts?.method)
      return Response.json({role_id:fixtureRole,role_name:"Fixture",active_role_id:fixtureRole,connection_revision:"fixture",
        connection_roles:[{id:fixtureRole,name:"Fixture",model:"fixture"}],provider:"openai_compatible",
        base_url:"http://127.0.0.1:11434/v1",model:"fixture",temperature:0.8,api_key_masked:"",key_storage:"none"});
    if(pathname.endsWith("/performance") && !opts?.method)
      return Response.json({role_id:fixtureRole,window:20,rows:[]});
    if(pathname.endsWith("/conversation-language") && !opts?.method)
      return Response.json({role_id:fixtureRole,language:"en-zh"});
    if(!["/api/jkm/voice","/api/jkm/voice/catalog","/api/jkm/voice/preview"].includes(pathname))return baseFetch(url,opts);
    if(searchParams.get("role_id")!==fixtureRole) return Response.json({detail:"Wrong role"},{status:409});
    if(pathname.endsWith("/preview")){
      stats.follow=!!JSON.parse(opts.body).expressive;
      stats.natural=!!JSON.parse(opts.body).conversational;
      stats.cat=!!JSON.parse(opts.body).cat;
      stats.preview=JSON.parse(opts.body).voice;
      return new Response(Uint8Array.from(atob(clip),c=>c.charCodeAt(0)),{headers:{...roleHeaders,"Content-Type":"audio/wav"}});
    }
    if(pathname.endsWith("/voice") && !opts?.method) return Response.json({role_id:fixtureRole,current:vv,default:vv,online_providers:["edge","hybrid"],
      personal_voices:[{name:"SAMPLE",default:"80",detail:"六种语气 · 本机声库",expressive:true,
        labels:{"80":"日常","81":"闹别扭","82":"开心","83":"难过","84":"耳语","85":"惊讶"}}]});
    if(searchParams.get("provider")==="edge")return catalogResponse(window.voices);
    if(searchParams.get("provider")==="aivis")return catalogResponse([
      {id:"10",label:"コハク · ノーマル",language:"ja"},
      {id:"11",label:"コハク · ねむたい",language:"ja"},
      ...["ノーマル","ふつー","あまあま","おちつき","からかい","せつなめ"].map((tone,i)=>
        ({id:String(20+i),label:"まお · "+tone,language:"ja"})),
      ...["neutral","sulk","cheerful","sad","soft","reaction"].map((tone,i)=>
        ({id:String(80+i),label:"SAMPLE · "+tone,language:"ja"})),
      {id:"30",label:"Other · ノーマル",language:"ja"},
      {id:"40",label:"天深シノ · ノーマル",language:"ja"},
      {id:"41",label:"天深シノ · ふきげん",language:"ja"},
      {id:"50",label:"凛音エル · ノーマル",language:"ja"},
      {id:"51",label:"凛音エル · Happy",language:"ja"}
    ]);
    if(searchParams.get("provider")==="voicevox")return catalogResponse([
      {id:"58",label:"猫使ビィ · ノーマル",language:"ja"},
      {id:"2",label:"青山龍星 · ノーマル",language:"ja"}
    ]);
    throw Error("unexpected settings write");
  }
  return baseFetch(url,opts);
};
window.startSpeech=async()=>{
  await context.resume();
  const sound=await context.decodeAudioData(Uint8Array.from(atob(micClip),c=>c.charCodeAt(0)).buffer);
  window.micSource=context.createBufferSource();
  micSource.buffer=sound;
  micSource.connect(dest);
  stats.speechStart=performance.now();
  micSource.onended=()=>{stats.endSpoken=performance.now()};
  micSource.start();
};
window.echo=()=>ws.emit({type:"audio",audio:clip,display_text:{text:"おかえり、今日も一緒に見ようね。\n回来啦，今天也一起看番吧。"},actions:{expressions:[1]}});
window.setup=()=>{
  ws.url="ws://127.0.0.1:12493/client-ws";
  ws.send=text=>{
    const msg=JSON.parse(text);
    if(msg.type==="mic-barge-in"){
      stats.probes=(stats.probes||0)+1;
      stats.firstSize??=msg.audio.length;
      ws.emit({type:"mic-barge-in-result",id:msg.id,confirmed:stats.probes>1});
      if(stats.probes===1)stats.stillPlaying=!playing.paused;
    }
    if(msg.type==="interrupt-signal"){
      stats.interrupts=(stats.interrupts||0)+1;
      stats.stopped=playing.paused;
      stats.interruptAt=performance.now();
      setTimeout(echo,80);
    }
    if(msg.type==="mic-audio-data")stats.fullSize=(stats.fullSize||0)+msg.audio.length;
    if(msg.type==="mic-audio-end")stats.ends=(stats.ends||0)+1;
  };
  ws.emit({type:"jikimao-mic-status",decision:"ready"});
  ws.emit({type:"control",text:"start-mic"});
};
"""

PROGRAM = rig.PROGRAM.split("  await delay(550);")[0].replace(
    'const wc=win.webContents;', 'const wc=win.webContents; wc.setAudioMuted(true);'
).replace(
    'type:"set-model-and-conf",model_info:model', 'type:"set-model-and-conf",conf_uid:"角色 1",conf_name:"Fixture",model_info:model'
).replace('i<100;i++', 'i<190;i++').replace(
    'throw Error("Timeout "+code);',
    """throw Error("Timeout "+code+" "+JSON.stringify(await js("({p:stats.preview,n:document.querySelectorAll('[data-tone]').length,off:!!document.querySelector('.voice-settings fieldset:disabled'),paused:playing.paused,probes:stats.probes,ends:stats.ends})")));"""
).replace(
    'app.whenReady()', 'app.commandLine.appendSwitch("autoplay-policy","no-user-gesture-required");app.whenReady()'
) + r"""
  const clip=fs.readFileSync(__PET_WAVE__).toString("base64");
  const micClip=fs.readFileSync(__WAVE__).toString("base64");
  await js("window.micClip="+JSON.stringify(micClip)+";true");
  await js("window.clip="+JSON.stringify(clip)+"; window.voices="+JSON.stringify(__VOICES__)+";setup();pixi.start();rig.autoUpdate=true;true");
  win.setContentSize(960,880);
  const shot=async(name)=>{
    await delay(400);
    await wc.capturePage();
    await delay(700);
    fs.writeFileSync(path.join(root,name+".png"),(await wc.capturePage()).toPNG());
  };
  await wait("!!window.dest");
  await wait("state().motion==='Pastime'");
  result.idle=await js("state().motion");
  await js("ws.emit({type:'control',text:'conversation-chain-start'});true");
  await wait("state().motion==='Think'");
  result.waiting=await js("state().motion");
  await js("echo();echo();true");
  await wait("!!window.playing && !playing.paused && !document.querySelector('.voice-settings fieldset:disabled') && state().motion!=='Think'");
  await shot("dialogue");
  result.position=await js("(()=>{const a=document.querySelector('.comic-bubble').getBoundingClientRect(),b=rig.getBounds();return {level:(a.top+a.height/2-b.top)/b.height,x:a.left,edge:a.right}})()");
  if(Math.abs(result.position.level-.166)>.02)result.errors.push("bubble height");
  if(result.position.x<390)result.errors.push("bubble covers the star");
  await js("startSpeech()");
  await wait("stats.ends===1");
  result.stats=await js("({...stats,latePaused:playing.paused})");
  const s=result.stats;
  if(!s.stopped || !s.stillPlaying || !s.latePaused || s.interrupts!==1 || !(s.interruptAt<s.endSpoken) ||
      !(s.fullSize>s.firstSize) || s.screen!==0) result.errors.push("barge-in or late audio");
  await js("action('open-panel');true");
  await wait("!!document.querySelector('[data-voice-tab]')");
  await js("document.querySelector('[data-voice-tab]').click();true");
  await wait("!!document.querySelector('.voice-engine[data-provider=edge]')");
  await wait("document.querySelector('.voice-current').textContent.includes('猫使ビィ')");
  if(await js("document.querySelector('.voice-settings').textContent.includes('青山龍星')"))result.errors.push("unlisted preset");
  await js("document.querySelector('[data-bii=original]').click();true");
  await wait("stats.preview==='58' && !stats.natural && !playing.paused && !document.querySelector('.voice-settings fieldset:disabled')");
  await js("document.querySelector('[data-bii=natural]').click();true");
  await wait("stats.preview==='58' && stats.natural && !playing.paused && !document.querySelector('.voice-settings fieldset:disabled')");
  await shot("voices");
  await js("document.querySelector('[data-singer=SAMPLE]').click();true");
  await wait("stats.preview==='80' && stats.follow && !playing.paused && !document.querySelector('.voice-settings fieldset:disabled')");
  await shot("local-voice");
  await js("document.querySelector('[data-tone=soft]').click();true");
  await wait("stats.preview==='84' && !stats.follow && !playing.paused && !document.querySelector('.voice-settings fieldset:disabled')");
  await js("document.querySelector('[data-follow-tone]').click();true");
  await wait("stats.preview==='80' && stats.follow && !playing.paused && !document.querySelector('.voice-settings fieldset:disabled')");
  await js("document.querySelector('[data-singer=コハク]').click();true");
  await wait("stats.preview==='10' && !playing.paused && !document.querySelector('.voice-settings fieldset:disabled')");
  await js("document.querySelector('[data-tone=ねむたい]').click();true");
  await wait("stats.preview==='11' && !playing.paused && !document.querySelector('.voice-settings fieldset:disabled')");
  await js("document.querySelector('[data-singer=まお]').click();true");
  await wait("stats.preview==='20' && !playing.paused && !document.querySelector('.voice-settings fieldset:disabled') && document.querySelectorAll('.voice-settings [data-tone]').length===6");
  await js("document.querySelector('[data-tone=からかい]').click();true");
  await wait("stats.preview==='24' && !playing.paused && !document.querySelector('.voice-settings fieldset:disabled')");
  if(!await js("document.querySelector('.voice-current').textContent.includes('猫使ビィ')"))result.errors.push("preview changed current");
  if(!await js("Array.from(document.querySelectorAll('[data-singer]'),b=>b.dataset.singer).join(',')==='SAMPLE,コハク,まお'"))
    result.errors.push("unexpected featured voices");
  await js("document.querySelector('[data-cat-mode]').click();true");
  await wait("stats.cat && stats.preview==='24' && !playing.paused && !document.querySelector('.voice-settings fieldset:disabled')");
  if(await js("stats.follow")) result.errors.push("automatic styles leaked to another voice");
  if(await js("stats.natural")) result.errors.push("VOICEVOX delivery leaked to AivisSpeech");
  await js("document.querySelector('.voice-more summary').click();document.querySelector('.voice-engine[data-provider=edge]').click();true");
  await wait("document.querySelectorAll('.voice-preset').length===window.voices.length");
  await js("document.querySelector('.voice-preset').click();true");
  await wait("stats.preview==='ja-JP-NanamiNeural' && !playing.paused && !document.querySelector('.voice-settings fieldset:disabled')");
  if(await js("stats.cat")) result.errors.push("cat setting leaked to Edge");
  result.card=await js("(()=>{const card=document.querySelector('.voice-settings');return [card.clientWidth,card.scrollWidth]})()");
  if(result.card[0]<result.card[1]) result.errors.push("card overflow");
  done(result.errors.length?3:0);
}).catch(e=>{result.failure=String(e).slice(0,290);done(4)});
setTimeout(()=>done(5),72000);
"""


def main(sample, speaker=None):
    from jikimao_server.tts.edge_tts import PRESETS

    output = smoke.ROOT / ".runtime/voice-preview"
    output.mkdir(parents=True, exist_ok=True)
    model = next(m for m in skins.read(skins.MANIFEST) if m["name"] == rig.NAME)
    manifest = skins.manifest_path(skins.SERVER, model)
    files = {"/" + file.relative_to(skins.SERVER).as_posix(): str(file) for file in skins.files(manifest)}
    program = PROGRAM.replace("__OUTPUT__", json.dumps(str(output))).replace(
        "__FILES__", json.dumps(files)).replace("__MODELS__", json.dumps([model])).replace(
        "__PET_WAVE__", json.dumps(str((speaker or sample).resolve()))).replace(
        "__WAVE__", json.dumps(str(sample.resolve()))).replace("__VOICES__", json.dumps(PRESETS))
    return smoke.main(startup=True, fixture=FIXTURE, program=program, timeout=85)


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]), Path(sys.argv[2]) if len(sys.argv)>2 else None))
