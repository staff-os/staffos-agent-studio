import { afterEach, describe, expect, it } from 'vite-plus/test'
import {
  enterpriseDefaultAgentIcon,
  enterpriseDefaultAppIcon,
  resolveIconUrl,
  resolveShippedIconUrl,
} from '../default-entity-icons'

/** Flags are read off <body>, the same attributes `getDatasetMap()` writes. */
const setEnterpriseMode = (enabled: boolean) => {
  document.documentElement.dataset.enterpriseMode = String(enabled)
}

describe('enterprise default icons', () => {
  afterEach(() => {
    delete document.documentElement.dataset.enterpriseMode
    delete document.documentElement.dataset.enterpriseEntityIcons
    delete document.documentElement.dataset.basePath
  })

  it('leaves upstream emoji defaults in place outside enterprise mode', () => {
    expect(enterpriseDefaultAppIcon()).toBeUndefined()
    expect(enterpriseDefaultAgentIcon()).toBeUndefined()
  })

  it('seeds a new app with the workflow mark and a new agent with the robot', () => {
    setEnterpriseMode(true)
    // Stored bare, even under a base path: the prefix is a deployment setting, and a copy of one
    // inside a data row is wrong the moment the deployment moves.
    document.documentElement.dataset.basePath = '/dify'

    // `link` is an icon type the backend already stores; nothing here is a sentinel value.
    expect(enterpriseDefaultAppIcon()).toEqual({
      type: 'link',
      icon: '/staffos/app-icon-workflow.svg',
      url: '/staffos/app-icon-workflow.svg',
    })
    expect(enterpriseDefaultAgentIcon()).toEqual({
      type: 'link',
      icon: '/staffos/agent-icon-robot.svg',
      url: '/staffos/agent-icon-robot.svg',
    })
  })

  it('lets a deployment keep upstream emoji without leaving enterprise mode', () => {
    setEnterpriseMode(true)
    document.documentElement.dataset.enterpriseEntityIcons = 'false'

    expect(enterpriseDefaultAppIcon()).toBeUndefined()
  })

  it('resolves a link icon to its own URL and ignores every other icon type', () => {
    // Upstream's AppIcon draws `image` from a signed `icon_url`; a link icon has no such field.
    expect(resolveIconUrl('link', '/staffos/app-icon-workflow.svg')).toBe(
      '/staffos/app-icon-workflow.svg',
    )
    expect(resolveIconUrl('link', 'https://cdn.example.com/icon.png')).toBe(
      'https://cdn.example.com/icon.png',
    )
    expect(resolveIconUrl('emoji', '🤖')).toBeUndefined()
    expect(resolveIconUrl('image', 'file-id')).toBeUndefined()
    expect(resolveIconUrl('link', undefined)).toBeUndefined()
  })

  describe('resolveShippedIconUrl', () => {
    it('leaves every URL alone on a root deployment', () => {
      expect(resolveShippedIconUrl('/staffos/app-icon-workflow.svg')).toBe(
        '/staffos/app-icon-workflow.svg',
      )
    })

    // The reported breakage: rows written before the console moved under /dify hold a bare path,
    // and every one of them drew a broken image until the prefix was put back at render time.
    it('points a shipped asset at where this container serves it', () => {
      document.documentElement.dataset.basePath = '/dify'

      expect(resolveShippedIconUrl('/staffos/agent-icon-robot.svg')).toBe(
        '/dify/staffos/agent-icon-robot.svg',
      )
    })

    it('does not prefix a row that already carries it', () => {
      document.documentElement.dataset.basePath = '/dify'

      expect(resolveShippedIconUrl('/dify/staffos/agent-icon-robot.svg')).toBe(
        '/dify/staffos/agent-icon-robot.svg',
      )
    })

    // Narrow on purpose: an absolute URL is another host's, and the signed URL behind an `image`
    // icon is the API's to compose. Prefixing either would break an icon that works today.
    it('touches nothing that is not a shipped asset', () => {
      document.documentElement.dataset.basePath = '/dify'

      expect(resolveShippedIconUrl('https://cdn.example.com/icon.png')).toBe(
        'https://cdn.example.com/icon.png',
      )
      expect(resolveShippedIconUrl('/files/abc/file-preview?timestamp=1')).toBe(
        '/files/abc/file-preview?timestamp=1',
      )
      expect(resolveShippedIconUrl(undefined)).toBeUndefined()
    })
  })
})
