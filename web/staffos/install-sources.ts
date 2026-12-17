import { enterpriseFlag } from './enterprise-flags'

/**
 * [staffos] Whether GitHub is offered as a plugin install source.
 *
 * The install menu on 模型服务 and 工具 lists three sources: the marketplace, GitHub, and a local
 * package file. On an air-gapped deployment the first is already gone (`MARKETPLACE_ENABLED`),
 * and github.com is just as unreachable -- the entry opens a dialog that asks for a repository
 * URL and can only ever time out. The local-package path is what actually installs plugins here,
 * so it is the one left standing.
 *
 * Not a security control: it hides an entry point, it does not stop the backend from installing
 * from a repository. Removing that ability is `plugin_installation_permission` on the API side.
 *
 * Plain function rather than a `use…` hook: it calls no hooks, and the lint rule that flags that
 * is worth respecting for a value read straight off the environment.
 */
export const githubInstallSourceEnabled = () => enterpriseFlag('githubInstallSource')
