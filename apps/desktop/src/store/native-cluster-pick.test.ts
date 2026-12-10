// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest'

import { TRANSLATIONS } from '@/i18n'
import { parseErrorSurface } from '@/lib/error-surface'
import { errorCardText } from '@/lib/error-surface-copy'

import { keepPickOnNativeCluster } from './native-cluster-pick'

// Hermes 0.22.9 on NativeCluster (2026-11-13): a composer pick lived in the window's own storage,
// which NativeCluster's window starts empty at every open, and a route Hermes lost itself read
// "The AI service rejected your sign-in".

function bridge(nativeCluster: boolean) {
  const calls: { body?: unknown; path: string }[] = []
  Object.defineProperty(window, 'hermesDesktop', {
    configurable: true,
    value: {
      api: async (request: { body?: unknown; path: string }) => {
        calls.push(request)

        return { ok: true }
      },
      nativeCluster
    }
  })

  return calls
}

afterEach(() => {
  Reflect.deleteProperty(window, 'hermesDesktop')
})

describe('a pick in the composer on NativeCluster', () => {
  it('is saved as the person’s main model, where Settings → Model saves it', async () => {
    const calls = bridge(true)

    expect(await keepPickOnNativeCluster('custom:nativecluster', 'agent/qwen3.8:27b')).toBe(true)
    expect(calls).toHaveLength(1)
    expect(calls[0].path).toBe('/api/model/set')
    expect(calls[0].body).toMatchObject({ model: 'agent/qwen3.8:27b', provider: 'custom:nativecluster', scope: 'main' })
  })

  it('saves nothing elsewhere, where a composer pick stays the window’s', async () => {
    const calls = bridge(false)

    expect(await keepPickOnNativeCluster('openrouter', 'some/model')).toBe(false)
    expect(calls).toHaveLength(0)
  })
})

describe('a failure Hermes words as a rejected sign-in', () => {
  const surface = parseErrorSurface({ code: 'auth_permanent', layer: 'auth', provider: 'custom', retryable: false })

  it('names no sign-in and no “AI service” on NativeCluster', () => {
    bridge(true)
    const card = errorCardText(TRANSLATIONS.en.assistant.thread, surface)

    expect(`${card.title} ${card.body}`).not.toMatch(/sign-in|sign in|credentials|AI service/i)
    expect(`${card.title} ${card.body}`).toMatch(/NativeCluster|group’s models/)
  })

  it('keeps Hermes’s own words elsewhere', () => {
    bridge(false)

    const card = errorCardText(TRANSLATIONS.en.assistant.thread, surface)

    expect(`${card.title} ${card.body}`).not.toMatch(/NativeCluster|group’s models/)
    expect(card.title).toMatch(/rejected your/)
  })
})
