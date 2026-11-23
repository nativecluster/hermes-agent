import { act, cleanup, renderHook } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { en } from '@/i18n/en'
import { createClientSessionState } from '@/lib/chat-runtime'

import type { GatewayRequest } from './utils'

vi.mock('@/store/gateway', async original => ({
  ...(await original<Record<string, unknown>>()),
  retainGatewayForSessionTurn: vi.fn(async () => () => undefined)
}))

// Web Locks as WebKit (Safari, and the WKWebView NativeCluster opens Hermes in) arbitrates them:
// a name longer than 1024 characters is refused outright, before any callback runs.
function webkitLocks(names: string[]) {
  const held = new Set<string>()

  return {
    query: async () => ({ held: [...held].map(name => ({ name })) }),
    request: async (name: string, ...rest: unknown[]) => {
      names.push(name)

      if (name.length > 1024) {
        throw new DOMException('Lock name cannot cannot be longer than 1024 characters', 'NotSupportedError')
      }

      const callback = rest.at(-1) as (lock: { name: string } | null) => Promise<unknown>
      const options = (rest.length > 1 ? rest[0] : {}) as { ifAvailable?: boolean }

      if (held.has(name) && options.ifAvailable) { return callback(null) }
      held.add(name)

      try { return await callback({ name }) } finally { held.delete(name) }
    }
  }
}

function openWindow(submitted: Record<string, unknown>[]) {
  const requestGateway = vi.fn(async (method: string, params?: Record<string, unknown>) => {
    if (method !== 'prompt.submit') { return {} as never }
    submitted.push(params!)

    return { admission_id: params!.submission_id, status: 'started' } as never
  })

  const state = createClientSessionState()

  return import('./submit').then(({ useSubmitPrompt }) => {
    const hook = renderHook(() =>
      useSubmitPrompt({
        activeSessionIdRef: { current: 'runtime-a' },
        selectedStoredSessionIdRef: { current: 'stored-a' },
        busyRef: { current: false },
        copy: en.desktop,
        createBackendSessionForSend: vi.fn(async () => null),
        getRoutedStoredSessionId: () => null,
        getRuntimeIdForStoredSession: () => 'runtime-a',
        getRouteToken: () => 'same-route',
        requestGateway: requestGateway as GatewayRequest,
        runtimeIdByStoredSessionIdRef: { current: new Map([['stored-a', 'runtime-a']]) },
        resumeStoredSession: vi.fn(),
        syncAttachmentsForSubmit: vi.fn(async (sessionId: string) => ({ sessionId, attachments: [] })),
        updateSessionState: vi.fn((_sid, updater) => updater(state))
      })
    )

    // A send that never settles fails here instead of hanging the test.
    const send = (text: string) =>
      act(() =>
        Promise.race([
          hook.result.current(text),
          new Promise<'never settled'>(resolve => setTimeout(() => resolve('never settled'), 3000))
        ])
      )

    return { send }
  })
}

afterEach(() => {
  cleanup()
  Reflect.deleteProperty(navigator, 'locks')
  window.localStorage.clear()
})

// The message Pablo pasted on 2026-11-23: a cron job's prompt, longer than WebKit's lock names.
const LONG_MESSAGE =
  'Can you please create the following cron job: [IMPORTANT: You are running as a scheduled cron job. ' +
  'DELIVERY: Your final response will be automatically delivered to the user. '.repeat(12) +
  'FAILURE: put [CRON_FAILURE] on the first line by itself.]\n\nOutreach: search check, every weekday at 9:00.'

it('a message longer than a WebKit lock name is sent, under a lock of a fixed length', async () => {
  const names: string[] = []
  Object.defineProperty(navigator, 'locks', { configurable: true, value: webkitLocks(names) })
  expect(LONG_MESSAGE.length).toBeGreaterThan(1024)
  const submitted: Record<string, unknown>[] = []
  const pane = await openWindow(submitted)

  expect(await pane.send(LONG_MESSAGE)).toBe(true)
  expect(submitted.map(params => params.text)).toEqual([LONG_MESSAGE])
  expect(names.length).toBeGreaterThan(0)
  expect(Math.max(...names.map(name => name.length))).toBeLessThan(128)
})

it.each([
  ['rejects', async () => { throw new DOMException('refused', 'SecurityError') }],
  ['throws', () => { throw new DOMException('refused', 'NotSupportedError') }]
])('a send whose lock request %s still goes', async (_how, request) => {
  Object.defineProperty(navigator, 'locks', { configurable: true, value: { query: async () => ({ held: [] }), request } })
  const submitted: Record<string, unknown>[] = []
  const pane = await openWindow(submitted)
  const warn = vi.spyOn(console, 'warn').mockImplementation(() => undefined)

  expect(await pane.send('hello?')).toBe(true)
  expect(submitted.map(params => params.text)).toEqual(['hello?'])
  warn.mockRestore()
})
