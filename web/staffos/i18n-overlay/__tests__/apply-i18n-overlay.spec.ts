import { beforeEach, describe, expect, it, vi } from 'vite-plus/test'
import { applyI18nOverlay } from '..'

const mocks = vi.hoisted(() => ({
  brandName: 'Dify',
  brandNameZhHans: undefined as string | undefined,
}))

vi.mock('@/env', () => ({
  env: {
    get NEXT_PUBLIC_BRAND_NAME() {
      return mocks.brandName
    },
    get NEXT_PUBLIC_BRAND_NAME_ZH_HANS() {
      return mocks.brandNameZhHans
    },
  },
}))

/** The enterprise switch is read off <body>, the same attribute `getDatasetMap()` writes. */
const setEnterpriseMode = (enabled: boolean) => {
  document.documentElement.dataset.enterpriseMode = String(enabled)
}

describe('applyI18nOverlay', () => {
  beforeEach(() => {
    mocks.brandName = 'Dify'
    mocks.brandNameZhHans = undefined
    delete document.documentElement.dataset.enterpriseMode
    delete document.documentElement.dataset.enterpriseCopy
  })

  it('returns the untouched resource when no brand name and no overlay apply', async () => {
    // A namespace with no registered overlay, so this exercises the pure default path.
    const resource = { 'about.version': '版本 {{version}}', pageTitle: '登录' }

    const result = await applyI18nOverlay('zh-Hans', 'login', resource)

    // Identity, not just equality: the default path must not walk the resource at all.
    expect(result).toBe(resource)
  })

  it('merges enterprise-only keys even when no brand name is configured', async () => {
    const resource = { 'menus.tools': '工具' }

    const zhHans = (await applyI18nOverlay('zh-Hans', 'common', resource)) as Record<string, string>
    const enUS = (await applyI18nOverlay('en-US', 'common', resource)) as Record<string, string>

    expect(zhHans['staffos.mainNav.models']).toBe('模型服务')
    expect(enUS['staffos.mainNav.models']).toBe('Models')
    // The upstream key it was merged onto survives.
    expect(zhHans['menus.tools']).toBe('工具')
  })

  it('leaves locales without their own overlay to fall back to en-US', async () => {
    const result = (await applyI18nOverlay('ja-JP', 'common', {
      'menus.tools': 'ツール',
    })) as Record<string, string>

    // No ja-JP overlay: i18next resolves the key through fallbackLng rather than rendering it raw.
    expect(result['staffos.mainNav.models']).toBeUndefined()
  })

  it('treats an explicitly empty brand name as unconfigured', async () => {
    mocks.brandName = '   '
    const resource = { 'login.pageTitle': '登录 Dify' }

    expect(await applyI18nOverlay('zh-Hans', 'login', resource)).toBe(resource)
  })

  it('substitutes the brand name in translated copy', async () => {
    mocks.brandName = 'StaffOS'

    const result = (await applyI18nOverlay('zh-Hans', 'common', {
      'about.nowAvailable': 'Dify {{version}} 现已可用。',
      'mainNav.help.learnDify': '了解 Dify',
    })) as Record<string, string>

    expect(result['about.nowAvailable']).toBe('StaffOS {{version}} 现已可用。')
    expect(result['mainNav.help.learnDify']).toBe('了解 StaffOS')
  })

  it('substitutes every occurrence within a single string', async () => {
    mocks.brandName = 'StaffOS'

    const result = (await applyI18nOverlay('zh-Hans', 'login', {
      licenseLostTip: '无法连接 Dify 许可证服务器，请联系管理员以继续使用 Dify。',
    })) as Record<string, string>

    expect(result.licenseLostTip).not.toContain('Dify')
  })

  it('leaves URLs alone so documentation links stay resolvable', async () => {
    mocks.brandName = 'StaffOS'

    const result = (await applyI18nOverlay('en-US', 'common', {
      absolute: 'https://docs.dify.ai/en/introduction',
      relative: '/logo/logo.svg',
      mixed: 'Dify docs',
    })) as Record<string, string>

    expect(result.absolute).toBe('https://docs.dify.ai/en/introduction')
    expect(result.relative).toBe('/logo/logo.svg')
    expect(result.mixed).toBe('StaffOS docs')
  })

  it('prefers the zh-Hans brand name in zh-Hans copy', async () => {
    mocks.brandName = 'AgentStudio'
    mocks.brandNameZhHans = '智能体平台'

    const result = (await applyI18nOverlay('zh-Hans', 'common', {
      'mainNav.help.learnDify': '了解 Dify',
    })) as Record<string, string>

    expect(result['mainNav.help.learnDify']).toBe('了解 智能体平台')
  })

  it('leaves every other locale on the base brand name', async () => {
    mocks.brandName = 'AgentStudio'
    mocks.brandNameZhHans = '智能体平台'

    // zh-Hant is deliberately not mapped: it would need its own traditional form, and simplified
    // characters in traditional copy read worse than the Latin name does.
    for (const locale of ['en-US', 'ja-JP', 'zh-Hant']) {
      const result = (await applyI18nOverlay(locale, 'common', {
        'mainNav.help.learnDify': 'Learn Dify',
      })) as Record<string, string>

      expect(result['mainNav.help.learnDify']).toBe('Learn AgentStudio')
    }
  })

  it('ignores a blank zh-Hans brand name rather than erasing the brand', async () => {
    mocks.brandName = 'AgentStudio'
    mocks.brandNameZhHans = '   '

    const result = (await applyI18nOverlay('zh-Hans', 'common', {
      'mainNav.help.learnDify': '了解 Dify',
    })) as Record<string, string>

    expect(result['mainNav.help.learnDify']).toBe('了解 AgentStudio')
  })

  it('does not mutate the resource it was given', async () => {
    mocks.brandName = 'StaffOS'
    const resource = { 'login.pageTitle': '登录 Dify' }

    await applyI18nOverlay('zh-Hans', 'login', resource)

    expect(resource['login.pageTitle']).toBe('登录 Dify')
  })

  it('walks nested values', async () => {
    mocks.brandName = 'StaffOS'

    const result = (await applyI18nOverlay('en-US', 'common', {
      list: ['Dify one', 'Dify two'],
      nested: { deep: 'Dify deep' },
    })) as unknown as { list: string[]; nested: { deep: string } }

    expect(result.list).toEqual(['StaffOS one', 'StaffOS two'])
    expect(result.nested.deep).toBe('StaffOS deep')
  })

  it('leaves upstream wording alone outside enterprise mode', async () => {
    const result = (await applyI18nOverlay('zh-Hans', 'common', {
      'menus.apps': '工作室',
    })) as Record<string, string>

    // Only the additive staffos.* keys merged; the section keeps the name upstream gave it.
    expect(result['menus.apps']).toBe('工作室')
    expect(result['staffos.mainNav.models']).toBe('模型服务')
  })

  it('renames the studio section for an enterprise build', async () => {
    setEnterpriseMode(true)

    const zhHans = (await applyI18nOverlay('zh-Hans', 'common', {
      'menus.apps': '工作室',
    })) as Record<string, string>
    const enUS = (await applyI18nOverlay('en-US', 'common', {
      'menus.apps': 'Studio',
    })) as Record<string, string>

    // One key covers the navigation entry, the list page heading, the breadcrumb and the title.
    expect(zhHans['menus.apps']).toBe('应用中心')
    expect(enUS['menus.apps']).toBe('App Center')
  })

  it('lets a deployment keep upstream wording without leaving enterprise mode', async () => {
    setEnterpriseMode(true)
    document.documentElement.dataset.enterpriseCopy = 'false'

    const result = (await applyI18nOverlay('zh-Hans', 'common', {
      'menus.apps': '工作室',
    })) as Record<string, string>

    expect(result['menus.apps']).toBe('工作室')
  })
})
