import { useState } from 'react'
import './TacticalCopilot.css'

const API_BASE_URL = 'http://127.0.0.1:8000'

const priorityLabels = {
  1: 'HIGH',
  2: 'MEDIUM',
  3: 'LOW',
}

function extractPriority(response) {
  const match = response.match(
    /\bpriority(?:\s+level)?\s*(?::|=|-|\bis\b)?\s*(1|2|3|high|medium|low)\b/i,
  )
  if (!match) return null

  const value = match[1].toLowerCase()
  const priority = /^\d$/.test(value)
    ? Number(value)
    : { high: 1, medium: 2, low: 3 }[value]

  return { priority, label: priorityLabels[priority] }
}

function createSessionId() {
  const id = globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random()}`
  return `tactical-copilot-${id}`
}

export default function TacticalCopilot({ onApproveRecommendation, approvalDisabled = false }) {
  const [query, setQuery] = useState('')
  const [sessionId] = useState(createSessionId)
  const [response, setResponse] = useState('')
  const [recommendation, setRecommendation] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  const requestRecommendation = async (event) => {
    event.preventDefault()
    if (!query.trim() || loading) return

    setLoading(true)
    setError('')
    setResponse('')
    setRecommendation(null)

    try {
      const requestQuery = [
        'Review the operator-provided incident context using available indexed evidence. ',
        'If evidence supports a priority suggestion, begin with exactly one line ',
        'in the form "Priority: 1", "Priority: 2", or "Priority: 3", where ',
        '1 means HIGH, 2 means MEDIUM, and 3 means LOW. Explain the basis briefly. ',
        'If evidence is insufficient, say so and do not recommend a priority. ',
        'Do not claim compliance verification or invent operational facts.',
        '\n\nOperator-provided context:\n',
        query.trim(),
      ].join('')

      const result = await fetch(`${API_BASE_URL}/chat`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          query: requestQuery,
          session_id: sessionId,
          search_mode: 'hybrid',
          target_lang: 'en',
        }),
      })
      const data = await result.json().catch(() => null)

      if (!result.ok) {
        throw new Error(`The AI service could not process the request (HTTP ${result.status}).`)
      }
      if (typeof data?.response !== 'string' || !data.response.trim()) {
        throw new Error('The AI service returned no response text.')
      }

      setResponse(data.response)
      setRecommendation(extractPriority(data.response))
    } catch (requestError) {
      setError(requestError instanceof Error
        ? requestError.message
        : 'The AI recommendation could not be generated.')
    } finally {
      setLoading(false)
    }
  }

  return (
    <section className="tactical-copilot panel" aria-labelledby="tactical-copilot-title">
      <div className="panel-header">
        <div>
          <span className="eyebrow">AI-ASSISTED REVIEW</span>
          <h2 id="tactical-copilot-title">Tactical Copilot</h2>
        </div>
        <span className="tactical-copilot-badge">OPERATOR APPROVAL REQUIRED</span>
      </div>
      <p className="tactical-copilot-disclaimer">
        Enter incident context to request an evidence-informed priority suggestion.
        This response is advisory, not a compliance verification or mission order.
      </p>
      <form className="tactical-copilot-form" onSubmit={requestRecommendation}>
        <label htmlFor="tactical-copilot-query">Incident context
          <textarea
            id="tactical-copilot-query"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            maxLength={10000}
            rows={5}
            placeholder="Describe the incident using details available to you."
            required
          />
        </label>
        <button className="inventory-allocation-button" type="submit" disabled={loading || !query.trim()}>
          {loading ? 'Reviewing available evidence...' : 'Request AI review'}
        </button>
      </form>
      {error && <span className="inventory-feedback inventory-feedback-error" role="alert">{error}</span>}
      {loading && <span className="muted" role="status">Waiting for the existing chat service response...</span>}
      {response && !loading && <div className="tactical-copilot-response" aria-live="polite">
        <strong>AI response · review before use</strong>
        <p>{response}</p>
      </div>}
      {response && !recommendation && !loading && <span className="muted" role="status">
        No explicit priority was returned, so there is no recommendation to approve.
      </span>}
      {recommendation && !loading && <div className="tactical-copilot-approval">
        <div>
          <span className="eyebrow">PROPOSED PRIORITY</span>
          <strong>{recommendation.label}</strong>
        </div>
        <button
          className="inventory-allocation-button"
          type="button"
          onClick={() => onApproveRecommendation({ priority: recommendation.priority })}
          disabled={approvalDisabled}
        >
          Approve for operator review
        </button>
      </div>}
      <p className="tactical-copilot-footer">
        Approval only transfers priority to Team Deployment. It does not create a mission.
      </p>
    </section>
  )
}
