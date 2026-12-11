// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest'

import { connectorIconUrl } from './connector-tools'

describe('connectorIconUrl', () => {
  afterEach(() => {
    delete (window as { hermesDesktop?: unknown }).hermesDesktop
  })

  it("is Composio's logo where the page may load it", () => {
    expect(connectorIconUrl('canva')).toBe('https://logos.composio.dev/api/canva')
  })

  it("is Hermes's own server's copy on NativeCluster, whose window loads no picture from elsewhere", () => {
    Object.assign(window, {
      hermesDesktop: { connectorLogoUrl: (slug: string) => `/nc/connector-logo/${slug}`, nativeCluster: true }
    })

    expect(connectorIconUrl('canva')).toBe('/nc/connector-logo/canva')
  })
})
