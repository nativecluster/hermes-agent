// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'

import { createProfile, getProfiles, PROFILE_CREATE_TIMEOUT_MS } from './profiles'

describe('createProfile request timeout', () => {
  const originalDesktop = window.hermesDesktop

  afterEach(() => {
    window.hermesDesktop = originalDesktop
  })

  it('passes a timeout exceeding default-plugins preflight (120s) + skill seeding (60s)', async () => {
    const api = vi.fn(async () => ({ name: 'work', ok: true, path: '/tmp/work' }))
    window.hermesDesktop = { api } as unknown as Window['hermesDesktop']

    await createProfile({ name: 'work' })

    expect(PROFILE_CREATE_TIMEOUT_MS).toBeGreaterThanOrEqual(180_000)
    expect(api).toHaveBeenCalledWith(
      expect.objectContaining({
        path: '/api/profiles',
        method: 'POST',
        body: { name: 'work' },
        timeoutMs: PROFILE_CREATE_TIMEOUT_MS
      })
    )
  })
})

describe('the profile list on NativeCluster', () => {
  const originalDesktop = window.hermesDesktop

  afterEach(() => {
    window.hermesDesktop = originalDesktop
  })

  const listed = {
    profiles: [
      { name: 'default', is_default: true, path: '/data/hermes' },
      { name: 'hermes-setup', is_default: false, path: '/data/hermes/profiles/hermes-setup' }
    ]
  }

  // A person's window serves their own profile alone (its gateway refuses any other), while an install
  // upgraded from Hermes 0.21 still lists the hermes-setup profile that setup left.
  it("is the person's own profile alone", async () => {
    const api = vi.fn(async () => listed)
    window.hermesDesktop = { api, nativeCluster: true } as unknown as Window['hermesDesktop']

    expect((await getProfiles()).profiles.map(p => p.name)).toEqual(['default'])
  })

  it('is every profile elsewhere', async () => {
    const api = vi.fn(async () => listed)
    window.hermesDesktop = { api } as unknown as Window['hermesDesktop']

    expect((await getProfiles()).profiles.map(p => p.name)).toEqual(['default', 'hermes-setup'])
  })
})
