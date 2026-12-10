import React, { useState } from 'react';
import { Presentation, Play, FastForward, RotateCcw, ShieldAlert, RefreshCw } from 'lucide-react';
import { TimelineEvent } from '../../api/types';
import { INITIAL_FIXTURE_EVENTS } from '../../fixtures/mockTimelineEvents';
import './DemoRunner.css';

interface DemoRunnerProps {
  onLoadEvents: (events: TimelineEvent[]) => void;
  onAddEvent: (event: TimelineEvent) => void;
  onClearEvents: () => void;
  onSimulateVoiceSpeaking: () => void;
  onExecuteStep?: (stepIndex: number) => Promise<void> | void;
  onResetDemo?: () => void;
  onRunApprovalDemo?: () => Promise<void> | void;
  onRunFailureRecoveryDemo?: () => Promise<void> | void;
  totalSteps?: number;
}

export const DemoRunner: React.FC<DemoRunnerProps> = ({
  onLoadEvents,
  onAddEvent,
  onClearEvents,
  onSimulateVoiceSpeaking,
  onExecuteStep,
  onResetDemo,
  onRunApprovalDemo,
  onRunFailureRecoveryDemo,
  totalSteps,
}) => {
  const stepCount = totalSteps ?? INITIAL_FIXTURE_EVENTS.length;
  const [currentStep, setCurrentStep] = useState<number>(onExecuteStep ? 0 : stepCount);
  const [isPlaying, setIsPlaying] = useState<boolean>(false);

  const resetToStepZero = () => {
    setIsPlaying(false);
    setCurrentStep(0);
    onClearEvents();
    onResetDemo?.();
  };

  const loadFullDemo = () => {
    setIsPlaying(false);
    setCurrentStep(stepCount);
    onLoadEvents(INITIAL_FIXTURE_EVENTS);
  };

  const advanceNextStep = async () => {
    if (currentStep < stepCount) {
      if (onExecuteStep) {
        setIsPlaying(true);
        try {
          await onExecuteStep(currentStep);
          setCurrentStep((prev) => prev + 1);
        } finally {
          setIsPlaying(false);
        }
        return;
      }

      const nextEvent = INITIAL_FIXTURE_EVENTS[currentStep];
      onAddEvent(nextEvent);
      setCurrentStep((prev) => prev + 1);

      if (nextEvent.type === 'voice_output') {
        onSimulateVoiceSpeaking();
      }
    }
  };

  const autoplayDemo = async () => {
    setIsPlaying(true);
    try {
      let step = currentStep >= stepCount ? 0 : currentStep;
      if (step === 0) {
        onClearEvents();
        onResetDemo?.();
      }

      while (step < stepCount) {
        if (onExecuteStep) {
          await onExecuteStep(step);
        } else {
          const nextEvt = INITIAL_FIXTURE_EVENTS[step];
          onAddEvent(nextEvt);
          if (nextEvt.type === 'voice_output') {
            onSimulateVoiceSpeaking();
          }
          await new Promise((r) => setTimeout(r, 900));
        }
        step++;
        setCurrentStep(step);
      }
    } finally {
      setIsPlaying(false);
    }
  };

  return (
    <section className="demo-card" aria-labelledby="demo-runner-heading">
      <div className="demo-header">
        <div className="demo-title-wrap">
          <Presentation size={18} color="#818cf8" aria-hidden="true" />
          <h2 id="demo-runner-heading" className="demo-title">
            Day 7 Interactive Demo
          </h2>
        </div>
        <span style={{ fontSize: '0.75rem', color: 'var(--text-muted)' }}>
          Step {currentStep} of {stepCount}
        </span>
      </div>

      <p style={{ fontSize: '0.8125rem', color: 'var(--text-muted)' }}>
        <strong style={{ color: '#a5b4fc' }}>Simulated Data (No Backend Keys Required):</strong> Run step-by-step mock voice capture, reasoning, approval/rejection gating, and failure recovery without a live backend.
      </p>

      <div className="demo-progress-bar" role="progressbar" aria-label="Demo steps progress" aria-valuenow={currentStep} aria-valuemin={0} aria-valuemax={stepCount}>
        <div
          className="demo-progress-fill"
          style={{ width: `${(currentStep / stepCount) * 100}%` }}
        />
      </div>

      <div className="demo-actions" role="toolbar" aria-label="Demo controls">
        <button
          type="button"
          className="btn-demo btn-demo-primary"
          onClick={() => void advanceNextStep()}
          disabled={isPlaying || currentStep >= stepCount}
          aria-label="Advance next demo step"
        >
          <FastForward size={14} aria-hidden="true" />
          <span>Next Step</span>
        </button>

        <button
          type="button"
          className="btn-demo btn-demo-secondary"
          onClick={() => void autoplayDemo()}
          disabled={isPlaying}
          aria-label="Autoplay full demonstration"
        >
          <Play size={14} aria-hidden="true" />
          <span>{isPlaying ? 'Playing...' : 'Autoplay Demo'}</span>
        </button>

        {onRunApprovalDemo && (
          <button
            type="button"
            className="btn-demo btn-demo-secondary"
            onClick={() => void onRunApprovalDemo()}
            disabled={isPlaying}
            aria-label="Run simulated approval and rejection demo scenario"
          >
            <ShieldAlert size={14} aria-hidden="true" />
            <span>Demo: Approval Path</span>
          </button>
        )}

        {onRunFailureRecoveryDemo && (
          <button
            type="button"
            className="btn-demo btn-demo-secondary"
            onClick={() => void onRunFailureRecoveryDemo()}
            disabled={isPlaying}
            aria-label="Run simulated timeout failure and recovery demo scenario"
          >
            <RefreshCw size={14} aria-hidden="true" />
            <span>Demo: Timeout & Recovery</span>
          </button>
        )}

        <button
          type="button"
          className="btn-demo btn-demo-secondary"
          onClick={loadFullDemo}
          disabled={isPlaying}
          aria-label="Load complete fixture scenario"
        >
          <span>Load All</span>
        </button>

        <button
          type="button"
          className="btn-demo btn-demo-secondary"
          onClick={resetToStepZero}
          disabled={isPlaying}
          aria-label="Reset demo steps"
        >
          <RotateCcw size={13} aria-hidden="true" />
          <span>Reset</span>
        </button>
      </div>
    </section>
  );
};
