import React, { useEffect, useRef } from 'react';
import { ShieldAlert, AlertTriangle, Check, X, Shield, Terminal } from 'lucide-react';
import { ApprovalActionDetails, RiskLevel } from '../../api/types';
import './ApprovalDialog.css';

export interface ApprovalDialogProps {
  isOpen: boolean;
  actionDetails: ApprovalActionDetails | null;
  isLoading?: boolean;
  errorMessage?: string | null;
  onApprove: (approvalId: string) => void | Promise<void>;
  onReject: (approvalId: string, reason?: string) => void | Promise<void>;
  onClose: () => void;
}

export const ApprovalDialog: React.FC<ApprovalDialogProps> = ({
  isOpen,
  actionDetails,
  isLoading = false,
  errorMessage = null,
  onApprove,
  onReject,
  onClose,
}) => {
  const dialogRef = useRef<HTMLDivElement>(null);
  const rejectButtonRef = useRef<HTMLButtonElement>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);
  const wasOpenRef = useRef(false);

  // Focus trap, focus restoration, and Escape key listener
  useEffect(() => {
    if (!isOpen) {
      if (wasOpenRef.current) {
        wasOpenRef.current = false;
        const prev = previousFocusRef.current;
        previousFocusRef.current = null;
        if (prev && typeof prev.focus === 'function') {
          prev.focus();
        }
      }
      return;
    }

    if (!wasOpenRef.current) {
      wasOpenRef.current = true;
      previousFocusRef.current =
        typeof document !== 'undefined' && document.activeElement instanceof HTMLElement
          ? document.activeElement
          : null;
    }

    // Safety: focus the reject/cancel button by default so accidental 'Enter' does not approve
    const timer = setTimeout(() => {
      rejectButtonRef.current?.focus();
    }, 50);

    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        onClose();
        return;
      }

      if (e.key === 'Tab' && dialogRef.current) {
        const focusableElements = dialogRef.current.querySelectorAll<HTMLElement>(
          'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])'
        );
        const firstEl = focusableElements[0];
        const lastEl = focusableElements[focusableElements.length - 1];

        if (e.shiftKey) {
          if (document.activeElement === firstEl) {
            e.preventDefault();
            lastEl?.focus();
          }
        } else {
          if (document.activeElement === lastEl) {
            e.preventDefault();
            firstEl?.focus();
          }
        }
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => {
      clearTimeout(timer);
      window.removeEventListener('keydown', handleKeyDown);
    };
  }, [isOpen, onClose]);

  if (!isOpen || !actionDetails) {
    return null;
  }

  const getRiskMetadata = (level: RiskLevel) => {
    switch (level) {
      case 'D':
        return {
          label: 'Category D: High Risk / Destructive Action',
          description: 'This action deletes, moves, or overwrites critical workspace resources and cannot be undone automatically.',
          badgeClass: 'risk-d',
        };
      case 'C':
        return {
          label: 'Category C: Sensitive File / Process Modification',
          description: 'This action alters configuration, dependencies, or source code files in your workspace.',
          badgeClass: 'risk-c',
        };
      case 'B':
        return {
          label: 'Category B: External Service Interaction',
          description: 'This action communicates with external tools or local runtime services.',
          badgeClass: 'risk-b',
        };
      case 'A':
      default:
        return {
          label: 'Category A: Informational Read-Only',
          description: 'Low-risk inspection operation.',
          badgeClass: 'risk-a',
        };
    }
  };

  const risk = getRiskMetadata(actionDetails.risk_level);

  return (
    <div
      className="approval-modal-backdrop"
      onClick={(e) => {
        if (e.target === e.currentTarget && !isLoading) {
          onClose();
        }
      }}
    >
      <div
        ref={dialogRef}
        className="approval-modal-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="approval-dialog-title"
        aria-describedby="approval-dialog-desc"
      >
        <div className="approval-modal-header">
          <div className="approval-header-icon" aria-hidden="true">
            <ShieldAlert size={22} color="var(--color-warning)" />
          </div>
          <div>
            <h2 id="approval-dialog-title" className="approval-modal-title">
              Authorization Required: {actionDetails.tool_name}
            </h2>
            <p className="approval-modal-subtitle">
              The AI Co-Pilot is requesting authorization to perform a controlled action.
            </p>
          </div>
          <button
            type="button"
            className="btn-modal-close"
            onClick={onClose}
            disabled={isLoading}
            aria-label="Close approval dialog without executing"
          >
            <X size={18} aria-hidden="true" />
          </button>
        </div>

        <div className="approval-modal-body">
          {/* Risk Level Badge & Explanation */}
          <div className={`risk-banner ${risk.badgeClass}`} role="note">
            <div className="risk-banner-header">
              <AlertTriangle size={16} aria-hidden="true" />
              <strong>{risk.label}</strong>
            </div>
            <p className="risk-banner-text">{risk.description}</p>
          </div>

          {/* Action Details */}
          <div className="approval-details-section">
            <h3 className="section-heading">Action Summary</h3>
            <p id="approval-dialog-desc" className="action-summary-text">
              {actionDetails.change_summary}
            </p>

            <div className="detail-meta-grid">
              <div className="detail-meta-item">
                <span className="meta-label">Tool / Operation:</span>
                <code className="meta-code">{actionDetails.tool_name}</code>
              </div>
              {actionDetails.target && (
                <div className="detail-meta-item">
                  <span className="meta-label">Target Resource:</span>
                  <code className="meta-code">{actionDetails.target}</code>
                </div>
              )}
              <div className="detail-meta-item">
                <span className="meta-label">Approval Request ID:</span>
                <span className="meta-value">{actionDetails.approval_id}</span>
              </div>
            </div>

            {actionDetails.parameters && Object.keys(actionDetails.parameters).length > 0 && (
              <div className="parameters-preview">
                <div className="params-header">
                  <Terminal size={14} aria-hidden="true" />
                  <span>Execution Parameters</span>
                </div>
                <pre className="params-json">
                  {JSON.stringify(actionDetails.parameters, null, 2)}
                </pre>
              </div>
            )}
          </div>

          {errorMessage && (
            <div className="dialog-error-alert" role="alert">
              <AlertTriangle size={16} aria-hidden="true" />
              <span>{errorMessage}</span>
            </div>
          )}

          <div className="safety-notice" role="note">
            <Shield size={14} aria-hidden="true" />
            <span>
              <strong>Safety Policy:</strong> Rejecting this action strictly aborts execution. Rejected operations will never be dispatched or executed.
            </span>
          </div>
        </div>

        <div className="approval-modal-footer">
          <button
            ref={rejectButtonRef}
            type="button"
            className="btn-dialog-reject"
            onClick={() => onReject(actionDetails.approval_id, 'User rejected action via safety dialog')}
            disabled={isLoading}
            aria-label="Reject action and cancel execution"
          >
            <X size={16} aria-hidden="true" />
            <span>Reject Action</span>
          </button>

          <button
            type="button"
            className="btn-dialog-approve"
            onClick={() => onApprove(actionDetails.approval_id)}
            disabled={isLoading}
            aria-label="Authorize and execute action"
          >
            <Check size={16} aria-hidden="true" />
            <span>{isLoading ? 'Authorizing...' : 'Authorize & Execute'}</span>
          </button>
        </div>
      </div>
    </div>
  );
};
