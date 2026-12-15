'use strict'

// One visible conversation with the installed official CLI. No API listener,
// credential handling, model selection, prompt rewriting or background prompts.
const childProcess = require('node:child_process')
const path = require('node:path')

const { t } = require('./ui-language.cjs')
const errors = new Set(['CLOSED', 'CANCELLED', 'BUSY', 'INPUT', 'DIRECTORY',
  'START', 'AUTH', 'PROTOCOL', 'EXIT', 'TIMEOUT', 'FAILED'])
function failure(code) {
  return Object.assign(new Error(t(code)), { code })
}

function spawnAgent(cwd) {
  // Use the installed executable directly. Never search a workspace for a binary,
  // start a shell, or forward the application's API keys and runtime overrides.
  const env = {}
  for (const key of [
    'LOCALAPPDATA', 'APPDATA', 'USERPROFILE', 'HOMEDRIVE', 'HOMEPATH', 'HOME',
    'TEMP', 'TMP', 'PATH', 'PATHEXT', 'SYSTEMROOT', 'SYSTEMDRIVE', 'WINDIR',
    'COMSPEC', 'PROGRAMDATA', 'PROGRAMFILES', 'PROGRAMFILES(X86)', 'LANG',
  ]) {
    if (process.env[key]) env[key] = process.env[key]
  }
  if (!env.LOCALAPPDATA || !path.win32.isAbsolute(env.LOCALAPPDATA)) throw failure('START')
  const executable = path.win32.join(env.LOCALAPPDATA, 'agy', 'bin', 'agy.exe')
  return childProcess.spawn(executable, ['acp', '--sandbox', '--include-default-customizations=false'], {
    cwd, env, shell: false, windowsHide: true, stdio: ['pipe', 'pipe', 'ignore'],
  })
}

class AgySession {
  constructor({ cwd, onText, onStatus = () => {} }) {
    if (typeof cwd !== 'string' || !path.isAbsolute(cwd)) throw failure('DIRECTORY')
    this.cwd = cwd
    this.onText = onText
    this.onStatus = onStatus
    this.nextId = 1
    this.closed = false
    this.busy = false
    this.cancelled = false
    this.child = null
    this.sessionId = null
    this.pending = null
  }

  // A language switch only needs a refreshed label, never a new ACP request.
  refreshStatus() {
    if (this.busy && !this.cancelled && !this.closed) {
      this.onStatus(t(this.sessionId ? 'agyWaiting' : 'agyConnecting'))
    }
  }

  async send(text) {
    if (this.closed) throw failure('CLOSED')
    if (this.busy) throw failure('BUSY')
    if (typeof text !== 'string' || !text.trim() || text.length > 32768) throw failure('INPUT')
    this.busy = true
    this.cancelled = false
    try {
      if (!this.sessionId) {
        this.refreshStatus()
        this._checkTurn()
        this._start()
        const info = await this._request('initialize', {
          protocolVersion: 1, clientCapabilities: {},
          clientInfo: { name: 'jikimao', title: t('name'), version: '1.0.0' },
        })
        this._checkTurn()
        if (info?.protocolVersion !== 1) throw failure('PROTOCOL')
        const session = await this._request('session/new', { cwd: this.cwd, mcpServers: [] })
        this._checkTurn()
        if (typeof session?.sessionId !== 'string' || !session.sessionId) throw failure('PROTOCOL')
        this.sessionId = session.sessionId
      }
      this.refreshStatus()
      this._checkTurn()
      const result = await this._request('session/prompt', {
        sessionId: this.sessionId, prompt: [{ type: 'text', text }],
      })
      this._checkTurn()
      if (result?.stopReason === 'cancelled') throw failure('CANCELLED')
      if (result?.stopReason !== 'end_turn') throw failure('FAILED')
      this.onStatus(t('agyDone'))
    } catch (err) {
      const code = this.cancelled ? 'CANCELLED'
        : errors.has(err?.code) ? err.code : 'FAILED'
      // Keep a session only after a confirmed end of the cancelled turn. A
      // transport error while cancelling must not carry over to the next turn.
      if (code !== 'CANCELLED' || err?.code !== 'CANCELLED') this._disconnect(code)
      throw failure(code)
    } finally {
      this.busy = false
    }
  }

  _checkTurn() {
    if (this.closed || this.cancelled) throw failure('CANCELLED')
  }

  _start() {
    try {
      const child = spawnAgent(this.cwd)
      this.child = child
      const fail = code => {
        if (this.child === child) this._disconnect(code)
      }
      child.on('error', () => fail('START'))
      child.once('close', () => fail('EXIT'))
      child.stdout.once('end', () => fail('EXIT'))
      child.stdin.on('error', () => fail('EXIT'))
      child.stdout.on('error', () => fail('EXIT'))
      child.stdout.setEncoding('utf8')
      let partial = ''
      child.stdout.on('data', chunk => {
        if (this.child !== child) return
        const lines = (partial + chunk).split('\n')
        partial = lines.pop()
        if (partial.length > 4 * 1024 * 1024) return fail('PROTOCOL')
        for (const line of lines) {
          if (this.child !== child) break
          if (!line.trim()) continue
          try {
            if (line.length > 4 * 1024 * 1024) return fail('PROTOCOL')
            this._receive(JSON.parse(line))
          } catch {
            return fail('PROTOCOL')
          }
        }
      })
    } catch {
      throw failure('START')
    }
  }

  _write(message) {
    try {
      this.child.stdin.write(JSON.stringify({ jsonrpc: '2.0', ...message }) + '\n')
    } catch {
      this._disconnect('EXIT')
    }
  }

  _request(method, params) {
    if (!this.child) throw failure('EXIT')
    return new Promise((resolve, reject) => {
      const id = this.nextId++
      const timeout = method === 'session/prompt' ? 180000 : 30000
      const timer = setTimeout(() => this._disconnect('TIMEOUT'), timeout)
      this.pending = { id, method, resolve, reject, timer }
      this._write({ id, method, params })
    })
  }

  _receive(message) {
    if (message?.jsonrpc !== '2.0') throw failure('PROTOCOL')
    const { id, method, params } = message
    const turn = this.pending
    const ours = this.sessionId && params?.sessionId === this.sessionId
    if (method !== undefined) {
      if (id !== undefined) {
        if (method === 'session/request_permission' && ours) {
          // Only choose a one-time rejection. Never persist a rule or select Allow.
          const deny = !this.cancelled && Array.isArray(params.options)
            && params.options.find(option => option?.kind === 'reject_once')
          const outcome = typeof deny?.optionId === 'string'
            ? { outcome: 'selected', optionId: deny.optionId } : { outcome: 'cancelled' }
          this._write({ id, result: { outcome } })
        } else {
          this._write({ id, error: { code: -32601, message: 'Method not found' } })
        }
        return
      }
      if (!ours || method !== 'session/update' || this.cancelled || turn?.method !== 'session/prompt') return
      const update = params.update
      if (update?.sessionUpdate === 'agent_message_chunk' && update.content?.type === 'text'
        && typeof update.content.text === 'string') this.onText(update.content.text)
      return
    }
    if (!turn || turn.id !== id) return
    this.pending = null
    clearTimeout(turn.timer)
    if (message.error) turn.reject(failure(message.error.code === -32000 ? 'AUTH' : 'FAILED'))
    else turn.resolve(message.result)
  }

  cancel() {
    if (!this.busy || this.cancelled) return
    this.cancelled = true
    if (this.pending?.method !== 'session/prompt') return this._disconnect('CANCELLED')
    clearTimeout(this.pending.timer)
    this.pending.timer = setTimeout(() => this._disconnect('CANCELLED'), 3000)
    this._write({ method: 'session/cancel', params: { sessionId: this.sessionId } })
  }

  _disconnect(code) {
    const child = this.child
    this.child = null
    this.sessionId = null
    if (this.pending) {
      clearTimeout(this.pending.timer)
      this.pending.reject(failure(code))
      this.pending = null
    }
    if (child) {
      try { child.stdin.end() } catch {}
      try { child.kill() } catch {}
    }
  }

  close() {
    this.closed = true
    this.cancel()
    this._disconnect('CLOSED')
  }
}

module.exports = { AgySession }
