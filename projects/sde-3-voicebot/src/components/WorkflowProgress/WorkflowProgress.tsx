import React from 'react';
import {
  Mic,
  FileAudio,
  Brain,
  ShieldCheck,
  Server,
  Layout,
  CheckCircle2,
  AlertCircle,
  Clock,
  Loader2,
  LucideIcon,
} from 'lucide-react';
import { WorkflowStage, WorkflowStageId, WorkflowStageStatus } from '../../api/types';
import './WorkflowProgress.css';

export interface WorkflowProgressProps {
  stages: WorkflowStage[];
  sessionId?: string;
  isLiveMode?: boolean;
}

const STAGE_ICONS: Record<WorkflowStageId, LucideIcon> = {
  audio: Mic,
  transcription: FileAudio,
  reasoning: Brain,
  workflow_policy: ShieldCheck,
  backend_processing: Server,
  frontend_ui_update: Layout,
};

export const WorkflowProgress: React.FC<WorkflowProgressProps> = ({
  stages,
  sessionId,
  isLiveMode = false,
}) => {
  const getStatusBadge = (status: WorkflowStageStatus) => {
    switch (status) {
      case 'completed':
        return (
          <span className="wf-status-badge wf-status-completed">
            <CheckCircle2 size={12} aria-hidden="true" />
            <span>Completed</span>
          </span>
        );
      case 'in_progress':
        return (
          <span className="wf-status-badge wf-status-in-progress">
            <Loader2 size={12} className="spin" aria-hidden="true" />
            <span>In Progress</span>
          </span>
        );
      case 'failed':
        return (
          <span className="wf-status-badge wf-status-failed">
            <AlertCircle size={12} aria-hidden="true" />
            <span>Failed</span>
          </span>
        );
      case 'pending':
      default:
        return (
          <span className="wf-status-badge wf-status-pending">
            <Clock size={12} aria-hidden="true" />
            <span>Pending</span>
          </span>
        );
    }
  };

  const completedCount = stages.filter((s) => s.status === 'completed').length;
  const progressPercent = Math.round((completedCount / stages.length) * 100);

  return (
    <section
      className="workflow-progress-card"
      role="region"
      aria-labelledby="workflow-progress-title"
      aria-live="polite"
    >
      <div className="wf-header">
        <div className="wf-title-group">
          <h3 id="workflow-progress-title" className="wf-title">
            Session Workflow Pipeline
          </h3>
          {sessionId && <span className="wf-session-id">[{sessionId}]</span>}
          <span className="wf-mode-pill">
            {isLiveMode ? 'Live Backend Orchestrator' : 'Mock Orchestrator'}
          </span>
        </div>
        <div className="wf-progress-stat">
          <span className="wf-stat-text">
            {completedCount} of {stages.length} stages completed ({progressPercent}%)
          </span>
          <div
            className="wf-progress-bar-bg"
            role="progressbar"
            aria-valuenow={progressPercent}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-label="Workflow progress completion"
          >
            <div
              className="wf-progress-bar-fill"
              style={{ width: `${progressPercent}%` }}
            />
          </div>
        </div>
      </div>

      <ol className="wf-stages-list" aria-label="Workflow pipeline stages">
        {stages.map((stage, idx) => {
          const Icon = STAGE_ICONS[stage.id] || Clock;
          const isCurrent = stage.status === 'in_progress';
          return (
            <li
              key={stage.id}
              className={`wf-stage-item wf-stage-${stage.status} ${isCurrent ? 'wf-stage-current' : ''}`}
              aria-current={isCurrent ? 'step' : undefined}
            >
              <div className="wf-stage-icon-wrap" aria-hidden="true">
                <Icon size={16} />
              </div>

              <div className="wf-stage-content">
                <div className="wf-stage-title-row">
                  <span className="wf-stage-number">{idx + 1}.</span>
                  <span className="wf-stage-label">{stage.label}</span>
                  {getStatusBadge(stage.status)}
                </div>

                {stage.details && (
                  <p className="wf-stage-details">{stage.details}</p>
                )}

                {stage.error && (
                  <div className="wf-stage-error" role="alert">
                    <AlertCircle size={14} aria-hidden="true" />
                    <span>{stage.error}</span>
                  </div>
                )}
              </div>
            </li>
          );
        })}
      </ol>
    </section>
  );
};
