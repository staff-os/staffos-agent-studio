import Evaluation from '@/app/components/evaluation'
import { StaffOSAgentEvaluation } from '@/staffos/agent-quality' // [staffos] agent quality

type AgentEvaluationPageProps = {
  agentId: string
}

export function AgentEvaluationPage({ agentId }: AgentEvaluationPageProps) {
  // [staffos] injection point -- see docs/staffos/injection-points.md (Agent quality tabs)
  return (
    <StaffOSAgentEvaluation agentId={agentId}>
      <Evaluation resourceType="agents" resourceId={agentId} />
    </StaffOSAgentEvaluation>
  )
}
