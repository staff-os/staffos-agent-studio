import { enterpriseModeEnabled } from './enterprise-flags'

/**
 * [staffos] Whether the Agent configure page offers its Preview mode.
 *
 * Upstream greys Preview out on the COMMUNITY edition ("Preview is available on Dify Cloud and
 * Enterprise only") and leaves only Build. That is a product line, not a technical one: both
 * modes post to the same `agent/<id>/chat-messages` endpoint, Build with `draft_type=debug_build`
 * and Preview with `draft_type=draft`, and the backend makes no edition check on either. So an
 * enterprise build -- which runs as COMMUNITY on purpose, see StaffOSBrandingConfig -- gets
 * Preview back simply by not taking the edition into account.
 *
 * Tied to the master switch directly rather than given a per-item override: there is no
 * deployment that wants the enterprise console but not a way to try the agent it just built.
 *
 * Callers still AND this with their own permission checks (`canTestAndRun`); this only lifts the
 * edition gate.
 */
export const agentPreviewEditionAllowed = (deploymentEdition: string | undefined) =>
  deploymentEdition !== 'COMMUNITY' || enterpriseModeEnabled()
