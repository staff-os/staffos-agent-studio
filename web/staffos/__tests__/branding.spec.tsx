import { screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vite-plus/test'
import { renderWithConsoleQuery } from '@/test/console/query-data'
import {
  brandApplicationTitle,
  brandFaviconSrc,
  brandLogoSrc,
  enterpriseHeadAssets,
  legalNoticesEnabled,
} from '../branding'

/**
 * [staffos] The identity the web container answers with on the sign-in page, and what it stops
 * attributing to LangGenius once it does.
 *
 * The point of these is the case the console actually hits: an enterprise web build talking to
 * an API service that was handed no branding values. Upstream renders the Dify logo there;
 * upstream's own spec covers that, and it keeps passing because the mode is off by default.
 */

vi.mock('@/i18n-config', () => ({ setLocaleOnClient: vi.fn() }))
vi.mock('@/next/dynamic', () => ({ default: () => () => null }))
vi.mock('@/next/navigation', () => ({ useRouter: () => ({ refresh: vi.fn() }) }))
vi.mock('@/features/theme/theme-selector', () => ({ ThemeSelector: () => null }))
vi.mock('@/app/components/auth-shell/locale-menu', () => ({ default: () => null }))

const { default: SigninHeader } = await import('@/app/components/auth-shell/header')
const { AuthShell: SigninLayout } = await import('@/app/components/auth-shell')

const BACKEND_LOGO = 'https://cdn.example.com/tenant.svg'
const SHIPPED_LOGO = '/staffos/logo-login.svg'

describe('enterprise branding', () => {
  afterEach(() => {
    for (const key of Object.keys(document.documentElement.dataset)) delete document.documentElement.dataset[key]
  })

  describe('brandLogoSrc', () => {
    it('draws no logo of its own outside enterprise mode', () => {
      expect(brandLogoSrc({ enabled: false }, 'login_page_logo')).toBeUndefined()
    })

    it('stands in for an API service that was handed no branding', () => {
      document.documentElement.dataset.enterpriseMode = 'true'

      expect(brandLogoSrc({ enabled: false }, 'login_page_logo')).toBe(SHIPPED_LOGO)
      expect(brandLogoSrc({ enabled: true }, 'workspace_logo')).toBe(SHIPPED_LOGO)
    })

    it('yields to branding the backend does hand down', () => {
      document.documentElement.dataset.enterpriseMode = 'true'

      expect(
        brandLogoSrc({ enabled: true, login_page_logo: BACKEND_LOGO }, 'login_page_logo'),
      ).toBe(BACKEND_LOGO)
    })

    // An absolute URL is someone else's host and must survive untouched, base path or not.
    it('prefixes the shipped asset with the base path, and leaves an absolute URL alone', () => {
      document.documentElement.dataset.enterpriseMode = 'true'
      document.documentElement.dataset.basePath = '/studio'

      expect(brandLogoSrc({ enabled: false }, 'login_page_logo')).toBe(`/studio${SHIPPED_LOGO}`)
      expect(brandLogoSrc({ enabled: true, workspace_logo: BACKEND_LOGO }, 'workspace_logo')).toBe(
        BACKEND_LOGO,
      )
    })

    // The failure this prevents is silent: STAFFOS_BRANDING_LOGIN_PAGE_LOGO=/staffos/logo.svg
    // renders a whole working console with one missing image, and a 404 in a devtools panel
    // nobody has open. A root-relative path names a file THIS container serves, so it belongs
    // under the same prefix the container is mounted at.
    it('prefixes a root-relative backend path, which names a file this container serves', () => {
      document.documentElement.dataset.enterpriseMode = 'true'
      document.documentElement.dataset.basePath = '/studio'

      expect(
        brandLogoSrc({ enabled: true, login_page_logo: SHIPPED_LOGO }, 'login_page_logo'),
      ).toBe(`/studio${SHIPPED_LOGO}`)
    })

    // ...and does not double it, because the setting is documented as accepting either form.
    it('leaves a backend path that already carries the base path', () => {
      document.documentElement.dataset.enterpriseMode = 'true'
      document.documentElement.dataset.basePath = '/studio'

      const prefixed = `/studio${SHIPPED_LOGO}`

      expect(brandLogoSrc({ enabled: true, login_page_logo: prefixed }, 'login_page_logo')).toBe(
        prefixed,
      )
    })
  })

  describe('the sign-in page', () => {
    it('carries the enterprise mark rather than the Dify one', () => {
      document.documentElement.dataset.enterpriseMode = 'true'

      const { container } = renderWithConsoleQuery(<SigninHeader />)

      expect(container.querySelector('img')).toHaveAttribute('src', SHIPPED_LOGO)
    })

    it('leaves upstream rendering the Dify logo when the mode is off', () => {
      renderWithConsoleQuery(<SigninHeader />)

      expect(screen.getByAltText('Dify')).toBeInTheDocument()
    })
  })

  describe('enterpriseHeadAssets', () => {
    // These are server-rendered tags: whatever they name is fetched before any client code runs,
    // so an empty object here is Dify's icon set already on screen.
    it('leaves every upstream tag alone outside enterprise mode', () => {
      expect(enterpriseHeadAssets()).toEqual({})
    })

    it('names the shipped icon set, and drops the Windows tile tags with it', () => {
      document.documentElement.dataset.enterpriseMode = 'true'

      expect(enterpriseHeadAssets()).toEqual({
        manifest: '/staffos/manifest.json',
        icon: '/staffos/icon-192x192.png',
        appleTouchIcon: '/staffos/apple-touch-icon.png',
        themeColor: '#0f4d3a',
        appTitle: '智能体平台',
        windowsTiles: false,
      })
    })

    it('serves them from under the base path', () => {
      document.documentElement.dataset.enterpriseMode = 'true'
      document.documentElement.dataset.basePath = '/studio'

      expect(enterpriseHeadAssets().manifest).toBe('/studio/staffos/manifest.json')
    })
  })

  describe('the browser tab', () => {
    it('keeps upstream naming itself when the mode is off', () => {
      expect(brandFaviconSrc({ enabled: false })).toBeUndefined()
      expect(brandApplicationTitle({ enabled: false })).toBeUndefined()
    })

    it('carries the enterprise name and mark', () => {
      document.documentElement.dataset.enterpriseMode = 'true'

      expect(brandFaviconSrc({ enabled: false })).toBe('/staffos/favicon.ico')
      expect(brandApplicationTitle({ enabled: false })).toBe('智能体平台')
    })

    it('yields to branding the backend does hand down', () => {
      document.documentElement.dataset.enterpriseMode = 'true'
      const branding = {
        enabled: true,
        favicon: 'https://cdn.example.com/tenant.ico',
        application_title: '租户控制台',
      }

      expect(brandFaviconSrc(branding)).toBe(branding.favicon)
      expect(brandApplicationTitle(branding)).toBe(branding.application_title)
    })
  })

  describe('the sign-in page footer', () => {
    it('drops the LangGenius copyright line', () => {
      document.documentElement.dataset.enterpriseMode = 'true'

      renderWithConsoleQuery(<SigninLayout>{null}</SigninLayout>)

      expect(screen.queryByText(/LangGenius, Inc\./)).not.toBeInTheDocument()
    })

    it('leaves it standing when the mode is off', () => {
      renderWithConsoleQuery(<SigninLayout>{null}</SigninLayout>)

      expect(screen.getByText(/LangGenius, Inc\./)).toBeInTheDocument()
    })
  })

  describe('legalNoticesEnabled', () => {
    it('stops the console attributing itself, and its users agreement, to LangGenius', () => {
      document.documentElement.dataset.enterpriseMode = 'true'

      expect(legalNoticesEnabled()).toBe(false)
    })

    it('leaves both standing for a deployment that keeps them', () => {
      document.documentElement.dataset.enterpriseMode = 'true'
      document.documentElement.dataset.showLegalNotices = 'true'

      expect(legalNoticesEnabled()).toBe(true)
    })
  })
})
