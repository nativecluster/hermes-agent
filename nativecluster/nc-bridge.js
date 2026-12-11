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

  // A notice at the foot of the window, or at its top: its id names it, each
  // replacing its own last one (the file pickers' words, nc-attach).
  var NOTICE_ID = 'nc-notice'

  // A notice at the foot of the window, or at its top (atTop, as the
  // interface's own error notices: clear of the message box): the send's
  // (NOTICE_ID) or another's (id), each replacing its own last one; empty
  // text takes it away. Its box.
  function notice(text, action, id, atTop) {
    id = id || NOTICE_ID
    var doc = window.document
    if (!doc || !doc.body) return
    var old = doc.getElementById(id)
    if (old) old.remove()
    if (!text) return
    var box = doc.createElement('div')
    box.setAttribute('id', id)
    box.setAttribute('role', 'alert')
    box.style.cssText = 'position:fixed;left:50%;' + (atTop ? 'top:56px' : 'bottom:24px') + ';transform:translateX(-50%);z-index:2147483647;' +
      'max-width:min(560px,calc(100vw - 32px));display:flex;gap:12px;align-items:center;padding:10px 14px;' +
      'border-radius:10px;background:#2b2b2b;color:#fff;font:14px/1.4 -apple-system,system-ui,sans-serif;' +
      'box-shadow:0 6px 24px rgba(0,0,0,.25);white-space:pre-line'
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
        notice('', null, id, atTop)
        action.run()
      })
      box.appendChild(button)
    }
    return box
  }

  // The chat's socket, as the interface opens it: its frames go out in the
  // order it sent them, each turn's after its request. Whether a message
  // reached Hermes is the interface's to know and to say: it waits for
  // Hermes's receipt, sends the message again until Hermes has it, and says
  // where it is (apps/desktop use-prompt-actions/nativecluster-delivery.ts),
  // where this bridge said only that a message was not yet received
  // (0.22.11).
  function watchSocket(ws) {
    var nativeSend = ws.send
    var queue = []
    var send = function (data) {
      // A turn's frame whose socket closed while its turn's request was
      // answered goes nowhere: the interface sends it again once it has
      // reconnected (a closed socket fails every request it carried).
      if (ws.readyState !== 1 && turnConversation(frameOf(data)) !== null) return
      return nativeSend.call(ws, data)
    }
    var flush = function () {
      while (queue.length && queue[0].ready) send(queue.shift().data)
    }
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
    // The one source (getAgentRoster's), whose one backend this window's socket already reaches:
    // so an agent's request rides that socket (store/gateway.ts, isPrimaryRegistryRoute and
    // ridesPrimaryBackend), where Hermes 1.0 dialed a second socket to the same Hermes for each
    // background request (groups, projects), every ten seconds, and closed it at once.
    connectionId: 'local',
    sharedPrimary: true,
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
  // conversations, and from Hermes 1.0 Routines: profile=all) are the person's
  // one profile here, which the gateway answers for (it refuses "all" to a
  // profile's own ticket: profile_scope_mismatch).
  var ALL_PROFILES = /([?&](?:profile|recents_profile)=)(?:all|__all__)(?=&|#|$)/g
  function scopedPath(req) {
    var path = req.path || ''
    var own = encodeURIComponent(req.profile || 'default')
    if (/^\/api\/profiles\/(sessions|sessions\/sidebar|projects\/tree)(\?|$)/.test(path)) {
      return path.replace(ALL_PROFILES, '$1' + own)
    }
    if (!/^\/api\/cron\/jobs(\/|\?|$)/.test(path)) return path
    if (/[?&]profile=/.test(path)) return path.replace(ALL_PROFILES, '$1' + own)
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

  // What the person attaches. On Hermes's desktop app an attachment is a
  // path on the person's computer, which the agent then reads. Here Hermes
  // runs in NativeCluster's sandbox, which lets it read its person's data
  // folder alone (Pablo, 2026-11-23: Files…, Folder…, Images… and Paste image
  // did nothing). So what is picked, pasted or dropped is sent as bytes to
  // Hermes's own server (POST /nc/attach, hermes_cli/nativecluster_attach.py),
  // which saves it in the person's Files folder, under attachments/<date>/,
  // and answers where: the interface attaches that path as the desktop app
  // attaches a picked one. The Mac's open panel is the page's own file input,
  // which NativeCluster's window opens for it.
  function preferences(method, payload) {
    var init = { method: method, credentials: 'same-origin', headers: { accept: 'application/json' } }
    if (payload) {
      init.headers['content-type'] = 'application/json'
      init.body = JSON.stringify(payload)
    }
    return fetch(BASE + '/nc/ui-preferences', init).then(function (r) {
      return r.json().catch(function () { return {} }).then(function (out) {
        if (!r.ok) throw new Error((out && out.detail) || 'Hermes could not keep the window’s preferences (' + r.status + ')')
        return out
      })
    })
  }

  var ATTACH = BASE + '/nc/attach'
  var ATTACH_NOTICE_ID = 'nc-attach-notice'
  var ATTACH_NOTICE_MS = 12000
  var MB = 1024 * 1024
  // The server's most for one file, checked here first so a file too large
  // is not sent for nothing.
  var ATTACH_MAX_BYTES = 100 * MB
  // A picked folder is copied whole, so it is held to what a person means to
  // attach: a project's dependencies or a disk's worth of photos is refused,
  // in words, before anything is copied.
  var FOLDER_MAX_FILES = 1000
  var FOLDER_MAX_BYTES = 500 * MB
  var PASTE_INSTEAD = 'Hermes could not read the clipboard. Click in the message box and press ⌘V to paste the image there.'
  var IMAGE_EXTENSIONS = {
    'image/png': '.png', 'image/jpeg': '.jpg', 'image/gif': '.gif', 'image/webp': '.webp',
    'image/bmp': '.bmp', 'image/tiff': '.tiff'
  }

  function tooLarge() {
    return 'It is larger than ' + ATTACH_MAX_BYTES / MB + ' MB, the most Hermes takes in one file.'
  }

  function notAttached(name, why) {
    return 'Hermes could not attach ' + name + '. ' + why
  }

  // What could not be attached, said once, for a while; a long list is cut short.
  function attachFailed(lines) {
    if (!lines.length) return
    var shown = lines.length > 5 ? lines.slice(0, 4).concat(['And ' + (lines.length - 4) + ' more.']) : lines
    var box = notice(shown.join('\n'), { label: 'OK', run: noop }, ATTACH_NOTICE_ID, true)
    setTimeout(function () {
      if (box && box.parentNode) box.remove()
    }, ATTACH_NOTICE_MS)
  }

  // What is being sent while it takes a moment (a folder, a large file):
  // shown only once a send has lasted SHOW_AFTER_MS, kept up to date after.
  var SHOW_AFTER_MS = 600
  var attachingText = ''
  var attachingTimer = null
  var attachingShown = false
  function attaching(text) {
    attachingText = text
    if (!text) {
      clearTimeout(attachingTimer)
      attachingTimer = null
      if (attachingShown) notice('', null, ATTACH_NOTICE_ID, true)
      attachingShown = false
    } else if (attachingShown) {
      notice(text, null, ATTACH_NOTICE_ID, true)
    } else if (!attachingTimer) {
      attachingTimer = setTimeout(function () {
        attachingTimer = null
        if (!attachingText) return
        attachingShown = true
        notice(attachingText, null, ATTACH_NOTICE_ID, true)
      }, SHOW_AFTER_MS)
    }
  }

  // A POST to the attach route; the path it saved, or an Error in words the
  // person reads.
  function postAttach(query, body) {
    var init = { method: 'POST', credentials: 'same-origin' }
    if (body !== undefined) init.body = body
    return fetch(ATTACH + '?' + query, init).then(function (r) {
      return r.text().then(function (text) {
        var out = null
        try {
          out = JSON.parse(text)
        } catch (e) {}
        if (r.ok && out && out.ok && out.path) return out.path
        var plain = typeof text === 'string' && text.length < 200 ? text.trim() : ''
        throw new Error((out && out.error) || plain || 'Hermes answered ' + r.status + '.')
      })
    }, function () {
      throw new Error('Hermes could not be reached. Try again in a moment.')
    })
  }

  // One file's bytes, saved as name (at its place in a picked folder's own
  // folder, into); its saved path.
  function upload(blob, name, into) {
    if (blob.size > ATTACH_MAX_BYTES) return Promise.reject(new Error(tooLarge()))
    return postAttach('name=' + encodeURIComponent(name) + (into ? '&into=' + encodeURIComponent(into) : ''), blob)
  }

  function extensionsOf(filters) {
    var exts = []
    ;(filters || []).forEach(function (f) {
      ;((f && f.extensions) || []).forEach(function (e) {
        e = String(e).replace(/^\./, '').toLowerCase()
        if (e && e !== '*' && exts.indexOf(e) < 0) exts.push(e)
      })
    })
    return exts
  }

  function extensionOf(name) {
    var m = /\.([^./]+)$/.exec(name || '')
    return m ? m[1].toLowerCase() : ''
  }

  function orList(words) {
    return words.length < 2 ? words.join('') : words.slice(0, -1).join(', ') + ' or ' + words[words.length - 1]
  }

  // The Mac's open panel, as the page's own file input, opened while the
  // person's click is still being answered (a file input opens for no other):
  // the files chosen, null when the person cancels.
  function choose(options) {
    var doc = window.document
    var input = doc.createElement('input')
    input.setAttribute('type', 'file')
    if (options.directories) input.setAttribute('webkitdirectory', '')
    else if (options.multiple !== false) input.setAttribute('multiple', '')
    var accept = extensionsOf(options.filters).map(function (e) { return '.' + e }).join(',')
    if (accept) input.setAttribute('accept', accept)
    input.style.cssText = 'position:fixed;left:-10000px;top:0;width:1px;height:1px;opacity:0'
    doc.body.appendChild(input)
    return new Promise(function (resolve) {
      var settle = function (files) {
        input.remove()
        resolve(files)
      }
      input.addEventListener('change', function () { settle(Array.prototype.slice.call(input.files || [])) })
      input.addEventListener('cancel', function () { settle(null) })
      input.click()
    })
  }

  // Picked files, saved one after another: the paths saved, in the order
  // picked. One of a kind the picker does not take (the Mac's panel offers
  // every file) or that could not be saved is said so.
  function saveFiles(files, filters) {
    var exts = extensionsOf(filters)
    var saved = []
    var failed = []
    return files.reduce(function (done, file, i) {
      return done.then(function () {
        if (exts.length && exts.indexOf(extensionOf(file.name)) < 0) {
          failed.push(notAttached(file.name, 'Choose a ' + orList(exts) + ' file.'))
          return
        }
        attaching('Attaching ' + file.name + (files.length > 1 ? ' (' + (i + 1) + ' of ' + files.length + ')' : '') + '…')
        return upload(file, file.name).then(function (path) { saved.push(path) }, function (err) {
          failed.push(notAttached(file.name, err.message))
        })
      })
    }, Promise.resolve()).then(function () {
      attaching('')
      attachFailed(failed)
      return saved
    })
  }

  // A picked folder, copied whole into a folder of its own among the
  // attachments, each file at its place in it: that folder's path.
  function saveFolder(files) {
    var inside = files.filter(function (f) { return f.webkitRelativePath })
    if (!inside.length) return saveFiles(files)
    var name = inside[0].webkitRelativePath.split('/')[0]
    var kept = inside.filter(function (f) { return f.name !== '.DS_Store' })
    var bytes = kept.reduce(function (n, f) { return n + f.size }, 0)
    if (kept.length > FOLDER_MAX_FILES || bytes > FOLDER_MAX_BYTES) {
      attachFailed([notAttached(name, 'It holds ' + kept.length + ' files, ' + Math.ceil(bytes / MB) +
        ' MB; Hermes copies a folder of at most ' + FOLDER_MAX_FILES + ' files and ' + FOLDER_MAX_BYTES / MB +
        ' MB. Attach the files you need, or a smaller folder.')])
      return Promise.resolve([])
    }
    var failed = []
    return postAttach('folder=' + encodeURIComponent(name)).then(function (folder) {
      return kept.reduce(function (done, file, i) {
        return done.then(function () {
          var place = file.webkitRelativePath.split('/').slice(1).join('/')
          attaching('Copying ' + name + ' for Hermes: ' + (i + 1) + ' of ' + kept.length + ' files…')
          return upload(file, place, folder).catch(function (err) { failed.push(notAttached(place, err.message)) })
        })
      }, Promise.resolve()).then(function () { return [folder] })
    }, function (err) {
      failed.push(notAttached(name, err.message))
      return []
    }).then(function (paths) {
      attaching('')
      attachFailed(failed)
      return paths
    })
  }

  // A pasted or dropped image's name, as the desktop app keeps one: the name
  // it came with, else pasted-image, with its kind's extension.
  function imageName(name, ext) {
    ext = String(ext || '')
    ext = /^\.?[a-z0-9]{1,5}$/i.test(ext) ? (ext.charAt(0) === '.' ? ext : '.' + ext).toLowerCase() : '.png'
    var base = String(name || '').split(/[\\/]/).pop().replace(/\.[^.]+$/, '')
    return (base || 'pasted-image') + ext
  }

  var attachments = {
    // The Attach menu's picks (attach: the interface marks them) are copied
    // where Hermes reads them. A folder picked to work in (Change working
    // folder, a project's folders) would be a path the sandbox keeps Hermes
    // from, and a copy would quietly be worked on in its place: it is said so.
    selectPaths: function (options) {
      options = options || {}
      if (!options.attach) {
        attachFailed(['Hermes works in its own Files folder here, so it cannot open a folder elsewhere on this Mac. ' +
          'To give Hermes a folder, attach it with Folder… in the message box’s + menu.'])
        return Promise.resolve([])
      }
      return choose(options).then(function (files) {
        if (files === null) return []
        if (!options.directories) return saveFiles(files, options.filters)
        if (files.length) return saveFolder(files)
        attachFailed(['The folder you picked holds no files for Hermes to attach.'])
        return []
      })
    },
    saveImageBuffer: function (data, ext, name) {
      return upload(new Blob([data]), imageName(name, ext))
    },
    savePastedText: function (text) {
      return upload(new Blob([String(text)], { type: 'text/plain' }), 'pasted-text.txt')
    },
    // The Attach menu's Paste image: the clipboard's image, read as the
    // person's click allows (the Mac may ask them to confirm with Paste); ''
    // when it holds none.
    saveClipboardImage: function () {
      var clip = navigator.clipboard
      if (!clip || typeof clip.read !== 'function') return Promise.reject(new Error(PASTE_INSTEAD))
      return clip.read().then(function (items) {
        for (var i = 0; i < items.length; i++) {
          var type = items[i].types.filter(function (t) { return /^image\//.test(t) })[0]
          if (type) {
            return items[i].getType(type).then(function (blob) {
              return upload(blob, imageName('', IMAGE_EXTENSIONS[type]))
            })
          }
        }
        return ''
      }, function () {
        throw new Error(PASTE_INSTEAD)
      })
    },
    // A file of the person's data folder, read by Hermes's server (an
    // attachment's preview, an image the chat shows): a data URL, or, for one
    // not there, the desktop app's answer for a missing file.
    readFileDataUrl: function (path) {
      return api({ path: '/api/fs/read-data-url?path=' + encodeURIComponent(path) }).then(function (out) {
        return (out && out.dataUrl) || ''
      }, function (err) {
        if (err.status !== 404) throw err
        return { ok: false, error: 'ENOENT', message: 'File does not exist.', path: String(path) }
      })
    },
    // A page knows no file's path on the Mac: a dropped file is sent as bytes
    // (saveImageBuffer; stageFileForAttach, the interface's hook for a shell
    // with no paths, which attaches the path it answers).
    getPathForFile: function () { return '' },
    stageFileForAttach: function (file) {
      return upload(file, file.name)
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
    // A connector's logo, from Hermes's own server (nc_main.py's /nc/connector-logo/): the page
    // here loads no picture from elsewhere (lib/native-cluster.ts's nativeClusterConnectorLogo).
    connectorLogoUrl: function (slug) {
      return BASE + '/nc/connector-logo/' + encodeURIComponent(slug)
    },
    // The window's own preferences (layout, accent, density, its agents' order, which welcome and
    // tips were seen), kept in the person's Hermes folder by nc_main.py (/nc/ui-preferences): this
    // web view keeps nothing between opens. The page is served with them, as native Desktop's
    // preload hands them over, and nothing else writes them while the window is open.
    uiPreferences: {
      snapshot: window.__NC_UI_PREFERENCES__ || null,
      read: function () { return preferences('GET') },
      write: function (payload) { return preferences('PATCH', payload) }
    },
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
      // No setDefault: a person's window has their one profile, so "Make default agent" is not
      // offered (app/agent-settings/default-agent.ts reads its absence) rather than saving nothing.
      getDefault: function () { return Promise.resolve(null) },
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
  Object.keys(attachments).forEach(function (k) { impl[k] = attachments[k] })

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
