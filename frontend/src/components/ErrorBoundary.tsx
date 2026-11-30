import { Component, type ReactNode, type ErrorInfo } from 'react'

interface ErrorBoundaryProps {
  children: ReactNode
  fallback?: ReactNode
}

interface ErrorBoundaryState {
  hasError: boolean
  error: Error | null
  showDetails: boolean
}

export class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  public override state: ErrorBoundaryState = {
    hasError: false,
    error: null,
    showDetails: false,
  }

  public static getDerivedStateFromError(error: Error): Partial<ErrorBoundaryState> {
    return { hasError: true, error }
  }

  public override componentDidCatch(error: Error, errorInfo: ErrorInfo): void {
    console.error('[ErrorBoundary caught error]:', error, errorInfo)
  }

  private handleReset = (): void => {
    this.setState({ hasError: false, error: null, showDetails: false })
  }

  private handleReload = (): void => {
    window.location.reload()
  }

  private handleGoHome = (): void => {
    window.location.href = '/'
  }

  private toggleDetails = (): void => {
    this.setState((prev) => ({ showDetails: !prev.showDetails }))
  }

  public override render(): ReactNode {
    if (this.state.hasError) {
      if (this.props.fallback) {
        return this.props.fallback
      }

      return (
        <div
          style={{
            minHeight: '100vh',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            backgroundColor: 'var(--bg-base, #0B0D12)',
            color: 'var(--text-primary, #F3F4F6)',
            fontFamily: "'Inter', system-ui, -apple-system, sans-serif",
            padding: '2rem',
            position: 'relative',
            overflow: 'hidden',
          }}
        >

          <div
            style={{
              position: 'relative',
              maxWidth: '520px',
              width: '100%',
              backgroundColor: 'var(--bg-card, #151922)',
              border: '1px solid var(--border-strong, rgba(255, 255, 255, 0.14))',
              borderRadius: '10px',
              padding: '2.25rem',
              textAlign: 'center',
              boxShadow: '0 10px 28px rgba(0, 0, 0, 0.5)',
            }}
          >
            {/* Icon Badge */}
            <div
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                justifyContent: 'center',
                width: '56px',
                height: '56px',
                borderRadius: '8px',
                background: 'rgba(229, 83, 83, 0.12)',
                border: '1px solid rgba(229, 83, 83, 0.32)',
                fontSize: '26px',
                marginBottom: '1.25rem',
              }}
            >
              🛡️
            </div>

            <h2
              style={{
                fontFamily: "'Space Grotesk', system-ui, sans-serif",
                fontSize: '1.65rem',
                fontWeight: 700,
                letterSpacing: '-0.02em',
                marginBottom: '0.75rem',
                color: '#F3F4F6',
              }}
            >
              Something went wrong
            </h2>

            <p
              style={{
                color: '#9CA3AF',
                fontSize: '0.94rem',
                lineHeight: 1.6,
                marginBottom: '1.75rem',
              }}
            >
              Veritas caught an unhandled interface exception. Your session and learning progress are safe.
            </p>

            {/* Action Buttons */}
            <div
              style={{
                display: 'flex',
                gap: '12px',
                justifyContent: 'center',
                flexWrap: 'wrap',
                marginBottom: '1.5rem',
              }}
            >
              <button
                onClick={this.handleReload}
                className="btn btn-primary"
              >
                🔄 Reload App
              </button>

              <button
                onClick={this.handleReset}
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: '8px',
                  padding: '10px 20px',
                  borderRadius: '12px',
                  background: 'rgba(28, 36, 66, 0.85)',
                  color: '#F0F4FF',
                  fontWeight: 600,
                  fontSize: '0.9rem',
                  border: '1px solid rgba(255, 255, 255, 0.12)',
                  cursor: 'pointer',
                  transition: 'all 0.2s ease',
                }}
              >
                Try Again
              </button>

              <button
                onClick={this.handleGoHome}
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: '8px',
                  padding: '10px 18px',
                  borderRadius: '12px',
                  background: 'transparent',
                  color: '#9BA8C8',
                  fontWeight: 600,
                  fontSize: '0.9rem',
                  border: '1px solid rgba(255, 255, 255, 0.08)',
                  cursor: 'pointer',
                  transition: 'all 0.2s ease',
                }}
              >
                Home
              </button>
            </div>

            {/* Error diagnostics toggle */}
            {this.state.error && (
              <div style={{ marginTop: '1rem', textAlign: 'left' }}>
                <button
                  onClick={this.toggleDetails}
                  style={{
                    background: 'none',
                    border: 'none',
                    color: '#5A6580',
                    fontSize: '0.8rem',
                    cursor: 'pointer',
                    textDecoration: 'underline',
                    padding: 0,
                  }}
                >
                  {this.state.showDetails ? 'Hide error details' : 'View error details'}
                </button>

                {this.state.showDetails && (
                  <pre
                    style={{
                      marginTop: '0.75rem',
                      padding: '1rem',
                      borderRadius: '8px',
                      background: 'rgba(9, 12, 25, 0.85)',
                      border: '1px solid rgba(255, 255, 255, 0.07)',
                      color: '#F87171',
                      fontSize: '0.75rem',
                      overflowX: 'auto',
                      maxHeight: '160px',
                      whiteSpace: 'pre-wrap',
                      wordBreak: 'break-all',
                    }}
                  >
                    {this.state.error.toString()}
                  </pre>
                )}
              </div>
            )}
          </div>
        </div>
      )
    }

    return this.props.children
  }
}

export default ErrorBoundary
