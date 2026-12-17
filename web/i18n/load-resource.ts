import type { ResourceKey } from 'i18next'
import type { Locale } from './locale'
import type { Namespace, NamespaceInFileName } from './resources'
import { kebabCase } from 'es-toolkit/string'
import { applyI18nOverlay } from '@/staffos/i18n-overlay'
import { defaultLocale, normalizeLocale } from './locale'

type LocaleResourceModule = {
  loadResource: (fileNamespace: string) => Promise<{ default: ResourceKey }>
}

const contactsLocalizedLocales = new Set<Locale>(['en-US', 'zh-Hans'])

const loadLocaleResources = (locale: string): Promise<LocaleResourceModule> => {
  const normalized = normalizeLocale(locale)
  return import(`./locale-resources/${normalized}.ts`)
}

export const loadI18nResource = async (
  locale: string,
  namespace: Namespace | NamespaceInFileName,
) => {
  const normalizedLocale = normalizeLocale(locale)
  const fileNamespace = kebabCase(namespace)
  const resourceLocale =
    fileNamespace === 'contacts' && !contactsLocalizedLocales.has(normalizedLocale)
      ? defaultLocale
      : normalizedLocale
  const { loadResource } = await loadLocaleResources(resourceLocale)
  const { default: resource } = await loadResource(fileNamespace)
  // [staffos] injection point -- see docs/staffos/injection-points.md
  // Single chokepoint for brand words in translated copy, so web/i18n/** stays untouched.
  // Returns `resource` unchanged when no brand name and no overlay are configured.
  return { default: await applyI18nOverlay(normalizeLocale(locale), fileNamespace, resource) }
}
