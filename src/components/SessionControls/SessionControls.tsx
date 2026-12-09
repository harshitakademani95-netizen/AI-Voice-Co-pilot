import React from 'react';
import { Play, Pause, Square, RotateCcw, Activity } from 'lucide-react';
import { SessionStatus, BackendSessionState, BackendConnectionState } from '../../api/types';
import './SessionControls.css';

interface SessionControlsProps {
  sessionId: string;
  status: SessionStatus;
  durationFormatted: string;
  turnCount: number;
  activeApp: string;
  backendState?: BackendSessionState;
  connectionState?: BackendConnectionState;
  isLiveMode?: boolean;
  isLoading?: boolean;
  sessionError?: string | null;
  onStart: () => void;
  onPause: () => void;
  onResume: () => void;
  onEnd: () => void;
  onReset: () => void;
  onConnectBackend?: () => void;
  onToggleLiveMode?: () => void;
}

export const SessionControls: React.FC<SessionControlsProps> = ({
  sessionId,
  status,
  durationFormatted,
  turnCount,
  activeApp,
  backendState,
  connectionState,
  isLiveMode: _isLiveMode,
  isLoading,
  sessionError,
  onStart,
  onPause,
  onResume,
  onEnd,
  onReset,
  onConnectBackend,
  onToggleLiveMode,
}) => {
  return (
    <section
      className="session-card"
      aria-labelledby="session-controls-heading"
    >
      <div className="session-header">
        <div className="session-title-wrap">
          <Activity size={18} color="var(--color-primary)" aria-hidden="true" />
          <h2 id="session-controls-heading" className="session-title">
            Session Controls
          </h2>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          {connectionState === 'mock' ? (
            <span
              className="session-backend-badge session-backend-mock"
              role="status"
              aria-label="Mode is Mock (Simulated)"
              style={{
                fontSize: '0.6875rem',
                padding: '2px 8px',
                borderRadius: '9999px',
                background: 'rgba(56, 189, 248, 0.15)',
                color: 'var(--color-primary, #38bdf8)',
                display: 'inline-flex',
                alignItems: 'center',
                gap: 4,
                fontWeight: 500,
              }}
            >
              <span
                style={{
                  width: 5,
                  height: 5,
                  borderRadius: '50%',
                  backgroundColor: 'currentColor',
                }}
                aria-hidden="true"
              />
              Mode: Mock (Simulated)
            </span>
          ) : connectionState ? (
            <span
              className={`session-backend-badge session-backend-${connectionState}`}
              role="status"
              aria-label={`Backend connection status is ${connectionState}`}
              style={{
                fontSize: '0.6875rem',
                padding: '2px 8px',
                borderRadius: '9999px',
                background:
                  connectionState === 'connected'
                    ? 'rgba(52, 211, 153, 0.15)'
                    : connectionState === 'reconnecting'
                    ? 'rgba(245, 158, 11, 0.15)'
                    : connectionState === 'error'
                    ? 'rgba(239, 68, 68, 0.15)'
                    : 'rgba(148, 163, 184, 0.15)',
                color:
                  connectionState === 'connected'
                    ? 'var(--color-success, #34d399)'
                    : connectionState === 'reconnecting'
                    ? '#f59e0b'
                    : connectionState === 'error'
                    ? 'var(--color-error, #f87171)'
                    : 'var(--text-muted, #94a3b8)',
                display: 'inline-flex',
                alignItems: 'center',
                gap: 4,
                fontWeight: 500,
              }}
            >
              <span
                style={{
                  width: 5,
                  height: 5,
                  borderRadius: '50%',
                  backgroundColor: 'currentColor',
                }}
                aria-hidden="true"
              />
              {connectionState === 'connected'
                ? `Live Backend: connected (${backendState || 'active'})`
                : connectionState === 'reconnecting'
                ? 'Live Backend: reconnecting...'
                : connectionState === 'connecting'
                ? 'Live Backend: connecting...'
                : 'Live Backend: disconnected (offline)'}
              {isLoading ? '...' : ''}
            </span>
          ) : null}

          <span
            className={`session-badge session-badge-${status}`}
            role="status"
            aria-label={`Session status is ${status}`}
          >
            <span
              style={{
                width: 6,
                height: 6,
                borderRadius: '50%',
                backgroundColor: 'currentColor',
              }}
              aria-hidden="true"
            />
            {status}
          </span>
        </div>
      </div>

      {sessionError && connectionState !== 'connected' && (
        <div
          className="session-error-banner"
          role="alert"
          style={{
            fontSize: '0.75rem',
            color: '#f87171',
            padding: '6px 10px',
            background: 'rgba(239, 68, 68, 0.12)',
            border: '1px solid rgba(239, 68, 68, 0.25)',
            borderRadius: '6px',
            margin: '6px 0',
          }}
        >
          {sessionError}
        </div>
      )}

      <div className="session-meta-grid" role="region" aria-label="Session Metadata">
        <div className="session-meta-item">
          <div className="session-meta-label">Session ID</div>
          <div className="session-meta-value" title={sessionId}>
            {sessionId}
          </div>
        </div>

        <div className="session-meta-item">
          <div className="session-meta-label">Active App</div>
          <div className="session-meta-value" title={activeApp}>
            {activeApp}
          </div>
        </div>

        <div className="session-meta-item">
          <div className="session-meta-label">Duration</div>
          <div className="session-meta-value">{durationFormatted}</div>
        </div>

        <div className="session-meta-item">
          <div className="session-meta-label">Turns</div>
          <div className="session-meta-value">{turnCount}</div>
        </div>
      </div>

      <div className="session-actions" role="toolbar" aria-label="Session management actions">
        {status === 'idle' || status === 'ended' ? (
          <button
            type="button"
            className="btn-session btn-session-primary"
            onClick={onStart}
            aria-label="Start new session"
          >
            <Play size={14} aria-hidden="true" />
            <span>Start Session</span>
          </button>
        ) : status === 'active' ? (
          <button
            type="button"
            className="btn-session btn-session-secondary"
            onClick={onPause}
            aria-label="Pause current session"
          >
            <Pause size={14} aria-hidden="true" />
            <span>Pause</span>
          </button>
        ) : (
          <button
            type="button"
            className="btn-session btn-session-primary"
            onClick={onResume}
            aria-label="Resume current session"
          >
            <Play size={14} aria-hidden="true" />
            <span>Resume</span>
          </button>
        )}

        {status !== 'idle' && status !== 'ended' && (
          <button
            type="button"
            className="btn-session btn-session-danger"
            onClick={onEnd}
            aria-label="End active session"
          >
            <Square size={13} aria-hidden="true" />
            <span>End Session</span>
          </button>
        )}

        {onToggleLiveMode && (
          <button
            type="button"
            className="btn-session btn-session-secondary"
            onClick={onToggleLiveMode}
            disabled={isLoading}
            aria-label={connectionState === 'connected' ? 'Switch to Mock Mode' : 'Connect to Live Backend'}
          >
            <span>{connectionState === 'connected' ? 'Use Mock Mode' : 'Connect Live Backend'}</span>
          </button>
        )}

        {onConnectBackend && connectionState !== 'connected' && connectionState !== 'mock' && (
          <button
            type="button"
            className="btn-session btn-session-secondary"
            onClick={onConnectBackend}
            disabled={isLoading}
            aria-label="Retry live backend connection"
          >
            <span>Retry Live</span>
          </button>
        )}

        <button
          type="button"
          className="btn-session btn-session-secondary"
          onClick={onReset}
          disabled={isLoading}
          aria-label="Reset session state"
        >
          <RotateCcw size={13} aria-hidden="true" />
          <span>Reset</span>
        </button>
      </div>
    </section>
  );
};
