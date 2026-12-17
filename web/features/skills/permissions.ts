import { useAtomValue } from 'jotai'
import { workspacePermissionKeysAtom } from '@/context/permission-state'
import { usePortalAccessSkillAccess } from '@/staffos/portal-access/skill-access'
import { hasPermission } from '@/utils/permission'

const SkillPermission = {
  View: 'skill.view',
  Edit: 'skill.edit',
  Publish: 'skill.publish',
  Delete: 'skill.delete',
} as const

export function useCanViewSkills() {
  const permissionKeys = useAtomValue(workspacePermissionKeysAtom)

  return hasPermission(permissionKeys, SkillPermission.View)
}

export function useSkillPermissions(skillId?: string) {
  const workspaceKeys = useAtomValue(workspacePermissionKeysAtom)
  // [staffos] injection point -- see docs/staffos/injection-points.md
  // With portal-access on, each skill carries its own grants: narrow to the keys held on this one.
  const skillAccess = usePortalAccessSkillAccess(skillId)
  const permissionKeys = skillAccess
    ? workspaceKeys.filter((key) => skillAccess.permission_keys.includes(key))
    : workspaceKeys

  return {
    canView: hasPermission(permissionKeys, SkillPermission.View),
    canEdit: hasPermission(permissionKeys, SkillPermission.Edit),
    canPublish: hasPermission(permissionKeys, SkillPermission.Publish),
    canDelete: hasPermission(permissionKeys, SkillPermission.Delete),
  }
}
