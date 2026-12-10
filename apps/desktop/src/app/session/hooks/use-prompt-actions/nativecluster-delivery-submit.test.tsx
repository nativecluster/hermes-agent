import { act, cleanup, renderHook } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { en } from '@/i18n/en'
import { createClientSessionState } from '@/lib/chat-runtime'

import type { GatewayRequest } from './utils'

vi.mock('@/store/gateway', async original => ({
  ...(await original<Record<string, unknown>>()),
  retainGatewayForSessionTurn: vi.fn(async () => () => undefined),
  activeGateway: () => ({ invalidate: vi.fn() })
}))

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  window.localStorage.clear()
})

it('on NativeCluster a send whose acknowledgement never came is sent again and taken once', async () => {
  vi.stubGlobal('hermesDesktop', { nativeCluster: true })
  const sent: Record<string, unknown>[] = []
  let ignored = false

  const requestGateway = vi.fn(async (method: string, params?: Record<string, unknown>) => {
    if (method === 'gateway.ping') { return { ok: true } as never }

    if (method !== 'prompt.submit') { return {} as never }
    sent.push(params!)

    // The first answer never reaches the window: its request gives up as the client's own timeout does.
    if (!ignored) {
      ignored = true
      throw new Error('request timed out: prompt.submit')
    }

    return { admission_id: 'adm-1', status: 'queued', submission_id: params!.submission_id } as never
  })

  const state = createClientSessionState()
  const { useSubmitPrompt } = await import('./submit')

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

  expect(await act(() => hook.result.current('Are you there?'))).toBe(true)
  expect(sent.map(params => params.text)).toEqual(['Are you there?', 'Are you there?'])
  expect(new Set(sent.map(params => params.submission_id)).size).toBe(1)
  expect(requestGateway.mock.calls.map(call => call[0]).filter(m => m !== 'session.resume')).toEqual([
    'prompt.submit',
    'gateway.ping',
    'prompt.submit'
  ])
})
