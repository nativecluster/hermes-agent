// Hermes's window as NativeCluster's Mac app shows it, in WebKit (Playwright's,
// the engine of the WKWebView NativeCluster opens Hermes in): the built
// interface and the bridge served from the test's front. It opens a new tab
// (⌘T, as the tab strip's "+"), pastes a message, sends it, and prints one
// JSON line: every prompt.submit frame the window sent, the answers to them,
// the chat sockets it opened, its pings, the page's errors, and whether the
// reply came. With NC_WINDOW_HOLD=1 it prints {"event": "ready"} before it
// sends and waits for a line on stdin, so the test can change the world first.
// NC_WINDOW_WATCH, a JSON list of words, records which of them the window
// showed while the message was on its way (seen) and which it still shows a
// second after the reply (left). Lines on stdin once it has sent: "press
// <label>" presses the window's button of that label (pressedAt, ms from the
// start), "reload" reloads the window (reloadedAt), and "enter" sends what the
// new tab's composer holds (enteredAt, and the words it held: entered).
//
//   node webkit_window.cjs <fork> <origin> <message file> [wait ms]
'use strict'
const fs = require('fs')
const path = require('path')

const [fork, origin, messageFile, waitMs = '30000'] = process.argv.slice(2)
// Playwright as the desktop's own browser tests have it: pnpm links @playwright/test into
// apps/desktop alone (nothing is hoisted to the root), and it carries Playwright's launchers.
const { webkit } = require(require.resolve('@playwright/test', { paths: [path.join(fork, 'apps', 'desktop')] }))
const message = fs.readFileSync(messageFile, 'utf8')

;(async () => {
  const out = { creates: [], submits: [], answers: [], sockets: 0, pings: 0, pageErrors: [], replied: false, seen: [], left: [] }
  const said = []
  let heard = null
  require('readline').createInterface({ input: process.stdin }).on('line', line => {
    said.push(line)
    if (heard) heard()
  })
  const nextLine = () => new Promise(resolve => {
    if (said.length) return resolve(said.shift())
    heard = () => { heard = null; resolve(said.shift()) }
  })
  const watch = JSON.parse(process.env.NC_WINDOW_WATCH || '[]')
  const showing = async page => {
    const text = await page.locator('body').innerText()
    return watch.filter(words => text.includes(words))
  }
  const t0 = Date.now()
  const browser = await webkit.launch({ headless: true })
  try {
    const page = await browser.newPage({ viewport: { width: 1400, height: 900 } })
    // Hermes's first screen on NativeCluster asks for a Nous sign-in; this window has done it.
    await page.addInitScript(() => localStorage.setItem('hermes-nativecluster-sign-in-v1', '1'))
    page.on('pageerror', e => out.pageErrors.push(String(e)))
    const submitIds = new Set()
    page.on('websocket', ws => {
      if (/\/api\/ws/.test(ws.url())) out.sockets += 1
      ws.on('framesent', f => {
        let m
        try { m = JSON.parse(String(f.payload)) } catch (e) { return }
        if (m && m.method === 'gateway.ping' && typeof m.id === 'number') out.pings += 1
        if (m && m.method === 'session.create') out.creates.push(Object.assign({ at: Date.now() - t0 }, m.params))
        if (m && m.method === 'prompt.submit') {
          submitIds.add(m.id)
          out.submits.push(Object.assign({ at: Date.now() - t0 }, m.params))
        }
      })
      ws.on('framereceived', f => {
        let m
        try { m = JSON.parse(String(f.payload)) } catch (e) { return }
        if (m && submitIds.has(m.id)) out.answers.push(m.result || { error: m.error })
        if (m && m.params && m.params.type === 'message.complete') out.replied = true
      })
    })
    // The composer shown: a new tab's, or (Hermes 1.0, #145594) the untouched draft ⌘T brings to the
    // front instead of opening a twin of it; the new layout mounts the shown tab's composer alone.
    const shownComposer = () => page.locator('[contenteditable="true"]:visible').last()
    await page.goto(origin + '/')
    await shownComposer().waitFor({ timeout: 60000 })
    await page.waitForTimeout(2000)
    await page.keyboard.press('Meta+t')
    await page.waitForTimeout(1500)
    const tabComposer = shownComposer()
    await tabComposer.waitFor({ timeout: 30000 })
    await tabComposer.click()
    await tabComposer.evaluate((el, text) => {
      const data = new DataTransfer()
      data.setData('text/plain', text)
      el.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }))
    }, message)
    if (process.env.NC_WINDOW_HOLD === '1') {
      console.log(JSON.stringify({ event: 'ready' }))
      await nextLine()
    }
    await page.keyboard.press('Enter')
    const end = Date.now() + Number(waitMs)
    while (Date.now() < end && !out.replied) {
      for (const words of await showing(page)) if (!out.seen.includes(words)) out.seen.push(words)
      const command = said.length ? said.shift() : ''
      if (command.startsWith('press ')) {
        await page.getByRole('button', { name: command.slice(6) }).first().click({ timeout: 15000 })
        out.pressedAt = Date.now() - t0
      } else if (command.startsWith('press-if-offered ')) {
        // Pressed if the window offers it within a few seconds; else noted, and the window goes on.
        const offered = page.getByRole('button', { name: command.slice(17) }).first()
        if (await offered.waitFor({ timeout: 5000 }).then(() => true, () => false)) {
          await offered.click()
          out.pressedAt = Date.now() - t0
        } else out.notOffered = command.slice(17)
      } else if (command === 'reload') {
        await page.reload()
        await shownComposer().waitFor({ timeout: 60000 })
        // A window that brings its tabs back with the first one shown: show the new tab again.
        const tab = page.getByRole('tab', { name: /untitled session/i })
        if (await tab.count()) await tab.first().click({ timeout: 15000 })
        await shownComposer().waitFor({ timeout: 60000 })
        out.reloadedAt = Date.now() - t0
      } else if (command === 'enter') {
        const composer = shownComposer()
        out.entered = await composer.innerText()
        await composer.click()
        await page.keyboard.press('End')
        await page.keyboard.press('Enter')
        out.enteredAt = Date.now() - t0
      }
      await page.waitForTimeout(250)
    }
    await page.waitForTimeout(1000)
    out.left = await showing(page)
    // NC_WINDOW_LINGER_MS: the window left open, idle, that long after; the sockets it opens meanwhile.
    const linger = Number(process.env.NC_WINDOW_LINGER_MS || 0)
    if (linger) {
      const before = out.sockets
      await page.waitForTimeout(linger)
      out.socketsWhileIdle = out.sockets - before
    }
    if (process.env.NC_WINDOW_SHOT) await page.screenshot({ path: process.env.NC_WINDOW_SHOT })
  } catch (e) {
    // What the window showed when the driver gave up: its words, and (NC_WINDOW_SHOT) a picture.
    const page = browser.contexts()[0] && browser.contexts()[0].pages()[0]
    if (page) {
      out.shown = (await page.locator('body').innerText().catch(() => '')).slice(0, 2000)
      if (process.env.NC_WINDOW_SHOT) await page.screenshot({ path: process.env.NC_WINDOW_SHOT }).catch(() => {})
    }
    out.driverError = String((e && e.stack) || e)
  } finally {
    await browser.close()
  }
  console.log(JSON.stringify(out))
})().catch(e => {
  console.log(JSON.stringify({ driverError: String((e && e.stack) || e) }))
  process.exit(1)
})
