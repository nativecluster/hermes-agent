// Hermes's window, for the end-to-end tests: nc-bridge.js loaded as the page
// loads it (window.hermesDesktop, the page's WebSocket and fetch), served from
// the test's front, doing what Hermes's interface does on the bridge: it opens
// the chat's socket at the address the bridge gives and sends its JSON-RPC
// frames there. The test drives it one JSON line at a time on stdin; each
// answer is one JSON line on stdout.
//
//   node window.js <nc-bridge.js> <the front's origin>
'use strict'

const [bridgePath, origin] = process.argv.slice(2)
globalThis.window = globalThis
globalThis.location = new URL(origin + '/')
globalThis.__NC_BASE__ = ''
if (process.env.NC_SUBMIT_ACK_MS) globalThis.__NC_SUBMIT_ACK_MS__ = Number(process.env.NC_SUBMIT_ACK_MS)
// A page's fetch takes an address relative to the page; node's takes whole ones.
const nodeFetch = globalThis.fetch
globalThis.fetch = (input, init) => nodeFetch(typeof input === 'string' ? new URL(input, location.href).href : input, init)

// The page's body, as far as the bridge writes to it: what it shows the person.
function element(tag) {
  const el = {
    tagName: tag.toUpperCase(),
    children: [],
    attributes: {},
    style: {},
    textContent: '',
    listeners: {},
    parentNode: null,
    appendChild(child) { child.parentNode = el; el.children.push(child); return child },
    removeChild(child) { el.children = el.children.filter(c => c !== child); child.parentNode = null; return child },
    remove() { if (el.parentNode) el.parentNode.removeChild(el) },
    setAttribute(k, v) { el.attributes[k] = String(v) },
    getAttribute(k) { return el.attributes[k] },
    addEventListener(type, fn) { (el.listeners[type] = el.listeners[type] || []).push(fn) },
    click() {
      if (el.tagName === 'INPUT' && el.attributes.type === 'file') return openPanel(el)
      ;(el.listeners.click || []).forEach(fn => fn({ preventDefault() {} }))
    }
  }
  return el
}

// The Mac's open panel, which the window opens for a page's file input: it
// picks what the test chose (choose), or is cancelled.
let chosen = 'cancel'
function fileOf(spec) {
  const bytes = spec.b64 ? Buffer.from(spec.b64, 'base64') : Buffer.from(spec.text || '')
  const f = new File([bytes], spec.name, { type: spec.type || '' })
  if (spec.relative) Object.defineProperty(f, 'webkitRelativePath', { value: spec.relative })
  return f
}
function openPanel(input) {
  const picked = chosen
  chosen = 'cancel'
  setTimeout(() => {
    if (picked === 'cancel') return (input.listeners.cancel || []).forEach(fn => fn({}))
    input.files = picked.map(fileOf)
    ;(input.listeners.change || []).forEach(fn => fn({}))
  }, 5)
}
const body = element('body')
globalThis.document = {
  body,
  readyState: 'complete',
  createElement: element,
  getElementById(id) { return find(body, e => e.attributes.id === id) },
  addEventListener() {}
}
function find(el, pred) {
  if (pred(el)) return el
  for (const c of el.children) {
    const hit = find(c, pred)
    if (hit) return hit
  }
  return null
}
function texts(el) {
  return [el.textContent, ...el.children.map(texts)].filter(Boolean).join(' ').trim()
}

require(bridgePath)

let ws = null
let nextId = 1
const pending = new Map()
const events = []
const waiters = []

function out(obj) { process.stdout.write(JSON.stringify(obj) + '\n') }

function onFrame(raw) {
  let msg
  try { msg = JSON.parse(raw) } catch (e) { return }
  if (msg && msg.id !== undefined && pending.has(msg.id) && ('result' in msg || 'error' in msg)) {
    const done = pending.get(msg.id)
    pending.delete(msg.id)
    done(msg)
    return
  }
  events.push(msg)
  for (const w of waiters.slice()) w()
}

async function open() {
  const { wsUrl } = await window.hermesDesktop.getGatewayWsUrl()
  ws = new window.WebSocket(wsUrl, ['hermes-gateway-v1'])
  ws.addEventListener('message', e => onFrame(typeof e.data === 'string' ? e.data : Buffer.from(e.data).toString()))
  ws.addEventListener('close', () => {
    for (const [id, done] of pending) done({ id, error: { code: -1, message: 'Hermes gateway connection closed' } })
    pending.clear()
  })
  await new Promise((resolve, reject) => {
    ws.addEventListener('open', resolve, { once: true })
    ws.addEventListener('error', () => reject(new Error('the chat socket did not open')), { once: true })
  })
  return { open: true, instance: ws instanceof window.WebSocket }
}

function call(method, params, timeoutMs) {
  const id = nextId++
  return new Promise(resolve => {
    const timer = setTimeout(() => {
      pending.delete(id)
      resolve({ id, timeout: true })
    }, timeoutMs || 60000)
    pending.set(id, msg => {
      clearTimeout(timer)
      resolve(msg)
    })
    ws.send(JSON.stringify({ jsonrpc: '2.0', id, method, params: params || {} }))
  })
}

function waitEvent(type, sessionId, timeoutMs) {
  const match = m => m && m.params && m.params.type === type && (!sessionId || m.params.session_id === sessionId)
  return new Promise(resolve => {
    let i = 0
    const look = () => {
      for (; i < events.length; i++) {
        if (match(events[i])) {
          const hit = events[i]
          events.splice(i, 1)
          cleanup()
          resolve({ event: hit })
          return true
        }
      }
      return false
    }
    const timer = setTimeout(() => { cleanup(); resolve({ timeout: true }) }, timeoutMs || 60000)
    const cleanup = () => {
      clearTimeout(timer)
      const k = waiters.indexOf(look)
      if (k >= 0) waiters.splice(k, 1)
    }
    if (!look()) waiters.push(look)
  })
}

const ops = {
  open: () => open(),
  call: c => call(c.method, c.params, c.timeout_ms),
  // Sends a request without waiting for its answer (answer() reads it).
  send: c => {
    const id = nextId++
    const answered = new Promise(resolve => pending.set(id, resolve))
    ops._answers = ops._answers || new Map()
    ops._answers.set(id, answered)
    ws.send(JSON.stringify({ jsonrpc: '2.0', id, method: c.method, params: c.params || {} }))
    return { id }
  },
  answer: async c => {
    const answered = ops._answers.get(c.id)
    const timeout = new Promise(resolve => setTimeout(() => resolve({ id: c.id, timeout: true }), c.timeout_ms || 60000))
    return Promise.race([answered, timeout])
  },
  wait_event: c => waitEvent(c.type, c.session_id, c.timeout_ms),
  close: () => { ws.close(); return { closed: true } },
  state: () => ({ readyState: ws ? ws.readyState : null }),
  page: () => ({ text: texts(body), notices: body.children.length }),
  click: c => {
    const el = find(body, e => e.tagName === 'BUTTON' && e.textContent === c.label)
    if (!el) return { clicked: false }
    el.click()
    return { clicked: true }
  },
  sleep: c => new Promise(resolve => setTimeout(() => resolve({ slept: c.ms }), c.ms)),
  // What the open panel picks next: files ({name, text | b64, type, relative}), or 'cancel'.
  choose: c => { chosen = c.files; return { chosen: true } },
  // One of the bridge's members, as the interface calls it (a {file} argument is a File).
  bridge: async c => {
    const args = (c.args || []).map(a => (a && a.file ? fileOf(a.file) : a))
    const result = await window.hermesDesktop[c.member](...args)
    return { result: result === undefined ? null : result }
  }
}

const readline = require('readline')
const rl = readline.createInterface({ input: process.stdin })
let chain = Promise.resolve()
rl.on('line', line => {
  chain = chain.then(async () => {
    let cmd
    try { cmd = JSON.parse(line) } catch (e) { return out({ error: 'not JSON' }) }
    try {
      out(await ops[cmd.op](cmd))
    } catch (e) {
      out({ error: String((e && e.message) || e) })
    }
  })
})
rl.on('close', () => chain.then(() => process.exit(0)))
