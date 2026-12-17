import { enterpriseFlag } from './enterprise-flags'

/**
 * [staffos] Whether Notion and web-crawler sources are offered when creating a knowledge base.
 *
 * The knowledge-base wizard opens on three sources: uploading files, syncing from Notion, and
 * crawling a website. The latter two both start with a call out of the network -- notion.com's
 * OAuth flow, and whichever crawler is configured (Firecrawl, Jina Reader, WaterCrawl, each a
 * hosted service). From an intranet deployment neither has a route, so both entries lead to a
 * connection that hangs and then fails, on the first screen a new user sees.
 *
 * Uploading files is unaffected, and it is what actually fills a knowledge base here.
 *
 * Not a security control: it takes two entries out of a selector. The backend still accepts a
 * dataset created from either source, which is what keeps already-synced documents working --
 * they keep their source, their icon and their sync button; only the wizard stops offering new
 * ones. A deployment that has a route to these (an egress proxy, a self-hosted crawler) sets
 * `SHOW_EXTERNAL_DATA_SOURCES=true` and gets them back.
 *
 * Plain function rather than a `use…` hook: it calls no hooks, and the lint rule that flags that
 * is worth respecting for a value read straight off the environment.
 */
export const externalDataSourcesEnabled = () => enterpriseFlag('externalDataSources')
