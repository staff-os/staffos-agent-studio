import { enterpriseFlag } from './enterprise-flags'

/**
 * [staffos] Whether documentation entry points should be rendered at all.
 *
 * Pointing NEXT_PUBLIC_DOC_BASE_URL at an internal site only changes where links go.
 * Components that exist purely to open documentation (the help menu, "了解 Agent",
 * "了解如何创建外部知识库 API", ...) must also be hidden, otherwise the user is left
 * with a button that leads nowhere. Guard those components with this hook.
 *
 * Deliberately lives here rather than in `@/context/i18n`: roughly 90 upstream test files
 * mock that module wholesale, so any export added there is `undefined` inside them.
 */
// Named as a hook although it calls none: roughly fifteen upstream components read it, and
// each of those call sites is an injection point. Keeping the name means a policy that later
// becomes runtime-configurable can be swapped in here without reopening any of them.
// oxlint-disable-next-line eslint-react/no-unnecessary-use-prefix -- keeps the hook name upstream call sites use (see above)
export const useDocLinkEnabled = () => enterpriseFlag('docLinks')
