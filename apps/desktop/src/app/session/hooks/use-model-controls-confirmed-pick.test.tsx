import { QueryClient } from '@tanstack/react-query'
import { act, cleanup, render, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { $activeGatewayProfile } from '@/store/profile'
import { $activeSessionId, setCurrentModel, setCurrentModelSource, setCurrentProvider } from '@/store/session'
import * as SessionStates from '@/store/session-states'

import { useModelControls } from './use-model-controls'

// NativeCluster, 2026-11-18 (Pablo: "whenever I open Hermes' it switches the model that I had been
// using"): a pick is kept as the person's model by keepPickOnNativeCluster, but a pick the switch
// first asked to confirm was applied to its session and never kept, so Hermes opened on the old one.

const keepPick = vi.hoisted(() => vi.fn(async () => true))
const confirmMock = vi.fn()

vi.mock('@/store/native-cluster-pick', () => ({ keepPickOnNativeCluster: keepPick }))
vi.mock('@/hermes', () => ({ getGlobalModelInfo: vi.fn(), setApiRequestProfile: vi.fn(), setGlobalModel: vi.fn() }))
vi.mock('@/store/confirm', () => ({ confirm: (...args: unknown[]) => confirmMock(...args) }))
vi.mock('@/store/notifications', () => ({ dismissNotification: vi.fn(), notify: vi.fn(), notifyError: vi.fn() }))
vi.mock('@/i18n', async importOriginal => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useI18n: () => ({
    t: {
      desktop: { modelSwitchFailed: 'Model switch failed' },
      shell: { modelMenu: { pickDeferred: (model: string) => `${model} applies from your next message` } }
    }
  })
}))

type Controls = ReturnType<typeof useModelControls>

function Harness({ onReady, requestGateway }: { onReady: (c: Controls) => void; requestGateway: never }) {
  onReady(useModelControls({ queryClient: new QueryClient(), requestGateway }))

  return null
}

describe('a model picked in a running chat on NativeCluster', () => {
  beforeEach(() => {
    keepPick.mockClear()
    confirmMock.mockReset()
    $activeGatewayProfile.set('default')
    $activeSessionId.set('session-1')
    setCurrentModel('agent/qwen3.8:27b')
    setCurrentModelSource('')
    setCurrentProvider('custom:nativecluster')
    SessionStates.$sessionStates.set({})
  })

  afterEach(() => {
    cleanup()
    $activeSessionId.set(null)
    setCurrentModel('')
    setCurrentProvider('')
  })

  it('is kept as the person’s model once it applies', async () => {
    const requestGateway = vi.fn(async () => ({ key: 'model', value: 'agent/gemma4:31b-q8' }))
    let controls!: Controls

    render(<Harness onReady={c => (controls = c)} requestGateway={requestGateway as never} />)
    await act(() => controls.selectModel({ model: 'agent/gemma4:31b-q8', provider: 'custom:nativecluster' }))

    expect(keepPick).toHaveBeenCalledWith('custom:nativecluster', 'agent/gemma4:31b-q8')
  })

  it('is kept as the person’s model when it was confirmed first', async () => {
    const requestGateway = vi
      .fn()
      .mockResolvedValueOnce({ confirm_message: 'Switching reads the whole chat again.', confirm_required: true })
      .mockResolvedValueOnce({ key: 'model', value: 'agent/gemma4:31b-q8' })

    confirmMock.mockResolvedValueOnce(true)
    let controls!: Controls

    render(<Harness onReady={c => (controls = c)} requestGateway={requestGateway as never} />)
    await act(() => controls.selectModel({ model: 'agent/gemma4:31b-q8', provider: 'custom:nativecluster' }))

    await waitFor(() => expect(requestGateway).toHaveBeenCalledTimes(2))
    await waitFor(() => expect(keepPick).toHaveBeenCalledWith('custom:nativecluster', 'agent/gemma4:31b-q8'))
  })

  it('is not kept when the person declines it', async () => {
    const requestGateway = vi.fn().mockResolvedValueOnce({ confirm_message: 'Switching reads the whole chat again.',
      confirm_required: true })

    confirmMock.mockResolvedValueOnce(false)
    let controls!: Controls

    render(<Harness onReady={c => (controls = c)} requestGateway={requestGateway as never} />)
    await act(() => controls.selectModel({ model: 'agent/gemma4:31b-q8', provider: 'custom:nativecluster' }))
    await act(async () => {})

    expect(keepPick).not.toHaveBeenCalled()
  })
})
