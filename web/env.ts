import type { CamelCase, Replace } from 'string-ts'
import { createEnv } from '@t3-oss/env-nextjs'
import { concat, kebabCase, length, slice } from 'string-ts'
import * as z from 'zod'
import { isClient, isServer } from './utils/client'
import { ObjectFromEntries, ObjectKeys } from './utils/object'

const CLIENT_ENV_PREFIX = 'NEXT_PUBLIC_'
type ClientSchema = Record<`${typeof CLIENT_ENV_PREFIX}${string}`, z.ZodType>

const coercedBoolean = z
  .string()
  .refine((s) => s === 'true' || s === 'false' || s === '0' || s === '1')
  .transform((s) => s === 'true' || s === '1')
const coercedNumber = z.coerce.number().int().positive()
const cookieYesSiteKeySchema = z
  .string()
  .regex(/^[\w-]+$/)
  .optional()

/// Keep keys sorted except grouped feature-specific blocks.
const clientSchema = {
  /**
   * Default is not allow to embed into iframe to prevent Clickjacking: https://owasp.org/www-community/attacks/Clickjacking
   */
  NEXT_PUBLIC_ALLOW_EMBED: coercedBoolean.default(false),
  /**
   * Allow inline style attributes in Markdown rendering.
   * Self-hosted opt-in for workflows using styled Jinja2 templates.
   */
  NEXT_PUBLIC_ALLOW_INLINE_STYLES: coercedBoolean.default(false),
  /**
   * Allow rendering unsafe URLs which have "data:" scheme.
   */
  NEXT_PUBLIC_ALLOW_UNSAFE_DATA_SCHEME: coercedBoolean.default(false),
  /**
   * The API key of amplitude
   */
  NEXT_PUBLIC_AMPLITUDE_API_KEY: z.string().optional(),
  /**
   * The base URL of console application, refers to the Console base URL of WEB service if console domain is
   * different from api or web app domain.
   * example: http://cloud.dify.ai/console/api
   */
  NEXT_PUBLIC_API_PREFIX: z.string().optional(),
  /**
   * The public base URL of the WebApp frontend, independent of the public API URL.
   */
  NEXT_PUBLIC_APP_WEB_URL: z.url().optional(),
  /**
   * The base path for the application
   */
  NEXT_PUBLIC_BASE_PATH: z
    .string()
    .regex(/^\/.*[^/]$/)
    .or(z.literal(''))
    .default(''),
  /**
   * number of concurrency
   */
  NEXT_PUBLIC_BATCH_CONCURRENCY: coercedNumber.default(5),
  /**
   * [staffos] Brand name substituted for "Dify" in translated copy.
   * Consumed by web/staffos/i18n-overlay; the default keeps upstream text untouched.
   */
  NEXT_PUBLIC_BRAND_NAME: z.string().default('Dify'),
  /**
   * [staffos] Simplified-Chinese brand name, used instead of NEXT_PUBLIC_BRAND_NAME when the
   * active locale is zh-Hans. Only that one locale: zh-Hant would need its own traditional
   * form, so it falls back to the base name rather than being served simplified characters.
   */
  NEXT_PUBLIC_BRAND_NAME_ZH_HANS: z.string().optional(),
  /**
   * When the frontend and backend run on different subdomains, set NEXT_PUBLIC_COOKIE_DOMAIN=1.
   */
  NEXT_PUBLIC_COOKIE_DOMAIN: z.string().optional(),
  /**
   * CookieYes site keys for the Dify Cloud Console and Web App domains.
   */
  NEXT_PUBLIC_COOKIEYES_SITE_KEY: cookieYesSiteKeySchema,
  NEXT_PUBLIC_WEBAPP_COOKIEYES_SITE_KEY: cookieYesSiteKeySchema,
  /**
   * CSP https://developer.mozilla.org/en-US/docs/Web/HTTP/CSP
   */
  NEXT_PUBLIC_CSP_WHITELIST: z.string().optional(),
  /**
   * For production release, change this to PRODUCTION
   */
  NEXT_PUBLIC_DEPLOY_ENV: z.enum(['DEVELOPMENT', 'PRODUCTION', 'TESTING']).optional(),
  NEXT_PUBLIC_DISABLE_UPLOAD_IMAGE_AS_ICON: coercedBoolean.default(false),
  /**
   * [staffos] Base URL for every documentation link produced by useDocLink.
   * Point it at the internal documentation site. Empty keeps the upstream default.
   */
  NEXT_PUBLIC_DOC_BASE_URL: z.string().optional(),
  NEXT_PUBLIC_ENABLE_ACCESS_TOKEN: coercedBoolean.default(false),
  NEXT_PUBLIC_ENABLE_AGENT_V2: coercedBoolean.default(false),
  /**
   * Enable preview features that are still in development.
   * Currently gates the `/create` and `/refine` slash commands in the
   * "Go to Anything" command palette (Cmd/Ctrl+K).
   */
  NEXT_PUBLIC_ENABLE_FEATURE_PREVIEW: coercedBoolean.default(true),
  /**
   * Enable HITL IM, Contacts, V2 editing, migration, and approval entry points.
   * When disabled, keep legacy V1 workflows available without exposing V2 UI.
   */
  NEXT_PUBLIC_ENABLE_HITL_IM: coercedBoolean.default(true),
  /**
   * Enable inline LaTeX rendering with single dollar signs ($...$)
   * Default is false for security reasons to prevent conflicts with regular text
   */
  NEXT_PUBLIC_ENABLE_SINGLE_DOLLAR_LATEX: coercedBoolean.default(false),
  NEXT_PUBLIC_ENABLE_WEBSITE_FIRECRAWL: coercedBoolean.default(true),
  NEXT_PUBLIC_ENABLE_WEBSITE_JINAREADER: coercedBoolean.default(true),
  NEXT_PUBLIC_ENABLE_WEBSITE_WATERCRAWL: coercedBoolean.default(false),
  /**
   * [staffos] The single switch that makes this an enterprise build.
   *
   * On, every customisation in web/staffos takes its enterprise value: the dark-green skin, the
   * regrouped navigation without a Home entry, enterprise icons on new apps and agents, and no
   * entry points to documentation, community sites, GitHub installs or the plugin debugger.
   *
   * Each of those still has its own NEXT_PUBLIC_* variable for the deployment that wants one of
   * them the other way, but none of them has to be set to get a coherent enterprise console.
   * Off, every one of them takes the upstream value and the app renders as upstream does.
   */
  NEXT_PUBLIC_ENTERPRISE_MODE: coercedBoolean.default(false),
  /**
   * [staffos] Whether enterprise wording is merged over the shipped locales (工作室 → 应用中心,
   * and the enterprise-only strings the navigation overlay needs).
   *
   * An override, not a setting: unset means "whatever ENTERPRISE_MODE implies", which is why it
   * carries no default. Resolution lives in web/staffos/enterprise-flags.
   */
  NEXT_PUBLIC_ENTERPRISE_COPY: coercedBoolean.optional(),
  /**
   * [staffos] Whether the console behaves as a console inside somebody else's page when it is
   * being displayed inside another application's frame: hiding what that application already
   * provides -- its own left navigation, and the account entry in the editor -- and signing the
   * user in through SSO without asking them to click a button.
   *
   * A deployment that embeds the console gives it a page that already has a menu and a user
   * menu, and hands it only the functional pages -- apps, agents, knowledge, to a user who
   * signed in to reach them. Two menus down the left, two account entries, and a second
   * sign-in are the result of not knowing, so the console asks. Consumed by
   * web/staffos/embedded and web/staffos/sso-auto-signin.
   *
   * Only framing changes anything: opened directly, the console renders its navigation either
   * way. Note that framing at all needs NEXT_PUBLIC_ALLOW_EMBED, which is upstream's, and
   * without which every console page answers with X-Frame-Options: DENY.
   *
   * An override, not a setting: unset means "whatever ENTERPRISE_MODE implies", which is why it
   * carries no default. Resolution lives in web/staffos/enterprise-flags.
   */
  NEXT_PUBLIC_ENTERPRISE_EMBEDDED_CONSOLE: coercedBoolean.optional(),
  /**
   * [staffos] Keep the console's left main navigation visible when embedded inside a portal frame
   * that provides only a top product bar (such as StaffOS Platform), while still hiding redundant
   * account bars in detail editors. Defaults to true when NEXT_PUBLIC_STAFFOS_PORTAL_BRIDGE is on,
   * and false for a generic embedding host.
   */
  NEXT_PUBLIC_ENTERPRISE_EMBEDDED_KEEP_NAV: coercedBoolean.optional(),
  /**
   * [staffos] Enable the StaffOS Platform same-origin postMessage bridge
   * (channel `staffos-platform-portal-v1`) for theme sync, route sync, and session-expiry relay.
   */
  NEXT_PUBLIC_STAFFOS_PORTAL_BRIDGE: coercedBoolean.optional(),
  /**
   * [staffos] Whether newly created apps and agents start with an enterprise icon instead of
   * upstream's default emoji (🤖 for apps, 🧸 for agents).
   *
   * Only the value a create form starts with changes; the picker, the storage format and every
   * existing app are untouched. Consumed by web/staffos/default-entity-icons.
   *
   * An override, not a setting: unset means "whatever ENTERPRISE_MODE implies", which is why it
   * carries no default. Resolution lives in web/staffos/enterprise-flags.
   */
  NEXT_PUBLIC_ENTERPRISE_ENTITY_ICONS: coercedBoolean.optional(),
  /**
   * [staffos] Whether the brand assets shipped in this image stand in when the backend hands
   * down no branding of its own.
   *
   * `SystemFeatures.branding` carries VALUES (logo URLs), which no switch can imply, so upstream
   * renders the Dify logo whenever the API has not been given them. That makes the console's
   * identity depend on two services agreeing: a web container built as an enterprise console but
   * talking to an API that was not, shows Dify. This lets the web container answer for its own
   * surfaces from `web/public/staffos/`. Backend branding still wins when it is set.
   * Consumed by web/staffos/branding.
   *
   * An override, not a setting: unset means "whatever ENTERPRISE_MODE implies", which is why it
   * carries no default. Resolution lives in web/staffos/enterprise-flags.
   */
  NEXT_PUBLIC_ENTERPRISE_BRAND_ASSETS: coercedBoolean.optional(),
  /**
   * [staffos] Whether the enterprise skin is applied (dark-green / warm-white palette).
   * Consumed by web/staffos/theme; the stylesheet ships either way, this only puts the
   * `data-staffos-skin` attribute on <html> and pins the theme to light.
   *
   * An override, not a setting: unset means "whatever ENTERPRISE_MODE implies", which is why it
   * carries no default. Resolution lives in web/staffos/enterprise-flags.
   */
  NEXT_PUBLIC_ENTERPRISE_SKIN: coercedBoolean.optional(),
  /**
   * The maximum number of tokens for segmentation
   */
  NEXT_PUBLIC_INDEXING_MAX_SEGMENTATION_TOKENS_LENGTH: coercedNumber.default(4000),
  NEXT_PUBLIC_IS_MARKETPLACE: coercedBoolean.default(false),
  /**
   * Maximum loop count in the workflow
   */
  NEXT_PUBLIC_LOOP_NODE_MAX_COUNT: coercedNumber.default(100),
  /**
   * Additional literal characters allowed in Markdown form field names.
   */
  NEXT_PUBLIC_MARKDOWN_FORM_FIELD_NAME_EXTRA_CHARS: z.string().default(''),
  /**
   * Maximum length of Markdown form field names.
   */
  NEXT_PUBLIC_MARKDOWN_FORM_FIELD_NAME_MAX_LENGTH: coercedNumber.default(128),
  /**
   * The API PREFIX for MARKETPLACE
   */
  NEXT_PUBLIC_MARKETPLACE_API_PREFIX: z.url().optional(),
  /**
   * The URL for MARKETPLACE
   */
  NEXT_PUBLIC_MARKETPLACE_URL_PREFIX: z.url().optional(),
  /**
   * The maximum number of iterations for agent setting
   */
  NEXT_PUBLIC_MAX_ITERATIONS_NUM: coercedNumber.default(99),
  /**
   * Maximum number of Parallelism branches in the workflow
   */
  NEXT_PUBLIC_MAX_PARALLEL_LIMIT: coercedNumber.default(10),
  /**
   * Maximum number of tools in the agent/workflow
   */
  NEXT_PUBLIC_MAX_TOOLS_NUM: coercedNumber.default(10),
  /**
   * The maximum number of tree node depth for workflow
   */
  NEXT_PUBLIC_MAX_TREE_DEPTH: coercedNumber.default(50),
  /**
   * The URL for Web APP, refers to the Web App base URL of WEB service if web app domain is different from
   * console or api domain.
   * example: http://udify.app/api
   */
  NEXT_PUBLIC_PUBLIC_API_PREFIX: z.string().optional(),
  /**
   * SENTRY
   */
  NEXT_PUBLIC_SENTRY_DSN: z.string().optional(),
  /**
   * [staffos] Whether entry points to Dify's public community sites are rendered.
   * Unlike documentation, these have no configurable destination and no internal
   * equivalent, so on an intranet deployment they can only ever be dead links.
   *
   * An override, not a setting: unset means "whatever ENTERPRISE_MODE implies", which is why it
   * carries no default. Resolution lives in web/staffos/enterprise-flags.
   */
  NEXT_PUBLIC_SHOW_COMMUNITY_LINKS: coercedBoolean.optional(),
  /**
   * [staffos] Whether documentation entry points are rendered at all.
   * Setting a doc base URL only redirects links; this hides the entry points themselves.
   *
   * An override, not a setting: unset means "whatever ENTERPRISE_MODE implies", which is why it
   * carries no default. Resolution lives in web/staffos/enterprise-flags.
   */
  NEXT_PUBLIC_SHOW_DOC_LINKS: coercedBoolean.optional(),
  /**
   * [staffos] Whether Notion and web-crawler sources are offered when creating a knowledge base.
   * Both reach out to services an intranet deployment has no route to -- notion.com, and whichever
   * crawler (Firecrawl / Jina / WaterCrawl) is configured -- so the entries can only ever fail.
   * Uploading files, the third source, is unaffected. Consumed by web/staffos/data-sources.
   *
   * An override, not a setting: unset means "whatever ENTERPRISE_MODE implies", which is why it
   * carries no default. Resolution lives in web/staffos/enterprise-flags.
   */
  NEXT_PUBLIC_SHOW_EXTERNAL_DATA_SOURCES: coercedBoolean.optional(),
  /**
   * [staffos] Whether GitHub is offered as a plugin install source.
   * An intranet deployment cannot reach github.com, so the entry can only ever fail; the
   * marketplace and local-package sources are unaffected. Consumed by web/staffos/install-sources.
   *
   * An override, not a setting: unset means "whatever ENTERPRISE_MODE implies", which is why it
   * carries no default. Resolution lives in web/staffos/enterprise-flags.
   */
  NEXT_PUBLIC_SHOW_GITHUB_INSTALL_SOURCE: coercedBoolean.optional(),
  /**
   * [staffos] Whether the sign-in page carries Dify's copyright line and the links to
   * dify.ai/terms and dify.ai/privacy.
   *
   * Upstream hides both behind `branding.enabled`, which is the backend's answer; this is the
   * web container's, for the same reason as NEXT_PUBLIC_ENTERPRISE_BRAND_ASSETS. An enterprise
   * deployment substitutes its own terms here, if it carries any -- this only stops the console
   * from attributing itself, and its users' agreement, to LangGenius.
   * Consumed by web/staffos/branding.
   *
   * An override, not a setting: unset means "whatever ENTERPRISE_MODE implies", which is why it
   * carries no default. Resolution lives in web/staffos/enterprise-flags.
   */
  NEXT_PUBLIC_SHOW_LEGAL_NOTICES: coercedBoolean.optional(),
  /**
   * [staffos] Whether `/` renders the enterprise overview instead of upstream's template gallery.
   *
   * Replaces NEXT_PUBLIC_SHOW_HOME_NAV, which used to take the Home entry OUT of the navigation.
   * That switch existed because the page behind it was a gallery of example apps; with an
   * overview page there instead, the entry belongs in the navigation in both modes and the only
   * thing left to switch is which page `/` serves. web/staffos/home/flag reads it WITHOUT
   * importing `env`, for the reason documented on NEXT_PUBLIC_SPLIT_INTEGRATIONS_NAV below; this
   * entry is what makes `getDatasetMap()` emit the attribute it reads.
   *
   * An override, not a setting: unset means "whatever ENTERPRISE_MODE implies", which is why it
   * carries no default. Resolution lives in web/staffos/enterprise-flags.
   */
  NEXT_PUBLIC_ENTERPRISE_HOME: coercedBoolean.optional(),
  /**
   * [staffos] Whether the plugin remote-debugging entry point is rendered.
   * Not a link switch: it exposes the debug host/port/key used when developing a plugin
   * against this instance, which an enterprise deployment hands to no one but its integrators.
   *
   * An override, not a setting: unset means "whatever ENTERPRISE_MODE implies", which is why it
   * carries no default. Resolution lives in web/staffos/enterprise-flags.
   */
  NEXT_PUBLIC_SHOW_PLUGIN_DEBUG_ENTRY: coercedBoolean.optional(),
  NEXT_PUBLIC_SITE_ABOUT: z.string().optional(),
  NEXT_PUBLIC_SOCKET_URL: z.string().optional(),
  /**
   * [staffos] Whether the main navigation lists model providers and tools as two top-level
   * entries instead of the single "Integrations" entry that holds both. The default keeps the
   * upstream navigation untouched, so upstream tests that assert on it keep passing unmodified.
   *
   * web/staffos/main-nav-routes reads this WITHOUT importing `env` -- straight from process.env
   * on the server and the <body> data attribute in the browser. This entry is still required:
   * it is what makes `getDatasetMap()` emit that attribute. See the comment there for why.
   *
   * An override, not a setting: unset means "whatever ENTERPRISE_MODE implies", which is why it
   * carries no default. Resolution lives in web/staffos/enterprise-flags.
   */
  NEXT_PUBLIC_SPLIT_INTEGRATIONS_NAV: coercedBoolean.optional(),
  NEXT_PUBLIC_SUPPORT_EMAIL_ADDRESS: z.email().optional(),
  NEXT_PUBLIC_SUPPORT_MAIL_LOGIN: coercedBoolean.default(false),
  /**
   * The timeout for the text generation in millisecond
   */
  NEXT_PUBLIC_TEXT_GENERATION_TIMEOUT_MS: coercedNumber.default(60000),
  /**
   * The maximum number of top-k value for RAG.
   */
  NEXT_PUBLIC_TOP_K_MAX_VALUE: coercedNumber.default(10),
  /**
   * Cloudflare Turnstile site key for Dify Cloud sign-in verification.
   */
  NEXT_PUBLIC_TURNSTILE_SITE_KEY: z.string().optional(),
  /**
   * Disable Upload Image as WebApp icon default is false
   */
  NEXT_PUBLIC_UPLOAD_IMAGE_AS_ICON: coercedBoolean.default(false),
  NEXT_PUBLIC_WEB_PREFIX: z.url().optional(),
  /**
   * [staffos] Whether the workspace card sits at the top of the main navigation.
   *
   * The card is a workspace switcher, and the community edition creates exactly one workspace
   * per instance with no way to add another -- so it opens onto a list of one, under a name
   * ("admin's Workspace") that is an artefact of who signed up first.
   *
   * The card is also where upstream puts workspace settings and "invite members"; with the
   * card gone those are reached through 账户 → 偏好设置 instead.
   *
   * An override, not a setting: unset means "whatever ENTERPRISE_MODE implies", which is why it
   * carries no default. Resolution lives in web/staffos/enterprise-flags.
   */
  NEXT_PUBLIC_SHOW_WORKSPACE_SWITCHER: coercedBoolean.optional(),
  /**
   * The timeout for the cmd+k workflow generation in millisecond
   */
  NEXT_PUBLIC_WORKFLOW_GENERATION_TIMEOUT_MS: coercedNumber.default(180000),
  NEXT_PUBLIC_ZENDESK_FIELD_ID_EMAIL: z.string().optional(),
  NEXT_PUBLIC_ZENDESK_FIELD_ID_ENVIRONMENT: z.string().optional(),
  NEXT_PUBLIC_ZENDESK_FIELD_ID_PLAN: z.string().optional(),
  NEXT_PUBLIC_ZENDESK_FIELD_ID_VERSION: z.string().optional(),
  NEXT_PUBLIC_ZENDESK_FIELD_ID_WORKSPACE_ID: z.string().optional(),
  NEXT_PUBLIC_ZENDESK_WIDGET_KEY: z.string().optional(),
} satisfies ClientSchema

export const env = createEnv({
  server: {
    CONSOLE_API_URL: z.string().optional(),
    SERVER_CONSOLE_API_URL: z.string().optional(),
    /**
     * Maximum length of segmentation tokens for indexing
     */
    INDEXING_MAX_SEGMENTATION_TOKENS_LENGTH: coercedNumber.default(4000),
    /**
     * Disable Next.js Telemetry (https://nextjs.org/telemetry)
     */
    NEXT_TELEMETRY_DISABLED: coercedBoolean.optional(),
    PORT: coercedNumber.default(3000),
    /**
     * The timeout for the text generation in millisecond
     */
    TEXT_GENERATION_TIMEOUT_MS: coercedNumber.default(60000),
    /** Ingress proof for the optional pre-render WebApp gate; never expose to the browser. */
    WEBAPP_ACCESS_PREFLIGHT_PROXY_SECRET: z.string().optional(),
    /** Fixed internal Gateway access-mode URL. Unset preserves self-hosted routing. */
    WEBAPP_ACCESS_PREFLIGHT_URL: z.url().optional(),
    /**
     * The timeout for the cmd+k workflow generation in millisecond
     */
    WORKFLOW_GENERATION_TIMEOUT_MS: coercedNumber.default(180000),
  },
  client: clientSchema,
  experimental__runtimeEnv: {
    // Read at runtime so that flipping ALLOW_EMBED in `.env` takes effect on
    // restart, without rebuilding the image. See getServerRuntimeEnv.
    NEXT_PUBLIC_ALLOW_EMBED: isServer
      ? (getServerRuntimeEnv('NEXT_PUBLIC_ALLOW_EMBED') ??
        getServerRuntimeEnv('ALLOW_EMBED') ??
        process.env.NEXT_PUBLIC_ALLOW_EMBED)
      : getRuntimeEnv('allowEmbed'),
    NEXT_PUBLIC_ALLOW_INLINE_STYLES: isServer
      ? process.env.NEXT_PUBLIC_ALLOW_INLINE_STYLES
      : getRuntimeEnv('allowInlineStyles'),
    NEXT_PUBLIC_ALLOW_UNSAFE_DATA_SCHEME: isServer
      ? process.env.NEXT_PUBLIC_ALLOW_UNSAFE_DATA_SCHEME
      : getRuntimeEnv('allowUnsafeDataScheme'),
    NEXT_PUBLIC_AMPLITUDE_API_KEY: isServer
      ? process.env.NEXT_PUBLIC_AMPLITUDE_API_KEY
      : getRuntimeEnv('amplitudeApiKey'),
    NEXT_PUBLIC_API_PREFIX: isServer
      ? process.env.NEXT_PUBLIC_API_PREFIX
      : getRuntimeEnv('apiPrefix'),
    NEXT_PUBLIC_APP_WEB_URL: isServer
      ? process.env.NEXT_PUBLIC_APP_WEB_URL
      : getRuntimeEnv('appWebUrl'),
    NEXT_PUBLIC_BASE_PATH: isServer ? process.env.NEXT_PUBLIC_BASE_PATH : getRuntimeEnv('basePath'),
    NEXT_PUBLIC_BATCH_CONCURRENCY: isServer
      ? process.env.NEXT_PUBLIC_BATCH_CONCURRENCY
      : getRuntimeEnv('batchConcurrency'),
    NEXT_PUBLIC_BRAND_NAME: isServer
      ? process.env.NEXT_PUBLIC_BRAND_NAME
      : getRuntimeEnv('brandName'),
    NEXT_PUBLIC_BRAND_NAME_ZH_HANS: isServer
      ? process.env.NEXT_PUBLIC_BRAND_NAME_ZH_HANS
      : getRuntimeEnv('brandNameZhHans'),
    NEXT_PUBLIC_COOKIE_DOMAIN: isServer
      ? process.env.NEXT_PUBLIC_COOKIE_DOMAIN
      : getRuntimeEnv('cookieDomain'),
    NEXT_PUBLIC_COOKIEYES_SITE_KEY: isServer
      ? process.env.NEXT_PUBLIC_COOKIEYES_SITE_KEY
      : getRuntimeEnv('cookieyesSiteKey'),
    NEXT_PUBLIC_WEBAPP_COOKIEYES_SITE_KEY: isServer
      ? process.env.NEXT_PUBLIC_WEBAPP_COOKIEYES_SITE_KEY
      : getRuntimeEnv('webappCookieyesSiteKey'),
    NEXT_PUBLIC_CSP_WHITELIST: isServer
      ? process.env.NEXT_PUBLIC_CSP_WHITELIST
      : getRuntimeEnv('cspWhitelist'),
    NEXT_PUBLIC_DEPLOY_ENV: isServer
      ? process.env.NEXT_PUBLIC_DEPLOY_ENV
      : getRuntimeEnv('deployEnv'),
    NEXT_PUBLIC_DISABLE_UPLOAD_IMAGE_AS_ICON: isServer
      ? process.env.NEXT_PUBLIC_DISABLE_UPLOAD_IMAGE_AS_ICON
      : getRuntimeEnv('disableUploadImageAsIcon'),
    NEXT_PUBLIC_DOC_BASE_URL: isServer
      ? process.env.NEXT_PUBLIC_DOC_BASE_URL
      : getRuntimeEnv('docBaseUrl'),
    NEXT_PUBLIC_ENABLE_ACCESS_TOKEN: isServer
      ? process.env.NEXT_PUBLIC_ENABLE_ACCESS_TOKEN
      : getRuntimeEnv('enableAccessToken'),
    NEXT_PUBLIC_ENABLE_AGENT_V2: isServer
      ? process.env.NEXT_PUBLIC_ENABLE_AGENT_V2
      : getRuntimeEnv('enableAgentV2'),
    NEXT_PUBLIC_ENABLE_FEATURE_PREVIEW: isServer
      ? process.env.NEXT_PUBLIC_ENABLE_FEATURE_PREVIEW
      : getRuntimeEnv('enableFeaturePreview'),
    NEXT_PUBLIC_ENABLE_HITL_IM: isServer
      ? process.env.NEXT_PUBLIC_ENABLE_HITL_IM
      : getRuntimeEnv('enableHitlIm'),
    NEXT_PUBLIC_ENABLE_SINGLE_DOLLAR_LATEX: isServer
      ? process.env.NEXT_PUBLIC_ENABLE_SINGLE_DOLLAR_LATEX
      : getRuntimeEnv('enableSingleDollarLatex'),
    NEXT_PUBLIC_ENABLE_WEBSITE_FIRECRAWL: isServer
      ? process.env.NEXT_PUBLIC_ENABLE_WEBSITE_FIRECRAWL
      : getRuntimeEnv('enableWebsiteFirecrawl'),
    NEXT_PUBLIC_ENABLE_WEBSITE_JINAREADER: isServer
      ? process.env.NEXT_PUBLIC_ENABLE_WEBSITE_JINAREADER
      : getRuntimeEnv('enableWebsiteJinareader'),
    NEXT_PUBLIC_ENABLE_WEBSITE_WATERCRAWL: isServer
      ? process.env.NEXT_PUBLIC_ENABLE_WEBSITE_WATERCRAWL
      : getRuntimeEnv('enableWebsiteWatercrawl'),
    NEXT_PUBLIC_ENTERPRISE_COPY: isServer
      ? process.env.NEXT_PUBLIC_ENTERPRISE_COPY
      : getRuntimeEnv('enterpriseCopy'),
    NEXT_PUBLIC_ENTERPRISE_BRAND_ASSETS: isServer
      ? process.env.NEXT_PUBLIC_ENTERPRISE_BRAND_ASSETS
      : getRuntimeEnv('enterpriseBrandAssets'),
    NEXT_PUBLIC_ENTERPRISE_EMBEDDED_CONSOLE: isServer
      ? process.env.NEXT_PUBLIC_ENTERPRISE_EMBEDDED_CONSOLE
      : getRuntimeEnv('enterpriseEmbeddedConsole'),
    NEXT_PUBLIC_ENTERPRISE_ENTITY_ICONS: isServer
      ? process.env.NEXT_PUBLIC_ENTERPRISE_ENTITY_ICONS
      : getRuntimeEnv('enterpriseEntityIcons'),
    NEXT_PUBLIC_ENTERPRISE_MODE: isServer
      ? process.env.NEXT_PUBLIC_ENTERPRISE_MODE
      : getRuntimeEnv('enterpriseMode'),
    NEXT_PUBLIC_ENTERPRISE_SKIN: isServer
      ? process.env.NEXT_PUBLIC_ENTERPRISE_SKIN
      : getRuntimeEnv('enterpriseSkin'),
    NEXT_PUBLIC_INDEXING_MAX_SEGMENTATION_TOKENS_LENGTH: isServer
      ? process.env.NEXT_PUBLIC_INDEXING_MAX_SEGMENTATION_TOKENS_LENGTH
      : getRuntimeEnv('indexingMaxSegmentationTokensLength'),
    NEXT_PUBLIC_IS_MARKETPLACE: isServer
      ? process.env.NEXT_PUBLIC_IS_MARKETPLACE
      : getRuntimeEnv('isMarketplace'),
    NEXT_PUBLIC_LOOP_NODE_MAX_COUNT: isServer
      ? process.env.NEXT_PUBLIC_LOOP_NODE_MAX_COUNT
      : getRuntimeEnv('loopNodeMaxCount'),
    NEXT_PUBLIC_MARKDOWN_FORM_FIELD_NAME_EXTRA_CHARS: isServer
      ? process.env.NEXT_PUBLIC_MARKDOWN_FORM_FIELD_NAME_EXTRA_CHARS
      : getRuntimeEnv('markdownFormFieldNameExtraChars'),
    NEXT_PUBLIC_MARKDOWN_FORM_FIELD_NAME_MAX_LENGTH: isServer
      ? process.env.NEXT_PUBLIC_MARKDOWN_FORM_FIELD_NAME_MAX_LENGTH
      : getRuntimeEnv('markdownFormFieldNameMaxLength'),
    NEXT_PUBLIC_MARKETPLACE_API_PREFIX: isServer
      ? process.env.NEXT_PUBLIC_MARKETPLACE_API_PREFIX
      : getRuntimeEnv('marketplaceApiPrefix'),
    NEXT_PUBLIC_MARKETPLACE_URL_PREFIX: isServer
      ? process.env.NEXT_PUBLIC_MARKETPLACE_URL_PREFIX
      : getRuntimeEnv('marketplaceUrlPrefix'),
    NEXT_PUBLIC_MAX_ITERATIONS_NUM: isServer
      ? process.env.NEXT_PUBLIC_MAX_ITERATIONS_NUM
      : getRuntimeEnv('maxIterationsNum'),
    NEXT_PUBLIC_MAX_PARALLEL_LIMIT: isServer
      ? process.env.NEXT_PUBLIC_MAX_PARALLEL_LIMIT
      : getRuntimeEnv('maxParallelLimit'),
    NEXT_PUBLIC_MAX_TOOLS_NUM: isServer
      ? process.env.NEXT_PUBLIC_MAX_TOOLS_NUM
      : getRuntimeEnv('maxToolsNum'),
    NEXT_PUBLIC_MAX_TREE_DEPTH: isServer
      ? process.env.NEXT_PUBLIC_MAX_TREE_DEPTH
      : getRuntimeEnv('maxTreeDepth'),
    NEXT_PUBLIC_PUBLIC_API_PREFIX: isServer
      ? process.env.NEXT_PUBLIC_PUBLIC_API_PREFIX
      : getRuntimeEnv('publicApiPrefix'),
    NEXT_PUBLIC_SENTRY_DSN: isServer
      ? process.env.NEXT_PUBLIC_SENTRY_DSN
      : getRuntimeEnv('sentryDsn'),
    NEXT_PUBLIC_SHOW_COMMUNITY_LINKS: isServer
      ? process.env.NEXT_PUBLIC_SHOW_COMMUNITY_LINKS
      : getRuntimeEnv('showCommunityLinks'),
    NEXT_PUBLIC_SHOW_DOC_LINKS: isServer
      ? process.env.NEXT_PUBLIC_SHOW_DOC_LINKS
      : getRuntimeEnv('showDocLinks'),
    NEXT_PUBLIC_SHOW_EXTERNAL_DATA_SOURCES: isServer
      ? process.env.NEXT_PUBLIC_SHOW_EXTERNAL_DATA_SOURCES
      : getRuntimeEnv('showExternalDataSources'),
    NEXT_PUBLIC_SHOW_GITHUB_INSTALL_SOURCE: isServer
      ? process.env.NEXT_PUBLIC_SHOW_GITHUB_INSTALL_SOURCE
      : getRuntimeEnv('showGithubInstallSource'),
    NEXT_PUBLIC_SHOW_LEGAL_NOTICES: isServer
      ? process.env.NEXT_PUBLIC_SHOW_LEGAL_NOTICES
      : getRuntimeEnv('showLegalNotices'),
    NEXT_PUBLIC_ENTERPRISE_HOME: isServer
      ? process.env.NEXT_PUBLIC_ENTERPRISE_HOME
      : getRuntimeEnv('enterpriseHome'),
    NEXT_PUBLIC_SHOW_PLUGIN_DEBUG_ENTRY: isServer
      ? process.env.NEXT_PUBLIC_SHOW_PLUGIN_DEBUG_ENTRY
      : getRuntimeEnv('showPluginDebugEntry'),
    NEXT_PUBLIC_SITE_ABOUT: isServer
      ? process.env.NEXT_PUBLIC_SITE_ABOUT
      : getRuntimeEnv('siteAbout'),
    NEXT_PUBLIC_SOCKET_URL: isServer
      ? process.env.NEXT_PUBLIC_SOCKET_URL
      : getRuntimeEnv('socketUrl'),
    NEXT_PUBLIC_SPLIT_INTEGRATIONS_NAV: isServer
      ? process.env.NEXT_PUBLIC_SPLIT_INTEGRATIONS_NAV
      : getRuntimeEnv('splitIntegrationsNav'),
    NEXT_PUBLIC_ENTERPRISE_EMBEDDED_KEEP_NAV: isServer
      ? process.env.NEXT_PUBLIC_ENTERPRISE_EMBEDDED_KEEP_NAV
      : getRuntimeEnv('enterpriseEmbeddedKeepNav'),
    NEXT_PUBLIC_STAFFOS_PORTAL_BRIDGE: isServer
      ? process.env.NEXT_PUBLIC_STAFFOS_PORTAL_BRIDGE
      : getRuntimeEnv('staffosPortalBridge'),
    NEXT_PUBLIC_SUPPORT_EMAIL_ADDRESS: isServer
      ? process.env.NEXT_PUBLIC_SUPPORT_EMAIL_ADDRESS
      : getRuntimeEnv('supportEmailAddress'),
    NEXT_PUBLIC_SUPPORT_MAIL_LOGIN: isServer
      ? process.env.NEXT_PUBLIC_SUPPORT_MAIL_LOGIN
      : getRuntimeEnv('supportMailLogin'),
    NEXT_PUBLIC_TEXT_GENERATION_TIMEOUT_MS: isServer
      ? process.env.NEXT_PUBLIC_TEXT_GENERATION_TIMEOUT_MS
      : getRuntimeEnv('textGenerationTimeoutMs'),
    NEXT_PUBLIC_SHOW_WORKSPACE_SWITCHER: isServer
      ? process.env.NEXT_PUBLIC_SHOW_WORKSPACE_SWITCHER
      : getRuntimeEnv('showWorkspaceSwitcher'),
    NEXT_PUBLIC_TOP_K_MAX_VALUE: isServer
      ? process.env.NEXT_PUBLIC_TOP_K_MAX_VALUE
      : getRuntimeEnv('topKMaxValue'),
    NEXT_PUBLIC_TURNSTILE_SITE_KEY: isServer
      ? process.env.NEXT_PUBLIC_TURNSTILE_SITE_KEY
      : getRuntimeEnv('turnstileSiteKey'),
    NEXT_PUBLIC_UPLOAD_IMAGE_AS_ICON: isServer
      ? process.env.NEXT_PUBLIC_UPLOAD_IMAGE_AS_ICON
      : getRuntimeEnv('uploadImageAsIcon'),
    NEXT_PUBLIC_WEB_PREFIX: isServer
      ? process.env.NEXT_PUBLIC_WEB_PREFIX
      : getRuntimeEnv('webPrefix'),
    NEXT_PUBLIC_WORKFLOW_GENERATION_TIMEOUT_MS: isServer
      ? process.env.NEXT_PUBLIC_WORKFLOW_GENERATION_TIMEOUT_MS
      : getRuntimeEnv('workflowGenerationTimeoutMs'),
    NEXT_PUBLIC_ZENDESK_FIELD_ID_EMAIL: isServer
      ? process.env.NEXT_PUBLIC_ZENDESK_FIELD_ID_EMAIL
      : getRuntimeEnv('zendeskFieldIdEmail'),
    NEXT_PUBLIC_ZENDESK_FIELD_ID_ENVIRONMENT: isServer
      ? process.env.NEXT_PUBLIC_ZENDESK_FIELD_ID_ENVIRONMENT
      : getRuntimeEnv('zendeskFieldIdEnvironment'),
    NEXT_PUBLIC_ZENDESK_FIELD_ID_PLAN: isServer
      ? process.env.NEXT_PUBLIC_ZENDESK_FIELD_ID_PLAN
      : getRuntimeEnv('zendeskFieldIdPlan'),
    NEXT_PUBLIC_ZENDESK_FIELD_ID_VERSION: isServer
      ? process.env.NEXT_PUBLIC_ZENDESK_FIELD_ID_VERSION
      : getRuntimeEnv('zendeskFieldIdVersion'),
    NEXT_PUBLIC_ZENDESK_FIELD_ID_WORKSPACE_ID: isServer
      ? process.env.NEXT_PUBLIC_ZENDESK_FIELD_ID_WORKSPACE_ID
      : getRuntimeEnv('zendeskFieldIdWorkspaceId'),
    NEXT_PUBLIC_ZENDESK_WIDGET_KEY: isServer
      ? process.env.NEXT_PUBLIC_ZENDESK_WIDGET_KEY
      : getRuntimeEnv('zendeskWidgetKey'),
  },
  emptyStringAsUndefined: true,
})

/**
 * [staffos] Exported so `web/staffos/enterprise-flags` can name the same variables in its own
 * table. It reads them raw rather than through `env` (see the comment there); a type-only import
 * is erased at build time, so it keeps the compile-time check on the names without pulling zod
 * into that module's dependency graph.
 */
export type ClientEnvKey = keyof typeof clientSchema
export type DatasetKey = CamelCase<Replace<ClientEnvKey, typeof CLIENT_ENV_PREFIX>>

function getDatasetAttributeName(envKey: ClientEnvKey) {
  const datasetName = kebabCase(slice(envKey, length(CLIENT_ENV_PREFIX))).replace(/-(\d)/g, '$1')
  return concat('data-', datasetName)
}

/**
 * Browser-only function to get runtime env value from the root element dataset.
 * The root element exists before streamed body content, so module-level reads are safe.
 */
function getRuntimeEnv(key: DatasetKey) {
  if (typeof window === 'undefined') {
    throw new TypeError('getRuntimeEnv can only be called in the browser')
  }

  const value = document.documentElement.dataset[key]
  return value || undefined
}

/**
 * Server-only function to read a variable from the real runtime environment.
 *
 * Next.js statically replaces every literal `process.env.NEXT_PUBLIC_*` reference
 * at build time, so those values are frozen into the image and cannot be changed
 * by editing `.env` afterwards. Indexing `process.env` dynamically defeats that
 * substitution and keeps the lookup at runtime — the proxy runs on the Node.js
 * runtime, where the container environment is actually available.
 */
function getServerRuntimeEnv(key: string) {
  return process.env[key] || undefined
}

/**
 * Server-only function to get dataset map for embedding into the root HTML element.
 */
export function getDatasetMap() {
  if (isClient) {
    throw new TypeError('getDatasetMap can only be called on the server')
  }
  return ObjectFromEntries(
    ObjectKeys(clientSchema).map((envKey) => [getDatasetAttributeName(envKey), env[envKey]]),
  )
}
