// Hermes's window as NativeCluster's Mac app shows it, in WebKit (Playwright's,
// the engine of the WKWebView NativeCluster opens Hermes in): the built
// interface and the bridge served from the test's front. It opens a new tab
// (⌘T, as the tab strip's "+"), pastes a message, sends it, and prints one
// JSON line: every prompt.submit frame the window sent, the answers to them,
// the page's errors, and whether the reply came.
//
//   node webkit_window.cjs <fork> <origin> <message file> [wait ms]
'use strict'
const fs = require('fs')
const path = require('path')

const [fork, origin, messageFile, waitMs = '30000'] = process.argv.slice(2)
const { webkit } = require(path.join(fork, 'node_modules', 'playwright-core'))
const message = fs.readFileSync(messageFile, 'utf8')

;(async () => {
  const out = { submits: [], answers: [], pageErrors: [], replied: false }
  const browser = await webkit.launch({ headless: true })
  try {
    const page = await browser.newPage({ viewport: { width: 1400, height: 900 } })
    // Hermes's first screen on NativeCluster asks for a Nous sign-in; this window has done it.
    await page.addInitScript(() => localStorage.setItem('hermes-nativecluster-sign-in-v1', '1'))
    page.on('pageerror', e => out.pageErrors.push(String(e)))
    const submitIds = new Set()
    page.on('websocket', ws => {
      ws.on('framesent', f => {
        let m
        try { m = JSON.parse(String(f.payload)) } catch (e) { return }
        if (m && m.method === 'prompt.submit') {
          submitIds.add(m.id)
          out.submits.push(m.params)
        }
      })
      ws.on('framereceived', f => {
        let m
        try { m = JSON.parse(String(f.payload)) } catch (e) { return }
        if (m && submitIds.has(m.id)) out.answers.push(m.result || { error: m.error })
        if (m && m.params && m.params.type === 'message.complete') out.replied = true
      })
    })
    await page.goto(origin + '/')
    await page.locator('[contenteditable="true"]').first().waitFor({ timeout: 60000 })
    await page.waitForTimeout(2000)
    await page.keyboard.press('Meta+t')
    const tabComposer = page.locator('[contenteditable="true"]').nth(1)
    await tabComposer.waitFor({ timeout: 30000 })
    await tabComposer.click()
    await tabComposer.evaluate((el, text) => {
      const data = new DataTransfer()
      data.setData('text/plain', text)
      el.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }))
    }, message)
    await page.keyboard.press('Enter')
    const end = Date.now() + Number(waitMs)
    while (Date.now() < end && !out.replied) await page.waitForTimeout(250)
  } finally {
    await browser.close()
  }
  console.log(JSON.stringify(out))
})().catch(e => {
  console.log(JSON.stringify({ driverError: String((e && e.stack) || e) }))
  process.exit(1)
})
