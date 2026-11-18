// Hermes's desktop interface in a browser, on NativeCluster.
//
// Hermes's desktop app is this same web interface inside Electron, which
// hands the page a bridge (window.hermesDesktop) to its backend and to the
// Mac. On NativeCluster the backend is the Hermes server behind this page's
// own origin, and the Mac's side is the browser's: this file is that bridge.
// The backend's address, socket and token are this origin's (NativeCluster's
// gate adds the token; the page never holds it). What only a desktop window
// can do (other windows, the tray, SSH hosts, local folders, the pet) answers
// that it is not available here, and the interface goes on without it.
;(function () {
  'use strict'
  var BASE = (window.__NC_BASE__ || '').replace(/\/+$/, '')
  var ORIGIN = location.origin + BASE
  var WS = ORIGIN.replace(/^http/, 'ws') + '/api/ws'
  // What a call of a desktop-only part answers: nothing, which the interface
  // reads as "none here" (its code asks `x?.y` of these).
  var NOT_HERE = undefined
  var noop = function () {}
  var mcpWaits = {}
  var listen = function () {
    return noop
  }

  // A person's message is a turn of their own in NativeCluster's line. The
  // host lets work wait in the people's lane while the request that started
  // it may last (its 20-minute turn), and the chat's socket is one request
  // that stays open for hours: work the window started more than twenty
  // minutes after the socket opened waited behind people, placed like
  // background work (2026-11-17: the 16:35 message of a window opened at
  // 15:52 went to a slow laptop in the background lane). So each message the
  // window sends, and each answer the person gives a running turn, is first
  // its own request, POST /nc/turn naming its conversation (nc_main.py's
  // Front), and goes on the socket once that request is answered, in the
  // order the interface sent its frames.
  var TURN_METHODS = {}
  ;[
    'prompt.submit', 'prompt.background', 'prompt.btw', 'prompt.steer_queued',
    'prompt.replace_queued', 'session.steer', 'slash.exec', 'command.dispatch',
    'approval.respond', 'clarify.respond'
  ].forEach(function (m) { TURN_METHODS[m] = true })
  var CONVERSATION_ID = /^[A-Za-z0-9_.:-]{1,80}$/
  // A turn's request that has not been answered by then lets its frame go
  // anyway: the message is never held back for it.
  var TURN_WAIT_MS = 5000

  function frameOf(data) {
    if (typeof data !== 'string' || data.indexOf('"method"') < 0) return null
    try {
      var m = JSON.parse(data)
      return m && typeof m === 'object' && typeof m.method === 'string' ? m : null
    } catch (e) {
      return null
    }
  }

  function turnConversation(frame) {
    if (!frame || !TURN_METHODS[frame.method]) return null
    var sid = frame.params && frame.params.session_id
    return typeof sid === 'string' && CONVERSATION_ID.test(sid) ? sid : ''
  }

  function startTurn(conversation) {
    var ctl = typeof AbortController === 'function' ? new AbortController() : null
    var timer = ctl ? setTimeout(function () { ctl.abort() }, TURN_WAIT_MS) : null
    var init = {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ conversation: conversation }),
      credentials: 'same-origin'
    }
    if (ctl) init.signal = ctl.signal
    var done = function () {
      if (timer) clearTimeout(timer)
    }
    return fetch(BASE + '/nc/turn', init).then(done, done)
  }

  // A message is never sent into nothing (2026-11-17: twice between 17:20
  // and 17:25 a message sent in a new chat never reached Hermes, and the
  // window said nothing). Hermes acknowledges a prompt.submit as soon as it
  // has taken the message in; one not acknowledged within SUBMIT_ACK_MS is
  // said so, with Try again, which reconnects the chat's socket: the
  // interface then sends the message again on the new one, as it does after
  // any lost connection, and Hermes takes a message it already has only
  // once (its submission_id). A message that cannot go because the socket
  // has closed is said so too; the interface sends it again as it
  // reconnects.
  var SUBMIT_ACK_MS = window.__NC_SUBMIT_ACK_MS__ || 15000
  var NOTICE_ID = 'nc-send-notice'

  function notice(text, action) {
    var doc = window.document
    if (!doc || !doc.body) return
    var old = doc.getElementById(NOTICE_ID)
    if (old) old.remove()
    if (!text) return
    var box = doc.createElement('div')
    box.setAttribute('id', NOTICE_ID)
    box.setAttribute('role', 'alert')
    box.style.cssText = 'position:fixed;left:50%;bottom:24px;transform:translateX(-50%);z-index:2147483647;' +
      'max-width:min(560px,calc(100vw - 32px));display:flex;gap:12px;align-items:center;padding:10px 14px;' +
      'border-radius:10px;background:#2b2b2b;color:#fff;font:14px/1.4 -apple-system,system-ui,sans-serif;' +
      'box-shadow:0 6px 24px rgba(0,0,0,.25)'
    doc.body.appendChild(box)
    var words = doc.createElement('span')
    words.textContent = text
    box.appendChild(words)
    if (action) {
      var button = doc.createElement('button')
      button.textContent = action.label
      button.style.cssText = 'flex:none;padding:4px 10px;border-radius:6px;border:0;background:#fff;color:#2b2b2b;' +
        'font:inherit;cursor:pointer'
      button.addEventListener('click', function () {
        notice('')
        action.run()
      })
      box.appendChild(button)
    }
  }

  // The chat's socket, as the interface opens it: its frames go out in the
  // order it sent them, each turn's after its request, and each message it
  // sends is acknowledged or said not to be.
  function watchSocket(ws) {
    var nativeSend = ws.send
    var queue = []
    var waiting = {}
    var unanswered = function () {
      for (var id in waiting) return true
      return false
    }
    var settle = function (id) {
      if (!(id in waiting)) return
      clearTimeout(waiting[id])
      delete waiting[id]
      if (!unanswered()) notice('')
    }
    var watch = function (frame) {
      if (!frame || frame.method !== 'prompt.submit' || frame.id === undefined || frame.id === null) return
      var id = String(frame.id)
      clearTimeout(waiting[id])
      waiting[id] = setTimeout(function () {
        if (!(id in waiting) || ws.readyState !== 1) return
        notice('Hermes has not received your message yet.', {
          label: 'Try again',
          run: function () { ws.close(4000, 'message not acknowledged') }
        })
      }, SUBMIT_ACK_MS)
    }
    var send = function (data) {
      var frame = frameOf(data)
      if (ws.readyState !== 1 && turnConversation(frame) !== null) {
        notice('Hermes lost its connection as your message was sent. It is sent again as Hermes reconnects.')
        return
      }
      watch(frame)
      return nativeSend.call(ws, data)
    }
    var flush = function () {
      while (queue.length && queue[0].ready) send(queue.shift().data)
    }
    ws.addEventListener('message', function (e) {
      if (!unanswered() || typeof e.data !== 'string') return
      try {
        var m = JSON.parse(e.data)
        if (m && m.id !== undefined && m.id !== null && ('result' in m || 'error' in m)) settle(String(m.id))
      } catch (err) {}
    })
    ws.addEventListener('close', function () {
      for (var id in waiting) clearTimeout(waiting[id])
      waiting = {}
    })
    ws.send = function (data) {
      var conversation = turnConversation(frameOf(data))
      if (conversation === null && !queue.length) return send(data)
      var item = { data: data, ready: conversation === null }
      queue.push(item)
      if (conversation === null) return flush()
      startTurn(conversation).then(function () {
        item.ready = true
        flush()
      })
    }
    return ws
  }

  var NativeWebSocket = window.WebSocket
  if (typeof NativeWebSocket === 'function') {
    var isChatSocket = function (url) {
      try {
        var u = new URL(String(url), location.href)
        return u.host === location.host && u.pathname === BASE + '/api/ws'
      } catch (e) {
        return false
      }
    }
    var ChatAwareWebSocket = function WebSocket(url, protocols) {
      var ws = arguments.length > 1 ? new NativeWebSocket(url, protocols) : new NativeWebSocket(url)
      return isChatSocket(url) ? watchSocket(ws) : ws
    }
    ChatAwareWebSocket.prototype = NativeWebSocket.prototype
    ;['CONNECTING', 'OPEN', 'CLOSING', 'CLOSED'].forEach(function (k) {
      ChatAwareWebSocket[k] = NativeWebSocket[k]
    })
    window.WebSocket = ChatAwareWebSocket
  }

  // Hermes 0.22 reaches its own gateway natively: a chat socket names a dial
  // and a one-use ticket, which the desktop app mints on the gateway's private
  // socket. Here NativeCluster's side of this origin mints the real one for
  // each socket (nc_main.py's Front), in place of this placeholder.
  var nativeDial = function () {
    var id = typeof crypto !== 'undefined' && crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random()
    return WS + '?native_dial=' + encodeURIComponent(id) + '&ticket=nativecluster'
  }
  var connection = {
    baseUrl: ORIGIN,
    token: '',
    wsUrl: WS + '?native_dial=unminted',
    authMode: 'native',
    isFullscreen: false,
    isMaximized: false,
    mode: 'local',
    source: 'local',
    nativeOverlayWidth: 0,
    customWindowControls: false,
    logs: []
  }
  // Hermes is installed already: no first-run install to show.
  var installed = {
    active: false,
    manifest: null,
    stages: {},
    error: null,
    log: [],
    startedAt: null,
    completedAt: null,
    setupChoice: null,
    unsupportedPlatform: null
  }
  var bootDone = {
    error: null,
    fakeMode: false,
    message: 'Hermes is ready',
    phase: 'ready',
    progress: 1,
    running: false,
    retryable: false,
    timestamp: Date.now()
  }

  // Hermes's desktop app names a call's profile in its path where the gateway
  // takes only a named one (electron/connection-config.ts's
  // pathWithProfileScope): every route of a job's (its runs, pause, run now,
  // edit, delete; hermes_cli/dashboard_auth/native_http.py). Here there is one
  // profile, the person's own.
  // Its lists across every profile (Artifacts, the command palette's
  // conversations: profile=all) are the person's one profile here, which the
  // gateway answers for (it refuses "all" to a profile's own ticket:
  // profile_scope_mismatch).
  function scopedPath(req) {
    var path = req.path || ''
    var own = encodeURIComponent(req.profile || 'default')
    if (/^\/api\/profiles\/(sessions|sessions\/sidebar|projects\/tree)(\?|$)/.test(path)) {
      return path.replace(/([?&](?:profile|recents_profile)=)(?:all|__all__)(?=&|#|$)/g, '$1' + own)
    }
    if (!/^\/api\/cron\/jobs(\/|\?|$)/.test(path) || /[?&]profile=/.test(path)) return path
    return path + (path.indexOf('?') < 0 ? '?' : '&') + 'profile=' + own
  }

  // REST calls go to the Hermes server through this origin.
  function api(req) {
    var init = { method: req.method || (req.body !== undefined || req.upload ? 'POST' : 'GET'), headers: {} }
    if (req.upload) {
      var fd = new FormData()
      fd.append('file', new Blob([req.upload.bytes], { type: req.upload.contentType || 'application/octet-stream' }), req.upload.filename)
      init.body = fd
    } else if (req.body !== undefined) {
      init.headers['Content-Type'] = 'application/json'
      init.body = JSON.stringify(req.body)
    }
    var ctl = typeof AbortController === 'function' ? new AbortController() : null
    var timer = ctl && req.timeoutMs ? setTimeout(function () { ctl.abort() }, req.timeoutMs) : null
    if (ctl) init.signal = ctl.signal
    return fetch(BASE + scopedPath(req), init).then(function (r) {
      return r.text().then(function (text) {
        var data
        try {
          data = text ? JSON.parse(text) : null
        } catch (e) {
          data = text
        }
        if (!r.ok) {
          var why = (data && (data.detail || data.error || data.message)) || r.statusText || 'HTTP ' + r.status
          var err = new Error(typeof why === 'string' ? why : JSON.stringify(why))
          err.status = r.status
          err.body = data
          throw err
        }
        return data
      })
    }).finally(function () {
      if (timer) clearTimeout(timer)
    })
  }

  function notify(n) {
    try {
      if (!('Notification' in window)) return Promise.resolve(false)
      var show = function () {
        new Notification((n && n.title) || 'Hermes', { body: (n && (n.body || n.subtitle)) || '' })
        return true
      }
      if (Notification.permission === 'granted') return Promise.resolve(show())
      if (Notification.permission === 'denied') return Promise.resolve(false)
      return Notification.requestPermission().then(function (p) { return p === 'granted' && show() })
    } catch (e) {
      return Promise.resolve(false)
    }
  }

  var impl = {
    glassSupported: false,
    translucencySupported: false,
    localModelsEnabled: false,
    // A fresh install's first run is the backend's to know (onboarding.state),
    // and a person's look is read from the backend once it answers.
    assumeFreshInstall: false,
    localSkin: null,
    // Its models are the group's: the model menus list those alone, and
    // offer no other provider (lib/native-cluster.ts).
    nativeCluster: true,
    getConnection: function () { return Promise.resolve(connection) },
    getConnectionFor: function () { return Promise.resolve(connection) },
    getGatewayWsUrl: function () { return Promise.resolve({ ok: true, wsUrl: nativeDial() }) },
    getGatewayWsUrlFor: function () { return Promise.resolve({ ok: true, wsUrl: nativeDial() }) },
    // The terminal panel's terminals: each a shell in a terminal of Hermes's
    // own process, over a socket to this origin (nc_main.py's /nc/terminal),
    // which NativeCluster lets it open only when the group allowed it.
    terminal: terminalApi(),
    // A folder the backend works in is the backend's to check; here every one
    // is already its person's own (Files, and what they open there).
    sanitizeWorkspaceCwd: function (cwd) { return Promise.resolve({ cwd: cwd, sanitized: false }) },
    getProfileRoutes: function () { return Promise.resolve([]) },
    revalidateConnection: function () { return Promise.resolve({ ok: true, rebuilt: false }) },
    touchBackend: function () { return Promise.resolve({ ok: true }) },
    getPoolLimits: function () { return Promise.resolve({ maxBackends: 1, idleMs: 0 }) },
    setPoolLimits: function () { return Promise.resolve({ ok: false, limits: { maxBackends: 1, idleMs: 0 } }) },
    getBootProgress: function () { return Promise.resolve(bootDone) },
    onBootProgress: function (cb) {
      setTimeout(function () { cb(bootDone) }, 0)
      return noop
    },
    claimAmbientCue: function () { return Promise.resolve(true) },
    getBootstrapState: function () { return Promise.resolve(installed) },
    onBootstrapEvent: listen,
    getAgentRoster: function () {
      return Promise.resolve({ agents: [], sources: [{ connectionId: 'local', label: 'NativeCluster', kind: 'local', reachable: true }] })
    },
    // No registry of connections: one backend, this origin's, as a Desktop from
    // before connections had one (store/connection-registry-state.ts), so every
    // session is that backend's (session-owner-resolution.ts).
    settings: {
      getDefaultProjectDir: function () { return Promise.resolve({ defaultLabel: 'Hermes', dir: null, resolvedCwd: '' }) },
      pickDefaultProjectDir: function () { return Promise.resolve({ canceled: true, dir: null }) },
      setDefaultProjectDir: function () { return Promise.resolve({ dir: null }) }
    },
    zoom: {
      get: function () { return Promise.resolve({ level: 0, percent: 100 }) },
      factor: function () { return 1 },
      set: function () { return Promise.resolve({ level: 0, percent: 100 }) },
      onChanged: listen
    },
    themes: {
      fetchMarketplace: function () { return Promise.reject(new Error('not available in NativeCluster')) },
      searchMarketplace: function () { return Promise.resolve([]) }
    },
    dataUrlReadMax: {
      get: function () { return Promise.resolve({ defaultMaxMb: 25, maxBytes: 25 << 20, maxMb: 25 }) },
      set: function () { return Promise.resolve({ defaultMaxMb: 25, maxBytes: 25 << 20, maxMb: 25 }) }
    },
    windowControls: { custom: false, minimize: noop, toggleMaximize: noop, close: noop },
    profile: {
      getDefault: function () { return Promise.resolve(null) },
      setDefault: function (route) { return Promise.resolve(route) },
      onDefaultChanged: listen,
      get: function () { return Promise.resolve({ profile: null }) },
      remember: function () { return Promise.resolve({ profile: null }) },
      set: function () { return Promise.resolve({ profile: null }) }
    },
    api: api,
    notify: notify,
    // An MCP server's sign-in comes back to this origin, to Hermes's own
    // callback route, which finds the sign-in by its state and completes it:
    // nothing listens anywhere else (the sandbox lets nothing), and nothing
    // is relayed, so wait only ends when the interface lets go of it.
    mcpOauth: {
      listen: function () {
        var id = 'nc-' + Date.now().toString(36) + Math.random().toString(36).slice(2)
        return Promise.resolve({ id: id, redirectUri: ORIGIN + '/api/mcp/oauth/callback/_session' })
      },
      wait: function (id) {
        return new Promise(function (resolve) { mcpWaits[id] = resolve })
      },
      cancel: function (id) {
        var done = mcpWaits[id]
        delete mcpWaits[id]
        if (done) done({})
        return Promise.resolve(true)
      }
    },
    openExternal: function (url) {
      window.open(url, '_blank', 'noopener')
      return Promise.resolve(true)
    },
    openPreviewInBrowser: function (url) {
      window.open(url, '_blank', 'noopener')
      return Promise.resolve(true)
    },
    writeClipboard: function (text) {
      return navigator.clipboard.writeText(String(text)).then(function () { return true }, function () { return false })
    },
    readClipboard: function () {
      return navigator.clipboard.readText().catch(function () { return '' })
    },
    getRecentLogs: function () { return Promise.resolve([]) },
    reportRendererError: noop,
    setActiveWork: noop,
    setTitleBarTheme: noop,
    setNativeTheme: noop,
    setTranslucency: noop,
    setKeepAwake: noop,
    setPreviewShortcutActive: noop,
    setActiveConnectionRoute: noop,
    signalDeepLinkReady: function () { return Promise.resolve(true) }
  }

  function terminalApi() {
    var terms = {}
    var send = function (t, m) {
      if (t && t.ws.readyState === 1) {
        t.ws.send(JSON.stringify(m))
        return true
      }
      return false
    }
    return {
      start: function (opts) {
        opts = opts || {}
        var q = '?cols=' + (opts.cols || 80) + '&rows=' + (opts.rows || 24) +
          (opts.cwd ? '&cwd=' + encodeURIComponent(opts.cwd) : '')
        var ws = new WebSocket(ORIGIN.replace(/^http/, 'ws') + '/nc/terminal' + q)
        var t = { ws: ws, data: [], exit: [], early: [], exited: null }
        return new Promise(function (resolve, reject) {
          var ended = function (how) {
            if (t.exited) return
            t.exited = how
            t.exit.slice().forEach(function (cb) { cb(how) })
          }
          ws.onmessage = function (e) {
            var m
            try { m = JSON.parse(e.data) } catch (err) { return }
            if (m.type === 'started') {
              t.id = m.id
              terms[m.id] = t
              resolve({ id: m.id, cwd: m.cwd, shell: m.shell })
            } else if (m.type === 'data') {
              if (t.data.length) t.data.forEach(function (cb) { cb(m.data) })
              else t.early.push(m.data)
            } else if (m.type === 'exit') {
              ended({ code: m.code, signal: m.signal })
            } else if (m.type === 'error') {
              reject(new Error(m.message))
            }
          }
          ws.onerror = function () { if (!t.id) reject(new Error('The terminal could not start.')) }
          ws.onclose = function () {
            if (!t.id) reject(new Error('The terminal could not start.'))
            else ended({ code: null, signal: null })
          }
        })
      },
      attach: function (id) { return Promise.resolve(Boolean(terms[id])) },
      cwd: function () { return Promise.resolve(null) },
      onData: function (id, cb) {
        var t = terms[id]
        if (!t) return noop
        t.data.push(cb)
        var early = t.early.splice(0)
        early.forEach(function (d) { cb(d) })
        return function () { t.data = t.data.filter(function (x) { return x !== cb }) }
      },
      onExit: function (id, cb) {
        var t = terms[id]
        if (!t) return noop
        t.exit.push(cb)
        if (t.exited) cb(t.exited)
        return function () { t.exit = t.exit.filter(function (x) { return x !== cb }) }
      },
      resize: function (id, size) {
        return Promise.resolve(send(terms[id], { type: 'resize', cols: size.cols, rows: size.rows }))
      },
      write: function (id, data) { return Promise.resolve(send(terms[id], { type: 'input', data: data })) },
      dispose: function (id) {
        var t = terms[id]
        delete terms[id]
        if (t) t.ws.close()
        return Promise.resolve(Boolean(t))
      }
    }
  }

  // What Hermes's interface counts on the desktop app to have (the members
  // apps/desktop/src/global.d.ts declares required, Hermes 0.22.5). One of
  // these this bridge does not carry answers NOT_HERE; any other member it
  // does not carry is absent, as in a browser, so the interface takes its
  // own way without it (an image draft's journal in the page's storage, say).
  var REQUIRED = {}
  ;[
    'getConnection', 'getProfileRoutes', 'revalidateConnection',
    'getGatewayWsUrl', 'openSessionWindow', 'openSessionInTerminal',
    'openWindow', 'openBrowserWindow', 'onBrowserPopoutClosed',
    'claimAmbientCue', 'windowControls', 'petOverlay', 'quickEntry',
    'getBootProgress', 'getConnectionConfig', 'saveConnectionConfig',
    'applyConnectionConfig', 'testConnectionConfig',
    'getSecretStorageEncryption', 'setSecretStorageEncryption', 'sshConfigHosts', 'sshResolveHost', 'probeConnectionConfig',
    'oauthLoginConnectionConfig', 'oauthLogoutConnectionConfig', 'cloud',
    'profile', 'api', 'notify', 'requestMicrophoneAccess', 'readFileDataUrl',
    'readFileText', 'selectPaths', 'writeClipboard', 'readClipboard',
    'saveImageFromUrl', 'saveImageBuffer', 'savePastedText',
    'saveClipboardImage', 'getPathForFile', 'normalizePreviewTarget',
    'watchPreviewFile', 'stopPreviewFileWatch', 'openExternal',
    'fetchLinkTitle', 'sanitizeWorkspaceCwd', 'settings', 'revealLogs',
    'getRecentLogs', 'readDir', 'terminal', 'onPreviewFileChanged',
    'onBackendExit', 'onBootProgress', 'getBootstrapState',
    'continueBootstrapLocal', 'resetBootstrap', 'updateHold', 'repairBootstrap',
    'cancelBootstrap', 'onBootstrapEvent', 'getVersion', 'getSyncStatus',
    'updates', 'uninstall', 'themes', 'findInPage', 'stopFindInPage',
    'onFoundInPage', 'onOpenFindBarRequested'
  ].forEach(function (k) { REQUIRED[k] = true })

  // A required member's stand-in: a listener's registration returns its
  // removal; a call answers NOT_HERE; a group of calls is more of the same.
  function stub(name) {
    var fn = function () {}
    return new Proxy(fn, {
      get: function (t, k) {
        if (k === 'then' || typeof k === 'symbol') return undefined
        return stub(name + '.' + String(k))
      },
      apply: function (t, self, args) {
        for (var i = 0; i < args.length; i++) {
          if (typeof args[i] === 'function') return noop
        }
        return Promise.resolve(NOT_HERE)
      }
    })
  }

  window.hermesDesktop = new Proxy(impl, {
    get: function (t, k) {
      if (k in t) return t[k]
      if (typeof k !== 'string' || !REQUIRED[k]) return undefined
      if (/^on[A-Z]/.test(k)) return listen
      return stub(k)
    }
  })
})()
