import { PROMPT_SUBMIT_REQUEST_TIMEOUT_MS } from '@/hermes'
import { NATIVE_CLUSTER_SEND, onNativeCluster } from '@/lib/native-cluster'
import { activeGateway } from '@/store/gateway'
import { reconnectGateway } from '@/store/gateway-reconnect'
import { dismissNotification, notify } from '@/store/notifications'
import { $gatewayState } from '@/store/session'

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
 *
 * The person sees where the message is, never a spinner alone: Sending… once it takes longer than
 * a moment, Reconnecting to NativeCluster… (retrying) while it waits to go again, with Retry now,
 * and nothing once Hermes has it. Retry now, or the window's socket opening again, ends the wait
 * at once.
 */
export const ACK_TIMEOUT_MS = 10_000
export const SENDING_NOTICE_MS = 2_000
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

  return deliverOnNativeCluster<T>(
    String(params.submission_id ?? params.input_id ?? ''),
    timeoutMs => requestGateway<T>('prompt.submit', params, timeoutMs),
    requestGateway
  )
}

/** A request Hermes takes once by its id, sent as a message is (above) until Hermes answers it:
 *  prompt.submit, and the session.create a new chat's first message makes its session with
 *  (use-session-actions/session-create-request.ts). `requestGateway` asks its socket the ping. */
export function deliverOnNativeCluster<T>(
  id: string,
  send: (timeoutMs: number) => Promise<T>,
  requestGateway: GatewayRequest
): Promise<T> {
  return deliver<T>({
    id,
    send,
    socketAnswers: () => requestGateway('gateway.ping', {}, PING_TIMEOUT_MS).then(
      () => true,
      () => false
    ),
    // Its pending requests fail as a closed socket's do, so each is sent again on the next.
    dropSocket: () => activeGateway()?.invalidate()
  })
}

export interface Delivery<T> {
  id: string
  send: (timeoutMs: number) => Promise<T>
  socketAnswers: () => Promise<boolean>
  dropSocket: () => void
}

export async function deliver<T>({ id, send, socketAnswers, dropSocket }: Delivery<T>): Promise<T> {
  const notice = new SendNotice(id)

  try {
    for (let misses = 0; ; ) {
      try {
        return await send(ACK_TIMEOUT_MS)
      } catch (error) {
        if (!sentWithoutVerdict(error)) {
          throw error
        }

        const unanswered = /request timed out/i.test(message(error))

        if (unanswered && (await socketAnswers())) {
          notice.show('info', NATIVE_CLUSTER_SEND.busy)

          continue
        }

        if (unanswered) {
          dropSocket()
        }

        notice.reconnecting()
        await notice.wait(RETRY_WAITS_MS[Math.min(misses, RETRY_WAITS_MS.length - 1)])
        misses += 1
      }
    }
  } finally {
    notice.done()
  }
}

/** One send's toast, until Hermes has the message or refuses it, and its wait to go again. */
class SendNotice {
  private readonly key: string
  private readonly sending: ReturnType<typeof setTimeout>
  private readonly offState: () => void
  private wake: (() => void) | null = null

  constructor(id: string) {
    this.key = `nativecluster-send:${id}`
    this.sending = setTimeout(() => this.show('info', NATIVE_CLUSTER_SEND.sending), SENDING_NOTICE_MS)
    this.offState = $gatewayState.listen(state => {
      if (state === 'open') {
        this.wake?.()
      }
    })
  }

  show(kind: 'info' | 'warning', text: string, title?: string, retry = false) {
    clearTimeout(this.sending)
    // Persistent: another send's start clears the window's notices, never this one.
    notify({
      id: this.key,
      kind,
      title,
      message: text,
      durationMs: 0,
      persistent: true,
      ...(retry && { action: { label: NATIVE_CLUSTER_SEND.retryNow, onClick: () => this.retryNow() } })
    })
  }

  /** Ends the wait; with the window's socket down, also dials it now rather than at its next
   *  backoff step, which the send then rides (a first message's session.create included). */
  retryNow() {
    if ($gatewayState.get() !== 'open') {
      void reconnectGateway().catch(() => undefined)
    }

    this.wake?.()
  }

  reconnecting() {
    this.show('warning', NATIVE_CLUSTER_SEND.reconnectingBody, NATIVE_CLUSTER_SEND.reconnecting, true)
  }

  wait(ms: number): Promise<void> {
    return new Promise(resolve => {
      const timer = setTimeout(() => this.wake?.(), ms)

      this.wake = () => {
        clearTimeout(timer)
        this.wake = null
        resolve()
      }
    })
  }

  done() {
    clearTimeout(this.sending)
    this.offState()
    dismissNotification(this.key)
  }
}
