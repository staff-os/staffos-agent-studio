import type { IntegrationSection } from '@/app/components/integrations/routes'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { IntegrationsSectionChrome } from '../integrations-chrome'
import { isIntegrationsSidebarHidden } from '../integrations-sidebar'

/**
 * [staffos] The strip that stands in for the "集成" sidebar on the pages the split main
 * navigation links to.
 *
 * The install control and the permission panel are upstream components with their own specs
 * and their own query fixtures; they are stubbed here so this spec stays about the two
 * decisions this module actually makes -- which sections lose the sidebar, and what the tool
 * tabs do.
 */

vi.mock('@/app/components/integrations/sidebar-actions', () => ({
  IntegrationSidebarActions: () => <div data-testid="install-actions" />,
  IntegrationSidebarUtilityActions: () => <div data-testid="utility-actions" />,
}))

vi.mock('react-i18next', async () => {
  const actual = await vi.importActual<typeof import('react-i18next')>('react-i18next')
  const { createReactI18nextMock } = await import('@/test/i18n-mock')

  return {
    ...actual,
    ...createReactI18nextMock({
      'common.staffos.integrations.toolTabs.plugin': '插件',
      'common.staffos.integrations.toolTabs.mcp': 'MCP',
      'common.staffos.integrations.toolTabs.workflow': '工作流',
      'common.staffos.integrations.toolTabs.openapi': 'OpenAPI',
    }),
  }
})

/** The flag is read off <body> in the browser, the same attribute `getDatasetMap()` writes. */
const setSplitNav = (enabled: boolean) => {
  if (enabled) document.documentElement.dataset.splitIntegrationsNav = 'true'
  else delete document.documentElement.dataset.splitIntegrationsNav
}

const renderChrome = (
  section: IntegrationSection,
  overrides: Partial<Parameters<typeof IntegrationsSectionChrome>[0]> = {},
) => {
  const onSelectSection = vi.fn()

  render(
    <IntegrationsSectionChrome
      canDebugger={false}
      canInstallPlugin={false}
      permission={undefined}
      section={section}
      showPermissionQuickPanel={false}
      onPermissionChange={vi.fn()}
      onSelectSection={onSelectSection}
      onSwitchToMarketplace={vi.fn()}
      {...overrides}
    />,
  )

  return { onSelectSection }
}

describe('isIntegrationsSidebarHidden', () => {
  beforeEach(() => {
    setSplitNav(false)
  })

  it('keeps the sidebar on every section until the deployment opts in', () => {
    const sections: IntegrationSection[] = ['provider', 'builtin', 'mcp', 'data-source']

    expect(sections.map(isIntegrationsSidebarHidden)).toEqual([false, false, false, false])
  })

  it('hides it on the sections the split navigation links to', () => {
    setSplitNav(true)

    const linked: IntegrationSection[] = [
      'provider',
      'builtin',
      'mcp',
      'workflow-tool',
      'custom-tool',
    ]

    expect(linked.every(isIntegrationsSidebarHidden)).toBe(true)
  })

  it('keeps it on the sections nothing else navigates to', () => {
    setSplitNav(true)

    // Without the sidebar these five would have no navigation at all -- the main navigation
    // does not list them, and they are not reachable from the tool tabs either.
    const unlinked: IntegrationSection[] = [
      'data-source',
      'trigger',
      'agent-strategy',
      'extension',
      'custom-endpoint',
    ]

    expect(unlinked.some(isIntegrationsSidebarHidden)).toBe(false)
  })
})

describe('IntegrationsSectionChrome', () => {
  afterEach(() => {
    setSplitNav(false)
  })

  it('lists the four kinds of tool, in order', () => {
    renderChrome('builtin')

    expect(screen.getAllByRole('radio').map((tab) => tab.textContent)).toEqual([
      '插件',
      'MCP',
      '工作流',
      'OpenAPI',
    ])
  })

  it('reports the tapped tab as a section, so it stays a real URL', async () => {
    const { onSelectSection } = renderChrome('builtin')

    await userEvent.setup().click(screen.getByRole('radio', { name: '工作流' }))

    expect(onSelectSection).toHaveBeenCalledWith('workflow-tool')
  })

  it('offers no tool tabs on the model provider page', () => {
    renderChrome('provider', { canInstallPlugin: true })

    expect(screen.queryByTestId('tab-slider-new')).not.toBeInTheDocument()
    expect(screen.getByTestId('install-actions')).toBeInTheDocument()
  })

  it('renders nothing at all when it would be empty', () => {
    const { container } = render(
      <IntegrationsSectionChrome
        canDebugger={false}
        canInstallPlugin={false}
        permission={undefined}
        section="data-source"
        showPermissionQuickPanel={false}
        onPermissionChange={vi.fn()}
        onSelectSection={vi.fn()}
        onSwitchToMarketplace={vi.fn()}
      />,
    )

    expect(container).toBeEmptyDOMElement()
  })
})
