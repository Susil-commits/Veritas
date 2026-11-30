import { useState } from 'react'
import { getSessionTraceEval, type TraceEvalRecord, type TraceStepEvent } from '../lib/api'
import './ThinkingTrace.css'

interface Props {
  steps: Array<string | TraceStepEvent>
  isActive: boolean
  sessionId?: string
}

function isStructuredStep(step: string | TraceStepEvent): step is TraceStepEvent {
  return typeof step === 'object' && step !== null && 'node' in step
}

export default function ThinkingTrace({ steps, isActive, sessionId }: Props) {
  const [inspectedTrace, setInspectedTrace] = useState<TraceEvalRecord | null>(null)
  const [inspectLoadingId, setInspectLoadingId] = useState<string | null>(null)
  const [inspectError, setInspectError] = useState<string | null>(null)

  const handleInspectTrace = async (traceId: string) => {
    if (!sessionId || !traceId) return
    if (inspectedTrace?.trace_id === traceId) {
      setInspectedTrace(null)
      return
    }
    setInspectLoadingId(traceId)
    setInspectError(null)
    try {
      const record = await getSessionTraceEval(sessionId, traceId)
      setInspectedTrace(record)
    } catch {
      setInspectError(`Could not load stored eval row for ${traceId}`)
    } finally {
      setInspectLoadingId(null)
    }
  }

  return (
    <div className="thinking-trace">
      <h4>
        Veritas Node Trace
        {isActive && (
          <span className="thinking-dot">
            <span /><span /><span />
          </span>
        )}
      </h4>
      {steps.length === 0 && (
        <p style={{ fontSize: '0.8rem', color: 'var(--text-muted)' }}>
          Waiting for input…
        </p>
      )}
      {steps.map((step, i) => {
        if (!isStructuredStep(step)) {
          return (
            <div key={i} className="thinking-step">
              {step}
            </div>
          )
        }
        return (
          <div key={`${step.trace_id}-${step.node}-${i}`} className="thinking-step thinking-step--structured">
            <div className="trace-step-header">
              <span className="trace-node-pill">{step.node}</span>
              <span className="trace-tool-pill">{step.tool}</span>
              <span className="trace-latency">
                {step.latency_ms !== null && step.latency_ms !== undefined
                  ? `${step.latency_ms.toFixed(1)}ms`
                  : 'null'}
              </span>
              <span className={`trace-status trace-status--${step.status}`}>{step.status}</span>
            </div>
            <div className="trace-summary-line">{step.summary}</div>
            <div className="trace-meta-row">
              <span className="trace-id-label">trace: {step.trace_id}</span>
              {step.eval_row_id && sessionId ? (
                <button
                  type="button"
                  className="trace-eval-link"
                  onClick={() => handleInspectTrace(step.trace_id)}
                >
                  {inspectLoadingId === step.trace_id
                    ? 'Loading row…'
                    : `eval_row: ${step.eval_row_id}`}
                </button>
              ) : step.eval_row_id ? (
                <span className="trace-id-label">eval_row: {step.eval_row_id}</span>
              ) : null}
            </div>
          </div>
        )
      })}
      {inspectError && <div className="trace-inspect-error">{inspectError}</div>}
      {inspectedTrace && (
        <div className="trace-eval-drawer" data-testid="trace-eval-drawer">
          <div className="trace-eval-drawer-header">
            <strong>Stored Eval Row: {inspectedTrace.eval_row_id}</strong>
            <button type="button" onClick={() => setInspectedTrace(null)} aria-label="Close eval row">
              ✕
            </button>
          </div>
          <div className="trace-eval-kv">
            <span>trace_id: <code>{inspectedTrace.trace_id}</code></span>
            <span>correctness: <code>{String(inspectedTrace.is_correct)}</code></span>
            {inspectedTrace.problem_id && (
              <span>problem_id: <code>{inspectedTrace.problem_id}</code></span>
            )}
            <span>nodes recorded: <code>{inspectedTrace.node_traces?.length ?? 0}</code></span>
          </div>
        </div>
      )}
    </div>
  )
}
