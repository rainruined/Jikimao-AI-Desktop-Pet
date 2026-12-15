"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const ts = require("typescript");
const src = fs.readFileSync(require.resolve("../src/services/starCat.ts"), "utf8");
const lib = {};
let now = 0;
vm.runInNewContext(ts.transpileModule(src, {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
}).outputText, {exports:lib,performance:{now:()=>now}});

test("Cubism render orders use the owning Core instance and preserve the legacy API", () => {
  const fixture = data => ({internalModel:{coreModel:{getModel:()=>data,getDrawableRenderOrders:()=>[0]}}});
  assert.deepEqual(lib.adaptCubism(fixture({drawables:{renderOrders:[0]}})).getDrawableRenderOrders(),[0]);
  assert.deepEqual(lib.adaptCubism(fixture({drawables:{}, getRenderOrders:()=>[1,0]})).getDrawableRenderOrders(),[1,0]);
  assert.throws(()=>lib.adaptCubism(fixture({drawables:{},offscreens:{count:1},getRenderOrders:()=>[]})));
});

test("visible meshes follow the moving hand and ignore empty space and hidden layers", () => {
  const d = {ids:["HandR"],opacities:[1],vertexPositions:[[-.1,.1,.1,.1,.1,-.1]],indices:[[0,1,2]]};
  const m = {drawables:d,canvasinfo:{CanvasWidth:100,CanvasHeight:100,PixelsPerUnit:100,CanvasOriginX:50,CanvasOriginY:50}};
  assert.equal(lib.hitStarCat(m,.52,.5),"hand");
  assert.equal(lib.hitStarCat(m,.12,.7),null);
  d.vertexPositions[0] = d.vertexPositions[0].map((v,i)=>i%2?v+.31:v);
  assert.equal(lib.hitStarCat(m,.52,.5),null);
  assert.equal(lib.hitStarCat(m,.52,.19),"hand");
  d.ids[0]="ArmR_Arc_Lift";
  assert.equal(lib.hitStarCat(m,.59,.19),"hand");
  assert.notEqual(lib.hitStarCat(m,.52,.19),"hand");
  d.ids[0]="FaceBase";
  assert.equal(lib.hitStarCat(m,.52,.19),"cheek");
  assert.equal(lib.hitStarCat(m,.52,.13),"head");
  d.opacities[0]=0;
  assert.equal(lib.hitStarCat(m,.52,.13),null);
});

test("chat uses expression tags first and only maps clear cues to gestures", () => {
  assert.equal(lib.lineReaction("おかえり！\n欢迎回来",1).group,"Wave");
  assert.equal(lib.lineReaction("再见",8).group,undefined);
  assert.equal(lib.lineReaction("突然提到一句早安。").group,undefined);
  assert.equal(lib.lineReaction("好厉害！",0).face,6);
  assert.equal(lib.lineReaction("喵",13).group,"ReachWink");
  assert.equal(lib.lineReaction("哼",10).group,"Jealous");
  assert.equal(lib.lineReaction("晚安",5).face,5);
});

test("a hot swap falls back by meaning when the old rig has no wink or cheek", () => {
  const a={name:"star",emotionMap:{wink_l:12,cheek:13,joy:4}};
  const b={name:"q",emotionMap:{joy:4,smirk:2}};
  assert.equal(lib.spokenFace(13,a,b),4);
  assert.equal(lib.spokenFace(12,a,b),2);
  assert.equal(lib.spokenFace(12,a,a),12);
  assert.equal(lib.spokenFace("joy",a,b),"joy");
});

function fixture() {
  const events={},params={},states=[];
  const d={ids:["Mouth_O","Mouth_Open_A","Mouth_Closed","Mouth_Grin","EyeL_Star"]};
  const core={getModel:()=>({drawables:d}),getDrawableDynamicFlagIsVisible:i=>i===2||i===4,
    getDrawableOpacity:i=>i===2||i===4?1:0,setParameterValueById:(id,value)=>params[id]=value,
    getParameterValueById:id=>params[id]||0};
  const on=(name,cb)=>{
    const prior=events[name];
    events[name]=(...args)=>{prior?.(...args);cb(...args)};
  };
  const api=lib.attachStarCat({internalModel:{on,motionManager:{on}},
    motion:async group=>{states.push(group);events.motionStart(group)},stopMotions:()=>events.motionFinish()},core,
    {expressionOverrides:Array.from({length:14},(_,i)=>({face:i}))});
  const draw=ms=>{now+=ms; params.face=0; events.beforeMotionUpdate(); events.beforeModelUpdate();};
  return {api,core,params,states,draw};
}

test("rapid taps are debounced, vary by area, and delayed voice cannot stomp the local reaction", () => {
  const {api,states,params,draw}=fixture();
  assert.equal(api.touch("head"),1);
  assert.equal(api.touch("head"),undefined);
  draw(410);
  assert.equal(api.touch("head"),2);
  api.line(10,"",true,true);
  draw(30);
  assert.equal(params.face,6);
  api.touch("body");
  draw(410);
  api.touch("body");
  assert.deepEqual(states,["TapHead","TapHead","TapBody","Jealous"]);
  draw(6100);
  assert.equal(api.touch("body"),1);
  assert.equal(lib.reaction("cheek",2).group,"ReachWink");
});

test("speech draws exactly one mouth, leaves eyes alone and returns to authored shapes", () => {
  const {api,core,draw,params}=fixture();
  const visible=()=>[0,1,2,3,4].filter(i=>core.getDrawableDynamicFlagIsVisible(i)&&core.getDrawableOpacity(i)===1);
  api.line(6,"",true,false);
  api.lip(.53);draw(120);
  assert.deepEqual(visible(),[1,4]);
  api.lip(0);draw(120);draw(120);
  assert.deepEqual(visible(),[2,4]);
  api.quiet();draw(5000);
  assert.equal(params.face,0);
  assert.deepEqual(visible(),[2,4]);
});

test("new interactive meshes and Japanese/Chinese speech map to the authored groups", () => {
  const d={ids:["FloatStarL"],opacities:[1],vertexPositions:[[-.1,.1,.1,.1,.1,-.1]],indices:[[0,1,2]]};
  const m={drawables:d,canvasinfo:{CanvasWidth:100,CanvasHeight:100,PixelsPerUnit:100,CanvasOriginX:50,CanvasOriginY:50}};
  assert.equal(lib.reaction(lib.hitStarCat(m,.53,.5),1).group,"StarBeat");
  d.ids[0]="Skirt_Front";
  assert.equal(lib.reaction(lib.hitStarCat(m,.53,.5),1).group,"SmoothSkirt");
  assert.equal(lib.lineReaction("先伸个懒腰吧",0).group,"Stretch");
  assert.equal(lib.lineReaction("ちょっと考えてみよう",1).group,"Think");
  assert.equal(lib.lineReaction("好厉害",6).face,6);
  assert.equal(lib.lineReaction("好厉害",6).group,undefined);
  assert.equal(lib.lineReaction("好厉害",8).group,undefined);
});

test("automatic waiting and pastime gestures yield to speech, manual previews and touch", () => {
  const {api,states,draw}=fixture();
  api.activity(true,true,false);
  draw(1100);api.activity(true,true,false);
  assert.equal(states.length,0);
  draw(140);api.activity(true,true,false);
  assert.equal(states.at(-1),"Think");
  api.line(0,"你好呀",true,false);
  assert.equal(states.at(-1),"Wave");
  api.quiet();api.preview("Idle");
  draw(9100);api.activity(false,false,false);
  assert.notEqual(states.at(-1),"Pastime");
  draw(1100);api.activity(false,false,false);
  assert.equal(states.at(-1),"Pastime");
  api.touch("skirt");
  api.activity(true,true,false);
  assert.equal(states.at(-1),"SmoothSkirt");
  api.preview("Stretch");api.activity(false,false,false);
  assert.equal(states.at(-1),"Stretch");
});

test("drag holds the settled guard and blush past TapBody, even while speaking", () => {
  const {api,params,states,core,draw}=fixture();
  api.touch("head");
  params.ParamHemLift=.95;
  api.drag(true);
  draw(70);
  assert.ok(params.ParamGuardL>0 && params.ParamGuardL<1);
  api.drag(true);
  draw(150);
  api.line(10,"我生气了",true,false);
  api.lip(.55);
  api.activity(true,true,true);
  api.expression(8);
  draw(7100);
  assert.equal(params.ParamGuardL,1);
  assert.equal(params.ParamGuardR,1);
  assert.equal(params.ParamGuardFlare,0);
  assert.equal(params.ParamHemLift,0);
  assert.equal(params.ParamIdleDrape,-.047);
  assert.equal(params.ParamExprSad,1);
  assert.equal(params.ParamSkirtPress,.95);
  assert.equal(params.ParamCheek,1);
  assert.equal(params.face,0);
  assert.equal(core.getDrawableOpacity(1),1);
  assert.deepEqual(states,["TapHead"]);
  api.drag(false);
  draw(120);
  const halfway=params.ParamGuardL;
  assert.ok(halfway>0 && halfway<1);
  api.drag(true);draw(0);
  assert.equal(params.ParamGuardL,halfway);
  api.drag(false);draw(270);
  assert.equal(params.ParamGuardR,0);
  assert.equal(params.ParamCheek,0);
  assert.equal(params.ParamSkirtPress,0);
  assert.equal(params.ParamExprSad,0);
  assert.equal(params.ParamHemLift,0);
  assert.equal(params.ParamIdleDrape,0);
  assert.equal(api.touch("body"),1);
  assert.equal(states.at(-1),"TapBody");
});
