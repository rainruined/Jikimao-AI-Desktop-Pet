"use strict";
const assert = require("node:assert/strict");
const test = require("node:test");
const fs = require("node:fs");
const vm = require("node:vm");
const ts = require("typescript");
const { outfitMenus } = require("../electron/outfit-menu.cjs");
const lib = {};
vm.runInNewContext(ts.transpileModule(fs.readFileSync(require.resolve("../src/services/outfits.ts"), "utf8"), {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
}).outputText, { exports: lib });

const group = {title:"极其猫", group:"jikimao"};
const q = {name:"jikimao", outfit:{...group, order:1, label:"Q 版"}};
const regular = {name:"StarCat_Reactions", outfit:{...group, order:0, label:"正常形态"}};
const other = {name:"other"};
test("legacy outfit labels share one jikimao menu and clicks still send the original rig ID", () => {
  const {menus, singles} = lib.groupOutfits([q,other,regular], q.name);
  assert.equal(singles.length,1);
  assert.equal(singles[0],other);
  const sent = [];
  const native = outfitMenus(menus, action=>sent.push(action));
  assert.equal(native.length,1);
  assert.equal(native[0].label,"jikimao");
  const [a,b] = native[0].submenu;
  assert.equal(a.label,"常态");
  assert.equal(b.label,"Q 版");
  assert.equal(a.checked,false);
  assert.equal(b.checked,true);
  b.click();
  a.click();
  assert.deepEqual(sent,["outfit:"+regular.name]);
});
test("the studio and Electron menus agree even for old catalogs with missing labels", () => {
  const models = [
    {name:"jikimao_orbit", url:"builtin:orbit", outfit:{...group, order:0, label:"极其猫"}},
    {name:"jikimao", label:"jikimao"},
    Object.freeze({name:"StarCat_Reactions", label:"StarCat_Reactions", reactionProfile:"starcat"}),
  ];
  assert.deepEqual(models.map(lib.outfitLabel), ["轻量版", "Q 版", "常态"]);
  const {menus,singles} = lib.groupOutfits(models, "StarCat_Reactions");
  const [native] = outfitMenus(menus, ()=>{});
  assert.equal(singles.length,0);
  assert.equal(menus.length,1);
  assert.equal(native.label,"jikimao");
  assert.deepEqual(Array.from(native.submenu, item=>item.label), ["常态", "Q 版", "轻量版"]);
  assert.equal(native.submenu[0].checked,true);
  assert.equal(models[2].reactionProfile,"starcat");
});
test("a custom role keeps its name when wearing a built-in outfit, and imports keep their labels", () => {
  const custom = {...regular, outfit:{group:"my-role", title:"月子", label:regular.name, order:3}};
  const imported = {name:"jikimao", imported:true, label:"星空连衣裙"};
  const {menus,singles} = lib.groupOutfits([custom, imported], imported.name);
  const [native] = outfitMenus(menus, ()=>{});
  assert.equal(native.label,"月子");
  assert.equal(native.submenu[0].label,"常态");
  assert.equal(singles[0], imported);
  assert.equal(lib.outfitLabel(imported), "星空连衣裙");
  assert.equal(custom.outfit.label, regular.name);
});
test("an older bundled outfit is relabeled without changing the saved ID or its custom role", () => {
  const outfit = Object.freeze({group:"role_test", title:"小雪", label:"迷你猫", order:3});
  const item = Object.freeze({name:"jikimao_orbit", url:"builtin:orbit", label:outfit.label, outfit});
  assert.equal(lib.outfitLabel(item), "轻量版");
  const {menus} = lib.groupOutfits([item], item.name);
  const [native] = outfitMenus(menus, ()=>{});
  assert.equal(native.label,"小雪");
  assert.equal(native.submenu[0].label,"轻量版");
  assert.equal(native.submenu[0].checked,true);
  assert.equal(menus[0].items[0].name,item.name);
  assert.equal(lib.outfitLabel({...item,imported:true}),outfit.label);
});
test("only old default names change, and custom artwork sharing an Orbit ID stays separate", () => {
  assert.equal(lib.roleLabel("StarCat", true), "jikimao");
  assert.equal(lib.roleLabel("StarCat", false), "StarCat");
  assert.equal(lib.roleLabel("小白", true), "小白");
  assert.equal(lib.outfitFor({...q, outfit:{...q.outfit, title:"小白"}}).title, "小白");
  const user = {name:"jikimao_orbit", url:"/other.model3.json", label:"我的立绘"};
  assert.equal(lib.outfitLabel(user), "我的立绘");
  assert.equal(lib.groupOutfits([user]).menus.length,0);
});
test("uninstalled outfits never appear and another active model does not select the first outfit", () => {
  const {menus} = lib.groupOutfits([q,other],other.name);
  const [group] = outfitMenus(menus,()=>{});
  assert.equal(group.submenu.length,1);
  assert.equal(group.submenu[0].type,"normal");
  assert.equal(group.submenu[0].checked,false);
  assert.deepEqual(outfitMenus(undefined,()=>{}),[]);
});
test("context menu display titles stay character-agnostic for single or default wardrobes", () => {
  const {menus} = lib.groupOutfits([regular, q], regular.name);
  assert.equal(lib.outfitMenuTitle(menus[0], menus.length, "切换外观"), "切换外观");
  const customMenu = {group:"role_moon", title:"月子", items:[]};
  assert.equal(lib.outfitMenuTitle(customMenu, 1, "切换外观"), "切换外观");
  assert.equal(lib.outfitMenuTitle(customMenu, 2, "切换外观"), "月子");
  assert.equal(lib.outfitMenuTitle(menus[0], 2, "切换外观"), "切换外观");
});
