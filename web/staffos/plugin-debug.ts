import { enterpriseFlag } from './enterprise-flags'

/**
 * [staffos] Whether the plugin remote-debugging entry point should be rendered.
 *
 * Separate from both link switches: the entry is not a link. It exposes the debug host, port
 * and key used when developing a plugin against this instance -- a plugin-author workflow that
 * an enterprise deployment hands to no one but its own integrators. Hiding it removes both the
 * credentials and the documentation link inside its panel.
 *
 * Lives in the enterprise namespace rather than next to the component for the reason recorded
 * in ./doc-links: upstream test files mock shared modules wholesale.
 */
// Named as a hook although it calls none: roughly fifteen upstream components read it, and
// each of those call sites is an injection point. Keeping the name means a policy that later
// becomes runtime-configurable can be swapped in here without reopening any of them.
// oxlint-disable-next-line eslint-react/no-unnecessary-use-prefix -- keeps the hook name upstream call sites use (see above)
export const usePluginDebugEntryEnabled = () => enterpriseFlag('pluginDebugEntry')
