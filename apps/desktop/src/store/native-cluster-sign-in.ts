import { atom } from 'nanostores'

import { listOAuthProviders, type ProfileScope } from '@/hermes'
import { onNativeCluster } from '@/lib/native-cluster'
import { readKey, writeKey } from '@/lib/storage'

import { NOUS_PROVIDER_ID } from './free-tier'

/**
 * Hermes's first screen on NativeCluster: its sign-in, then the model, before anything else
 * (Pablo, 2026-10-27: "we need to do the setup portion for login + model selection for the agent
 * modifying just the beginning").
 *
 * Elsewhere that screen asks for a model provider, and Hermes signs in with the one it picks, or
 * the free tier carries the guided setup. On NativeCluster the models are the group's, so Hermes
 * never asks for one, and its Nous sign-in (for Gmail, Calendar, Slack and the rest of Nous's
 * tools) would otherwise never come before the guided setup, whose chat starts without the tools
 * a signed-in account brings (a chat's tools are fixed when it starts). So the screen comes first:
 * Hermes's own sign-in card offering that one sign-in, then its model card with the group's
 * models, and the guided setup starts once it is done (store/onboarding-run.ts). Already signed in,
 * it is done; put off, it never asks again.
 */
export type NativeClusterSignIn = 'checking' | 'done' | 'needed'

const DONE_KEY = 'hermes-nativecluster-sign-in-v1'

const initial = (): NativeClusterSignIn => (!onNativeCluster() || readKey(DONE_KEY) === '1' ? 'done' : 'checking')

export const $nativeClusterSignIn = atom<NativeClusterSignIn>(initial())

let checking: null | Promise<void> = null

/** Whether a Nous account (not the free-tier identity) is signed in: the Accounts row's own status.
 *  `null` when the provider list could not be read, which is not proof either way. */
export async function nousAccountSignedIn(profile?: ProfileScope): Promise<boolean | null> {
  try {
    const { providers } = await listOAuthProviders(profile)
    const nous = providers.find(provider => provider.id === NOUS_PROVIDER_ID)

    return Boolean(nous?.status.logged_in && nous.status.free_tier !== true)
  } catch {
    return null
  }
}

/** Reads whether a Nous account is signed in, once, while the answer is owed. */
export function checkNativeClusterSignIn(profile?: ProfileScope): Promise<void> {
  if ($nativeClusterSignIn.get() !== 'checking') {
    return Promise.resolve()
  }

  const read =
    checking ??
    nousAccountSignedIn(profile).then(signedIn => {
      checking = null

      if ($nativeClusterSignIn.get() !== 'checking') {
        return
      }

      if (signedIn === true) {
        finishNativeClusterSignIn()
      } else {
        $nativeClusterSignIn.set('needed')
      }
    })

  checking = read

  return read
}

/** A Nous sign-in on the first screen failed (Nous out of reach, a refused code): only then is it
 *  put off for this launch ("I'll sign in later"), so Hermes still opens. */
export const $nousSignInFailed = atom(false)

/** The first screen is done with: signed in (`signedIn`, never asked again), or put off after a
 *  failed sign-in, for this launch only (asked again at the next). The sign-in is part of Hermes's
 *  setup on NativeCluster (Pablo, 2026-10-27: "I think it is okay to require uses to log into
 *  their Nous Account as part of the setup"): Nous's connectors come with it. */
export function finishNativeClusterSignIn(signedIn = true): void {
  if (signedIn) {
    writeKey(DONE_KEY, '1')
  }

  $nativeClusterSignIn.set('done')
}

/** Resolves once the first screen is done with (at once off NativeCluster), reading whether a Nous
 *  account is signed in when that is still owed. */
export function nativeClusterFirstScreenDone(profile?: ProfileScope): Promise<void> {
  if ($nativeClusterSignIn.get() === 'done') {
    return Promise.resolve()
  }

  void checkNativeClusterSignIn(profile)

  return new Promise(resolve => {
    const stop = $nativeClusterSignIn.subscribe(state => {
      if (state === 'done') {
        queueMicrotask(() => stop())
        resolve()
      }
    })
  })
}

export function resetNativeClusterSignInForTests(): void {
  checking = null
  $nousSignInFailed.set(false)
  $nativeClusterSignIn.set(initial())
}
