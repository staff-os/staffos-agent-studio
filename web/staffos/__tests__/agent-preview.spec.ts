import { afterEach, describe, expect, it } from 'vite-plus/test'
import { agentPreviewEditionAllowed } from '../agent-preview'

describe('agent preview edition gate', () => {
  afterEach(() => {
    delete document.documentElement.dataset.enterpriseMode
  })

  it('keeps upstream behaviour without enterprise mode', () => {
    expect(agentPreviewEditionAllowed('COMMUNITY')).toBe(false)
    expect(agentPreviewEditionAllowed('ENTERPRISE')).toBe(true)
    expect(agentPreviewEditionAllowed('CLOUD')).toBe(true)
    expect(agentPreviewEditionAllowed(undefined)).toBe(true)
  })

  it('allows preview on a community build in enterprise mode', () => {
    document.documentElement.dataset.enterpriseMode = 'true'

    expect(agentPreviewEditionAllowed('COMMUNITY')).toBe(true)
  })
})
