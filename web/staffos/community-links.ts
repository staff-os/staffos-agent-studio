import { enterpriseFlag } from './enterprise-flags'

/**
 * [staffos] Whether entry points to Dify's public community sites should be rendered.
 *
 * Separate from the documentation switch on purpose. Documentation has a destination that can
 * be redirected (`DOC_BASE_URL`), so an enterprise running its own doc site still wants those
 * entry points. The community sites -- forum.dify.ai, the Discord invite -- have no
 * configurable destination and no internal equivalent, and Discord is unreachable from
 * mainland China regardless. On an intranet deployment they can only ever be dead links.
 *
 * Not a hook: the only caller runs inside an effect that registers command-palette entries,
 * where hook rules do not apply. Reading `env` at call time is safe because these values are
 * injected into the document before hydration.
 */
export const communityLinksEnabled = () => enterpriseFlag('communityLinks')

/**
 * [staffos] Same question for documentation, in a non-hook form.
 *
 * `useDocLinkEnabled` in ./doc-links covers components; this covers the same policy at the
 * registration sites that are not components.
 */
export const docLinksEnabled = () => enterpriseFlag('docLinks')

/**
 * [staffos] Hook form of the same policy, for use inside components.
 *
 * Mirrors `useDocLinkEnabled` in ./doc-links. Not literally a hook today -- there is no state
 * to subscribe to -- but named as one so call sites read consistently and so a future
 * runtime-configurable policy can be swapped in without touching every component.
 */
// Named as a hook although it calls none: roughly fifteen upstream components read it, and
// each of those call sites is an injection point. Keeping the name means a policy that later
// becomes runtime-configurable can be swapped in here without reopening any of them.
// oxlint-disable-next-line eslint-react/no-unnecessary-use-prefix -- keeps the hook name upstream call sites use (see above)
export const useCommunityLinkEnabled = () => enterpriseFlag('communityLinks')
