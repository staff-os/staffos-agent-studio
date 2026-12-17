import type { ResourceKey } from 'i18next'
import { env } from '@/env'
import { enterpriseFlag } from '../enterprise-flags'

/**
 * [staffos] i18n overlay -- L3 of the branding stack.
 *
 * L2 (`SystemFeatures.branding`) replaces logos and the application name, but the word "Dify"
 * also appears inside roughly 80 translated strings per locale. Editing `web/i18n/**` directly
 * would put a conflict on every one of those files at every upstream merge, and upstream edits
 * that copy often.
 *
 * So nothing under `web/i18n/` is touched. Instead `loadI18nResource` passes each freshly
 * loaded namespace through `applyI18nOverlay`, which does two things:
 *
 * 1. **Substitution.** Replaces the literal `Dify` with `NEXT_PUBLIC_BRAND_NAME`, or with
 *    `NEXT_PUBLIC_BRAND_NAME_ZH_HANS` when the locale is zh-Hans. Because it runs against
 *    whatever upstream currently ships, new and reworded strings are rebranded automatically --
 *    there is nothing to keep in sync.
 * 2. **Overlay.** Merges an explicit per-namespace override on top, for the strings where plain
 *    substitution reads wrong (a sentence that has to be rewritten, not renamed).
 *
 * Both steps are no-ops out of the box: with `NEXT_PUBLIC_BRAND_NAME` unset it resolves to
 * `Dify` and an empty overlay registry, so the function returns the upstream resource
 * unmodified -- and cheaply, without walking it.
 */

const UPSTREAM_BRAND = 'Dify'

/**
 * The brand carries two names -- a Chinese one and a Latin one -- and which reads correctly
 * depends on the sentence around it, not on a preference. Only zh-Hans is mapped: zh-Hant would
 * need its own traditional form, and serving it simplified characters is worse than serving it
 * the Latin name.
 */
const localisedBrand = (locale: string): string | undefined =>
  locale === 'zh-Hans' ? env.NEXT_PUBLIC_BRAND_NAME_ZH_HANS?.trim() || undefined : undefined

/**
 * Explicit overrides, keyed by `<locale>/<file-namespace>`.
 *
 * The value is a loader rather than the module itself so bundlers keep each override in its own
 * chunk, matching how upstream loads locale resources. Keys use the on-disk file namespace
 * (kebab-case, e.g. `app-overview`), which is what `loadI18nResource` has already resolved by
 * the time it calls in here.
 *
 * Entries serve two purposes:
 *
 * 1. **Rewording.** Overriding an upstream key, when plain brand substitution reads wrong and the
 *    sentence has to be rewritten. Add one only when substitution genuinely gets it wrong -- such
 *    an entry silently keeps its old wording once upstream rewrites the original, so a growing
 *    list of these means the brand name is being used where a rewrite was needed.
 * 2. **Enterprise-only strings.** Copy that has no upstream key at all, prefixed `staffos.` so it
 *    can never collide with a key upstream adds later. These also need a type-side declaration in
 *    `./resources`, otherwise they are a type error at the call site.
 *
 * Provide at least the `en-US` entry for an enterprise-only key: i18next falls back to en-US, so
 * locales without their own overlay render English rather than a raw key.
 */
type OverlayLoader = () => Promise<{ default: Record<string, unknown> }>

/**
 * Additive strings only -- every key here is `staffos.`-prefixed, so merging them can never
 * change what an unconfigured build renders. They load regardless of the enterprise switches:
 * the components that read them are themselves behind those switches, and a key that resolves
 * to nothing renders as its own raw name.
 */
const overlayLoaders: Record<string, OverlayLoader> = {
  'en-US/common': () => import('./en-US/common.json'),
  'zh-Hans/common': () => import('./zh-Hans/common.json'),
}

/**
 * Rewordings of keys upstream already ships (工作室 → 应用中心, ...). These DO change what the
 * app says, so they load only for an enterprise build -- `enterpriseFlag('copyOverlay')`, which
 * follows `ENTERPRISE_MODE` unless the deployment overrides it.
 *
 * Add an entry only when the enterprise console genuinely names something differently. Such an
 * entry silently keeps its old wording once upstream rewrites the original, so a growing list
 * here means the fork is drifting from upstream's copy rather than renaming a section.
 */
const enterpriseCopyLoaders: Record<string, OverlayLoader> = {
  'en-US/navigation': () => import('./en-US/common.enterprise.json'),
  'zh-Hans/navigation': () => import('./zh-Hans/common.enterprise.json'),
  'en-US/common': () => import('./en-US/common.enterprise.json'),
  'zh-Hans/common': () => import('./zh-Hans/common.enterprise.json'),
}

const isUrlLike = (value: string) => value.includes('://') || value.startsWith('/')

const rebrandValue = (value: unknown, brand: string): unknown => {
  if (typeof value === 'string') {
    // Leave URLs alone: docs.dify.ai and friends are redirected by NEXT_PUBLIC_DOC_BASE_URL,
    // not by text substitution, and rewriting a host name here would produce a dead link.
    if (isUrlLike(value)) return value
    return value.replaceAll(UPSTREAM_BRAND, brand)
  }
  if (Array.isArray(value)) return value.map((item) => rebrandValue(item, brand))
  if (value && typeof value === 'object')
    return Object.fromEntries(
      Object.entries(value as Record<string, unknown>).map(([key, item]) => [
        key,
        rebrandValue(item, brand),
      ]),
    )
  return value
}

export const applyI18nOverlay = async (
  locale: string,
  fileNamespace: string,
  resource: ResourceKey,
): Promise<ResourceKey> => {
  // An explicitly empty value means "not configured", not "delete the brand name": substituting
  // it would leave stray spacing and punctuation behind in every sentence that mentioned it.
  const brand = localisedBrand(locale) || env.NEXT_PUBLIC_BRAND_NAME.trim() || UPSTREAM_BRAND
  const key = `${locale}/${fileNamespace}`
  const loaders = [
    overlayLoaders[key],
    enterpriseFlag('copyOverlay') ? enterpriseCopyLoaders[key] : undefined,
  ].filter((loader) => loader !== undefined)

  if (brand === UPSTREAM_BRAND && loaders.length === 0) return resource

  const rebranded =
    brand === UPSTREAM_BRAND ? resource : (rebrandValue(resource, brand) as ResourceKey)

  if (loaders.length === 0) return rebranded

  const overlays = await Promise.all(loaders.map(async (loader) => (await loader()).default))

  // Upstream resources are flat maps of dotted keys, so a shallow spread is a full override.
  return Object.assign({ ...(rebranded as Record<string, unknown>) }, ...overlays) as ResourceKey
}
