import { enterpriseFlag } from '../enterprise-flags'

/**
 * [staffos] Whether `/` serves the enterprise overview instead of upstream's template gallery.
 *
 * In its own module, and importing only `../enterprise-flags`, for the reason documented on
 * `../main-nav-flag`: the page component is loaded from `app/(commonLayout)/page.tsx`, which
 * renders on the server first, and pulling `@/env` (and zod behind it) into that path costs more
 * than reading one `<body data-*>` attribute.
 */
export const enterpriseHomeEnabled = () => enterpriseFlag('enterpriseHome')
