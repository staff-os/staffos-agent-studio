import type { Metadata, Viewport } from '@/next'
import { TooltipProvider } from '@langgenius/dify-ui/tooltip'
import { HydrationBoundary } from '@tanstack/react-query'
import { dir } from 'i18next'
import { Provider as JotaiProvider } from 'jotai/react'
import { NuqsAdapter } from 'nuqs/adapters/next/app'
import { IS_PROD } from '@/config'
import { getDatasetMap } from '@/env'
import { brandFaviconSrc, enterpriseHeadAssets } from '@/staffos/branding'
import { EMBED_HIDE_STYLE, EMBED_PROBE_SCRIPT, embeddedConsoleEnabled } from '@/staffos/embedded'
import { StaffosPortalBridge } from '@/staffos/staffos-bridge'
import { staffosSkinHtmlProps, getForcedTheme } from '@/staffos/theme'
import AppAccessBoundary from '@/features/app-access-error/boundary'
import { getAppAccessErrorDocument } from '@/features/app-access-error/document'
import { SystemFeaturesBootstrapBoundary } from '@/features/system-features/bootstrap-boundary'
import {
  dehydrateSystemFeatures,
  getOptionalSystemFeatures,
} from '@/features/system-features/server'
import { ThemeProvider } from '@/features/theme/provider'
import { getLocaleOnServer } from '@/i18n/server'
import { headers } from '@/next/headers'
import { getApplicationTitle } from '@/utils/document-title'
import { basePath } from '@/utils/var'
import { CloudAnalytics } from './components/base/analytics-consent/cloud-analytics'
import { AgentationLoader } from './components/devtools/agentation-loader'
import { ReactScanLoader } from './components/devtools/react-scan/loader'
import { I18nServerProvider } from './components/provider/i18n-server'
import { getHotkeyPlatform } from './hotkey-platform'
import { HotkeysProvider } from './hotkeys-provider'
import { AppToaster } from './notifications/app-toaster'
import { TanStackQueryProvider } from './query-provider'
import { QueryStateProvider } from './query-state-provider'
import '@/service/console/server'
import './styles/globals.css'
import './styles/markdown.css'

export const viewport: Viewport = {
  width: 'device-width',
  initialScale: 1,
}

export async function generateMetadata(): Promise<Metadata> {
  if (getAppAccessErrorDocument(await headers()))
    return { icons: { icon: `${basePath}/favicon.ico` } }
  const systemFeatures = await getOptionalSystemFeatures()
  const branding = systemFeatures?.branding
  const applicationTitle = getApplicationTitle(branding)
  // [staffos] injection point -- see docs/staffos/injection-points.md
  // The shipped icon stands in when the API service was handed no branding of its own; it
  // resolves to `undefined` on an unconfigured build, which is upstream's own branch.
  const brandedFavicon = brandFaviconSrc(branding ?? {})

  return {
    title: {
      default: applicationTitle,
      template: `%s - ${applicationTitle}`,
    },
    icons: brandedFavicon
      ? { icon: brandedFavicon, apple: brandedFavicon }
      : { icon: `${basePath}/favicon.ico` },
  }
}

export default async function RootLayout({ children }: { children: React.ReactNode }) {
  const datasetMap = getDatasetMap()
  const requestHeaders = await headers()
  const nonce = IS_PROD ? (requestHeaders.get('x-nonce') ?? undefined) : undefined
  const brandAssets = enterpriseHeadAssets()

  const errorDocument = getAppAccessErrorDocument(requestHeaders)
  const hotkeyPlatform = errorDocument ? null : getHotkeyPlatform(requestHeaders.get('user-agent'))
  const [locale] = errorDocument
    ? [errorDocument.locale]
    : await Promise.all([getLocaleOnServer(), getOptionalSystemFeatures()])
  const dehydratedState = errorDocument ? undefined : dehydrateSystemFeatures()

  return (
    // [staffos] injection point -- see docs/staffos/injection-points.md
    // Scopes the enterprise skin; absent entirely when the skin is off.
    <html
      lang={locale}
      dir={dir(locale)}
      {...datasetMap}
      className="h-full"
      suppressHydrationWarning
      {...staffosSkinHtmlProps()}
    >
      <head>
        {/* [staffos] injection point -- see docs/staffos/injection-points.md
            Server-rendered, so the browser fetches what they name before any client code runs.
            Upstream ships none of these tags, so nothing is overridden here -- the block is
            absent entirely unless this build carries the enterprise assets. */}
        {brandAssets.manifest && (
          <>
            <link rel="manifest" href={brandAssets.manifest} />
            <meta name="theme-color" content={brandAssets.themeColor} />
            <meta name="mobile-web-app-capable" content="yes" />
            <meta name="apple-mobile-web-app-capable" content="yes" />
            <meta name="apple-mobile-web-app-status-bar-style" content="default" />
            <meta name="apple-mobile-web-app-title" content={brandAssets.appTitle} />
            <link rel="apple-touch-icon" href={brandAssets.appleTouchIcon} />
            <link rel="icon" type="image/png" sizes="32x32" href={brandAssets.icon} />
            <link rel="icon" type="image/png" sizes="16x16" href={brandAssets.icon} />
          </>
        )}

        {/* [staffos] injection point -- see docs/staffos/injection-points.md
            Both halves of the embedded-console check, here so the answer is settled before the
            first paint: React renders the navigation either way and the browser has already
            decided whether this page is the one showing it. Absent unless the deployment opts
            in. The style needs no nonce -- style-src carries 'unsafe-inline' -- and the script
            does. */}
        {embeddedConsoleEnabled() && (
          <>
            <style>{EMBED_HIDE_STYLE}</style>
            <script nonce={nonce} dangerouslySetInnerHTML={{ __html: EMBED_PROBE_SCRIPT }} />
          </>
        )}

        {!errorDocument && <ReactScanLoader />}
      </head>
      <body className="h-full bg-background-body">
        {!errorDocument && <CloudAnalytics />}
        <div className="isolate h-full">
          <JotaiProvider>
            <ThemeProvider nonce={nonce} forcedTheme={getForcedTheme()}>
              {!errorDocument && <StaffosPortalBridge />}
              <NuqsAdapter>
                {errorDocument ? (
                  children
                ) : (
                  <QueryStateProvider>
                    <TanStackQueryProvider>
                      <HydrationBoundary state={dehydratedState}>
                        <I18nServerProvider>
                          <AppToaster timeout={5000} limit={3} />
                          <SystemFeaturesBootstrapBoundary>
                            <HotkeysProvider platform={hotkeyPlatform}>
                              <TooltipProvider delay={300} closeDelay={200}>
                                <AppAccessBoundary>{children}</AppAccessBoundary>
                              </TooltipProvider>
                            </HotkeysProvider>
                          </SystemFeaturesBootstrapBoundary>
                        </I18nServerProvider>
                      </HydrationBoundary>
                    </TanStackQueryProvider>
                  </QueryStateProvider>
                )}
              </NuqsAdapter>
            </ThemeProvider>
          </JotaiProvider>
          {!errorDocument && <AgentationLoader />}
        </div>
      </body>
    </html>
  )
}
