import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'

const mockGetSessionTraceEval = vi.fn().mockResolvedValue({
  trace_id: 'tr_abc123',
  eval_row_id: 'ev_row_99',
  session_id: 'sess-1',
  student_id: 'stu-1',
  problem_id: 'prob-42',
  attempt_text: 'Is x = 4?',
  is_correct: true,
  agent_response: 'Spot on!',
  node_traces: [
    {
      trace_id: 'tr_abc123',
      node: 'tutor_agent',
      tool: 'gemini:gemini-3.5-flash-lite',
      latency_ms: 41.2,
      status: 'ok',
      summary: 'Tutor agent generated guidance',
      eval_row_id: 'ev_row_99',
    },
  ],
  created_at: '2026-11-29T00:00:00Z',
})

vi.mock('../lib/api', () => ({
  getSessionTraceEval: (...args: unknown[]) => mockGetSessionTraceEval(...args),
}))

import ThinkingTrace from './ThinkingTrace'

describe('ThinkingTrace structured node telemetry', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('renders node, tool, latency_ms, status, and inspects linked stored eval row', async () => {
    render(
      <ThinkingTrace
        isActive={false}
        sessionId="sess-1"
        steps={[
          {
            trace_id: 'tr_abc123',
            node: 'tutor_agent',
            tool: 'gemini:gemini-3.5-flash-lite',
            latency_ms: 41.2,
            status: 'ok',
            summary: 'Tutor agent generated guidance',
            eval_row_id: 'ev_row_99',
          },
        ]}
      />,
    )

    expect(screen.getByText('tutor_agent')).toBeTruthy()
    expect(screen.getByText('gemini:gemini-3.5-flash-lite')).toBeTruthy()
    expect(screen.getByText('41.2ms')).toBeTruthy()
    expect(screen.getByText('ok')).toBeTruthy()

    const linkBtn = screen.getByRole('button', { name: /eval_row: ev_row_99/i })
    fireEvent.click(linkBtn)

    await waitFor(() => {
      expect(mockGetSessionTraceEval).toHaveBeenCalledWith('sess-1', 'tr_abc123')
      expect(screen.getByTestId('trace-eval-drawer')).toBeTruthy()
      expect(screen.getByText(/Stored Eval Row: ev_row_99/i)).toBeTruthy()
      expect(screen.getByText('prob-42')).toBeTruthy()
    })
  })

  it('renders null latency when latency_ms is missing instead of hardcoding 0.0ms', () => {
    render(
      <ThinkingTrace
        isActive={false}
        steps={[
          {
            trace_id: 'tr_null_lat',
            node: 'safety_boundary',
            tool: 'tier1_filter',
            latency_ms: null,
            status: 'ok',
            summary: 'Safety boundary pipeline passed',
          },
        ]}
      />,
    )

    expect(screen.getByText('safety_boundary')).toBeTruthy()
    expect(screen.getByText('null')).toBeTruthy()
    expect(screen.queryByText('0.0ms')).toBeNull()
  })
})
