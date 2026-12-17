/**
 * [staffos] One switch for the whole enterprise build, and the per-item overrides under it.
 *
 * Every customisation in this fork is opt-in, so that an unconfigured build renders exactly what
 * upstream renders and upstream's test suite keeps passing untouched. Making each of them its own
 * environment variable made that true one item at a time, and turned "deploy the enterprise
 * console" into nine variables that always move together.
 *
 * So there is one: `ENTERPRISE_MODE`. Turning it on gives every item below its enterprise value.
 * The per-item variables stay, but they are now *overrides* rather than settings -- unset means
 * "whatever the mode says", not "off". That is why none of them carries a zod `.default()`
 * any more: a default makes unset indistinguishable from an explicit `false`.
 *
 * ## Reading without `@/env`
 *
 * `@/env` pulls in zod and the whole client-env schema. `main-nav-routes` needs these flags and
 * cannot afford that import: measured, it took upstream's navigation spec from 10s to 50s and
 * pushed the lazily-loaded web-apps section past `findByRole`'s 1s timeout. Splitting the read
 * in two -- raw here, validated elsewhere -- would mean two resolution paths that can disagree,
 * which is exactly the bug this module exists to prevent. So every flag is read raw.
 *
 * The values still come from where `@/env` would read them: `process.env` on the server, the
 * `data-*` attributes on <body> in the browser. Both are written from the env.ts schema by
 * `getDatasetMap()`, so the schema entries there are still load-bearing -- they are what put the
 * attributes on <body> at all. What is skipped is only zod's validation of a boolean string, so
 * an unparseable value reads as "unset" here instead of failing the boot.
 *
 * The names below are still type-checked against the schema: `@/env` is imported for its types
 * only, and a type-only import is erased at build time, so a variable renamed there is a
 * compile error here rather than a flag that silently reads as unset.
 */

import type { ClientEnvKey, DatasetKey } from '@/env'

type EnterpriseFlag = {
  /** The `NEXT_PUBLIC_*` variable read on the server. */
  envKey: ClientEnvKey
  /** The camel-cased `<body data-*>` attribute `getDatasetMap()` writes for it. */
  datasetKey: DatasetKey
  /** What the flag means with `ENTERPRISE_MODE` on. Off, every flag takes the opposite value. */
  enterprise: boolean
}

/** Where one client variable is read from, on each side. Both are written from the env.ts schema. */
export type EnvSource = Omit<EnterpriseFlag, 'enterprise'>

const MASTER: EnvSource = {
  envKey: 'NEXT_PUBLIC_ENTERPRISE_MODE',
  datasetKey: 'enterpriseMode',
}

/**
 * Each entry's `enterprise` value is also, negated, its upstream value -- every one of these is a
 * two-state choice between "what upstream does" and "what this deployment does instead", so a
 * separate upstream column would only ever hold the negation.
 */
const FLAGS = {
  /** Dark-green / warm-white palette, and the theme pinned to light. */
  enterpriseSkin: {
    envKey: 'NEXT_PUBLIC_ENTERPRISE_SKIN',
    datasetKey: 'enterpriseSkin',
    enterprise: true,
  },
  /** Model providers and tools as two top-level entries instead of one "Integrations". */
  splitIntegrationsNav: {
    envKey: 'NEXT_PUBLIC_SPLIT_INTEGRATIONS_NAV',
    datasetKey: 'splitIntegrationsNav',
    enterprise: true,
  },
  /** New apps and agents start on an enterprise icon rather than upstream's default emoji. */
  entityIcons: {
    envKey: 'NEXT_PUBLIC_ENTERPRISE_ENTITY_ICONS',
    datasetKey: 'enterpriseEntityIcons',
    enterprise: true,
  },
  /** The brand assets shipped in this image, used when the backend hands down no branding. */
  brandAssets: {
    envKey: 'NEXT_PUBLIC_ENTERPRISE_BRAND_ASSETS',
    datasetKey: 'enterpriseBrandAssets',
    enterprise: true,
  },
  /**
   * Deferring the left navigation to the application framing this one.
   *
   * True here does not mean the navigation is gone -- it means the console looks. Opened
   * directly it renders exactly as it does now; framed, the host already has a menu.
   */
  embeddedConsole: {
    envKey: 'NEXT_PUBLIC_ENTERPRISE_EMBEDDED_CONSOLE',
    datasetKey: 'enterpriseEmbeddedConsole',
    enterprise: true,
  },
  /** Enterprise wording on top of the shipped locales (工作室 → 应用中心, and so on). */
  copyOverlay: {
    envKey: 'NEXT_PUBLIC_ENTERPRISE_COPY',
    datasetKey: 'enterpriseCopy',
    enterprise: true,
  },
  /**
   * The overview page at `/`, in place of upstream's gallery of example apps.
   *
   * Replaces the old `homeNav` switch, which hid the Home entry because the page behind it was
   * that gallery. The entry itself is no longer a difference between the two modes -- both list
   * it -- so it cannot be expressed by this table, whose every row is "enterprise value / the
   * opposite". What differs is which page `/` serves, which is what this row now says.
   */
  enterpriseHome: {
    envKey: 'NEXT_PUBLIC_ENTERPRISE_HOME',
    datasetKey: 'enterpriseHome',
    enterprise: true,
  },
  /** The workspace card above the navigation, which switches between workspaces. */
  workspaceSwitcher: {
    envKey: 'NEXT_PUBLIC_SHOW_WORKSPACE_SWITCHER',
    datasetKey: 'showWorkspaceSwitcher',
    enterprise: false,
  },
  /** Entry points that open documentation. */
  docLinks: {
    envKey: 'NEXT_PUBLIC_SHOW_DOC_LINKS',
    datasetKey: 'showDocLinks',
    enterprise: false,
  },
  /** Entry points to Dify's public community sites. */
  communityLinks: {
    envKey: 'NEXT_PUBLIC_SHOW_COMMUNITY_LINKS',
    datasetKey: 'showCommunityLinks',
    enterprise: false,
  },
  /** The plugin remote-debugging panel, which exposes the debug host, port and key. */
  pluginDebugEntry: {
    envKey: 'NEXT_PUBLIC_SHOW_PLUGIN_DEBUG_ENTRY',
    datasetKey: 'showPluginDebugEntry',
    enterprise: false,
  },
  /** GitHub as a plugin install source. Unreachable from an air-gapped network. */
  githubInstallSource: {
    envKey: 'NEXT_PUBLIC_SHOW_GITHUB_INSTALL_SOURCE',
    datasetKey: 'showGithubInstallSource',
    enterprise: false,
  },
  /** Dify's own copyright line and its terms/privacy links on the sign-in page. */
  legalNotices: {
    envKey: 'NEXT_PUBLIC_SHOW_LEGAL_NOTICES',
    datasetKey: 'showLegalNotices',
    enterprise: false,
  },
  /** Notion and web-crawler knowledge sources. Neither is reachable from an intranet. */
  externalDataSources: {
    envKey: 'NEXT_PUBLIC_SHOW_EXTERNAL_DATA_SOURCES',
    datasetKey: 'showExternalDataSources',
    enterprise: false,
  },
} as const satisfies Record<string, EnterpriseFlag>

export type EnterpriseFlagName = keyof typeof FLAGS

/**
 * One client variable, read the way `@/env` would but without zod. Exported for the enterprise
 * modules that need a variable carrying a VALUE rather than a state -- a switch table cannot
 * hold those, and going through `@/env` for them would pull zod into the graph this module
 * exists to keep out.
 */
export const readRawEnv = ({ envKey, datasetKey }: EnvSource) =>
  typeof window === 'undefined' ? process.env[envKey] : document.documentElement.dataset[datasetKey]

const readBoolean = (flag: EnvSource) => {
  const raw = readRawEnv(flag)

  if (raw === 'true' || raw === '1') return true

  if (raw === 'false' || raw === '0') return false

  return undefined
}

/** Whether this deployment is an enterprise build at all. Off, nothing below is enabled. */
export const enterpriseModeEnabled = () => readBoolean(MASTER) ?? false

/**
 * Resolves one customisation: its own variable when the deployment set one, otherwise whatever
 * the mode implies.
 */
export const enterpriseFlag = (name: EnterpriseFlagName) => {
  const flag = FLAGS[name]

  // 工作空间入口在两种模式下均默认展示，仍允许部署显式关闭。
  if (name === 'workspaceSwitcher') return readBoolean(flag) ?? true

  return readBoolean(flag) ?? (enterpriseModeEnabled() ? flag.enterprise : !flag.enterprise)
}
