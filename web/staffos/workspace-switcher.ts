import { enterpriseFlag } from './enterprise-flags'

/**
 * [staffos] Whether the workspace card is rendered at the top of the main navigation.
 *
 * The card is a workspace switcher. The community edition creates one workspace per instance
 * and offers no way to add another, so the menu it opens is a list of one -- listed under a
 * name the backend derived from whoever signed up first ("admin's Workspace"), which names
 * nothing the operator chose. It occupies the most valuable strip of the console to say that.
 *
 * Upstream also hangs workspace settings and "invite members" off that same menu. Those are
 * not lost with the card: 账户 → 偏好设置 opens the same settings dialog, members tab included.
 *
 * Plain function rather than a `use…` hook: it calls no hooks, and the lint rule that flags
 * that is worth respecting for a value read straight off `env`.
 */
export const workspaceSwitcherEnabled = () => enterpriseFlag('workspaceSwitcher')
