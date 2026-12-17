import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vite-plus/test'
import { DataSourceType } from '@/models/datasets'

/**
 * [staffos] The knowledge-base wizard on an intranet: uploading files is the source that works,
 * so it is the one left standing.
 *
 * Both crawlers are enabled in the config mock, so what removes the web entry here is the
 * enterprise switch rather than an unconfigured crawler -- the two conditions are separate, and
 * upstream's own spec already covers the unconfigured one.
 */

vi.mock('@/config', () => ({
  ENABLE_WEBSITE_FIRECRAWL: true,
  ENABLE_WEBSITE_JINAREADER: true,
  ENABLE_WEBSITE_WATERCRAWL: false,
}))

vi.mock('../../app/components/datasets/create/index.module.css', () => ({
  default: {
    dataSourceItem: 'ds-item',
    active: 'active',
    disabled: 'disabled',
    datasetIcon: 'icon',
    notion: 'notion-icon',
    web: 'web-icon',
  },
}))

const { default: DataSourceTypeSelector } =
  await import('@/app/components/datasets/create/step-one/components/data-source-type-selector')

const props = {
  currentType: DataSourceType.FILE,
  disabled: false,
  onChange: vi.fn(),
  onClearPreviews: vi.fn(),
}

const label = (key: 'file' | 'notion' | 'web') =>
  `datasetCreation.stepOne.dataSourceType.${key}` as const

describe('knowledge-base data sources', () => {
  afterEach(() => {
    for (const key of Object.keys(document.documentElement.dataset)) delete document.documentElement.dataset[key]
  })

  it('offers only the source an air-gapped deployment can reach', () => {
    document.documentElement.dataset.enterpriseMode = 'true'

    render(<DataSourceTypeSelector {...props} />)

    expect(screen.getByText(label('file'))).toBeInTheDocument()
    expect(screen.queryByText(label('notion'))).not.toBeInTheDocument()
    expect(screen.queryByText(label('web'))).not.toBeInTheDocument()
  })

  it('gives both back to a deployment that has a route to them', () => {
    document.documentElement.dataset.enterpriseMode = 'true'
    document.documentElement.dataset.showExternalDataSources = 'true'

    render(<DataSourceTypeSelector {...props} />)

    expect(screen.getByText(label('notion'))).toBeInTheDocument()
    expect(screen.getByText(label('web'))).toBeInTheDocument()
  })
})
