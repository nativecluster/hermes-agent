// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

import { PROMPT_SUBMIT_REQUEST_TIMEOUT_MS } from '@/hermes'
import { $notifications, clearNotifications } from '@/store/notifications'
import { $gatewayState } from '@/store/session'

import { ACK_TIMEOUT_MS, PING_TIMEOUT_MS, RETRY_WAITS_MS, SENDING_NOTICE_MS, submitPrompt } from './nativecluster-delivery'
import type { GatewayRequest } from './utils'

const invalidate = vi.fn()
const reconnectGateway = vi.fn(async () => undefined)

vi.mock('@/store/gateway', async original => ({
  ...(await original<Record<string, unknown>>()),
  activeGateway: () => ({ invalidate })
}))

vi.mock('@/store/gateway-reconnect', async original => ({
  ...(await original<Record<string, unknown>>()),
  reconnectGateway: () => reconnectGateway()
}))

const PARAMS = { session_id: 'local-a', text: 'Can you please create the following cron job: …', submission_id: 'id-1' }
const RECEIPT = { admission_id: 'adm-1', status: 'queued', submission_id: 'id-1' }

type Answer = (() => Promise<unknown>) | Error | object

/** Hermes's socket as a request function: each call takes the next scripted answer. */
function gateway(script: Record<string, Answer[]>) {
  const calls: { method: string; params?: Record<string, unknown>; timeoutMs?: number; at: number }[] = []

  const request = vi.fn(async (method: string, params?: Record<string, unknown>, timeoutMs?: number) => {
    calls.push({ method, params, timeoutMs, at: Date.now() })
    const next = script[method]?.shift()

    if (next instanceof Error) { throw next }

    return typeof next === 'function' ? next() : next
  })

  return { calls, request: request as unknown as GatewayRequest }
}

const timedOut = () => new Error('request timed out: prompt.submit')

beforeEach(() => {
  vi.useFakeTimers()
  vi.stubGlobal('hermesDesktop', { nativeCluster: true })
  invalidate.mockClear()
  reconnectGateway.mockClear()
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  $notifications.set([])
})

/** What the window says about the send now: each notice's kind, title and words. */
const shown = () => $notifications.get().map(n => [n.kind, n.title ?? null, n.message])

it('an ignored acknowledgement is sent again, the same message under the same submission id', async () => {
  const g = gateway({ 'prompt.submit': [timedOut(), RECEIPT], 'gateway.ping': [{ ok: true }] })

  await expect(submitPrompt(g.request, PARAMS)).resolves.toEqual(RECEIPT)
  expect(g.calls.map(c => c.method)).toEqual(['prompt.submit', 'gateway.ping', 'prompt.submit'])
  expect(g.calls.filter(c => c.method === 'prompt.submit').map(c => [c.params, c.timeoutMs])).toEqual([
    [PARAMS, ACK_TIMEOUT_MS],
    [PARAMS, ACK_TIMEOUT_MS]
  ])
  expect(g.calls[1].timeoutMs).toBe(PING_TIMEOUT_MS)
  // The socket answered: Hermes has the message and was busy. Nothing is dropped.
  expect(invalidate).not.toHaveBeenCalled()
})

it('a closed socket is reconnected and the message sent again', async () => {
  const g = gateway({ 'prompt.submit': [new Error('Hermes gateway connection closed'), RECEIPT] })
  const sent = submitPrompt(g.request, PARAMS)

  await vi.advanceTimersByTimeAsync(RETRY_WAITS_MS[0])
  await expect(sent).resolves.toEqual(RECEIPT)
  expect(g.calls.map(c => c.params)).toEqual([PARAMS, PARAMS])
})

it('an unanswered send on a socket that no longer answers drops the socket and goes again', async () => {
  const g = gateway({ 'prompt.submit': [timedOut(), RECEIPT], 'gateway.ping': [new Error('request timed out: gateway.ping')] })
  const sent = submitPrompt(g.request, PARAMS)

  await vi.advanceTimersByTimeAsync(RETRY_WAITS_MS[0])
  await expect(sent).resolves.toEqual(RECEIPT)
  expect(invalidate).toHaveBeenCalledTimes(1)
  expect(g.calls.map(c => c.method)).toEqual(['prompt.submit', 'gateway.ping', 'prompt.submit'])
})

it('a message is sent again until Hermes has it, waiting longer each time, up to half a minute', async () => {
  const misses = Array.from({ length: 8 }, () => new Error('Hermes gateway is not connected'))
  const g = gateway({ 'prompt.submit': [...misses, RECEIPT] })
  const sent = submitPrompt(g.request, PARAMS)

  await vi.advanceTimersByTimeAsync(10 * 60_000)
  await expect(sent).resolves.toEqual(RECEIPT)
  const at = g.calls.map(c => c.at)
  expect(at.slice(1).map((t, i) => t - at[i])).toEqual([1_000, 2_000, 4_000, 8_000, 15_000, 30_000, 30_000, 30_000])
})

it("a refusal is Hermes's answer: it is not sent again", async () => {
  const g = gateway({ 'prompt.submit': [new Error('permission_denied')] })

  await expect(submitPrompt(g.request, PARAMS)).rejects.toThrow('permission_denied')
  expect(g.calls).toHaveLength(1)
})

it("off NativeCluster prompt.submit goes once, with Hermes's own deadline", async () => {
  vi.stubGlobal('hermesDesktop', {})
  const g = gateway({ 'prompt.submit': [new Error('request timed out: prompt.submit')] })

  await expect(submitPrompt(g.request, PARAMS)).rejects.toThrow('request timed out')
  expect(g.calls.map(c => [c.method, c.timeoutMs])).toEqual([['prompt.submit', PROMPT_SUBMIT_REQUEST_TIMEOUT_MS]])
})

it('a message Hermes takes at once shows nothing', async () => {
  const g = gateway({ 'prompt.submit': [RECEIPT] })

  await expect(submitPrompt(g.request, PARAMS)).resolves.toEqual(RECEIPT)
  await vi.advanceTimersByTimeAsync(SENDING_NOTICE_MS * 2)
  expect(shown()).toEqual([])
})

it('a message Hermes has not taken within a moment says Sending…, until Hermes has it', async () => {
  let admit!: (value: unknown) => void
  const g = gateway({ 'prompt.submit': [() => new Promise(resolve => { admit = resolve })] })
  const sent = submitPrompt(g.request, PARAMS)

  await vi.advanceTimersByTimeAsync(SENDING_NOTICE_MS - 1)
  expect(shown()).toEqual([])
  await vi.advanceTimersByTimeAsync(1)
  expect(shown()).toEqual([['info', null, 'Sending…']])
  // Another send's start clears the window's notices; this one stays while it is owed.
  clearNotifications()
  expect(shown()).toEqual([['info', null, 'Sending…']])
  admit(RECEIPT)
  await expect(sent).resolves.toEqual(RECEIPT)
  expect(shown()).toEqual([])
})

it('a busy Hermes, and a send waiting to go again, are said so, and the words go once Hermes has it', async () => {
  let admit!: (value: unknown) => void

  const g = gateway({
    'prompt.submit': [timedOut(), new Error('Hermes gateway connection closed'), () => new Promise(resolve => { admit = resolve })],
    'gateway.ping': [{ ok: true }]
  })

  const seen: unknown[] = []
  const off = $notifications.subscribe(() => seen.push(...shown()))
  const sent = submitPrompt(g.request, PARAMS)

  await vi.advanceTimersByTimeAsync(RETRY_WAITS_MS[0])
  expect(seen).toContainEqual(['info', null, 'Sending… Hermes is busy and takes your message as soon as it can.'])
  expect(shown()).toEqual([
    ['warning', 'Reconnecting to NativeCluster… (retrying)', 'Your message is kept, and sent again until Hermes has it.']
  ])
  admit(RECEIPT)
  await expect(sent).resolves.toEqual(RECEIPT)
  expect(shown()).toEqual([])
  off()
})

it('a refused message leaves no notice: its error card says why', async () => {
  const g = gateway({ 'prompt.submit': [new Error('Hermes gateway connection closed'), new Error('permission_denied')] })
  const sent = submitPrompt(g.request, PARAMS)
  const refused = expect(sent).rejects.toThrow('permission_denied')

  await vi.advanceTimersByTimeAsync(RETRY_WAITS_MS[0])
  await refused
  expect(shown()).toEqual([])
})

it('Retry now sends the message again at once', async () => {
  const g = gateway({ 'prompt.submit': [new Error('Hermes gateway is not connected'), RECEIPT] })
  const sent = submitPrompt(g.request, PARAMS)

  await vi.advanceTimersByTimeAsync(0)
  const notice = $notifications.get()[0]
  expect(notice.action?.label).toBe('Retry now')
  notice.action!.onClick()
  await vi.advanceTimersByTimeAsync(0)
  await expect(sent).resolves.toEqual(RECEIPT)
  expect(g.calls[1].at - g.calls[0].at).toBe(0)
})

it('Retry now dials the window\'s socket at once when it is down, not at its next backoff step', async () => {
  $gatewayState.set('connecting')
  const g = gateway({ 'prompt.submit': [new Error('Hermes gateway is not connected'), RECEIPT] })
  const sent = submitPrompt(g.request, PARAMS)

  await vi.advanceTimersByTimeAsync(0)
  $notifications.get()[0].action!.onClick()
  await vi.advanceTimersByTimeAsync(0)
  await expect(sent).resolves.toEqual(RECEIPT)
  expect(reconnectGateway).toHaveBeenCalledOnce()
})

it('Retry now leaves an open socket be', async () => {
  $gatewayState.set('open')
  const g = gateway({ 'prompt.submit': [new Error('Hermes gateway is not connected'), RECEIPT] })
  const sent = submitPrompt(g.request, PARAMS)

  await vi.advanceTimersByTimeAsync(0)
  $notifications.get()[0].action!.onClick()
  await vi.advanceTimersByTimeAsync(0)
  await expect(sent).resolves.toEqual(RECEIPT)
  expect(reconnectGateway).not.toHaveBeenCalled()
})

it("the window's socket opening again sends the message at once", async () => {
  $gatewayState.set('connecting')
  const misses = Array.from({ length: 4 }, () => new Error('Hermes gateway is not connected'))
  const g = gateway({ 'prompt.submit': [...misses, RECEIPT] })
  const sent = submitPrompt(g.request, PARAMS)

  // Three waits (1, 2 and 4 s) go by; the fourth would last 8 s, but the socket opens after 1.
  await vi.advanceTimersByTimeAsync(1_000 + 2_000 + 4_000 + 1_000)
  expect(g.calls).toHaveLength(4)
  $gatewayState.set('open')
  await vi.advanceTimersByTimeAsync(0)
  await expect(sent).resolves.toEqual(RECEIPT)
  expect(g.calls[4].at - g.calls[3].at).toBe(1_000)
})
