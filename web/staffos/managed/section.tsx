'use client'

import type { ReactNode } from 'react'
import type { useTranslation as useTranslationType } from 'react-i18next'
import { cn } from '@langgenius/dify-ui/cn'
import { useContext } from 'react'
import { useTranslation } from 'react-i18next'
import Link from '@/next/link'
import { usePathname } from '@/next/navigation'
import { useEmbeddedInSettings } from '../admin-settings/embed'
import { ManagedTabSwitchContext } from './tab-switch'

/**
 * [staffos] The frame every Managed Agents page sits in: the tab strip, the heading, and the
 * three ways a page can have nothing to show.
 *
 * It exists because the section has more than one page and they are the same page twice --
 * a list of one kind of configuration, a button that creates one, and identical answers for
 * "switched off", "empty" and "broken". Writing that framing per page would mean five copies of
 * a layout whose only job is to be the same everywhere.
 *
 * The tabs are the section's only internal navigation. The settings dialog opens the first of
 * them (see `staffos/admin-settings`), so a page added here is reachable as soon as it is listed
 * in `SECTION_TABS` and in that dialog's page map -- no other navigation change.
 */

/** The `t` a tab's label is resolved with, taken from the hook so the two cannot disagree. */
type TFn = ReturnType<typeof useTranslationType>['t']

/**
 * In the order somebody sets them up: mint a credential, point something at it, say where it
 * runs and when -- and then, last, read what actually happened. The five are the whole section;
 * anything added here is reachable the moment it is listed, so an entry with no page behind it
 * would teach the reader the section is broken rather than that it is coming.
 */
const SECTION_TABS = [
  {
    key: 'tokens',
    href: '/managed-agents/tokens',
    // Resolved through a callback rather than stored as a key string: the accessor form of `t`
    // takes a literal, and a `$[someVariable]` lookup gives up the compile-time check that every
    // key here exists in the overlay -- which is the only thing standing between a renamed key
    // and a tab that renders its own key path.
    label: (t: TFn) => t(($) => $['staffos.managed.tabs.tokens'], { ns: 'common' }),
  },
  {
    key: 'webhooks',
    href: '/managed-agents/webhooks',
    label: (t: TFn) => t(($) => $['staffos.managed.tabs.webhooks'], { ns: 'common' }),
  },
  {
    key: 'environments',
    href: '/managed-agents/environments',
    label: (t: TFn) => t(($) => $['staffos.managed.tabs.environments'], { ns: 'common' }),
  },
  {
    key: 'triggers',
    href: '/managed-agents/triggers',
    label: (t: TFn) => t(($) => $['staffos.managed.tabs.triggers'], { ns: 'common' }),
  },
  {
    key: 'sessions',
    href: '/managed-agents/sessions',
    label: (t: TFn) => t(($) => $['staffos.managed.tabs.sessions'], { ns: 'common' }),
  },
] as const

export type ManagedTabKey = (typeof SECTION_TABS)[number]['key']

const tabClassName = (active: boolean) =>
  cn(
    '-mb-px border-b-2 px-3 py-2 system-sm-medium',
    active
      ? 'border-components-tab-active text-text-primary'
      : 'border-transparent text-text-tertiary hover:text-text-secondary',
  )

function SectionTabs() {
  const { t } = useTranslation(['app', 'common'])
  const pathname = usePathname()
  const switcher = useContext(ManagedTabSwitchContext)

  if (switcher) {
    return (
      <nav
        aria-label={t(($) => $['staffos.mainNav.managedAgents'], { ns: 'common' })}
        className="flex items-center gap-1 border-b-[0.5px] border-divider-subtle"
      >
        {SECTION_TABS.map((tab) => (
          <button
            key={tab.key}
            type="button"
            aria-current={switcher.active === tab.key ? 'page' : undefined}
            className={tabClassName(switcher.active === tab.key)}
            onClick={() => switcher.select(tab.key)}
          >
            {tab.label(t)}
          </button>
        ))}
      </nav>
    )
  }

  return (
    <nav
      aria-label={t(($) => $['staffos.mainNav.managedAgents'], { ns: 'common' })}
      className="flex items-center gap-1 border-b-[0.5px] border-divider-subtle"
    >
      {SECTION_TABS.map((tab) => {
        // `usePathname` is typed as a string but hands back null outside a router context, and
        // the tab strip is not worth crashing a page over: with no path, nothing is current and
        // every tab still links where it should.
        const active = Boolean(
          pathname && (pathname === tab.href || pathname.startsWith(`${tab.href}/`)),
        )

        return (
          <Link
            key={tab.key}
            href={tab.href}
            aria-current={active ? 'page' : undefined}
            className={tabClassName(active)}
          >
            {tab.label(t)}
          </Link>
        )
      })}
    </nav>
  )
}

/**
 * A page-level statement, used for all three of the section's empty-ish states.
 *
 * They are separate states on purpose. "The deployment does not have this feature", "nothing has
 * been created yet" and "the request failed" all render a page with no rows, and they ask the
 * reader for three different things -- talk to an administrator, create something, or try again.
 * Collapsing them into one "no data" makes a transient outage read as a configuration fact.
 */
export function ManagedNotice({ title, hint }: { title: string; hint: string }) {
  return (
    <div className="rounded-xl border-[0.5px] border-components-panel-border bg-components-panel-bg px-6 py-12 text-center">
      <p className="system-md-medium text-text-secondary">{title}</p>
      <p className="mx-auto mt-1 max-w-160 system-sm-regular text-text-tertiary">{hint}</p>
    </div>
  )
}

type ManagedSectionProps = {
  title: string
  subtitle: string
  /** The page's primary button. Omitted while the surface is off, by the page that knows. */
  action?: ReactNode
  children: ReactNode
}

export function ManagedSection({ title, subtitle, action, children }: ManagedSectionProps) {
  const embedded = useEmbeddedInSettings()

  const body = (
    <>
      <SectionTabs />

      <div className="flex items-start justify-between gap-4">
        <div>
          {/* In the settings dialog the dialog's own heading names the section, so the tab's
              title sits one level below it. */}
          {embedded ? (
            <h4 className="title-md-semi-bold text-text-primary">{title}</h4>
          ) : (
            <h1 className="title-xl-semi-bold text-text-primary">{title}</h1>
          )}
          <p className="mt-1 system-sm-regular text-text-tertiary">{subtitle}</p>
        </div>
        {action}
      </div>

      {children}
    </>
  )

  // The dialog owns the scroll area and the inset, so the section is just its contents there.
  if (embedded) return <div className="flex flex-col gap-4">{body}</div>

  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden border-s-[0.5px] border-divider-regular">
      <div className="flex-1 overflow-y-auto p-6">
        {/* Same frame the integration sections fill with (see tools/content-inset): full width
            up to the 1600px cap, centered -- not a narrow article column. */}
        <div className="mx-auto flex w-full max-w-[1600px] flex-col gap-4">{body}</div>
      </div>
    </div>
  )
}
