'use client'

import { Button } from '@langgenius/dify-ui/button'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { toast } from '@/app/notifications'
import { getAgentACLCapabilities } from '@/features/agent-v2/acl'
import { consoleQuery } from '@/service/console'
import { evalCaseFromMessage, isEvaluationHidden } from './api'

/**
 * [staffos] "Add to evaluation cases" on one turn of an Agent's log, in the trace viewer.
 *
 * A turn that went wrong in production is the case most worth keeping: added here, its question
 * is asked again by every later repeated run. The answer is not kept as the expected output -- a
 * turn worth adding is usually one whose answer was wrong; write what a good one says on the
 * case set tab. Shown to whoever may read the Agent's logs and run its evaluations.
 *
 * Reads the Agent's permissions without suspending (unlike `useAgentPermissions`): the viewer
 * opens over panels that have no suspense boundary of their own, and a button that is not
 * there yet is better than a dialog that goes blank while it is decided.
 */
export function AddToEvalCasesButton({
  agentId,
  messageId,
}: {
  agentId: string
  messageId: string
}) {
  const { t } = useTranslation(['common'])
  const agentQuery = useQuery(
    consoleQuery.agent.byAgentId.get.queryOptions({ input: { params: { agent_id: agentId } } }),
  )
  const { canManageLogs, canTestAndRun } = getAgentACLCapabilities(agentQuery.data?.permission_keys)
  const mutation = useMutation({
    mutationFn: () => evalCaseFromMessage(agentId, messageId, false),
    onSuccess: () =>
      toast.success(t(($) => $['staffos.agentQuality.cases.addedFromLog'], { ns: 'common' })),
    onError: (error: Error) =>
      toast.error(
        isEvaluationHidden(error)
          ? t(($) => $['staffos.agentQuality.unavailable'], { ns: 'common' })
          : t(($) => $['staffos.agentQuality.saveFailed'], { ns: 'common', reason: error.message }),
      ),
  })
  if (!canManageLogs || !canTestAndRun) return null
  return (
    <Button
      variant="secondary"
      size="small"
      className="self-start"
      disabled={mutation.isPending || mutation.isSuccess}
      onClick={() => mutation.mutate()}
    >
      {mutation.isSuccess
        ? t(($) => $['staffos.agentQuality.cases.added'], { ns: 'common' })
        : t(($) => $['staffos.agentQuality.cases.addFromLog'], { ns: 'common' })}
    </Button>
  )
}
