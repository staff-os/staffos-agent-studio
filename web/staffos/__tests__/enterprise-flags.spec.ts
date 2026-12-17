import { afterEach, describe, expect, it } from 'vite-plus/test'
import { enterpriseFlag, enterpriseModeEnabled } from '../enterprise-flags'

/** Flags are read off <body>, the same attributes `getDatasetMap()` writes. */
const set = (key: string, value: boolean) => {
  document.documentElement.dataset[key] = value ? 'true' : 'false'
}

describe('enterprise flag resolution', () => {
  afterEach(() => {
    for (const key of Object.keys(document.documentElement.dataset))
      delete document.documentElement.dataset[key]
  })

  it('renders as upstream when no variable is set at all', () => {
    expect(enterpriseModeEnabled()).toBe(false)
    expect(enterpriseFlag('splitIntegrationsNav')).toBe(false)
    expect(enterpriseFlag('entityIcons')).toBe(false)
    expect(enterpriseFlag('enterpriseHome')).toBe(false)
    expect(enterpriseFlag('githubInstallSource')).toBe(true)
    expect(enterpriseFlag('brandAssets')).toBe(false)
    expect(enterpriseFlag('legalNotices')).toBe(true)
    expect(enterpriseFlag('externalDataSources')).toBe(true)
  })

  it('gives every customisation its enterprise value from the one switch', () => {
    set('enterpriseMode', true)

    expect(enterpriseFlag('splitIntegrationsNav')).toBe(true)
    expect(enterpriseFlag('entityIcons')).toBe(true)
    expect(enterpriseFlag('copyOverlay')).toBe(true)
    expect(enterpriseFlag('enterpriseHome')).toBe(true)
    expect(enterpriseFlag('workspaceSwitcher')).toBe(true)
    expect(enterpriseFlag('docLinks')).toBe(false)
    expect(enterpriseFlag('communityLinks')).toBe(false)
    expect(enterpriseFlag('pluginDebugEntry')).toBe(false)
    expect(enterpriseFlag('githubInstallSource')).toBe(false)
    expect(enterpriseFlag('brandAssets')).toBe(true)
    expect(enterpriseFlag('legalNotices')).toBe(false)
    expect(enterpriseFlag('externalDataSources')).toBe(false)
  })

  it('lets one item be overridden without leaving enterprise mode', () => {
    set('enterpriseMode', true)
    set('showPluginDebugEntry', true)

    expect(enterpriseFlag('pluginDebugEntry')).toBe(true)
    // The override is one item, not a way out of the mode.
    expect(enterpriseFlag('docLinks')).toBe(false)
  })

  it('shows the workspace switcher by default but respects an explicit override', () => {
    expect(enterpriseFlag('workspaceSwitcher')).toBe(true)
    set('enterpriseMode', true)
    expect(enterpriseFlag('workspaceSwitcher')).toBe(true)
    set('showWorkspaceSwitcher', false)
    expect(enterpriseFlag('workspaceSwitcher')).toBe(false)
  })

  it('lets one item be turned on outside enterprise mode', () => {
    set('splitIntegrationsNav', true)

    expect(enterpriseModeEnabled()).toBe(false)
    expect(enterpriseFlag('splitIntegrationsNav')).toBe(true)
    expect(enterpriseFlag('entityIcons')).toBe(false)
  })

  it('reads an unparseable value as unset rather than failing', () => {
    set('enterpriseMode', true)
    document.documentElement.dataset.enterpriseHome = 'yes'

    expect(enterpriseFlag('enterpriseHome')).toBe(true)
  })
})
