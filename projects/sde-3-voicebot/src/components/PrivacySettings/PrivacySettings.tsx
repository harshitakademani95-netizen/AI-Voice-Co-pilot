import React from 'react';
import {
  Shield,
  Monitor,
  MonitorOff,
  Lock,
  CheckCircle2,
  AlertCircle,
  EyeOff,
  Database,
  FileCheck,
} from 'lucide-react';
import { ScreenContextStatus } from '../../api/types';
import './PrivacySettings.css';

export interface PrivacySettingsProps {
  screenContextEnabled: boolean;
  screenContextStatus: ScreenContextStatus;
  onToggleScreenContext: (enabled: boolean) => void | Promise<void | boolean>;
  errorMessage?: string;
  onClearError?: () => void;
}

export const PrivacySettings: React.FC<PrivacySettingsProps> = ({
  screenContextEnabled,
  screenContextStatus,
  onToggleScreenContext,
  errorMessage,
  onClearError,
}) => {
  const getStatusBadge = () => {
    switch (screenContextStatus) {
      case 'active':
        return (
          <span className="privacy-badge privacy-badge-active">
            <CheckCircle2 size={12} aria-hidden="true" />
            <span>Sharing Enabled (Explicit Consent)</span>
          </span>
        );
      case 'denied':
        return (
          <span className="privacy-badge privacy-badge-denied">
            <AlertCircle size={12} aria-hidden="true" />
            <span>Permission Denied by User</span>
          </span>
        );
      case 'loading':
        return (
          <span className="privacy-badge privacy-badge-loading">
            <Lock size={12} aria-hidden="true" />
            <span>Requesting Consent...</span>
          </span>
        );
      case 'unavailable':
        return (
          <span className="privacy-badge privacy-badge-unavailable">
            <AlertCircle size={12} aria-hidden="true" />
            <span>Browser API Unavailable</span>
          </span>
        );
      case 'disabled':
      default:
        return (
          <span className="privacy-badge privacy-badge-disabled">
            <Lock size={12} aria-hidden="true" />
            <span>OFF by Default (Protected)</span>
          </span>
        );
    }
  };

  return (
    <section
      className="privacy-settings-panel"
      role="region"
      aria-labelledby="privacy-settings-title"
    >
      <div className="privacy-header">
        <div className="privacy-title-group">
          <Shield size={18} className="privacy-shield-icon" aria-hidden="true" />
          <h3 id="privacy-settings-title" className="privacy-title">
            Privacy & Screen Context Settings
          </h3>
        </div>
        {getStatusBadge()}
      </div>

      <div className="privacy-controls-body">
        {/* Screen Context Permission Toggle */}
        <div className="privacy-toggle-card">
          <div className="privacy-toggle-info">
            <div className="privacy-toggle-icon" aria-hidden="true">
              {screenContextEnabled ? <Monitor size={20} color="var(--color-primary)" /> : <MonitorOff size={20} color="var(--text-dim)" />}
            </div>
            <div>
              <label htmlFor="screen-context-privacy-switch" className="privacy-toggle-label">
                Screen Context Sharing
              </label>
              <p className="privacy-toggle-description">
                Transmits real-time workspace code snippets and window context to assist AI reasoning.
                <strong> Strictly OFF by default. Requires explicit browser authorization each session.</strong>
              </p>
            </div>
          </div>

          <div className="privacy-toggle-action">
            <button
              id="screen-context-privacy-switch"
              type="button"
              aria-pressed={screenContextEnabled}
              aria-label="Toggle Screen Context Sharing"
              className={`privacy-switch-btn ${screenContextEnabled ? 'privacy-switch-on' : 'privacy-switch-off'}`}
              onClick={() => onToggleScreenContext(!screenContextEnabled)}
            >
              <span className="switch-thumb" />
            </button>
            <span className="switch-state-text" aria-live="polite">
              {screenContextEnabled ? 'ENABLED' : 'OFF'}
            </span>
          </div>
        </div>

        {errorMessage && (
          <div className="privacy-error-banner" role="note">
            <AlertCircle size={16} aria-hidden="true" />
            <div className="privacy-error-content">
              <span>{errorMessage}</span>
              {onClearError && (
                <button
                  type="button"
                  className="privacy-error-dismiss"
                  onClick={onClearError}
                  aria-label="Dismiss privacy error"
                >
                  Dismiss
                </button>
              )}
            </div>
          </div>
        )}

        {/* Zero Data Leakage Guarantees */}
        <div className="privacy-guarantees">
          <h4 className="guarantees-title">Privacy Protection Guarantees</h4>
          <ul className="guarantees-list">
            <li>
              <EyeOff size={14} aria-hidden="true" />
              <span>
                <strong>No Passive Capture:</strong> When Screen Context is OFF, zero screen frames or workspace window pixels are gathered or transmitted.
              </span>
            </li>
            <li>
              <Database size={14} aria-hidden="true" />
              <span>
                <strong>Zero Persistent Storage:</strong> Audio and screen snapshots are processed ephemerally in-memory and discarded upon session completion.
              </span>
            </li>
            <li>
              <FileCheck size={14} aria-hidden="true" />
              <span>
                <strong>No Auto-Reconnection Resumption:</strong> Screen sharing is never automatically re-enabled upon stream reconnects without user action.
              </span>
            </li>
          </ul>
        </div>
      </div>
    </section>
  );
};
