"""View fabricated calendar entries in an offline, hidden copy of the desktop UI."""
import argparse
import json
from pathlib import Path
import check_desktop_session as smoke


FIXTURE = smoke.FIXTURE + r"""
window.petApi = {previewMode:true,onPetAction(callback){ window.menu=callback;return ()=>{}; },
   updateComponentHover(){},setOverlayOpen(){},clearHover(){}};
const NativeDate=Date;
window.Date=class extends NativeDate {
  constructor(...args){if(args.length)super(...args);else super(2026,11,14,14,0,0)}
};
const nativeFetch=window.fetch;
window.fetch=async(u,o)=>{
  const url=new URL(String(u),location.href);
  const result=x=>new Response(JSON.stringify(x),{headers:{"Content-Type":"application/json"}});
  if(url.pathname.endsWith("/watch/diary")){
    if (o?.method==="POST") {
      const {day,text}=JSON.parse(o.body);
      window.diarySaved={day,text};
      return result(window.diarySaved);
    }
    return result({role:"fixture",notes:url.searchParams.get("month")==="2026-12"?{"2026-12-13":"第一次一起看完球赛。明天也要记得去练习！"}:{}});
  }
  if(url.pathname.endsWith("/watch/calendar")){
    const startDay=url.searchParams.get("start"),endDay=url.searchParams.get("end");
    if(window.failNext){window.failNext=false;return result({available:false})}
    const data={startDay,endDay,available:true,truncated:false,days:[]};
    const item={title:"晴空之约",episode:6,start:"21:03",end:"21:28",source:"archive",
      scenes:["一直不敢接球的澪，最后主动站上了投手丘。"],
      owner:["我就知道她会回来！"],assistant:["她先看了一眼看台，你也注意到了吗？"]};
    const add=(day,label)=>data.days.push({day:startDay.slice(0,8)+day,count:1,items:[{...item,title:label}]});
    if(startDay==="2026-12-01"){
      add("13",item.title);add("04","小城食堂");add("02","雪日信箱");
      data.olderDay="2024-02-29";
    }else if(startDay==="2026-11-01"){add("02","过时返回");await new Promise(r=>setTimeout(r,620))}
    else if(startDay==="2024-02-01"){add("29","闰日的约定");data.newerDay="2026-12-02"}
    return result(data);
  }
  if(["http:","https:"].includes(url.protocol)) return result([]);
  return nativeFetch(u,o);
};
"""

PROGRAM = smoke.STARTUP.split("  result.micOn =")[0].replace(
    "show:false,", "show:false,width:1152,height:752,useContentSize:true,backgroundColor:'#716285',"
) + r"""
  const check=(ok,name)=>{if(!ok)throw new Error(name);result[name]=true};
  check(await until('!!window.menu && !!window.ws'),"ready");
  await js('ws.emit({type:"set-model-and-conf",model_info:{name:"jikimao_orbit",url:"builtin:orbit",kScale:0.35,emotionMap:{neutral:0}}});true');
  check(await until("!document.querySelector('.boot-splash')"),"modelReady");
  await js('menu("open-panel");true');
  check(await until("!!document.querySelector('[data-watch-tab]')"),"tab");
  const click=selector=>js('document.querySelector('+JSON.stringify(selector)+').click();true');
  await click("[data-watch-tab]");
  check(await until("document.querySelector('.wc-entry')?.innerText.includes('晴空之约')"),"lastDay");
  check(await js("Array.from(document.querySelectorAll('.wc-grid button:disabled')).length===17"),"futureDisabled");
  check(await js("document.querySelector('.panel-body').scrollWidth<=document.querySelector('.panel-body').clientWidth"),"fits");
  check(await until("document.querySelector('.diary-note textarea')?.value.includes('球赛')"),"diary");
  check(await js("!document.querySelector('.studio-shade') && document.querySelector('.panel-header h1').innerText==='日记'"),"unifiedConsole");
  if(__SNAP__){
    await wc.capturePage();wc.invalidate();await delay(450);
    const rect=await js("(()=>{const r=document.querySelector('.glass-panel').getBoundingClientRect();return {x:Math.floor(r.x),y:Math.floor(r.y),width:Math.ceil(r.width),height:Math.ceil(r.height)}})()");
    fs.writeFileSync(__SNAP__,(await wc.capturePage(rect)).toPNG());
  }
  await click(".wc-grid button[aria-label^='2026-12-04']");
  check(await until("document.querySelector('.wc-entry')?.innerText.includes('小城食堂')"),"select");
  await click("[title='上个月']");await delay(80);
  await click("[title='下个月']");await delay(820);
  check(await js("document.querySelector('.watch-calendar').innerText.includes('晴空之约')&&!document.body.innerText.includes('过时返回')"),"raced");
  await click(".wc-month-foot button");
  check(await until("document.querySelector('.wc-entry')?.innerText.includes('闰日的约定')"),"leap");
  check(await js("document.querySelectorAll('.wc-grid button').length===29"),"february");
  await js("window.failNext=true");
  await click("[title='刷新记录']");
  check(await until("document.querySelector('.wc-empty button')?.innerText==='重试'"),"errorState");
  await click(".wc-empty button");
  check(await until("document.querySelector('.wc-entry')?.innerText.includes('闰日的约定')"),"retry");
  await click("[title='回到今天']");
  check(await until("document.querySelector('.wc-empty')?.innerText.includes('今天')"),"today");
  await js("(()=>{const el=document.querySelector('.diary-note textarea');Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(el,'第一次练习');el.dispatchEvent(new Event('input',{bubbles:true}));return true})()");
  await click(".diary-save");
  check(await until("window.diarySaved?.text==='第一次练习' && window.diarySaved?.day==='2026-12-14'"),"saveDiary");
  finish(0);
}).catch(err=>{result.problem=String(err);finish(4)});
setTimeout(()=>finish(5),22000);
"""

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--client", type=Path, help="Use the client folder from a clean Windows build")
    parser.add_argument("--dist", type=Path)
    parser.add_argument("--temp", type=Path)
    parser.add_argument("--snapshot", type=Path)
    args = parser.parse_args()
    snap = json.dumps(str(args.snapshot.resolve())) if args.snapshot else "null"
    raise SystemExit(smoke.main(startup=True, client=args.client, dist=args.dist, staging_root=args.temp,
                                program=PROGRAM.replace("__SNAP__", snap), fixture=FIXTURE))
