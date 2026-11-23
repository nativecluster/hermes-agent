import { PROMPT_SUBMIT_REQUEST_TIMEOUT_MS } from '@/hermes'
import { onNativeCluster } from '@/lib/native-cluster'
import { activeGateway } from '@/store/gateway'

import type { GatewayRequest } from './utils'

/**
 * On NativeCluster a message the window sends reaches Hermes (Pablo, 2026-11-23: "it should retry
 * whenever it doesn't detect nativecluster, it can't silently fail like that"). Hermes answers a
 * prompt.submit as soon as it has taken the message in (its admission receipt), so each attempt
 * waits ACK_TIMEOUT_MS for that answer, not the thirty minutes a legacy backend that answered at
 * the turn's end needed (PROMPT_SUBMIT_REQUEST_TIMEOUT_MS).
 *
 * With no answer in time, the window's socket is asked whether it still answers (a ping, which
 * Hermes's reader answers after every frame sent before it, tui_gateway/ws.py): it does, so Hermes
 * has the message and is busy with an earlier request, and the message is sent again behind it;
 * it does not, so the socket is dropped and the window reconnects. A send that reached no Hermes
 * (its socket closed or stale, NativeCluster or Hermes out of reach) is sent again after a growing
 * wait, for as long as the window is open. Every attempt is the same message under the same
 * submission_id, which Hermes admits once (its admission's key is the person, the session and that
 * id: hermes_state_runtime.admit_session_input). A refusal is Hermes's answer: it goes on to the
 * window's error card, as before.
 */
export const ACK_TIMEOUT_MS = 10_000
export const PING_TIMEOUT_MS = 5_000
export const RETRY_WAITS_MS = [1_000, 2_000, 4_000, 8_000, 15_000, 30_000]

// Hermes gave no verdict on the send: it never arrived, or its answer did not (the client's own
// timeout and transport errors, and the two refusals Hermes asks a client to retry).
const NO_VERDICT =
  /request timed out|not connected|connection (closed|reset|changed)|gateway unavailable|did not connect|timed out (reconnecting|re-minting)|storage_unavailable|runtime_draining/i

const message = (error: unknown) => (error instanceof Error ? error.message : String(error))

export function sentWithoutVerdict(error: unknown): boolean {
  return NO_VERDICT.test(message(error))
}

/** prompt.submit: on NativeCluster delivered as above, elsewhere as Hermes sends it. */
export function submitPrompt<T>(requestGateway: GatewayRequest, params: Record<string, unknown>): Promise<T> {
  if (!onNativeCluster()) {
    return requestGateway<T>('prompt.submit', params, PROMPT_SUBMIT_REQUEST_TIMEOUT_MS)
  }

  return deliver<T>({
    send: timeoutMs => requestGateway<T>('prompt.submit', params, timeoutMs),
    socketAnswers: () => requestGateway('gateway.ping', {}, PING_TIMEOUT_MS).then(
      () => true,
      () => false
    ),
    // Its pending requests fail as a closed socket's do, so each is sent again on the next.
    dropSocket: () => activeGateway()?.invalidate()
  })
}

export interface Delivery<T> {
  send: (timeoutMs: number) => Promise<T>
  socketAnswers: () => Promise<boolean>
  dropSocket: () => void
}

const pause = (ms: number) => new Promise<void>(resolve => setTimeout(resolve, ms))

export async function deliver<T>({ send, socketAnswers, dropSocket }: Delivery<T>): Promise<T> {
  for (let misses = 0; ; ) {
    try {
      return await send(ACK_TIMEOUT_MS)
    } catch (error) {
      if (!sentWithoutVerdict(error)) {
        throw error
      }

      const unanswered = /request timed out/i.test(message(error))

      if (unanswered && (await socketAnswers())) {
        continue
      }

      if (unanswered) {
        dropSocket()
      }

      await pause(RETRY_WAITS_MS[Math.min(misses, RETRY_WAITS_MS.length - 1)])
      misses += 1
    }
  }
}
