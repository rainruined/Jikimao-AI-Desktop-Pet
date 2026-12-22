const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const ts = require("typescript");

const { outputText } = ts.transpileModule(fs.readFileSync(require.resolve("../src/components/ToolSettings.tsx"), "utf8"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX },
});
const defaults = { research: true, media: true, windows: false, clipboard: false, keyboard: false, mouse: false, vision: false };
const first = { ...defaults, role_id: "first", role_name: "Alpha", keyboard: true };
const second = { ...defaults, role_id: "second role", role_name: "Beta" };

function panel() {
  const views = {}, requests = [], slots = [], effects = [];
  let index, changes = 0;
  const hooks = {
    useState(value) {
      const i = index++;
      if (!(i in slots)) slots[i] = value;
      return [slots[i], next => { slots[i] = next; }];
    },
    useEffect(run, deps) {
      const i = index++, previous = slots[i];
      if (previous && deps.every((value, j) => value === previous.deps[j])) return;
      effects.push(() => { previous?.clean?.(); slots[i] = { deps, clean: run() }; });
    },
  };
  const jsx = (type, props) => ({ type, props });
  const modules = {
    react: hooks, "react/jsx-runtime": { jsx, jsxs: jsx }, "lucide-react": {},
    "../i18n": { t: (key, name) => key.replace("{0}", name), roleDisplayName: (_id, name) => name },
  };
  vm.runInNewContext(outputText, {
    exports: views, require: key => modules[key], AbortController,
    fetch: (url, options) => new Promise(resolve => {
      requests.push({ url, ...options, async send(data, status = 200) {
        resolve({ ok: status === 200, status, json: async () => data });
        await new Promise(setImmediate);
      } });
    }),
  });
  function render(role) {
    index = 0;
    const root = views.ToolSettings({ base: "/local", expectedRoleId: role.role_id, onRoleChanged: () => changes++ });
    const flat = node => Array.isArray(node) ? node.flatMap(flat) : node?.props ? [node, ...flat(node.props.children)] : [];
    const save = flat(root).find(node => node.type === "button")?.props.onClick;
    for (const apply of effects.splice(0)) apply();
    return { text: JSON.stringify(root), changes, save };
  }
  return { render, requests };
}

test("tool permissions use the displayed role and drop delayed saves on role switch", async () => {
  const { render, requests } = panel();
  assert.equal(render({ role_id: "" }).save, undefined);
  assert.equal(requests.length, 0);
  render(first);
  assert.match(requests[0].url, /\?role_id=first$/);
  await requests[0].send(first);
  assert.match(render(first).text, /工具权限仅对 Alpha 生效/);
  const pending = render(first).save();
  assert.equal(requests[1].url, requests[0].url);
  assert.deepEqual(JSON.parse(requests[1].body), { ...defaults, keyboard: true });
  assert.equal(render(second).save, undefined);
  assert.ok(requests[1].signal.aborted);
  assert.match(requests[2].url, /\?role_id=second%20role$/);
  await requests[2].send(second);
  await requests[1].send(first);
  await pending;
  assert.match(render(second).text, /工具权限仅对 Beta 生效/);
  assert.doesNotMatch(render(second).text, /Alpha|已保存/);
});

test("role mismatch on load or save removes the form and never retries a write", async () => {
  const { render, requests } = panel();
  render(first);
  await requests[0].send(second);
  assert.equal(render(first).save, undefined);
  render(second);
  await requests[1].send(second);
  const pending = render(second).save();
  await requests[2].send({}, 409);
  await pending;
  assert.equal(render(second).changes, 1);
  assert.equal(render(second).save, undefined);
  assert.equal(requests.length, 3);
});
