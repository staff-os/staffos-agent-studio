import { afterEach, describe, expect, it } from 'vite-plus/test'
import { staffosSkinHtmlProps, getForcedTheme } from '../theme'

/**
 * The switch is read off <body>, the same attribute `getDatasetMap()` writes, rather than through
 * `@/env` -- see the comment on `enterprise-flags`. The skin follows `ENTERPRISE_MODE` unless the
 * deployment sets its own value, so both are driven here.
 */
const setFlags = (flags: { enterpriseMode?: boolean; enterpriseSkin?: boolean }) => {
  for (const [key, value] of Object.entries(flags))
    document.documentElement.dataset[key] = value ? 'true' : 'false'
}

describe('enterprise skin switch', () => {
  afterEach(() => {
    delete document.documentElement.dataset.enterpriseMode
    delete document.documentElement.dataset.enterpriseSkin
  })

  it('adds no attribute at all when the deployment is not an enterprise build', () => {
    // Not `data-staffos-skin="off"`: the CSS keys off the attribute's presence, and shipping it
    // set to a falsy string would still match `[data-staffos-skin]` selectors added later.
    expect(staffosSkinHtmlProps()).toEqual({})
    expect(getForcedTheme()).toBeUndefined()
  })

  it('scopes the skin from the root element for an enterprise build', () => {
    setFlags({ enterpriseMode: true })

    expect(staffosSkinHtmlProps()).toEqual({ 'data-staffos-skin': 'on' })
    // The palette defines light values only; upstream's dark theme would show through as Dify
    // blue on an otherwise dark-green page.
    expect(getForcedTheme()).toBe('light')
  })

  it('lets a deployment keep the upstream palette without leaving enterprise mode', () => {
    setFlags({ enterpriseMode: true, enterpriseSkin: false })

    expect(staffosSkinHtmlProps()).toEqual({})
    expect(getForcedTheme()).toBeUndefined()
  })

  it('applies the skin on its own switch outside enterprise mode', () => {
    setFlags({ enterpriseSkin: true })

    expect(staffosSkinHtmlProps()).toEqual({ 'data-staffos-skin': 'on' })
  })
})
