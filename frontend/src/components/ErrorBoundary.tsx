import { Component, type ErrorInfo, type ReactNode } from 'react';
import { AlertOctagon, RefreshCw, BarChart3 } from 'lucide-react';

interface Props {
  children: ReactNode;
  fallbackTitle?: string;
  onReset?: () => void;
}

interface State {
  hasError: boolean;
  error: Error | null;
  errorInfo: ErrorInfo | null;
}

export class ErrorBoundary extends Component<Props, State> {
  constructor(props: Props) {
    super(props);
    this.state = {
      hasError: false,
      error: null,
      errorInfo: null,
    };
  }

  static getDerivedStateFromError(error: Error): State {
    return {
      hasError: true,
      error,
      errorInfo: null,
    };
  }

  componentDidCatch(error: Error, errorInfo: ErrorInfo) {
    console.error('ErrorBoundary caught error in view:', error, errorInfo);
    this.setState({ errorInfo });
  }

  handleReset = () => {
    this.setState({ hasError: false, error: null, errorInfo: null });
    if (this.props.onReset) {
      this.props.onReset();
    }
  };

  render() {
    if (this.state.hasError) {
      return (
        <div style={{
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          justifyContent: 'center',
          minHeight: '400px',
          padding: '32px',
          background: 'rgba(15, 23, 42, 0.65)',
          border: '1px solid rgba(239, 68, 68, 0.3)',
          borderRadius: '12px',
          margin: '20px auto',
          maxWidth: '800px',
          color: '#f87171',
          textAlign: 'center',
          fontFamily: 'inherit',
          backdropFilter: 'blur(8px)',
        }}>
          <AlertOctagon size={48} style={{ color: '#ef4444', marginBottom: '16px' }} />
          <h2 style={{ fontSize: '18px', fontWeight: 700, color: '#f8fafc', marginBottom: '8px' }}>
            {this.props.fallbackTitle || 'Component Rendering Interrupted'}
          </h2>
          <p style={{ fontSize: '13px', color: '#94a3b8', maxWidth: '600px', marginBottom: '20px' }}>
            {this.state.error?.message || 'An unexpected rendering error occurred in this workspace view.'}
          </p>

          <div style={{ display: 'flex', gap: '12px', flexWrap: 'wrap', justifyContent: 'center' }}>
            <button
              onClick={this.handleReset}
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: '8px',
                padding: '8px 16px',
                background: '#0284c7',
                border: 'none',
                borderRadius: '6px',
                color: '#fff',
                fontSize: '12px',
                fontWeight: 600,
                cursor: 'pointer',
              }}
            >
              <RefreshCw size={14} /> Retry Component
            </button>
            <button
              onClick={() => window.location.reload()}
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: '8px',
                padding: '8px 16px',
                background: 'rgba(51, 65, 85, 0.5)',
                border: '1px solid rgba(71, 85, 105, 0.6)',
                borderRadius: '6px',
                color: '#cbd5e1',
                fontSize: '12px',
                fontWeight: 600,
                cursor: 'pointer',
              }}
            >
              <BarChart3 size={14} /> Reload Application
            </button>
          </div>

          {this.state.errorInfo && (
            <details style={{ marginTop: '24px', textAlign: 'left', width: '100%' }}>
              <summary style={{ cursor: 'pointer', fontSize: '11px', color: '#64748b' }}>
                Technical Error Stack
              </summary>
              <pre style={{
                background: '#090d16',
                border: '1px solid #1e293b',
                padding: '12px',
                borderRadius: '6px',
                fontSize: '10.5px',
                color: '#f87171',
                overflowX: 'auto',
                marginTop: '8px',
                whiteSpace: 'pre-wrap',
              }}>
                {this.state.error?.stack}
                {'\n'}
                {this.state.errorInfo.componentStack}
              </pre>
            </details>
          )}
        </div>
      );
    }

    return this.props.children;
  }
}
