"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const ts = require("typescript");
const vm = require("node:vm");
const lib = {};
vm.runInNewContext(ts.transpileModule(fs.readFileSync(require.resolve("../src/services/bubbleLayout.ts"),"utf8"),{
  compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS}
}).outputText,{exports:lib});
test("one line, bilingual and thinking bubbles keep their center near the cheeks",()=>{
  const head={top:266,bottom:386,left:810,right:970};
  for(const h of [28,46,76,108]){
    const pos=lib.placeBubble(1240,760,head,240,h);
    assert.ok(Math.abs(pos.top+h/2-352)<=1);
    assert.ok(pos.left+240<830);
  }
});
test("bubble follows the free side and stays on screen after resizing",()=>{
  const head={top:60,bottom:190,left:0,right:150};
  assert.ok(lib.placeBubble(560,440,head,280,110).left>=130);
  assert.ok(lib.bubbleWidth(360,head)<=210);
  assert.ok(lib.placeBubble(320,380,{...head,right:310},290,90).top>=190);
  assert.equal(lib.placeBubble(960,600,{...head,top:-200,bottom:-70},140,70).top,12);
});

test("short and long captions use the same side of a left-hand character",()=>{
  for (const width of [58,160,310]) {
    const pos=lib.placeBubble(1440,900,{left:408,right:612,top:270,bottom:400},width,90);
    assert.ok(pos.left>590);
  }
});
