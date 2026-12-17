import { enterpriseFlag } from './enterprise-flags'

/**
 * [staffos] The navigation switches, in a module that does not import `@/env`.
 *
 * Kept separate from the modules that use them because several call sites need them -- the route
 * overlay, the build/access grouping and the recent-apps section -- and importing any one of
 * those from another would drag the whole graph along.
 *
 * Resolution, including the `ENTERPRISE_MODE` fallback and why these are read raw rather than
 * through `@/env`, lives in ./enterprise-flags.
 */

/** Whether model providers and tools are listed as two top-level entries. */
export const splitIntegrationsNavEnabled = () => enterpriseFlag('splitIntegrationsNav')
