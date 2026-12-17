import { enterpriseFlag } from '../enterprise-flags'

/**
 * [staffos] Enterprise skin switch.
 *
 * The skin itself is CSS (see ./index.css), scoped to `html[data-staffos-skin='on']`. A
 * stylesheet cannot be conditionally imported at build time, so the opt-in lives on the root
 * element instead: without the attribute every override sits inert in the bundle and the app
 * renders exactly as upstream does.
 *
 * Being inert is not the same as being free -- the palette adds ~9 KB of CSS to every build,
 * enabled or not. That is the price of keeping one build artifact that can be either.
 */
const skinEnabled = () => enterpriseFlag('enterpriseSkin')

/** Spread onto `<html>`. Empty when the skin is off, so the attribute is absent rather than "off". */
export const staffosSkinHtmlProps = (): { 'data-staffos-skin'?: 'on' } =>
  skinEnabled() ? { 'data-staffos-skin': 'on' } : {}

/**
 * The skin defines light values only -- the design system it implements is light-only, and
 * upstream's dark palette would show through as Dify blue on a page that is otherwise dark
 * green. So enabling the skin also pins the theme, and the theme toggle stops being offered.
 */
export const getForcedTheme = (): 'light' | undefined => (skinEnabled() ? 'light' : undefined)
