import { afterEach, beforeEach, expect, it, vi } from 'vitest'

import { PROMPT_SUBMIT_REQUEST_TIMEOUT_MS } from '@/hermes'

import { ACK_TIMEOUT_MS, PING_TIMEOUT_MS, RETRY_WAITS_MS, submitPrompt } from './nativecluster-delivery'
import type { GatewayRequest } from './utils'

const invalidate = vi.fn()

vi.mock('@/store/gateway', async original => ({
  ...(await original<Record<string, unknown>>()),
  activeGateway: () => ({ invalidate })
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
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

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
