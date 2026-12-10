// NativeCluster: Hermes's Settings → Model offers the group's models alone,
// under the provider's own name (Pablo, 2026-11-02, on Settings → Model → Main
// model showing provider "custom" and model "agent": "currently hermes doesn't
// show our models in the model selection menu ... we need to modify it to show
// our models"). The row is hermes_cli/nativecluster_models.py's.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'

import type * as ConfigApi from '@/api/config'
import { clearNotifications } from '@/store/notifications'

beforeAll(() => {
  Element.prototype.scrollIntoView = vi.fn()
  Element.prototype.hasPointerCapture = vi.fn(() => false)
  Element.prototype.releasePointerCapture = vi.fn()
  Object.defineProperty(window, 'hermesDesktop', { configurable: true, value: { nativeCluster: true } })
})

afterAll(() => {
  Reflect.deleteProperty(window, 'hermesDesktop')
})

const getGlobalModelInfo = vi.fn()
const getGlobalModelOptions = vi.fn()
const getAuxiliaryModels = vi.fn()
const getMoaModels = vi.fn()
const setModelAssignment = vi.fn()
const getHermesConfigRecord = vi.fn()

vi.mock('@/hermes', async () => ({
  ...(await vi.importActual<typeof ConfigApi>('@/api/config')),
  getGlobalModelInfo: (profile?: null | string) => getGlobalModelInfo(profile),
  getGlobalModelOptions: (opts?: unknown, profile?: null | string) => getGlobalModelOptions(opts, profile),
  getAuxiliaryModels: (profile?: null | string) => getAuxiliaryModels(profile),
  getApiRequestProfile: () => 'default',
  getMoaModels: (profile?: null | string) => getMoaModels(profile),
  profileScopeKey: (scope?: null | string) => (scope ?? '').trim() || 'default',
  setModelAssignment: (body: unknown) => setModelAssignment(body),
  getRecommendedDefaultModel: vi.fn(),
  saveMoaModels: vi.fn(),
  setEnvVar: vi.fn(),
  getHermesConfigRecord: () => getHermesConfigRecord(),
  saveHermesConfig: vi.fn(),
  setApiRequestProfile: () => {}
}))

vi.mock('../hooks/use-on-profile-switch', () => ({ useOnProfileSwitch: () => {} }))

const { ModelSettings } = await import('./model-settings')
const { settingsSubpages } = await import('./subpages')

// The host's list, best first, as the composer's model menu lists it.
const MODELS = ['agent/gemma4:31b-q8', 'agent/qwen3.8:27b', 'agent/gemma4:12b-vision']

const ROW = {
  slug: 'custom:nativecluster',
  name: 'NativeCluster',
  aliases: ['nativecluster', 'custom'],
  models: MODELS,
  authenticated: true,
  auth_type: 'nativecluster',
  api_url: 'http://models.nativecluster.invalid/v1'
}

beforeEach(() => {
  // The package's settings name the provider by its key (managed/config.yaml).
  getGlobalModelInfo.mockResolvedValue({ provider: 'nativecluster', model: 'agent/gemma4:31b-q8' })
  getGlobalModelOptions.mockResolvedValue({ providers: [ROW], provider: 'nativecluster', model: MODELS[0] })
  getAuxiliaryModels.mockResolvedValue({
    main: { provider: 'nativecluster', model: 'agent/gemma4:31b-q8' },
    tasks: [
      { task: 'vision', provider: 'nativecluster', model: 'agent', base_url: '' },
      { task: 'title_generation', provider: 'nativecluster', model: 'agent/qwen3.8:27b', base_url: '' }
    ]
  })
  getMoaModels.mockResolvedValue(null)
  setModelAssignment.mockResolvedValue({
    ok: true,
    provider: 'custom:nativecluster',
    model: 'agent/qwen3.8:27b',
    gateway_tools: []
  })
  getHermesConfigRecord.mockResolvedValue({ agent: { reasoning_effort: 'medium' } })
})

afterEach(() => {
  cleanup()
  clearNotifications()
  vi.clearAllMocks()
})

function renderPage(subpage: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })

  return render(
    <MemoryRouter>
      <QueryClientProvider client={client}>
        <ModelSettings subpage={subpage} />
      </QueryClientProvider>
    </MemoryRouter>
  )
}

const optionNames = () => screen.getAllByRole('option').map(option => option.textContent)

describe('Settings → Model on NativeCluster', () => {
  it("shows the provider as NativeCluster and the cluster's models by name, best first, with no typed model", async () => {
    renderPage('main')

    const provider = await screen.findByRole('combobox', { name: 'Provider' })
    await waitFor(() => expect(provider.textContent).toBe('NativeCluster'))
    expect(screen.queryByText('Set up provider')).toBeNull()

    const model = screen.getByRole('combobox', { name: 'Model' })
    expect(model.textContent).toBe('Gemma4:31BQ8')

    fireEvent.click(model)
    await screen.findAllByRole('option')
    expect(optionNames()).toEqual(['Gemma4:31BQ8', 'Qwen3.8:27B', 'Gemma4:12B Vision'])
    expect(screen.queryByText('Custom model…')).toBeNull()
  })

  it('offers no provider but NativeCluster', async () => {
    renderPage('main')

    const provider = await screen.findByRole('combobox', { name: 'Provider' })
    await waitFor(() => expect(provider.textContent).toBe('NativeCluster'))
    fireEvent.click(provider)
    await screen.findAllByRole('option')
    expect(optionNames()).toEqual(['NativeCluster'])
  })

  it('Apply makes the chosen model the default for new sessions', async () => {
    renderPage('main')

    const provider = await screen.findByRole('combobox', { name: 'Provider' })
    await waitFor(() => expect(provider.textContent).toBe('NativeCluster'))
    fireEvent.click(screen.getByRole('combobox', { name: 'Model' }))
    fireEvent.click(await screen.findByRole('option', { name: 'Qwen3.8:27B' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Apply' }))

    await waitFor(() =>
      expect(setModelAssignment).toHaveBeenCalledWith({
        model: 'agent/qwen3.8:27b',
        // The saved provider's own name, which the row answers to.
        provider: 'nativecluster',
        scope: 'main',
        base_url: 'http://models.nativecluster.invalid/v1'
      })
    )
  })

  it("names a helper task's route NativeCluster, its models by name, and offers the cluster's alone", async () => {
    renderPage('auxiliary')

    expect(await screen.findByText('NativeCluster · Best available')).toBeTruthy()
    expect(screen.getByText('NativeCluster · Qwen3.8:27B')).toBeTruthy()

    fireEvent.click(screen.getAllByRole('button', { name: 'Change' })[0])
    const model = await screen.findByRole('combobox', { name: 'Vision model' })
    expect((await screen.findByRole('combobox', { name: 'Vision provider' })).textContent).toBe('NativeCluster')
    fireEvent.click(model)
    await screen.findAllByRole('option')
    expect(optionNames()).toEqual(['Best available', 'Gemma4:31BQ8', 'Qwen3.8:27B', 'Gemma4:12B Vision'])
  })

  it('has no Mixture of Agents page, whose presets name hosted providers', () => {
    expect(settingsSubpages('config:model').map(page => page.id)).toEqual([
      'main',
      'fallbacks',
      'auxiliary',
      'delegation'
    ])
  })
})
