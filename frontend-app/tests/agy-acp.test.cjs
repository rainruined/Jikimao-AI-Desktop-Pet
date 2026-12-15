'use strict'

const { test } = require('node:test')
const assert = require('node:assert/strict')
const childProcess = require('node:child_process')
const { EventEmitter } = require('node:events')
const { PassThrough } = require('node:stream')
const path = require('node:path')
const { AgySession } = require('../electron/agy-acp.cjs')

function fixture(t) {
  const previous = process.env.LOCALAPPDATA
  process.env.LOCALAPPDATA = 'C:\\Fixture\\Local'
  t.after(() => {
    if (previous === undefined) delete process.env.LOCALAPPDATA
    else process.env.LOCALAPPDATA = previous
  })
  const child = new EventEmitter()
  child.stdin = new PassThrough()
  child.stdout = new PassThrough()
  child.kill = t.mock.fn()
  const spawn = t.mock.method(childProcess, 'spawn', () => child)
  const requests = []
  child.stdin.on('data', line => requests.push(JSON.parse(line)))
  const text = []
  const status = []
  const cwd = path.resolve('mock workspace')
  const session = new AgySession({ cwd, onText: s => text.push(s), onStatus: s => status.push(s) })
  t.after(() => session.close())
  function frame(data) {
    return Buffer.from(JSON.stringify({ jsonrpc: '2.0', ...data }) + '\r\n')
  }
  function receive(data) {
    child.stdout.write(frame(data))
  }
  function update(value, sessionId = 'ours', sessionUpdate = 'agent_message_chunk') {
    return {
      method: 'session/update',
      params: { sessionId, update: { sessionUpdate, content: { type: 'text', text: value } } },
    }
  }
  async function handshake() {
    assert.equal(requests[0].method, 'initialize')
    assert.equal(requests[0].params.protocolVersion, 1)
    assert.deepEqual(requests[0].params.clientCapabilities, {})
    receive({ id: requests[0].id, result: { protocolVersion: 1 } })
    await Promise.resolve()
    assert.equal(requests[1].method, 'session/new')
    assert.deepEqual(requests[1].params, { cwd, mcpServers: [] })
    receive({ id: requests[1].id, result: { sessionId: 'ours' } })
    await Promise.resolve()
    assert.equal(requests[2].method, 'session/prompt')
  }
  return { session, spawn, child, requests, frame, receive, update, handshake, text, status }
}

test('lazy safe spawn, single active prompt, scoped UTF-8 deltas and session reuse', async t => {
  const f = fixture(t)
  assert.equal(f.spawn.mock.callCount(), 0)
  const input = '猫\n" & %PATH%'
  const first = f.session.send(input)
  await assert.rejects(f.session.send('parallel'), { code: 'BUSY' })
  await f.handshake()
  const [file, args, opts] = f.spawn.mock.calls[0].arguments
  assert.equal(file, 'C:\\Fixture\\Local\\agy\\bin\\agy.exe')
  assert.deepEqual(args, ['acp', '--sandbox', '--include-default-customizations=false'])
  assert.equal(opts.shell, false)
  assert.equal(opts.windowsHide, true)
  assert.deepEqual(opts.stdio, ['pipe', 'pipe', 'ignore'])
  assert.deepEqual(f.requests[2].params, { sessionId: 'ours', prompt: [{ type: 'text', text: input }] })
  f.receive(f.update('other', 'foreign'))
  f.receive(f.update('hidden', 'ours', 'agent_thought_chunk'))
  f.receive({ id: 500, result: { stopReason: 'end_turn' } })
  const data = Buffer.concat([f.frame(f.update('猫')), f.frame(f.update('！'))])
  const cut = data.indexOf('猫') + 1
  f.child.stdout.write(data.subarray(0, cut))
  f.child.stdout.write(data.subarray(cut))
  f.receive({ id: f.requests[2].id, result: { stopReason: 'end_turn' } })
  await first
  f.receive(f.update('late'))
  assert.deepEqual(f.text, ['猫', '！'])
  const second = f.session.send('second')
  assert.equal(f.requests[3].method, 'session/prompt')
  f.receive({ id: f.requests[3].id, result: { stopReason: 'end_turn' } })
  await second
  assert.equal(f.spawn.mock.callCount(), 1)
})

test('switching language mid-turn refreshes status without resending a prompt or changing a reply', async t => {
  const ui = require('../electron/ui-language.cjs')
  const initial = ui.language()
  t.after(() => ui.setLanguage(initial))
  const f = fixture(t)
  const turn = f.session.send('发送')
  ui.setLanguage('en')
  f.session.refreshStatus()
  assert.equal(f.status.at(-1), 'Connecting to Antigravity…')
  await f.handshake()
  ui.setLanguage('ja')
  f.session.refreshStatus()
  assert.equal(f.status.at(-1), 'Antigravity の返答を待っています…')
  f.receive(f.update('发送'))
  f.receive({ id: f.requests[2].id, result: { stopReason: 'end_turn' } })
  await turn
  ui.setLanguage('ko')
  f.session.refreshStatus()
  assert.equal(f.status.at(-1), '返答が完了しました')
  assert.equal(f.requests.length, 3)
  assert.deepEqual(f.text, ['发送'])
})

test('reject permissions and provide no local tools or authentication', async t => {
  const f = fixture(t)
  const turn = f.session.send('test')
  await f.handshake()
  const permission = {
    id: 'permission', method: 'session/request_permission',
    params: { sessionId: 'ours', options: [{ kind: 'allow_always', optionId: 'yes' }] },
  }
  f.receive(permission)
  assert.deepEqual(f.requests.at(-1).result.outcome, { outcome: 'cancelled' })
  permission.params.options.push({ kind: 'reject_once', optionId: 'no' })
  f.receive(permission)
  assert.deepEqual(f.requests.at(-1).result.outcome, { outcome: 'selected', optionId: 'no' })
  for (const method of ['terminal/create', 'fs/read_text_file', 'fs/write_text_file', 'authenticate']) {
    f.receive({ id: 'remote', method, params: { sessionId: 'ours' } })
    assert.equal(f.requests.at(-1).error.code, -32601)
  }
  f.receive({ id: f.requests[2].id, result: { stopReason: 'end_turn' } })
  await turn
})

test('cancel ignores late text and emits exactly one cancel notification', async t => {
  const f = fixture(t)
  const turn = f.session.send('test')
  await f.handshake()
  f.session.cancel()
  f.session.cancel()
  assert.equal(f.requests.length, 4)
  assert.deepEqual(f.requests[3], {
    jsonrpc: '2.0', method: 'session/cancel', params: { sessionId: 'ours' },
  })
  f.receive(f.update('discard'))
  f.receive({ id: f.requests[2].id, result: { stopReason: 'cancelled' } })
  await assert.rejects(turn, { code: 'CANCELLED' })
  assert.deepEqual(f.text, [])
  assert.equal(f.child.kill.mock.callCount(), 0)
})

test('cancel during startup and close are safe and never send a prompt', async t => {
  const f = fixture(t)
  const turn = f.session.send('test')
  f.session.cancel()
  await assert.rejects(turn, { code: 'CANCELLED' })
  f.session.close()
  f.session.close()
  await assert.rejects(f.session.send('test'), { code: 'CLOSED' })
  assert.equal(f.child.kill.mock.callCount(), 1)
  assert.equal(f.requests.length, 1)
})

for (const cancel of [false, true]) {
  test(cancel ? 'cancel timeout terminates child' : 'prompt timeout terminates child', async t => {
    t.mock.timers.enable({ apis: ['setTimeout'] })
    const f = fixture(t)
    const turn = f.session.send('test')
    await f.handshake()
    if (cancel) f.session.cancel()
    t.mock.timers.tick(cancel ? 3001 : 180001)
    await assert.rejects(turn, { code: cancel ? 'CANCELLED' : 'TIMEOUT' })
    assert.equal(f.child.kill.mock.callCount(), 1)
  })
}

test('authentication errors are sanitized and never trigger automatic login', async t => {
  const f = fixture(t)
  const turn = f.session.send('test')
  f.receive({ id: 1, error: { code: -32000, message: 'PRIVATE_ERROR' } })
  await assert.rejects(turn, err => err.code === 'AUTH' && !err.message.includes('PRIVATE_ERROR'))
  assert.equal(f.requests.length, 1)
  assert.ok(f.status.every(message => !message.includes('PRIVATE_ERROR')))
})

test('invalid text, malformed output and abrupt disconnect do not leak data', async t => {
  const f = fixture(t)
  await assert.rejects(f.session.send(' '), { code: 'INPUT' })
  assert.equal(f.spawn.mock.callCount(), 0)
  const turn = f.session.send('test')
  f.child.stdout.write('PRIVATE_ERROR\n')
  f.child.emit('close')
  await assert.rejects(turn, err => err.code === 'PROTOCOL' && !err.message.includes('PRIVATE_ERROR'))
  assert.deepEqual(f.text, [])
})

test('unexpected process termination rejects an active request', async t => {
  const f = fixture(t)
  const turn = f.session.send('test')
  await f.handshake()
  f.child.emit('close')
  await assert.rejects(turn, { code: 'EXIT' })
})

test('a failed cancel acknowledgment discards the session without retry', async t => {
  const f = fixture(t)
  const turn = f.session.send('test')
  await f.handshake()
  f.session.cancel()
  f.receive({ id: f.requests[2].id, error: { code: -32603, message: 'PRIVATE_ERROR' } })
  await assert.rejects(turn, { code: 'CANCELLED' })
  assert.equal(f.child.kill.mock.callCount(), 1)
  assert.equal(f.requests.length, 4)
})

test('reject an incompatible ACP version before forwarding input', async t => {
  const f = fixture(t)
  const turn = f.session.send('test')
  f.receive({ id: f.requests[0].id, result: { protocolVersion: 2 } })
  await assert.rejects(turn, { code: 'PROTOCOL' })
  assert.equal(f.requests.length, 1)
  assert.equal(f.child.kill.mock.callCount(), 1)
})
