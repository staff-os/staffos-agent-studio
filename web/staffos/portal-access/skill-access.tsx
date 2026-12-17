'use client'

import type { ResourceAccess } from './api'
import { MenuItem } from '@langgenius/dify-ui/menu'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { resourceAccessQueryOptions, usePortalAccessEnabled } from './api'
import { usePortalAccessGrantsEntry } from './grants-entry'

/**
 * [staffos] Per-skill access for the skill pages, when portal-access manages it.
 *
 * Upstream gates skill buttons on workspace-wide keys only (`skill.edit` and so on), because a
 * skill has no access settings of its own there. With portal-access each skill carries grants, so
 * a person may edit one skill and only view the next; the backend answers which keys they hold
 * on a given skill (`/skills/<id>/access`) and the skill pages intersect it with the workspace
 * keys they already check.
 */

const NO_ACCESS: ResourceAccess = { permission_keys: [], can_manage_access: false }

/**
 * The keys held on this skill, or `undefined` when nothing narrows the workspace keys: portal-access
 * is off, or no particular skill is being asked about (the list page's create and import).
 * While the answer is loading, or when it fails, nothing is held -- a button that appears and then
 * vanishes is worse than one that appears a moment late.
 */
export function usePortalAccessSkillAccess(skillId: string | undefined): ResourceAccess | undefined {
  const portalAccessEnabled = usePortalAccessEnabled()
  const access = useQuery({
    ...resourceAccessQueryOptions('skills', skillId ?? ''),
    enabled: portalAccessEnabled && !!skillId,
  })
  if (!portalAccessEnabled || !skillId) return undefined
  return access.data ?? NO_ACCESS
}

/**
 * The "access" entry of a skill card's action menu, and the dialog it opens; see
 * `usePortalAccessGrantsEntry`. Both are `null` unless the person may manage access to this skill.
 */
export function usePortalAccessSkillAccessEntry(skillId: string, skillName: string) {
  const { t } = useTranslation(['app', 'common'])
  const access = usePortalAccessSkillAccess(skillId)
  const { onOpen, dialog } = usePortalAccessGrantsEntry({
    kind: 'skills',
    resourceId: skillId,
    resourceName: skillName,
    canManage: !!access?.can_manage_access,
  })
  if (!onOpen) return { menuItem: null, dialog: null }
  return {
    menuItem: (
      <MenuItem className="gap-2" onClick={onOpen}>
        <span aria-hidden className="i-ri-lock-line size-4 shrink-0 text-text-tertiary" />
        <span>{t(($) => $['staffos.portalAccess.title'], { ns: 'common' })}</span>
      </MenuItem>
    ),
    dialog,
  }
}
