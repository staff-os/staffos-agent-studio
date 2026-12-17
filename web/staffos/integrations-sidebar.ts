import type { IntegrationSection } from '@/app/components/integrations/routes'
import { splitIntegrationsNavEnabled } from './main-nav-flag'

/**
 * [staffos] Which integration sections still draw the second-level "集成" column.
 *
 * Once `NEXT_PUBLIC_SPLIT_INTEGRATIONS_NAV` promotes model providers and tools to the top
 * level (see main-nav-routes), that column repeats what the main navigation already says on
 * the pages it links to: two of its rows are the entry the user just clicked, and the tree
 * drawn around them costs 200px of every one of those pages. So there it goes away, replaced
 * by the strip in `integrations-chrome`.
 *
 * The sections the split navigation does NOT link to keep the column. It is the only way to
 * move between them -- neither the main navigation nor the tool tabs reach data sources,
 * triggers, agent strategies, extensions or custom endpoints -- so hiding it there would
 * leave those pages with no navigation at all.
 *
 * Split out of `integrations-chrome.tsx` rather than living beside the component it pairs
 * with: a module that exports both a component and a plain function loses fast refresh.
 */

/** The sections reachable from the main navigation once it is split. */
const SIDEBAR_LESS_SECTIONS = new Set<IntegrationSection>([
  'provider',
  'builtin',
  'mcp',
  'workflow-tool',
  'custom-tool',
])

/**
 * Not a hook: the flag is read straight from `process.env` / the `<body>` dataset,
 * deliberately without importing `@/env` (see main-nav-flag for why). Server and browser read
 * the same value, so this is stable across hydration.
 */
export const isIntegrationsSidebarHidden = (section: IntegrationSection) =>
  splitIntegrationsNavEnabled() && SIDEBAR_LESS_SECTIONS.has(section)
