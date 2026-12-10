// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import { makeOAuthProvider } from '@/test/oauth-provider'

import {
  $nativeClusterSignIn,
  checkNativeClusterSignIn,
  resetNativeClusterSignInForTests
} from './native-cluster-sign-in'
import {
  $desktopOnboarding,
  confirmOnboardingModel,
  type DesktopOnboardingState,
  type OnboardingContext,
  showTheGroupsModel,
  submitOnboardingCode
} from './onboarding'

const GROUPS_MODEL = 'agent/gemma4:31b'

function baseState(overrides: Partial<DesktopOnboardingState> = {}): DesktopOnboardingState {
  return {
    configured: true,
    flow: { status: 'idle' },
    mode: 'oauth',
    providers: null,
    reason: null,
    requested: false,
    firstRunSkipped: false,
    manual: false,
    localEndpoint: false,
    freeTierReady: false,
    ...overrides
  }
}

function onNativeCluster(api: (request: { body?: unknown; path: string }) => Promise<unknown>) {
  Object.defineProperty(window, 'hermesDesktop', {
    configurable: true,
    value: { api, nativeCluster: true }
  })
  resetNativeClusterSignInForTests()
}

function nousRow(loggedIn: boolean) {
  const nous = makeOAuthProvider('nous', 'Nous Portal')

  return { ...nous, status: { ...nous.status, logged_in: loggedIn } }
}

const gateway: OnboardingContext['requestGateway'] = async method => {
  if (method === 'reload.env') {
    return {} as never
  }

  throw new Error(`unexpected gateway method: ${method}`)
}

describe("Hermes's first screen on NativeCluster", () => {
  beforeEach(() => {
    window.localStorage.clear()
    $desktopOnboarding.set(baseState())
  })

  afterEach(() => {
    window.localStorage.clear()
    $desktopOnboarding.set(baseState())
    Reflect.deleteProperty(window, 'hermesDesktop')
    resetNativeClusterSignInForTests()
  })

  it('is owed until a Nous account is signed in', async () => {
    let signedIn = false
    onNativeCluster(async ({ path }) => {
      if (path === '/api/providers/oauth') {
        return { providers: [nousRow(signedIn)] }
      }

      throw new Error(`unexpected api path: ${path}`)
    })
    expect($nativeClusterSignIn.get()).toBe('checking')
    await checkNativeClusterSignIn()
    expect($nativeClusterSignIn.get()).toBe('needed')

    signedIn = true
    resetNativeClusterSignInForTests()
    await checkNativeClusterSignIn()
    expect($nativeClusterSignIn.get()).toBe('done')

    // Done stays done: the next launch never asks again.
    resetNativeClusterSignInForTests()
    expect($nativeClusterSignIn.get()).toBe('done')
  })

  it('keeps the group’s model after the sign-in, and the confirm card ends the screen', async () => {
    const calls: string[] = []
    onNativeCluster(async ({ path }) => {
      calls.push(path)

      if (path === '/api/providers/oauth/nous/submit') {
        return { ok: true, status: 'approved' }
      }

      if (path.startsWith('/api/model/options')) {
        return {
          model: GROUPS_MODEL,
          provider: 'custom',
          providers: [{ name: 'NativeCluster', slug: 'custom', models: [GROUPS_MODEL, 'agent/qwen3.8:27b'] }]
        }
      }

      throw new Error(`unexpected api path: ${path}`)
    })
    $nativeClusterSignIn.set('needed')
    $desktopOnboarding.set(
      baseState({
        flow: {
          status: 'awaiting_user',
          provider: makeOAuthProvider('nous', 'Nous Portal'),
          start: { auth_url: 'https://portal.example/auth', expires_in: 600, flow: 'pkce', session_id: 's' },
          code: 'code'
        }
      })
    )

    await submitOnboardingCode({ requestGateway: gateway })

    const { flow } = $desktopOnboarding.get()
    expect(flow.status).toBe('confirming_model')

    if (flow.status === 'confirming_model') {
      expect([flow.currentModel, flow.providerSlug, flow.label]).toEqual([GROUPS_MODEL, 'custom', 'Nous Portal'])
    }

    // Nous's own default is never asked for or assigned: Hermes thinks on the group's models.
    expect(calls.some(path => path.startsWith('/api/model/recommended-default'))).toBe(false)
    expect(calls).not.toContain('/api/model/set')
    expect($nativeClusterSignIn.get()).toBe('needed')

    confirmOnboardingModel({ requestGateway: gateway })
    expect($nativeClusterSignIn.get()).toBe('done')
    expect($desktopOnboarding.get().firstRunSkipped).toBe(false)
  })

  it('a sign-in put off after a failure lasts this launch only: the next one asks again', async () => {
    onNativeCluster(async ({ path }) => {
      if (path.startsWith('/api/model/options')) {
        return { model: GROUPS_MODEL, provider: 'custom:nativecluster', providers: [] }
      }

      if (path === '/api/providers/oauth') {
        return { providers: [nousRow(false)] }
      }

      throw new Error(`unexpected api path: ${path}`)
    })
    $nativeClusterSignIn.set('needed')

    await showTheGroupsModel({ requestGateway: gateway })
    confirmOnboardingModel({ requestGateway: gateway })
    expect($nativeClusterSignIn.get()).toBe('done')

    resetNativeClusterSignInForTests()
    expect($nativeClusterSignIn.get()).toBe('checking')
    await checkNativeClusterSignIn()
    expect($nativeClusterSignIn.get()).toBe('needed')
  })
})
