"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");
const { finiteBox, petBounds, createInteraction, createViewport } = require("../electron/pet-window.cjs");

const area={ x:-1920, y:40, width:1920, height:1040 };
const normal={left:1490, right:1750, top:405, bottom:961};
const speech={left:1180, right:1485, top:389, bottom:480};
const inside = (b,w) => b.x >= w.x && b.y >= w.y && b.x+b.width <= w.x+w.width && b.y+b.height <= w.y+w.height;

test("passive hover, startup errors and pass-through never gain keyboard focus", () => {
  const log = [];
  let focused = false;
  const apply = createInteraction({
    isDestroyed:()=>false, isFocused:()=>focused,
    setFocusable:v=>log.push(["keyboard",v]), setSkipTaskbar:()=>{},
    focus:()=>{focused=true;log.push(["focus"])}, blur:()=>{focused=false;log.push(["blur"])},
    setIgnoreMouseEvents:(...a)=>log.push(["mouse",...a]),
  }, false);
  apply({mode:"pet"});
  apply({mode:"pet",hover:true});
  apply({mode:"pet",hover:true,passthrough:true});
  apply({mode:"error"});
  assert.deepEqual(log,[
    ["mouse",true,{forward:true}],["mouse",false],["mouse",true,{forward:true}],["mouse",false],
  ]);
  apply({mode:"input"});
  focused=false;
  apply({mode:"input",hover:true});
  apply({mode:"input",hover:false});
  assert.equal(log.filter(e=>e[0]==="focus").length,1);
  apply({mode:"pet",hover:true});
  assert.deepEqual(log.at(-1), ["keyboard",false]);
  apply({mode:"studio"});
  apply({mode:"pet",hover:false});
  assert.deepEqual(log.slice(-2),[["blur"],["keyboard",false]]);
});

test("avatar, speech and native controls remain inside a non-origin work area", () => {
  const plain=petBounds(area,normal,null,"pet");
  const expanded=petBounds(area,normal,speech,"pet");
  for (const b of [plain,expanded]) {
    assert.ok(inside(b,area));
    assert.ok(b.width * b.height < area.width*area.height*.24);
    assert.ok(b.x<=area.x+normal.left && b.y<=area.y+normal.top);
    assert.ok(b.x+b.width>=area.x+normal.right && b.y+b.height>=area.y+normal.bottom);
  }
  assert.deepEqual(plain,expanded);
  assert.ok(expanded.x<=area.x+speech.left && expanded.y<=area.y+speech.top);
  for (const mode of ["pet","input","panel","error","studio","image"]) {
    for (const model of [null,{left:-2,right:75,top:-100,bottom:154},normal]) {
      const b=petBounds(area,model,null,mode);
      assert.ok(inside(b,area));
      assert.ok(b.width<area.width && b.height<area.height);
    }
  }
  assert.equal(finiteBox({...normal,right:Infinity}),false);
  assert.equal(finiteBox({...normal,bottom:-4}),false);
});

test("scale changes, speech, failed outfit loads and repeated bounds update only when needed", () => {
  const win=new EventEmitter(), screen=new EventEmitter(), calls=[];
  let frame={x:0,y:0,width:5,height:5}, active=area;
  screen.getPrimaryDisplay=()=>({workArea:active});
  Object.assign(win,{
    isDestroyed:()=>false,getContentBounds:()=>frame,getBounds:()=>frame,
    setBounds:b=>{frame=b},
    webContents:{isDestroyed:()=>false,send:(k,v)=>{assert.equal(k,"jkm-pet-viewport");calls.push(v)}},
  });
  const view=createViewport(win,screen);
  view.model(normal);
  const plain=frame;
  view.model({...normal});
  view.model(null);
  view.model({...normal,top:NaN});
  assert.equal(calls.length,1);
  view.bubble(speech);
  view.bubble({...speech,left:1425});
  view.bubble(null);
  screen.emit("display-metrics-changed");
  assert.equal(calls.length,1);
  view.bubble({...speech,top:120});
  assert.ok(calls.at(-1).height>calls[0].height);
  view.bubble(null);
  assert.deepEqual(frame,plain);
  active={x:8,y:-1080,width:1366,height:768};
  screen.emit("display-metrics-changed");
  assert.ok(inside(frame,active));
  assert.equal(view.snapshot().top,frame.y-active.y);
  win.emit("closed");
  assert.equal(screen.listenerCount("display-metrics-changed"),0);
  assert.equal(screen.listenerCount("display-added"),0);
  assert.equal(screen.listenerCount("display-removed"),0);
});

test("the console uses the free side and reserves room for the full expression and subtitle", () => {
  const modelLeft = { ...normal, left: 109, right: 381 };
  const textRight = { ...speech, left: 397, right: 701 };
  const right = petBounds(area, modelLeft, textRight, "panel");
  const left = petBounds(area, normal, speech, "panel");
  assert.ok(inside(left, area) && inside(right, area));
  assert.ok(left.x - area.x + 16 + 360 < speech.left);
  assert.ok(right.x - area.x + right.width - 16 - 360 > textRight.right);
  for (const [model, side] of [[modelLeft,"right"], [normal,"left"]]) {
    const screen = new EventEmitter(), win = new EventEmitter();
    let rect;
    screen.getPrimaryDisplay = () => ({workArea: area});
    Object.assign(win,{
      isDestroyed: () => false, getBounds: () => rect || {}, getContentBounds: () => rect,
      setBounds: (b) => { rect = b; }, webContents: {isDestroyed: () => false, send: () => {}},
    });
    const layer = createViewport(win,screen);
    layer.mode("panel");
    layer.model(model);
    assert.equal(layer.snapshot().panelSide, side);
    layer.bubble(speech);
    assert.equal(layer.snapshot().panelSide, side);
    win.emit("closed");
  }
});

test("caption changes, including a move to the other side, keep a stable surface", () => {
  for (const pet of [normal,{...normal,left:100,right:360}]) {
    const plain=petBounds(area,pet,null,"pet");
    for (const width of [58,144,309,310]) {
      const x=pet===normal ? pet.left+30-width : pet.right-30;
      const box={left:x,right:x+width,top:pet.top-30,bottom:pet.top+141};
      assert.deepEqual(petBounds(area,pet,box,"pet"),plain);
    }
  }
  const win=new EventEmitter(), screen=new EventEmitter();
  let frame={};
  screen.getPrimaryDisplay=()=>({workArea:area});
  Object.assign(win,{isDestroyed:()=>false,getContentBounds:()=>frame,getBounds:()=>frame,
    setBounds:b=>{frame=b},webContents:{isDestroyed:()=>false,send(){}}});
  const view=createViewport(win,screen);
  view.model(normal);
  view.bubble(speech);
  const previousWidth=frame.width;
  view.model({...normal,left:10,right:270});
  assert.equal(frame.width,previousWidth);
  assert.ok(inside(frame,area));
  win.emit("closed");
});

test("drag moves the existing surface, freezes the caption and changes side only on release", () => {
  const win = new EventEmitter(), screen = new EventEmitter();
  const a = { id: 1, workArea: area };
  const b = { id: 2, workArea: { x: 0, y: 0, width: 1366, height: 768 } };
  const calls = [], positions = [], displays = [];
  let frame = {}, present = [a,b];
  screen.getPrimaryDisplay = () => a;
  screen.getAllDisplays = () => present;
  screen.getDisplayNearestPoint = p => p.x >= 0 && present.includes(b) ? b : a;
  Object.assign(win, {
    isDestroyed: () => false,
    getContentBounds: () => frame, getBounds: () => frame,
    setBounds: rect => { calls.push("bounds"); frame = rect; },
    setPosition: (x,y,animated) => {
      assert.equal(animated, false);
      positions.push([x,y]);
      frame = { ...frame, x, y };
    },
    webContents: { isDestroyed: () => false, send: () => calls.push("viewport") },
  });
  const v = createViewport(win, screen, a, id => displays.push(id));
  v.model(normal);
  const origin = frame;
  assert.deepEqual(calls.splice(0), ["bounds","viewport"]);
  for (let dx=1; dx<=1050; dx++) {
    v.move(-dx, -120);
    v.move(-dx, -120);
    v.bubble(dx%2 ? { ...speech, left: -200, top: 11 } : null);
    assert.deepEqual(frame, { ...origin, x:origin.x-dx, y:origin.y-120 });
  }
  assert.equal(positions.length, 1050);
  assert.deepEqual(calls, []);
  const drop = v.move(-1050, -120, true);
  assert.deepEqual(calls.splice(0), ["bounds"]);
  assert.equal(drop.view.panelSide, "right");
  assert.equal(drop.view.width, origin.width);
  assert.deepEqual([drop.dx,drop.dy], [-1050,-120]);
  assert.deepEqual(displays, []);
  assert.ok(inside(frame, area));
  v.move(1540, -200);
  const cross = v.move(1540,-200,true);
  assert.equal(cross.view.area, b.workArea);
  assert.deepEqual(displays,[2]);
  assert.ok(inside(frame, b.workArea));
  assert.equal((normal.left+normal.right)/2+drop.dx+cross.dx,190);
  assert.equal((normal.top+normal.bottom)/2+drop.dy+cross.dy,403);
  const committed = frame;
  v.move(-40,20);
  v.cancelDrag();
  assert.deepEqual(frame,committed);
  v.move(Infinity, 1);
  v.move(7, NaN);
  assert.deepEqual(frame,committed);
  present = [a];
  screen.emit("display-removed");
  assert.equal(v.snapshot().area, area);
  assert.ok(inside(frame,area));
  v.mode("panel");
  const consoleBounds = frame;
  assert.equal(v.move(190,90,true), null);
  assert.deepEqual(frame,consoleBounds);
  win.emit("closed");
});

test("fractional Windows scaling keeps a single backing surface, including on negative monitor coordinates", () => {
  for (const scaleFactor of [1.25, 1.5, 1.75, 2.25]) {
    const screen = new EventEmitter(), win = new EventEmitter();
    const display = {id:44, workArea:area, scaleFactor};
    screen.getPrimaryDisplay = screen.getDisplayNearestPoint = () => display;
    screen.dipToScreenRect = (_win, r) => {
      const x = Math.floor(r.x * scaleFactor), y = Math.floor(r.y * scaleFactor);
      return {x, y, width:Math.ceil((r.x+r.width)*scaleFactor)-x, height:Math.ceil((r.y+r.height)*scaleFactor)-y};
    };
    let frame = {}, messages = 0;
    Object.assign(win, {
      isDestroyed:()=>false, getBounds:()=>frame, getContentBounds:()=>frame, setBounds:r=>{frame=r;},
      webContents:{isDestroyed:()=>false,send:()=>messages++},
    });
    const v = createViewport(win, screen);
    for (let offset=0; offset<4; offset++) {
      v.model({...normal, right:normal.right+offset, top:normal.top+offset});
      const origin = frame, physical = screen.dipToScreenRect(win,frame);
      const start = messages;
      for(let i=1; i<=150; i++) {
        v.move(-i, -i);
        const p = screen.dipToScreenRect(win,frame);
        assert.equal(p.width,physical.width);
        assert.equal(p.height,physical.height);
        assert.ok(Math.abs(origin.x-frame.x-i)<=3 && Math.abs(origin.y-frame.y-i)<=3);
      }
      assert.equal(messages,start);
      v.cancelDrag();
    }
    win.emit("closed");
  }
});

test("renderer sends the latest delta per paint and commits even a drop before the first paint", () => {
  const fs = require("node:fs"), ts = require("typescript"), vm = require("node:vm");
  const pending = new Map(), timers = new Map(), sent = [], api = {};
  let serial = 0;
  const landing = { area, left: 45, top: 7, width: 604, height: 684 };
  const window = {
    requestAnimationFrame(fn) { pending.set(++serial, fn); return serial; },
    cancelAnimationFrame(id) { pending.delete(id); },
    setTimeout(fn,ms) { assert.equal(ms,24); timers.set(++serial, fn); return serial; },
    clearTimeout(id) { timers.delete(id); },
    petApi: {
      initialViewport: {...landing,left:775},
      movePetWindow(x,y) { sent.push(["move",x,y]); },
      dropPetWindow(dx,dy) { sent.push(["drop",dx,dy]); return { dx, dy, view: landing }; }
    },
  };
  const code = fs.readFileSync(require.resolve("../src/services/petViewport.ts"),"utf8");
  vm.runInNewContext(ts.transpileModule(code,{compilerOptions:{
    target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS,
  }}).outputText, {exports:api, window});
  const drag = api.beginWindowDrag();
  for (let i=0; i<60; i++) drag.move(i,-i);
  assert.equal(pending.size,1);
  const [id,paint] = pending.entries().next().value;
  pending.delete(id);
  paint();
  assert.equal(api.viewport().left,775);
  drag.move(250, -40);
  drag.drop();
  assert.equal(api.viewport(),landing);
  assert.equal(pending.size, 0);
  assert.equal(timers.size, 0);
  const other = api.beginWindowDrag();
  other.move(9,61);
  other.drop();
  const swap = api.beginWindowDrag();
  swap.move(8,1);
  swap.cancel();
  assert.equal(pending.size,0);
  assert.equal(timers.size,0);
  const occluded = api.beginWindowDrag();
  for (let x=0; x<25; x++) occluded.move(x,4);
  assert.equal(timers.size,1);
  timers.values().next().value();
  assert.equal(timers.size,0);
  assert.equal(pending.size,0);
  assert.deepEqual(sent,[["move",59,-59],["drop",250,-40],["drop",9,61],["move",24,4]]);
  delete window.petApi.movePetWindow;
  assert.equal(api.beginWindowDrag(),null);
});

test("opaque pixels pass through except during deliberate interaction", () => {
  const {passesThrough}=require("../electron/pet-window.cjs");
  for (const fullscreen of [true,false]) {
    assert.equal(passesThrough("modifier",{fullscreen}),true);
    assert.equal(passesThrough("modifier",{fullscreen,modifier:true}),false);
    assert.equal(passesThrough("modifier",{fullscreen,dragging:true}),false);
    assert.equal(passesThrough("fullscreen",{fullscreen}),fullscreen);
    assert.equal(passesThrough("through",{fullscreen,modifier:true}),true);
    assert.equal(passesThrough("direct",{fullscreen}),false);
  }
});
test("unexpected native activation is released without refocusing another app", () => {
  let focus=false,requests=0,blur=0;
  const apply=createInteraction({
    isDestroyed:()=>false,isFocused:()=>focus,
    blur:()=>{focus=false;blur++},focus:()=>{focus=true;requests++},
    setFocusable(){},setIgnoreMouseEvents(){},setSkipTaskbar(){}
  },false);
  apply({mode:"pet",passthrough:true});
  focus=true;
  apply({mode:"pet",hover:true,passthrough:true});
  assert.equal(focus,false);
  assert.equal(blur,1);
  assert.equal(requests,0);
  apply({mode:"input"});
  apply({mode:"input",passthrough:true});
  assert.equal(focus,true);
  assert.equal(requests,1);
  apply({mode:"pet"});
  assert.equal(focus,false);
});

test("the studio and diary use one stable native window with no outer overlay", () => {
  const panel = petBounds(area, normal, speech, "panel");
  assert.deepEqual(petBounds(area, normal, speech, "studio"), panel);
  assert.equal(panel.width, Math.min(1152, area.width - 24));
  assert.equal(panel.height, Math.min(752, area.height - 24));
  const screen = new EventEmitter(), win = new EventEmitter();
  screen.getPrimaryDisplay = () => ({workArea: area});
  let rect = {};
  Object.assign(win, {isDestroyed:()=>false, getBounds:()=>rect, getContentBounds:()=>rect,
    setBounds:b=>{rect=b}, webContents:{isDestroyed:()=>false,send:()=>{}}});
  const viewport = createViewport(win, screen);
  viewport.model(normal); viewport.mode("panel");
  const moved = rect = {...rect, x:rect.x+7};
  viewport.bubble(speech);
  viewport.mode("studio");
  assert.deepEqual(rect,moved);
  viewport.mode("pet");
  assert.deepEqual(rect,petBounds(area,normal,speech,"pet"));
});
