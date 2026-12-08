import TacticalCopilot from '../TacticalCopilot'
import './TacticalCopilotPage.css'

export default function TacticalCopilotPage({
  hidden = false,
  onApproveRecommendation,
  approvalDisabled = false,
}) {
  return (
    <div className="tactical-copilot-page" hidden={hidden}>
      <TacticalCopilot
        isActive={!hidden}
        onApproveRecommendation={onApproveRecommendation}
        approvalDisabled={approvalDisabled}
      />
    </div>
  )
}
