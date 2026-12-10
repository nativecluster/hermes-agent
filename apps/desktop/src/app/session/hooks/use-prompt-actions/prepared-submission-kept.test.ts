// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'

import type { SubmissionDestination } from './submission-destination'

afterEach(() => {
  vi.unstubAllGlobals()
  vi.resetModules()
  localStorage.clear()
})

const destination = { scopeKey: 'local::default' } as SubmissionDestination

type LockCallback = (lock: { name: string } | null) => unknown

// NativeCluster's window (WebKit, a secure context) has Web Locks, as jsdom does not: a send this
// window holds is told from one a closed window left by its lock (preparedSubmissionSlot).
function onNativeClusterWindow() {
  const held = new Set<string>()

  vi.stubGlobal('hermesDesktop', { nativeCluster: true })
  vi.stubGlobal('navigator', {
    ...navigator,
    locks: {
      request: async (name: string, _options: { ifAvailable: boolean }, callback: LockCallback) => {
        if (held.has(name)) {
          return callback(null)
        }

        held.add(name)

        try {
          return await callback({ name })
        } finally {
          held.delete(name)
        }
      }
    }
  })
}
const owner = { connectionId: 'local', profile: 'default' }

async function journal() {
  const mod = await import('./prepared-submissions')

  // A send as the submit journals it before it goes: its words and its identity.
  const journalSend = async (text: string, id: string, { held = false } = {}) => {
    const intent = mod.preparedSubmissionKey('stored', destination, text, [], { submission_id: id })
    const key = held ? await mod.preparedSubmissionSlot(intent) : intent
    await mod.writePreparedSubmission(key, { id, text, attachments: [], params: { submission_id: id }, owner })

    return key
  }

  return { mod, journalSend }
}

it('on NativeCluster a message the window had not seen taken is offered back, with its identity', async () => {
  onNativeClusterWindow()
  const { mod, journalSend } = await journal()
  await journalSend('Can you please create the following cron job: …', 'id-unsent')

  expect(await mod.listPreparedImageDrafts('stored', destination.scopeKey)).toEqual([
    expect.objectContaining({ id: 'id-unsent', text: 'Can you please create the following cron job: …', attachments: [] })
  ])
})

it('a message this window is still sending is not offered back, nor one Hermes has taken', async () => {
  onNativeClusterWindow()
  const { mod, journalSend } = await journal()
  const key = await journalSend('On its way.', 'id-sending', { held: true })

  expect(await mod.listPreparedImageDrafts('stored', destination.scopeKey)).toEqual([])
  await mod.removePreparedSubmission(key, 'id-sending')
  expect(await mod.listPreparedImageDrafts('stored', destination.scopeKey)).toEqual([])
})

it('a window opened again offers back the message the closed one had not seen taken', async () => {
  onNativeClusterWindow()
  const before = await journal()
  await before.journalSend('Sent as the window closed.', 'id-closed', { held: true })

  // The window reloads: this module's memory of what it was sending is gone, the journal is not.
  vi.resetModules()
  const after = await journal()
  expect((await after.mod.listPreparedImageDrafts('stored', destination.scopeKey)).map(d => d.id)).toEqual(['id-closed'])
})

it('off NativeCluster only an image draft is offered back, as before', async () => {
  vi.stubGlobal('hermesDesktop', {})
  const { mod, journalSend } = await journal()
  await journalSend('Words alone.', 'id-words')

  expect(await mod.listPreparedImageDrafts('stored', destination.scopeKey)).toEqual([])
})
