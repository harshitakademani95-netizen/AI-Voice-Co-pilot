import React, { useState, useCallback, useRef, useEffect } from 'react';
import { AppShell } from './components/AppShell/AppShell';
import { SessionControls } from './components/SessionControls/SessionControls';
import { MicrophoneControl } from './components/MicrophoneControl/MicrophoneControl';
import { TranscriptTimeline } from './components/TranscriptTimeline/TranscriptTimeline';
import { ContextPanel } from './components/ContextPanel/ContextPanel';
import { CaptureStatus } from './components/CaptureStatus/CaptureStatus';
import { DemoRunner } from './components/DemoRunner/DemoRunner';
import { WorkflowProgress } from './components/WorkflowProgress/WorkflowProgress';
import { ApprovalDialog } from './components/ApprovalDialog/ApprovalDialog';
import { PrivacySettings } from './components/PrivacySettings/PrivacySettings';
import { useSession } from './hooks/useSession';
import { useMicrophone, CapturedAudioResult } from './hooks/useMicrophone';
import {
  TimelineEvent,
  ApiStandardError,
  MicrophonePermissionState,
  ApplicationStatusState,
  AppContextData,
  StreamSubscription,
  STTStreamEvent,
  WorkflowStage,
  WorkflowStageId,
  WorkflowStageStatus,
  ApprovalActionDetails,
  BackendSessionEvent,
} from './api/types';
import { INITIAL_FIXTURE_EVENTS } from './fixtures/mockTimelineEvents';
import { apiClient } from './api/apiClient';
import { AlertCircle, Radio, Sparkles, Workflow, ShieldCheck } from 'lucide-react';
import './App.css';

const INITIAL_WORKFLOW_STAGES: WorkflowStage[] = [
  { id: 'audio', label: 'Audio', status: 'pending', details: 'Microphone stream capture' },
  { id: 'transcription', label: 'Transcription', status: 'pending', details: 'Speech-to-Text conversion' },
  { id: 'reasoning', label: 'Reasoning', status: 'pending', details: 'Context & intent analysis' },
  { id: 'workflow_policy', label: 'Workflow Policy', status: 'pending', details: 'Safety verification & tool permissions' },
  { id: 'backend_processing', label: 'Backend Processing', status: 'pending', details: 'Session event logging & tool execution' },
  { id: 'frontend_ui_update', label: 'Frontend/UI Update', status: 'pending', details: 'Real-time timeline & state update' },
];

export const App: React.FC = () => {
  const session = useSession('session-001');
  const mic = useMicrophone('granted');
  const [events, setEvents] = useState<TimelineEvent[]>(INITIAL_FIXTURE_EVENTS);
  const [apiError, setApiError] = useState<string | null>(null);
  const [appStatus, setAppStatus] = useState<ApplicationStatusState>(
    typeof navigator !== 'undefined' && !navigator.onLine ? 'offline' : 'online'
  );
  const [ariaAnnouncement, setAriaAnnouncement] = useState<string>('System ready in Mock Mode');

  // Listen for real browser connectivity transitions
  useEffect(() => {
    const handleOnline = () => {
      setAppStatus('online');
      setAriaAnnouncement('Application online.');
    };
    const handleOffline = () => {
      setAppStatus('offline');
      setAriaAnnouncement('Application offline.');
    };

    if (typeof window !== 'undefined') {
      window.addEventListener('online', handleOnline);
      window.addEventListener('offline', handleOffline);
    }
    return () => {
      if (typeof window !== 'undefined') {
        window.removeEventListener('online', handleOnline);
        window.removeEventListener('offline', handleOffline);
      }
    };
  }, []);

  // Days 12-13: Screen Context OFF by default as required
  const [contextData, setContextData] = useState<AppContextData>({
    activeApp: 'VS Code',
    windowTitle: 'main.py - AI Voice Co-Pilot - Visual Studio Code',
    sessionId: session.sessionId,
    screenContextEnabled: false, // OFF by default (Strict Privacy Requirement)
    screenContextStatus: 'disabled',
    lastUpdated: '10:04:23 AM',
    freshnessState: 'fresh',
    details: 'Python environment loaded. Active workspace monitored.',
    terminalOutput: undefined, // empty while disabled
    sources: [
      {
        id: 'user_voice',
        label: 'User Voice Request',
        description: 'Microphone speech recognition input',
        active: true,
      },
      {
        id: 'active_app',
        label: 'Active Application',
        description: 'Foreground workspace window tracking',
        active: true,
      },
      {
        id: 'screen_context',
        label: 'Screen Context',
        description: 'Visual window snapshot & code recognition',
        active: false, // OFF by default
      },
      {
        id: 'document_context',
        label: 'Document Context',
        description: 'Workspace files, requirements.txt, project tree',
        active: true,
      },
      {
        id: 'conversation_history',
        label: 'Conversation History',
        description: 'Prior session turns and execution memory',
        active: true,
      },
    ],
  });

  // Week 3: Workflow Progress State
  const [workflowStages, setWorkflowStages] = useState<WorkflowStage[]>(INITIAL_WORKFLOW_STAGES);

  const updateStage = useCallback(
    (id: WorkflowStageId, status: WorkflowStageStatus, details?: string, error?: string) => {
      setWorkflowStages((prev) =>
        prev.map((s) => (s.id === id ? { ...s, status, details: details ?? s.details, error } : s))
      );
    },
    []
  );

  const resetWorkflow = useCallback(() => {
    setWorkflowStages(INITIAL_WORKFLOW_STAGES);
  }, []);

  // Week 3: Approval Dialog State
  const [approvalDialogOpen, setApprovalDialogOpen] = useState(false);
  const [activeApproval, setActiveApproval] = useState<ApprovalActionDetails | null>(null);
  const [approvalLoading, setApprovalLoading] = useState(false);
  const [approvalError, setApprovalError] = useState<string | null>(null);

  const handleOpenApprovalDialog = useCallback(
    (details: ApprovalActionDetails) => {
      setActiveApproval(details);
      setApprovalError(null);
      setApprovalDialogOpen(true);
      updateStage('workflow_policy', 'in_progress', `Awaiting user authorization for ${details.tool_name}`);
    },
    [updateStage]
  );

  // Reference to active voice stream subscription & interactive live mic segment
  const activeVoiceStreamRef = useRef<StreamSubscription | null>(null);
  const micIdleTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const liveMicSegmentIdRef = useRef<string | null>(null);
  const liveMicProcessingRef = useRef<boolean>(false);

  const stopVoiceStream = useCallback(() => {
    if (micIdleTimerRef.current) {
      clearTimeout(micIdleTimerRef.current);
      micIdleTimerRef.current = null;
    }
    if (activeVoiceStreamRef.current) {
      activeVoiceStreamRef.current.close();
      activeVoiceStreamRef.current = null;
    }
  }, []);

  // Reference to active session events stream subscription
  const activeSessionStreamRef = useRef<StreamSubscription | null>(null);
  const lastReceivedEventIdRef = useRef<string | undefined>(undefined);
  const processingApprovalIdsRef = useRef<Set<string>>(new Set());
  const hasAutoConnectedRef = useRef<boolean>(false);
  const userChoseMockRef = useRef<boolean>(false);

  // Synchronize contextData.sessionId whenever active sessionId changes
  useEffect(() => {
    setContextData((prev) =>
      prev.sessionId === session.sessionId ? prev : { ...prev, sessionId: session.sessionId }
    );
  }, [session.sessionId]);

  const stopSessionStream = useCallback(() => {
    if (activeSessionStreamRef.current) {
      activeSessionStreamRef.current.close();
      activeSessionStreamRef.current = null;
    }
  }, []);

  const mapBackendEventToTimeline = useCallback(
    (evt: BackendSessionEvent, sid: string): TimelineEvent | null => {
      const time = new Date(evt.timestamp || Date.now()).toLocaleTimeString([], {
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
      });

      if (evt.event_type === 'session_created') {
        return {
          id: evt.event_id,
          timestamp: time,
          type: 'system_notification',
          actor: 'assistant',
          title: 'Live Backend Session Created',
          content: `Backend session ${sid} initialized (state: ${evt.payload?.initial_state || 'created'}).`,
          metadata: { session_id: sid, backend_event_type: evt.event_type },
        };
      }
      if (evt.event_type === 'session_activated' || evt.event_type === 'state_transition' || evt.event_type === 'session_paused' || evt.event_type === 'session_resumed' || evt.event_type === 'session_stopped') {
        const toState = String(evt.payload?.to_state || 'updated');
        return {
          id: evt.event_id,
          timestamp: time,
          type: 'system_notification',
          actor: 'assistant',
          title: `Session Lifecycle: ${toState}`,
          content: `Backend session transitioned to '${toState}'.${evt.payload?.reason ? ` Reason: ${evt.payload.reason}` : ''}`,
          metadata: { session_id: sid, to_state: toState, backend_event_type: evt.event_type },
        };
      }
      if (evt.event_type === 'voice_transcription') {
        return {
          id: evt.event_id,
          segment_id: typeof evt.payload?.segment_id === 'string' ? evt.payload.segment_id : undefined,
          timestamp: time,
          type: 'user_voice',
          actor: 'user',
          title: 'User Voice Input (Live Backend)',
          content: String(evt.payload?.transcript || ''),
          is_final: true,
          metadata: {
            confidence: typeof evt.payload?.confidence === 'number' ? evt.payload.confidence : 0.98,
            source_event_id: evt.payload?.source_event_id,
          },
        };
      }
      if (evt.event_type === 'reasoning_step') {
        return {
          id: evt.event_id,
          timestamp: time,
          type: 'ai_thought',
          actor: 'assistant',
          title: 'Backend AI Reasoning',
          content: String(evt.payload?.summary || 'Reasoning completed on backend.'),
          metadata: {
            risk_level: evt.payload?.risk_level as 'A' | 'B' | 'C' | 'D' | undefined,
            approval_id: evt.payload?.approval_id as string | undefined,
          },
        };
      }
      if (evt.event_type === 'privacy_settings_updated') {
        return {
          id: evt.event_id,
          timestamp: time,
          type: 'system_notification',
          actor: 'context_engine',
          title: 'Privacy Policy Synchronized',
          content: `Screen context sharing is ${evt.payload?.screen_context_enabled ? 'ENABLED (Explicit Consent)' : 'OFF (Protected)'} for session ${sid}.`,
        };
      }
      if (evt.event_type === 'context_captured') {
        return {
          id: evt.event_id,
          timestamp: time,
          type: 'system_context',
          actor: 'context_engine',
          title: `Context Captured: ${String(evt.payload?.application || 'Workspace')}`,
          content: evt.payload?.screen_included
            ? 'Workspace & explicit screen context submitted.'
            : `Application: ${String(evt.payload?.application || 'VS Code')}. Screen capture disabled by user setting.`,
          metadata: {
            context_id: evt.payload?.context_id,
            application: String(evt.payload?.application || 'VS Code'),
          },
        };
      }
      if (evt.event_type === 'approval_requested') {
        return {
          id: evt.event_id,
          timestamp: time,
          type: 'approval_request',
          actor: 'safety_gate',
          title: `Authorization Required: ${String(evt.payload?.action_type || 'controlled_action')}`,
          content: `Requested execution of ${String(evt.payload?.action_type || 'controlled_action')}`,
          metadata: {
            approval_id: evt.payload?.approval_id as string | undefined,
            approval_status: 'pending',
            risk_level: (evt.payload?.risk_level as 'A' | 'B' | 'C' | 'D') || 'C',
            tool_name: String(evt.payload?.action_type || 'controlled_action'),
          },
        };
      }
      if (evt.event_type === 'action_rejected') {
        return {
          id: evt.event_id,
          timestamp: time,
          type: 'system_notification',
          actor: 'safety_gate',
          title: 'Action Aborted by User',
          content: `Modification of ${String(evt.payload?.action_type || 'action')} was rejected by user. Safety policy enforced; tool execution cancelled.`,
          metadata: {
            approval_id: evt.payload?.approval_id as string | undefined,
            approval_status: 'rejected',
            tool_name: String(evt.payload?.action_type || 'action'),
          },
        };
      }
      if (evt.event_type === 'tool_executed') {
        return {
          id: evt.event_id,
          timestamp: time,
          type: 'tool_execution',
          actor: 'tool',
          title: `Tool Executed: ${String(evt.payload?.tool_name || 'action')}`,
          content: `Tool ${String(evt.payload?.tool_name || 'action')} executed cleanly (${String(evt.payload?.execution_id || '')}).`,
          metadata: {
            approval_id: evt.payload?.approval_id as string | undefined,
            approval_status: 'approved',
            tool_name: String(evt.payload?.tool_name || 'action'),
            execution_id: evt.payload?.execution_id,
            tool_result: evt.payload?.result as Record<string, unknown> | undefined,
          },
        };
      }
      if (evt.event_type === 'policy_checked') {
        return {
          id: evt.event_id,
          timestamp: time,
          type: 'system_notification',
          actor: 'safety_gate',
          title: `Policy Check Passed (Category ${String(evt.payload?.risk_level || 'A')})`,
          content: 'Workflow policy verified action is safe for automatic execution.',
          metadata: { session_id: sid, risk_level: (evt.payload?.risk_level as 'A' | 'B' | 'C' | 'D') || 'A' },
        };
      }
      if (evt.event_type === 'backend_processing_completed') {
        return {
          id: evt.event_id,
          timestamp: time,
          type: 'ai_response',
          actor: 'assistant',
          title: 'Co-Pilot Answer',
          content: String(evt.payload?.response || 'Backend processing completed.'),
          metadata: { session_id: sid },
        };
      }
      return null;
    },
    []
  );

  // Start live session event stream with replay & auto-reconnection
  const startSessionEventStream = useCallback(
    (targetSessionId: string) => {
      stopSessionStream();

      const sub = apiClient.subscribeSessionEvents(targetSessionId, {
        lastEventId: lastReceivedEventIdRef.current,
        maxRetries: 5,
        retryDelayMs: 1000,
        onEvent: (evt: BackendSessionEvent) => {
          lastReceivedEventIdRef.current = evt.event_id;
          session.setConnectionState(apiClient.getMockMode() ? 'mock' : 'connected');

          if (evt.event_type === 'voice_transcription') {
            updateStage('audio', 'completed', 'Audio captured and delivered');
            updateStage('transcription', 'completed', `Transcribed: "${evt.payload?.transcript || ''}"`);
          } else if (evt.event_type === 'reasoning_step') {
            updateStage('reasoning', 'completed', String(evt.payload?.summary || 'Backend reasoning complete'));
          } else if (evt.event_type === 'approval_requested') {
            updateStage('workflow_policy', 'in_progress', `Awaiting approval (${evt.payload?.approval_id || ''})`);
          } else if (evt.event_type === 'policy_checked') {
            updateStage('workflow_policy', 'completed', `Policy verified (Category ${evt.payload?.risk_level || 'A'})`);
          } else if (evt.event_type === 'action_approved') {
            updateStage('workflow_policy', 'completed', 'Action authorized by user');
          } else if (evt.event_type === 'action_rejected') {
            updateStage('workflow_policy', 'failed', 'Stopped by policy: Action rejected by user', 'Execution blocked by safety gate');
          } else if (evt.event_type === 'backend_processing_completed') {
            updateStage('backend_processing', 'completed', 'Backend processing recorded');
            updateStage('frontend_ui_update', 'completed', 'Timeline updated with backend response');
          } else if (evt.event_type === 'tool_executed') {
            updateStage('backend_processing', 'completed', `Tool ${evt.payload?.tool_name || 'action'} executed successfully`);
            updateStage('frontend_ui_update', 'completed', 'Timeline updated with backend execution event');
          } else if (evt.event_type === 'session_stopped') {
            setWorkflowStages((prev) =>
              prev.map((s) =>
                s.status === 'in_progress'
                  ? { ...s, status: 'failed', error: 'Workflow interrupted: session stopped' }
                  : s
              )
            );
          }

          const mapped = mapBackendEventToTimeline(evt, targetSessionId);
          if (mapped) {
            const sourceEvtId = typeof evt.payload?.source_event_id === 'string' ? evt.payload.source_event_id : undefined;
            const segId = typeof evt.payload?.segment_id === 'string' ? evt.payload.segment_id : undefined;
            const payloadApprId = typeof evt.payload?.approval_id === 'string' ? evt.payload.approval_id : undefined;
            const payloadCtxId = typeof evt.payload?.context_id === 'string' ? evt.payload.context_id : undefined;
            setEvents((prev) => {
              const duplicate = prev.some(
                (e) =>
                  e.id === evt.event_id ||
                  (sourceEvtId && e.id === sourceEvtId) ||
                  (segId && e.segment_id === segId && e.is_final) ||
                  (payloadCtxId && e.metadata?.context_id === payloadCtxId) ||
                  (payloadApprId && e.type === mapped.type && e.metadata?.approval_id === payloadApprId)
              );
              return duplicate ? prev : [...prev, mapped];
            });
          }
        },
        onReconnecting: (attempt, maxRetries) => {
          session.setConnectionState('reconnecting');
          setAriaAnnouncement(`Live backend stream disconnected. Reconnecting attempt ${attempt} of ${maxRetries}...`);
        },
        onReconnected: () => {
          session.setConnectionState(apiClient.getMockMode() ? 'mock' : 'connected');
          // Privacy invariant: reconnection never auto-enables screen sharing
          setContextData((prev) =>
            prev.screenContextEnabled
              ? prev
              : {
                ...prev,
                screenContextEnabled: false,
                screenContextStatus: prev.screenContextStatus === 'denied' ? 'denied' : 'disabled',
                terminalOutput: undefined,
              }
          );
          setAriaAnnouncement('Live backend stream reconnected successfully. Missed events replayed.');
        },
        onError: (err) => {
          session.setConnectionState('error');
          setApiError(err.message);
          setAriaAnnouncement(`Backend stream error: ${err.message}`);
        },
      });

      activeSessionStreamRef.current = sub;
    },
    [mapBackendEventToTimeline, session, stopSessionStream, updateStage]
  );

  // Reference to active screen capture MediaStream to safely release hardware tracks
  const activeScreenStreamRef = useRef<MediaStream | null>(null);

  const stopScreenStream = useCallback(() => {
    if (activeScreenStreamRef.current) {
      try {
        const tracks = activeScreenStreamRef.current.getTracks();
        tracks.forEach((track) => {
          if (track.readyState === 'live') {
            track.stop();
          }
        });
      } catch {
        // Safe fallback
      }
      activeScreenStreamRef.current = null;
    }
  }, []);

  // Handle Start New Session
  const handleStartSession = useCallback(async () => {
    stopVoiceStream();
    stopSessionStream();
    stopScreenStream();
    lastReceivedEventIdRef.current = undefined;
    setApprovalDialogOpen(false);
    setActiveApproval(null);
    setContextData((prev) => ({
      ...prev,
      screenContextEnabled: false,
      screenContextStatus: 'disabled',
      terminalOutput: undefined,
    }));
    resetWorkflow();
    await session.startSession();
    mic.setIdle();
    if (session.isLiveMode) {
      startSessionEventStream(session.getActiveSessionId());
    }
    setAriaAnnouncement('New session started.');
  }, [mic, resetWorkflow, session, startSessionEventStream, stopScreenStream, stopSessionStream, stopVoiceStream]);

  // Handle Pause Session
  const handlePauseSession = useCallback(() => {
    stopVoiceStream();
    stopSessionStream();
    session.pauseSession();
    mic.setPaused();
    setWorkflowStages((prev) =>
      prev.map((s) =>
        s.status === 'in_progress' ? { ...s, details: `${s.details || s.label} (Paused)` } : s
      )
    );
    setAriaAnnouncement('Session paused.');
  }, [session, mic, stopVoiceStream, stopSessionStream]);

  // Handle Resume Session
  const handleResumeSession = useCallback(() => {
    session.resumeSession();
    mic.setIdle();
    setWorkflowStages((prev) =>
      prev.map((s) =>
        s.details?.endsWith(' (Paused)') ? { ...s, details: s.details.slice(0, -' (Paused)'.length) } : s
      )
    );
    if (session.isLiveMode) {
      startSessionEventStream(session.getActiveSessionId());
    }
    setAriaAnnouncement('Session resumed.');
  }, [session, mic, startSessionEventStream]);

  // Handle End Session
  const handleEndSession = useCallback(() => {
    stopVoiceStream();
    stopSessionStream();
    stopScreenStream();
    setApprovalDialogOpen(false);
    setActiveApproval(null);
    setContextData((prev) => ({
      ...prev,
      screenContextEnabled: false,
      screenContextStatus: 'disabled',
      terminalOutput: undefined,
    }));
    setWorkflowStages((prev) =>
      prev.map((s) =>
        s.status === 'in_progress'
          ? { ...s, status: 'failed', error: 'Workflow interrupted: session ended' }
          : s
      )
    );
    session.endSession();
    mic.setIdle();
    setAriaAnnouncement('Session ended.');
  }, [session, mic, stopVoiceStream, stopSessionStream, stopScreenStream]);

  // Handle Reset Session
  const handleResetSession = useCallback(() => {
    stopVoiceStream();
    stopSessionStream();
    stopScreenStream();
    lastReceivedEventIdRef.current = undefined;
    setApprovalDialogOpen(false);
    setActiveApproval(null);
    setContextData((prev) => ({
      ...prev,
      screenContextEnabled: false,
      screenContextStatus: 'disabled',
      terminalOutput: undefined,
    }));
    resetWorkflow();
    session.resetSession();
    mic.setIdle();
    setAriaAnnouncement('Session reset.');
  }, [session, mic, resetWorkflow, stopVoiceStream, stopSessionStream, stopScreenStream]);

  // Cleanup on unmount
  useEffect(() => {
    return () => {
      stopScreenStream();
      stopVoiceStream();
      stopSessionStream();
    };
  }, [stopScreenStream, stopVoiceStream, stopSessionStream]);

  const handleClearScreenError = useCallback(() => {
    setContextData((prev) => ({
      ...prev,
      errorMessage: undefined,
      screenContextStatus: prev.screenContextEnabled ? 'active' : 'disabled',
    }));
  }, []);

  // Handle Screen Context Toggle (Privacy Controlled + Browser Permission Explicitly Requested)
  const handleToggleScreenContext = useCallback(
    async (enabled: boolean) => {
      const activeSid = session.getActiveSessionId();
      if (!enabled) {
        stopScreenStream();
        setContextData((prev) => {
          const now = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
          return {
            ...prev,
            screenContextEnabled: false,
            screenContextStatus: 'disabled',
            errorMessage: undefined,
            lastUpdated: now,
            terminalOutput: undefined,
          };
        });
        if (session.isLiveMode) {
          apiClient
            .recordSessionEvent(activeSid, {
              event_type: 'privacy_settings_updated',
              payload: { screen_context_enabled: false, audio_retention: 'ephemeral' },
            })
            .catch(() => { });
        }
        setAriaAnnouncement('Screen Context disabled.');
        return;
      }

      // Enabling: Keep Screen Context OFF until permission is explicitly granted
      setContextData((prev) => ({
        ...prev,
        screenContextStatus: 'loading',
        errorMessage: undefined,
      }));

      try {
        if (
          typeof navigator === 'undefined' ||
          !navigator.mediaDevices ||
          typeof navigator.mediaDevices.getDisplayMedia !== 'function'
        ) {
          throw new Error('Screen capture is unavailable or not supported in this browser environment.');
        }

        // Explicitly request browser screen capture permission
        const stream = await navigator.mediaDevices.getDisplayMedia({ video: true });

        if (!stream) {
          throw new Error('Screen capture permission was denied.');
        }

        activeScreenStreamRef.current = stream;

        // Auto-disable if user stops sharing via native browser UI
        const tracks = stream.getVideoTracks ? stream.getVideoTracks() : stream.getTracks ? stream.getTracks() : [];
        if (tracks.length > 0 && tracks[0]) {
          tracks[0].onended = () => {
            stopScreenStream();
            setContextData((prev) => ({
              ...prev,
              screenContextEnabled: false,
              screenContextStatus: 'disabled',
              terminalOutput: undefined,
            }));
            setAriaAnnouncement('Screen Context disabled.');
          };
        }

        const now = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
        setContextData((prev) => ({
          ...prev,
          screenContextEnabled: true,
          screenContextStatus: 'active',
          errorMessage: undefined,
          lastUpdated: now,
          terminalOutput: session.isLiveMode
            ? `Terminal output: Uvicorn running on ${apiClient.getBaseUrl() || 'local proxy'}.\nActive session: ${activeSid}\nFastAPI dependencies loaded successfully.`
            : "Terminal output: Python environment active.\nActive window: VS Code.\nVisible lines: 1-28 in main.py.",
        }));
        if (session.isLiveMode) {
          apiClient
            .recordSessionEvent(activeSid, {
              event_type: 'privacy_settings_updated',
              payload: { screen_context_enabled: true, audio_retention: 'ephemeral' },
            })
            .catch(() => { });
        }
        setAriaAnnouncement('Screen Context enabled.');
      } catch (err: unknown) {
        stopScreenStream();
        const errObj = err as { name?: string; message?: string };
        let message =
          'Screen capture permission was denied. Please allow screen sharing in your browser settings to enable screen context.';

        if (
          errObj?.name === 'NotAllowedError' ||
          errObj?.name === 'PermissionDeniedError' ||
          errObj?.name === 'AbortError' ||
          errObj?.message?.toLowerCase().includes('denied') ||
          errObj?.message?.toLowerCase().includes('cancel') ||
          errObj?.message?.toLowerCase().includes('dismiss')
        ) {
          message =
            'Screen capture permission was denied or cancelled. Please allow screen sharing in your browser settings to enable screen context.';
        } else if (
          errObj?.name === 'NotFoundError' ||
          errObj?.name === 'NotSupportedError' ||
          errObj?.message?.toLowerCase().includes('unavailable') ||
          errObj?.message?.toLowerCase().includes('not supported')
        ) {
          message = 'Screen capture is unavailable or not supported in this browser environment.';
        } else if (errObj?.message) {
          message = errObj.message;
        }

        setContextData((prev) => ({
          ...prev,
          screenContextEnabled: false,
          screenContextStatus: 'unavailable',
          errorMessage: message,
          terminalOutput: undefined,
        }));
        setAriaAnnouncement(`Screen capture error: ${message}`);
      }
    },
    [session, stopScreenStream]
  );

  // Handle Refresh Context (Synchronized with active session & privacy settings)
  const handleRefreshContext = useCallback(async () => {
    const activeSid = session.getActiveSessionId();
    const appName = session.activeApp || 'VS Code';
    setContextData((prev) => ({
      ...prev,
      freshnessState: 'stale',
      errorMessage: undefined,
    }));
    try {
      const ctxRes = await apiClient.submitContext({
        session_id: activeSid,
        application: appName,
        user_query: 'Refresh active workspace context',
        screen_summary: contextData.screenContextEnabled ? 'VS Code Window Captured' : undefined,
      });
      const now = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
      setContextData((prev) => ({
        ...prev,
        activeApp: ctxRes.application || appName,
        windowTitle: prev.windowTitle || 'main.py - AI Voice Co-Pilot - Visual Studio Code',
        sessionId: activeSid,
        details: prev.screenContextEnabled
          ? ctxRes.relevant_context
          : `Application: ${ctxRes.application || appName}. Screen capture disabled by user setting.`,
        lastUpdated: now,
        freshnessState: 'fresh',
      }));
      setAriaAnnouncement('Workspace context refreshed successfully.');
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Failed to refresh workspace context.';
      setContextData((prev) => ({
        ...prev,
        freshnessState: 'unavailable',
        errorMessage: msg,
      }));
      setAriaAnnouncement(`Context refresh failed: ${msg}`);
    }
  }, [contextData.screenContextEnabled, session]);

  // Handle Clear Context
  const handleClearContext = useCallback(() => {
    setContextData((prev) => ({
      ...prev,
      activeApp: '',
      windowTitle: '',
      details: undefined,
      terminalOutput: undefined,
      freshnessState: 'unavailable',
    }));
    setAriaAnnouncement('Active context cleared.');
  }, []);

  // Shared helper: Drive Stages 3-6 (Reasoning -> Workflow Policy -> Backend Processing -> UI Update) from a real transcript
  const runReasoningAndPolicyForTranscript = useCallback(
    async (transcriptText: string, activeSid: string) => {
      const now = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
      try {
        updateStage('reasoning', 'in_progress', 'Fusing context and running AI reasoning...');
        const contextRes = await apiClient.submitContext({
          session_id: activeSid,
          application: session.activeApp,
          user_query: transcriptText,
          screen_summary: contextData.screenContextEnabled ? 'VS Code Window Captured' : undefined,
        });
        setContextData((prev) => ({
          ...prev,
          activeApp: contextRes.application || session.activeApp,
          sessionId: activeSid,
          details: prev.screenContextEnabled
            ? contextRes.relevant_context
            : `Application: ${contextRes.application || session.activeApp}. Screen capture disabled by user setting.`,
          lastUpdated: now,
          freshnessState: 'fresh',
        }));

        const contextEvt: TimelineEvent = {
          id: `evt-${Date.now()}-ctx`,
          timestamp: now,
          type: 'system_context',
          actor: 'context_engine',
          title: `Context Captured: ${contextRes.application}`,
          content: contextData.screenContextEnabled
            ? contextRes.relevant_context
            : `Application: ${session.activeApp}. Screen capture disabled by user setting.`,
          metadata: { application: contextRes.application, context_id: contextRes.context_id },
        };

        const chatRes = await apiClient.sendChatMessage({
          session_id: activeSid,
          message: transcriptText,
          context_id: contextRes.context_id,
        });
        updateStage('reasoning', 'completed', chatRes.response);

        if (chatRes.requires_approval && chatRes.approval_id) {
          const toolName = chatRes.action_type || 'controlled_file_ops';
          const riskLevel = chatRes.risk_level || 'C';
          const approvalDetails: ApprovalActionDetails = {
            approval_id: chatRes.approval_id,
            session_id: activeSid,
            tool_name: toolName,
            action_type: toolName,
            risk_level: riskLevel,
            change_summary: chatRes.response,
            parameters: { query: transcriptText, context_id: contextRes.context_id },
            status: 'pending',
          };
          const apprEvt: TimelineEvent = {
            id: `evt-${Date.now()}-appr-req`,
            timestamp: now,
            type: 'approval_request',
            actor: 'safety_gate',
            title: `Authorization Required: ${toolName}`,
            content: chatRes.response,
            metadata: {
              approval_id: chatRes.approval_id,
              approval_status: 'pending',
              risk_level: riskLevel,
              tool_name: toolName,
            },
          };
          setEvents((prev) => [...prev, contextEvt, apprEvt]);
          handleOpenApprovalDialog(approvalDetails);
          return;
        }

        updateStage('workflow_policy', 'completed', 'Category A informational query verified');
        updateStage('backend_processing', 'completed', 'Response generated on backend');

        const aiEvt: TimelineEvent = {
          id: `evt-${Date.now()}-ai`,
          timestamp: now,
          type: 'ai_response',
          actor: 'assistant',
          title: 'Co-Pilot Answer',
          content: chatRes.response,
        };
        const ttsEvt: TimelineEvent = {
          id: `evt-${Date.now()}-tts`,
          timestamp: now,
          type: 'voice_output',
          actor: 'assistant',
          title: 'Text-to-Speech Output',
          content: chatRes.response,
          metadata: { audio_duration_seconds: 3.5 },
        };

        setEvents((prev) => [...prev, contextEvt, aiEvt, ttsEvt]);
        updateStage('frontend_ui_update', 'completed', 'Timeline updated with response');
        mic.setSpeaking();
        setTimeout(() => {
          mic.setIdle();
        }, 2500);
      } catch (err) {
        const message = err instanceof Error ? err.message : 'Reasoning workflow failed';
        updateStage('reasoning', 'failed', undefined, message);
        setApiError(message);
        setAriaAnnouncement(`Error occurred: ${message}`);
        mic.setIdle();
      }
    },
    [contextData.screenContextEnabled, handleOpenApprovalDialog, mic, session.activeApp, updateStage]
  );

  // Shared helper: Transmit captured audio to /api/v1/voice/transcribe and run full 6-stage workflow
  const processCapturedAudioAndExecuteWorkflow = useCallback(
    async (captured: CapturedAudioResult, segmentId?: string) => {
      if (liveMicProcessingRef.current) return;
      liveMicProcessingRef.current = true;
      const activeSid = session.getActiveSessionId();

      try {
        updateStage('audio', 'completed', `Audio captured (${captured.format.toUpperCase()}${captured.capturedLive ? ' live mic' : ''})`);
        updateStage('transcription', 'in_progress', 'Transcribing captured audio on backend...');
        mic.setProcessing();

        const transcribed = await apiClient.transcribeAudio({
          session_id: activeSid,
          audio_data: captured.audioData,
          format: captured.format,
          spoken_text: captured.spokenText,
        });
        updateStage('transcription', 'completed', `Transcribed: "${transcribed.transcript}"`);

        const now = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
        const evtId = transcribed.event_id || `evt-${Date.now()}-user`;
        const userEvt: TimelineEvent = {
          id: evtId,
          segment_id: segmentId,
          timestamp: now,
          type: 'user_voice',
          actor: 'user',
          title: 'User Voice Input',
          content: transcribed.transcript,
          is_final: true,
          metadata: {
            confidence: transcribed.confidence,
            audio_duration_seconds: Math.round((captured.durationMs / 1000) * 10) / 10 || 1.2,
          },
        };

        setEvents((prev) => {
          if (segmentId && prev.some((e) => e.segment_id === segmentId)) {
            return prev.map((e) => (e.segment_id === segmentId ? userEvt : e));
          }
          return prev.some((e) => e.id === evtId) ? prev : [...prev, userEvt];
        });

        session.incrementTurn();
        setAriaAnnouncement(`Final transcript received: ${transcribed.transcript}`);

        await runReasoningAndPolicyForTranscript(transcribed.transcript, activeSid);
      } catch (err) {
        mic.setIdle();
        const message = err instanceof Error ? err.message : 'Transcription pipeline failed';
        updateStage('transcription', 'failed', undefined, message);
        setApiError(message);
        setAriaAnnouncement(`Error occurred: ${message}`);
      } finally {
        liveMicProcessingRef.current = false;
        liveMicSegmentIdRef.current = null;
      }
    },
    [mic, runReasoningAndPolicyForTranscript, session, updateStage]
  );

  // Interactive Microphone Button Handlers (Real Audio Capture + SpeechRecognition + Backend Transcribe)
  const handleStartLiveMic = useCallback(async () => {
    if (session.status === 'paused') {
      const msg = 'Session is currently paused. Please resume the session to capture audio.';
      setApiError(msg);
      setAriaAnnouncement(`Error occurred: ${msg}`);
      return;
    }
    if (session.status === 'ended') {
      const msg = 'Session has ended. Please start a new session to capture audio.';
      setApiError(msg);
      setAriaAnnouncement(`Error occurred: ${msg}`);
      return;
    }
    if (mic.permission !== 'granted' || mic.isMuted) {
      setAriaAnnouncement('Microphone unavailable.');
      return;
    }

    setApiError(null);
    stopVoiceStream();
    resetWorkflow();
    const segmentId = `seg-mic-${Date.now()}`;
    liveMicSegmentIdRef.current = segmentId;
    liveMicProcessingRef.current = false;

    updateStage('audio', 'in_progress', 'Listening to microphone audio...');
    setAriaAnnouncement('Microphone listening.');

    await mic.startLiveCapture({
      onInterim: (interimText: string) => {
        updateStage('audio', 'completed', 'Microphone audio streaming');
        updateStage('transcription', 'in_progress', `Listening: "${interimText}"`);
        const now = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
        const interimEvt: TimelineEvent = {
          id: `${segmentId}-interim`,
          segment_id: segmentId,
          timestamp: now,
          type: 'user_voice',
          actor: 'user',
          title: 'User Voice Input (Listening)',
          content: interimText,
          is_interim: true,
          metadata: { confidence: 0.85 },
        };
        setEvents((prev) => {
          const idx = prev.findIndex((e) => e.segment_id === segmentId && e.is_interim);
          if (idx >= 0) {
            const next = [...prev];
            next[idx] = interimEvt;
            return next;
          }
          return [...prev, interimEvt];
        });
      },
      onAutoFinalize: (captured) => {
        void processCapturedAudioAndExecuteWorkflow(captured, segmentId);
      },
      onError: (err) => {
        updateStage('audio', 'failed', undefined, err.message);
        setApiError(err.message);
        setAriaAnnouncement(`Microphone error: ${err.message}`);
      },
    });
  }, [mic, processCapturedAudioAndExecuteWorkflow, resetWorkflow, session.status, stopVoiceStream, updateStage]);

  const handleStopLiveMic = useCallback(async () => {
    stopVoiceStream();
    const segmentId = liveMicSegmentIdRef.current || undefined;
    if (mic.activity === 'listening' && !liveMicProcessingRef.current) {
      const captured = await mic.stopLiveCapture();
      await processCapturedAudioAndExecuteWorkflow(captured, segmentId);
    } else {
      mic.stopListening();
    }
    setAriaAnnouncement('Microphone stopped listening.');
  }, [mic, processCapturedAudioAndExecuteWorkflow, stopVoiceStream]);

  // Day 15: Stream real-time STT events from live backend event stream
  const handleStartLiveBackendStream = useCallback(
    (fixture = 'A') => {
      if (session.status === 'paused') {
        const msg = 'Session is currently paused. Please resume the session to stream audio.';
        setApiError(msg);
        setAriaAnnouncement(`Error occurred: ${msg}`);
        return;
      }
      if (session.status === 'ended') {
        const msg = 'Session has ended. Please start a new session to stream audio.';
        setApiError(msg);
        setAriaAnnouncement(`Error occurred: ${msg}`);
        return;
      }
      setApiError(null);
      stopVoiceStream();

      const activeSid = session.getActiveSessionId();
      resetWorkflow();
      updateStage('audio', 'in_progress', 'Streaming microphone audio to STT...');
      mic.startListening();
      setAriaAnnouncement(`Backend event stream started with fixture ${fixture}.`);

      const segmentId = `seg-stream-${Date.now()}`;
      const streamFinalSegments: string[] = [];

      const sub = apiClient.subscribeVoiceStream({
        fixture,
        speed: 80,
        sessionId: activeSid,
        onEvent: (evt: STTStreamEvent) => {
          const now = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });

          if (evt.type === 'interim') {
            mic.startListening();
            updateStage('audio', 'completed', 'Audio stream chunks captured');
            updateStage('transcription', 'in_progress', `Interim: "${evt.text}"`);
            const interimItem: TimelineEvent = {
              id: evt.event_id || `evt-${Date.now()}-interim`,
              segment_id: segmentId,
              timestamp: now,
              type: 'user_voice',
              actor: 'user',
              title: 'User Voice Input (Streaming)',
              content: evt.text,
              is_interim: true,
              metadata: {
                confidence: evt.confidence,
                duration_ms: (evt.end_time - evt.start_time) * 1000,
              },
            };
            setEvents((prev) => {
              const idx = prev.findIndex((e) => e.segment_id === segmentId && e.is_interim);
              if (idx >= 0) {
                const next = [...prev];
                next[idx] = interimItem;
                return next;
              }
              return [...prev, interimItem];
            });
            setAriaAnnouncement(`Transcript interim update: ${evt.text}`);
          } else if (evt.type === 'final') {
            mic.setProcessing();
            streamFinalSegments.push(evt.text);
            updateStage('audio', 'completed', 'Audio stream captured');
            updateStage('transcription', 'completed', `Transcribed: "${evt.text}"`);

            const finalId = evt.event_id || `evt-${Date.now()}-final`;
            const finalSegId = evt.segment_id || segmentId;
            const finalItem: TimelineEvent = {
              id: finalId,
              segment_id: finalSegId,
              timestamp: now,
              type: 'user_voice',
              actor: 'user',
              title: 'User Voice Input',
              content: evt.text,
              is_final: true,
              metadata: {
                confidence: evt.confidence,
                duration_ms: (evt.end_time - evt.start_time) * 1000,
              },
            };
            setEvents((prev) => {
              const hasInterim = prev.some((e) => e.segment_id === segmentId);
              if (hasInterim) {
                return prev.map((e) => (e.segment_id === segmentId ? finalItem : e));
              }
              return prev.some((e) => e.id === finalId) ? prev : [...prev, finalItem];
            });
            session.incrementTurn();
            setAriaAnnouncement(`Final transcript received: ${evt.text}`);

            // Record voice_transcription into session log when in Mock/test mode
            // (In Live Mode, /api/v1/voice/stream already persists it when session_id is supplied)
            if (activeSid && apiClient.getMockMode()) {
              apiClient
                .recordSessionEvent(activeSid, {
                  event_type: 'voice_transcription',
                  payload: {
                    source_event_id: finalId,
                    transcript: evt.text,
                    confidence: evt.confidence,
                    segment_id: finalSegId,
                  },
                })
                .catch(() => { });
            }

            if (micIdleTimerRef.current) clearTimeout(micIdleTimerRef.current);
            micIdleTimerRef.current = setTimeout(() => {
              mic.setIdle();
              micIdleTimerRef.current = null;
            }, 300);
          } else if (evt.type === 'error_event') {
            mic.setUnavailable();
            updateStage('transcription', 'failed', undefined, evt.error.message);
            setApiError(evt.error.message);
            setAriaAnnouncement(`Error occurred: ${evt.error.message}`);
          } else if (evt.type === 'done') {
            mic.setIdle();
            setAriaAnnouncement('Backend stream completed.');
            const fullTranscript = streamFinalSegments.join(' ').trim();
            if (fullTranscript) {
              const queryForReasoning = apiClient.getMockMode()
                ? 'Summarize current backend telemetry and stream status'
                : fullTranscript;
              void runReasoningAndPolicyForTranscript(queryForReasoning, activeSid);
            } else {
              updateStage('frontend_ui_update', 'completed', 'Timeline updated with final transcript');
            }
          }
        },
        onError: (err: Error) => {
          mic.setIdle();
          updateStage('transcription', 'failed', undefined, err.message);
          setApiError(err.message);
          setAriaAnnouncement(`Error occurred: ${err.message}`);
        },
        onComplete: () => {
          mic.setIdle();
          stopVoiceStream();
        },
      });

      activeVoiceStreamRef.current = sub;
    },
    [session, mic, stopVoiceStream, updateStage]
  );

  // Hydrate timeline with genuine backend session events and start SSE stream
  const activateLiveSessionStream = useCallback(
    async (currentId: string) => {
      setApiError(null);
      session.clearSessionError();
      lastReceivedEventIdRef.current = undefined;
      resetWorkflow();

      try {
        const fullSession = await apiClient.getBackendSession(currentId);
        if (fullSession && fullSession.events && fullSession.events.length > 0) {
          const mapped = fullSession.events
            .map((evt) => mapBackendEventToTimeline(evt, fullSession.session_id))
            .filter((item): item is TimelineEvent => item !== null);
          setEvents(mapped);
          lastReceivedEventIdRef.current = fullSession.events[fullSession.events.length - 1].event_id;
        }
      } catch {
        // Real SSE stream below will still deliver historic events
      }

      startSessionEventStream(currentId);
      setAriaAnnouncement('Connected to live backend successfully.');
    },
    [mapBackendEventToTimeline, resetWorkflow, session, startSessionEventStream]
  );

  // Live mode connection helpers
  const handleConnectLive = useCallback(async () => {
    userChoseMockRef.current = false;
    setAriaAnnouncement('Connecting to live backend...');
    setApiError(null);
    session.clearSessionError();
    const success = await session.switchToLiveMode();
    if (success) {
      stopScreenStream();
      setContextData((prev) => ({
        ...prev,
        screenContextEnabled: false,
        screenContextStatus: prev.screenContextStatus === 'denied' ? 'denied' : 'disabled',
        terminalOutput: undefined,
      }));
      const currentId = session.getActiveSessionId();
      await activateLiveSessionStream(currentId);
    } else {
      setAriaAnnouncement('Live backend connection failed. Server unreachable.');
    }
  }, [activateLiveSessionStream, session, stopScreenStream]);

  const handleSwitchToMock = useCallback(() => {
    userChoseMockRef.current = true;
    stopVoiceStream();
    stopSessionStream();
    lastReceivedEventIdRef.current = undefined;
    session.switchToMockMode();
    resetWorkflow();
    setEvents(INITIAL_FIXTURE_EVENTS);
    setAriaAnnouncement('Switched to Mock Mode.');
  }, [resetWorkflow, session, stopSessionStream, stopVoiceStream]);

  // In development/production browser environment, automatically connect once on mount if backend is healthy (React StrictMode safe)
  useEffect(() => {
    if (
      typeof window === 'undefined' ||
      import.meta.env.MODE === 'test' ||
      hasAutoConnectedRef.current ||
      userChoseMockRef.current ||
      session.isLiveMode
    ) {
      return;
    }

    hasAutoConnectedRef.current = true;
    let isMounted = true;
    apiClient
      .checkHealth(true)
      .then((health) => {
        if (isMounted && !userChoseMockRef.current && (health.status === 'healthy' || health.status === 'ok')) {
          return session.switchToLiveMode().then((success) => {
            if (success && isMounted && !userChoseMockRef.current) {
              const currentId = session.getActiveSessionId();
              void activateLiveSessionStream(currentId);
            }
          });
        }
      })
      .catch(() => {
        // Live backend offline; safely stay in Mock Mode
      });

    return () => {
      isMounted = false;
      if (!session.getActiveSessionId().startsWith('session-live-')) {
        hasAutoConnectedRef.current = false;
      }
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Ensure active voice stream is cleaned up when component unmounts
  useEffect(() => {
    return () => {
      stopVoiceStream();
    };
  }, [stopVoiceStream]);

  // Days 10-11: Demonstrate Interim Transcript -> Final Transcript Replacement via Backend Transcribe
  const handleSimulateInterimAndFinalSpeech = async (customSegmentId?: string, customText?: string) => {
    if (session.status === 'paused') {
      const msg = 'Session is currently paused. Please resume the session to capture audio.';
      setApiError(msg);
      setAriaAnnouncement(`Error occurred: ${msg}`);
      return;
    }
    if (session.status === 'ended') {
      const msg = 'Session has ended. Please start a new session to capture audio.';
      setApiError(msg);
      setAriaAnnouncement(`Error occurred: ${msg}`);
      return;
    }
    setApiError(null);
    resetWorkflow();

    const activeSid = session.getActiveSessionId();
    const segmentId = customSegmentId || `seg-${Date.now()}-${Math.floor(Math.random() * 1000)}`;
    const now = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });

    // Step 1: Emit Interim Transcript Event immediately & transition stages
    mic.startListening();
    updateStage('audio', 'completed', 'Audio stream buffer ready');
    updateStage('transcription', 'in_progress', 'Streaming interim recognition...');
    setAriaAnnouncement('Microphone listening.');

    const interimEvt: TimelineEvent = {
      id: `evt-${Date.now()}-interim`,
      segment_id: segmentId,
      timestamp: now,
      type: 'user_voice',
      actor: 'user',
      title: 'User Voice Input (Streaming)',
      content: customText ? `${customText.slice(0, 15)}...` : 'Why is my Fast...',
      is_interim: true,
      metadata: {
        confidence: 0.82,
        audio_duration_seconds: 1.2,
      },
    };

    setEvents((prev) => [...prev, interimEvt]);
    setAriaAnnouncement(`Transcript interim update: ${interimEvt.content}`);

    // Step 2: Call real /api/v1/voice/transcribe and replace Interim with Final in-place
    mic.setProcessing();
    try {
      const targetPhrase = customText || 'Why is my FastAPI backend failing with this error?';
      const transcribed = await apiClient.transcribeAudio({
        session_id: activeSid,
        audio_data: 'UklGRiQAAABXQVZFZm10IBAAAAABAAEAgD4AAAB9AAACABAAZGF0YQAAAAA=',
        format: 'pcm',
        spoken_text: targetPhrase,
      });
      const finalNow = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
      const finalEvt: TimelineEvent = {
        id: transcribed.event_id || `evt-${Date.now()}-final`,
        segment_id: segmentId,
        timestamp: finalNow,
        type: 'user_voice',
        actor: 'user',
        title: 'User Voice Input',
        content: transcribed.transcript,
        is_final: true,
        metadata: {
          confidence: transcribed.confidence,
          audio_duration_seconds: 3.2,
        },
      };

      setEvents((prev) =>
        prev.map((evt) => (evt.segment_id === segmentId ? finalEvt : evt))
      );
      updateStage('transcription', 'completed', `Transcribed: "${transcribed.transcript}"`);
      session.incrementTurn();
      mic.setIdle();
      setAriaAnnouncement(`Final transcript received: ${finalEvt.content}`);

      await runReasoningAndPolicyForTranscript(finalEvt.content, activeSid);
    } catch (err) {
      mic.setIdle();
      const msg = err instanceof Error ? err.message : 'Transcription failed';
      updateStage('transcription', 'failed', undefined, msg);
      setApiError(msg);
      setAriaAnnouncement(`Error occurred: ${msg}`);
    }
  };

  // Days 10-11: Demonstrate Transcript Revision with Preserved History & Backend Reasoning
  const handleSimulateTranscriptRevision = () => {
    const revisedText = "Why is my FastAPI backend failing with ModuleNotFoundError: No module named 'fastapi'?";
    let didRevise = false;

    setEvents((prev) => {
      const targetIndex = [...prev].reverse().findIndex((e) => e.type === 'user_voice' && e.is_final);
      if (targetIndex === -1) return prev;
      didRevise = true;

      const actualIndex = prev.length - 1 - targetIndex;
      const target = prev[actualIndex];
      const now = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
      const revisedEvent: TimelineEvent = {
        ...target,
        title: 'User Voice Input (Corrected)',
        content: revisedText,
        is_revised: true,
        revision_history: [
          ...(target.revision_history || []),
          {
            revision_number: (target.revision_history?.length || 0) + 1,
            timestamp: target.timestamp,
            content: target.content,
            confidence: target.metadata?.confidence,
            reason: 'Acoustic refinement from domain dictionary',
          },
        ],
        timestamp: now,
      };

      const nextEvents = [...prev];
      nextEvents[actualIndex] = revisedEvent;
      return nextEvents;
    });

    setAriaAnnouncement(`Transcript revised: ${revisedText}`);
    if (didRevise) {
      const activeSid = session.getActiveSessionId();
      void apiClient
        .recordSessionEvent(activeSid, {
          event_type: 'transcript_revised',
          payload: { revised_transcript: revisedText },
        })
        .catch(() => { });
      void runReasoningAndPolicyForTranscript(revisedText, activeSid);
    }
  };

  // Handle Standard Voice Simulation Flow
  const handleSimulateVoiceInput = async () => {
    if (session.status === 'paused') {
      const msg = 'Session is currently paused. Please resume the session to capture audio.';
      setApiError(msg);
      setAriaAnnouncement(`Error occurred: ${msg}`);
      return;
    }
    if (session.status === 'ended') {
      const msg = 'Session has ended. Please start a new session to capture audio.';
      setApiError(msg);
      setAriaAnnouncement(`Error occurred: ${msg}`);
      return;
    }
    if (mic.activity === 'unavailable' || mic.permission === 'denied') {
      const msg = 'Microphone is unavailable or permission is denied.';
      setApiError(msg);
      setAriaAnnouncement('Microphone unavailable.');
      return;
    }

    setApiError(null);
    resetWorkflow();
    try {
      updateStage('audio', 'in_progress', 'Capturing audio input...');
      setAriaAnnouncement('Microphone listening.');
      const audioSample = await mic.captureAudioSample(200);
      await processCapturedAudioAndExecuteWorkflow(audioSample);
    } catch (err: unknown) {
      mic.setIdle();
      const message = err instanceof Error ? err.message : 'Error occurred during voice simulation.';
      updateStage('audio', 'failed', undefined, message);
      setApiError(message);
      setAriaAnnouncement(`Error occurred: ${message}`);
    }
  };

  const handleApprovalDecision = async (approvalId: string, decision: 'approved' | 'rejected') => {
    if (processingApprovalIdsRef.current.has(approvalId)) return;
    processingApprovalIdsRef.current.add(approvalId);
    const activeSid = session.getActiveSessionId();
    const matchingEvt = events.find((e) => e.metadata?.approval_id === approvalId);
    const toolName = matchingEvt?.metadata?.tool_name || 'write_file';

    try {
      await apiClient.submitApproval({
        session_id: activeSid,
        approval_id: approvalId,
        decision,
      });
    } catch {
      // Handled defensively: rejection guarantee remains enforced locally
    }

    setEvents((prev) =>
      prev.map((evt) => {
        if (evt.metadata?.approval_id === approvalId) {
          return {
            ...evt,
            metadata: {
              ...evt.metadata,
              approval_status: decision,
            },
          };
        }
        return evt;
      })
    );

    const now = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
    if (decision === 'approved') {
      updateStage('workflow_policy', 'completed', `Action authorized for ${toolName}`);
      updateStage('backend_processing', 'in_progress', `Executing tool ${toolName}`);

      try {
        await apiClient.executeTool({
          session_id: activeSid,
          tool: toolName,
          parameters: toolName === 'write_file' ? { file: './requirements.txt' } : {},
          approval_id: approvalId,
        });
        updateStage('backend_processing', 'completed', `Tool ${toolName} executed successfully`);
        updateStage('frontend_ui_update', 'completed', 'Timeline updated with execution event');
      } catch (err) {
        updateStage('backend_processing', 'failed', undefined, err instanceof Error ? err.message : 'Execution failed');
      }

      const followUp: TimelineEvent = {
        id: `evt-${Date.now()}-exec`,
        timestamp: now,
        type: 'tool_execution',
        actor: 'tool',
        title: `Tool Executed: ${toolName}`,
        content: `Controlled action ${toolName} executed successfully after explicit user authorization.`,
        metadata: {
          risk_level: matchingEvt?.metadata?.risk_level || 'C',
          tool_name: toolName,
          approval_id: approvalId,
          approval_status: 'approved',
        },
      };
      setEvents((prev) => [...prev, followUp]);
    } else {
      // Rejection: CRITICAL SAFETY GUARANTEE - NEVER EXECUTES TOOL
      updateStage('workflow_policy', 'failed', 'Action rejected by user. Safety policy enforced; tool execution cancelled.', 'Rejected by user');
      updateStage('backend_processing', 'pending', 'Execution strictly aborted');
      updateStage('frontend_ui_update', 'completed', 'Timeline updated with rejection notice');

      const cancelEvt: TimelineEvent = {
        id: `evt-${Date.now()}-reject`,
        timestamp: now,
        type: 'system_notification',
        actor: 'safety_gate',
        title: 'Action Aborted by User',
        content: `Modification of ${toolName} was rejected by user. Safety policy enforced; tool execution cancelled.`,
        metadata: {
          risk_level: matchingEvt?.metadata?.risk_level || 'C',
          tool_name: toolName,
          approval_id: approvalId,
          approval_status: 'rejected',
        },
      };
      setEvents((prev) => [...prev, cancelEvt]);
    }
  };

  const handleApproveFromDialog = useCallback(
    async (approvalId: string) => {
      if (!activeApproval || approvalLoading || processingApprovalIdsRef.current.has(approvalId)) return;
      processingApprovalIdsRef.current.add(approvalId);
      setApprovalLoading(true);
      setApprovalError(null);
      const activeSid = session.getActiveSessionId();

      try {
        await apiClient.submitApproval({
          session_id: activeSid,
          approval_id: approvalId,
          decision: 'approved',
        });

        updateStage('workflow_policy', 'completed', `Action approved for ${activeApproval.tool_name}`);
        updateStage('backend_processing', 'in_progress', `Executing tool ${activeApproval.tool_name}...`);

        const execRes = await apiClient.executeTool({
          session_id: activeSid,
          tool: activeApproval.tool_name,
          parameters: activeApproval.parameters || {},
          approval_id: approvalId,
        });

        updateStage('backend_processing', 'completed', `Tool executed (${execRes.execution_id})`);
        updateStage('frontend_ui_update', 'completed', 'Timeline updated with execution result');

        const now = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
        setEvents((prev) => [
          ...prev.map((evt) =>
            evt.metadata?.approval_id === approvalId
              ? { ...evt, metadata: { ...evt.metadata, approval_status: 'approved' as const } }
              : evt
          ),
          {
            id: `evt-${Date.now()}-exec`,
            timestamp: now,
            type: 'tool_execution',
            actor: 'tool',
            title: `Tool Executed: ${activeApproval.tool_name}`,
            content: execRes.message || `Action ${activeApproval.tool_name} executed post-approval.`,
            metadata: {
              risk_level: activeApproval.risk_level,
              tool_name: activeApproval.tool_name,
              approval_id: approvalId,
              approval_status: 'approved',
              tool_result: execRes.result,
            },
          },
        ]);

        setAriaAnnouncement(`Action ${activeApproval.tool_name} approved and executed successfully.`);
        setApprovalDialogOpen(false);
        setActiveApproval(null);
      } catch (err) {
        const msg = err instanceof Error ? err.message : 'Approval or tool execution failed';
        setApprovalError(msg);
        updateStage('backend_processing', 'failed', undefined, msg);
        setAriaAnnouncement(`Approval error: ${msg}`);
        processingApprovalIdsRef.current.delete(approvalId);
      } finally {
        setApprovalLoading(false);
      }
    },
    [activeApproval, approvalLoading, session, updateStage]
  );

  const handleRejectFromDialog = useCallback(
    async (approvalId: string, reason?: string) => {
      if (!activeApproval || approvalLoading || processingApprovalIdsRef.current.has(approvalId)) return;
      processingApprovalIdsRef.current.add(approvalId);
      setApprovalLoading(true);
      setApprovalError(null);
      const activeSid = session.getActiveSessionId();

      try {
        await apiClient.submitApproval({
          session_id: activeSid,
          approval_id: approvalId,
          decision: 'rejected',
          user_notes: reason || 'User rejected action via safety dialog',
        });

        // CRITICAL SAFETY REQUIREMENT: NEVER execute tool on rejection!
        updateStage('workflow_policy', 'failed', 'Action rejected by user. Safety policy enforced; execution strictly aborted.', 'Rejected by user');
        updateStage('backend_processing', 'pending', 'Execution cancelled due to user rejection');
        updateStage('frontend_ui_update', 'completed', 'Timeline updated with rejection notice');

        const now = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
        setEvents((prev) => [
          ...prev.map((evt) =>
            evt.metadata?.approval_id === approvalId
              ? { ...evt, metadata: { ...evt.metadata, approval_status: 'rejected' as const } }
              : evt
          ),
          {
            id: `evt-${Date.now()}-reject`,
            timestamp: now,
            type: 'system_notification',
            actor: 'safety_gate',
            title: 'Action Aborted by User',
            content: `Modification of ${activeApproval.tool_name} was rejected by user. Safety policy enforced; tool execution cancelled.`,
            metadata: {
              risk_level: activeApproval.risk_level,
              tool_name: activeApproval.tool_name,
              approval_id: approvalId,
              approval_status: 'rejected',
            },
          },
        ]);

        setAriaAnnouncement(`Action ${activeApproval.tool_name} rejected. Execution aborted.`);
        setApprovalDialogOpen(false);
        setActiveApproval(null);
      } catch (err) {
        const msg = err instanceof Error ? err.message : 'Rejection failed';
        // Even on network failure, NEVER execute rejected action!
        updateStage('workflow_policy', 'failed', 'Action rejected locally (backend sync error). Tool execution blocked.', msg);
        setApprovalError(msg);
        processingApprovalIdsRef.current.delete(approvalId);
      } finally {
        setApprovalLoading(false);
      }
    },
    [activeApproval, approvalLoading, session, updateStage]
  );

  const handleTriggerApprovalPrompt = useCallback(async () => {
    const activeSid = session.getActiveSessionId();
    const approvalReq = await apiClient.createApprovalRequest({
      session_id: activeSid,
      tool_name: 'move_files',
      risk_level: 'D',
      target: 'archive/2026/',
      change_summary: 'Move 3 files into archive/2026/ destination directory',
      parameters: {
        destination: 'archive/2026/',
        files: ['report_q1.pdf', 'report_q2.pdf', 'report_summary.docx'],
      },
    });

    const now = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
    const approvalEvt: TimelineEvent = {
      id: `evt-${Date.now()}-appr-prompt`,
      timestamp: now,
      type: 'approval_request',
      actor: 'safety_gate',
      title: 'Authorization Required: move_files',
      content: approvalReq.change_summary,
      metadata: {
        approval_id: approvalReq.approval_id,
        approval_status: 'pending',
        risk_level: approvalReq.risk_level,
        tool_name: approvalReq.tool_name,
      },
    };

    setEvents((prev) => [...prev, approvalEvt]);
    handleOpenApprovalDialog(approvalReq);
  }, [handleOpenApprovalDialog, session]);

  const handleRunCompletePipeline = useCallback(async () => {
    if (session.status === 'paused') {
      const msg = 'Session is paused. Please resume to run workflow.';
      setApiError(msg);
      return;
    }
    if (session.status === 'ended') {
      const msg = 'Session has ended. Please start a new session to run workflow.';
      setApiError(msg);
      return;
    }

    resetWorkflow();
    setApiError(null);
    const activeSid = session.getActiveSessionId();

    try {
      // 1. Audio Stage (real permission & capture check)
      updateStage('audio', 'in_progress', 'Capturing microphone input...');
      setAriaAnnouncement('Starting end-to-end pipeline: Audio capture in progress.');
      const audioSample = await mic.captureAudioSample(160);
      updateStage('audio', 'completed', `Audio captured (${audioSample.format.toUpperCase()} ${audioSample.capturedLive ? 'live' : 'stream'})`);

      // 2. Transcription Stage (POST /api/v1/voice/transcribe)
      updateStage('transcription', 'in_progress', 'Transcribing audio via backend STT...');
      mic.setProcessing();
      const transcribed = await apiClient.transcribeAudio({
        session_id: activeSid,
        audio_data: audioSample.audioData,
        format: audioSample.format,
      });

      const now = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
      const userVoiceEvt: TimelineEvent = {
        id: transcribed.event_id || `evt-${Date.now()}-voice`,
        timestamp: now,
        type: 'user_voice',
        actor: 'user',
        title: 'User Voice Request (E2E Pipeline)',
        content: transcribed.transcript,
        is_final: true,
        metadata: { confidence: transcribed.confidence },
      };
      setEvents((prev) => [...prev, userVoiceEvt]);
      session.incrementTurn();
      updateStage('transcription', 'completed', `Transcribed: "${transcribed.transcript}"`);

      // 3. Reasoning Stage (POST /api/v1/context + /api/v1/ai/chat)
      updateStage('reasoning', 'in_progress', 'Analyzing context and intent...');
      const ctxRes = await apiClient.submitContext({
        session_id: activeSid,
        application: session.activeApp,
        user_query: transcribed.transcript,
        screen_summary: contextData.screenContextEnabled ? 'VS Code Window Captured' : undefined,
      });
      setContextData((prev) => ({
        ...prev,
        activeApp: ctxRes.application || session.activeApp,
        sessionId: activeSid,
        details: prev.screenContextEnabled
          ? ctxRes.relevant_context
          : `Application: ${ctxRes.application || session.activeApp}. Screen capture disabled by user setting.`,
        lastUpdated: now,
        freshnessState: 'fresh',
      }));
      const chatRes = await apiClient.sendChatMessage({
        session_id: activeSid,
        message: transcribed.transcript,
        context_id: ctxRes.context_id,
      });

      const ctxEvt: TimelineEvent = {
        id: `evt-${Date.now()}-ctx`,
        timestamp: now,
        type: 'system_context',
        actor: 'context_engine',
        title: `Context Captured: ${ctxRes.application}`,
        content: contextData.screenContextEnabled
          ? ctxRes.relevant_context
          : `Application: ${session.activeApp}. Screen capture disabled by user setting.`,
        metadata: { application: ctxRes.application, context_id: ctxRes.context_id },
      };
      const thoughtEvt: TimelineEvent = {
        id: `evt-${Date.now()}-thought`,
        timestamp: now,
        type: 'ai_thought',
        actor: 'assistant',
        title: 'AI Dependency Reasoning',
        content: chatRes.response,
      };
      setEvents((prev) => [...prev, ctxEvt, thoughtEvt]);
      updateStage('reasoning', 'completed', chatRes.response);

      // 4. Workflow Policy Stage
      updateStage('workflow_policy', 'in_progress', 'Evaluating workflow policy and risk level...');
      if (chatRes.requires_approval && chatRes.approval_id) {
        const toolName = chatRes.action_type || 'controlled_file_ops';
        const approvalReq: ApprovalActionDetails = {
          approval_id: chatRes.approval_id,
          session_id: activeSid,
          tool_name: toolName,
          action_type: toolName,
          risk_level: chatRes.risk_level || 'C',
          change_summary: chatRes.response,
          parameters: { query: transcribed.transcript, context_id: ctxRes.context_id },
          status: 'pending',
        };
        const approvalEvt: TimelineEvent = {
          id: `evt-${Date.now()}-appr-req`,
          timestamp: now,
          type: 'approval_request',
          actor: 'safety_gate',
          title: `Authorization Required: ${toolName}`,
          content: approvalReq.change_summary,
          metadata: {
            approval_id: approvalReq.approval_id,
            approval_status: 'pending',
            risk_level: approvalReq.risk_level,
            tool_name: toolName,
          },
        };
        setEvents((prev) => [...prev, approvalEvt]);
        mic.setIdle();
        handleOpenApprovalDialog(approvalReq);
        return;
      }

      const policyEvent = await apiClient
        .recordSessionEvent(activeSid, {
          event_type: 'policy_checked',
          payload: { risk_level: chatRes.risk_level || 'A', requires_approval: false },
        })
        .catch(() => null);
      const policyTimelineEvt: TimelineEvent = {
        id: policyEvent?.event_id || `evt-${Date.now()}-policy`,
        timestamp: now,
        type: 'system_notification',
        actor: 'safety_gate',
        title: `Policy Check Passed (Category ${chatRes.risk_level || 'A'})`,
        content: 'Read-only informational query cleared by workflow policy.',
      };
      setEvents((prev) => [...prev, policyTimelineEvt]);
      updateStage('workflow_policy', 'completed', `Category ${chatRes.risk_level || 'A'} query verified`);

      // 5. Backend Processing Stage
      updateStage('backend_processing', 'in_progress', 'Recording backend execution result...');
      const backendEvt = await apiClient
        .recordSessionEvent(activeSid, {
          event_type: 'backend_processing_completed',
          payload: { response: chatRes.response, request_id: chatRes.request_id },
        })
        .catch(() => null);
      const aiEvt: TimelineEvent = {
        id: backendEvt?.event_id || `evt-${Date.now()}-ai`,
        timestamp: now,
        type: 'ai_response',
        actor: 'assistant',
        title: 'Co-Pilot Answer',
        content: chatRes.response,
      };
      setEvents((prev) => [...prev, aiEvt]);
      updateStage('backend_processing', 'completed', 'Backend processing recorded');

      // 6. Frontend/UI Update Stage
      updateStage('frontend_ui_update', 'in_progress', 'Updating timeline and voice output...');
      const ttsEvt: TimelineEvent = {
        id: `evt-${Date.now()}-tts`,
        timestamp: now,
        type: 'voice_output',
        actor: 'assistant',
        title: 'Text-to-Speech Output',
        content: chatRes.response,
        metadata: { audio_duration_seconds: 3.5 },
      };
      setEvents((prev) => [...prev, ttsEvt]);
      updateStage('frontend_ui_update', 'completed', 'Timeline updated (6 of 6 stages Done)');
      mic.setSpeaking();
      setAriaAnnouncement('Full session pipeline completed: 6 of 6 stages done (100%).');
      setTimeout(() => {
        mic.setIdle();
      }, 2000);
    } catch (err) {
      mic.setIdle();
      const msg = err instanceof Error ? err.message : 'Pipeline execution failed';
      setApiError(msg);
      setWorkflowStages((prev) =>
        prev.map((s) => (s.status === 'in_progress' ? { ...s, status: 'failed', error: msg } : s))
      );
      setAriaAnnouncement(`Pipeline error: ${msg}`);
    }
  }, [contextData.screenContextEnabled, handleOpenApprovalDialog, mic, resetWorkflow, session, updateStage]);

  const demoContextRef = useRef<{ transcript: string; contextId: string; response: string }>({
    transcript: 'Why is this application showing this error?',
    contextId: 'ctx-demo',
    response: '',
  });

  const handleResetDemo = useCallback(() => {
    stopVoiceStream();
    setApprovalDialogOpen(false);
    setActiveApproval(null);
    setApiError(null);
    resetWorkflow();
    mic.setIdle();
    setAriaAnnouncement('Demo and workflow state reset.');
  }, [mic, resetWorkflow, stopVoiceStream]);

  const handleExecuteDemoStep = useCallback(
    async (stepIndex: number) => {
      if (session.status === 'paused' || session.status === 'ended') {
        const msg = `Cannot run demo step while session is ${session.status}.`;
        setApiError(msg);
        return;
      }
      const activeSid = session.getActiveSessionId();
      const now = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });

      try {
        if (stepIndex === 0) {
          updateStage('audio', 'in_progress', 'Capturing audio input...');
          const sample = await mic.captureAudioSample(100);
          updateStage('audio', 'completed', `Audio captured (${sample.format.toUpperCase()})`);
          setEvents((prev) => [
            ...prev,
            {
              id: `evt-${Date.now()}-demo-audio`,
              timestamp: now,
              type: 'system_notification',
              actor: 'user',
              title: 'Demo Step 1: Audio Captured',
              content: `Captured ${sample.format.toUpperCase()} audio frame for session ${activeSid}.`,
            },
          ]);
        } else if (stepIndex === 1) {
          updateStage('transcription', 'in_progress', 'Transcribing audio via backend STT...');
          const res = await apiClient.transcribeAudio({
            session_id: activeSid,
            audio_data: 'UklGRiQAAABXQVZFZm10IBAAAAABAAEAgD4AAAB9AAACABAAZGF0YQAAAAA=',
            format: 'pcm',
          });
          demoContextRef.current.transcript = res.transcript;
          updateStage('transcription', 'completed', `Transcribed: "${res.transcript}"`);
          session.incrementTurn();
          setEvents((prev) => [
            ...prev,
            {
              id: res.event_id || `evt-${Date.now()}-demo-stt`,
              timestamp: now,
              type: 'user_voice',
              actor: 'user',
              title: 'Demo Step 2: Transcription',
              content: res.transcript,
              is_final: true,
              metadata: { confidence: res.confidence },
            },
          ]);
        } else if (stepIndex === 2) {
          updateStage('reasoning', 'in_progress', 'Running context fusion and AI reasoning...');
          const ctx = await apiClient.submitContext({
            session_id: activeSid,
            application: session.activeApp,
            user_query: demoContextRef.current.transcript,
            screen_summary: contextData.screenContextEnabled ? 'VS Code Window Captured' : undefined,
          });
          const chat = await apiClient.sendChatMessage({
            session_id: activeSid,
            message: demoContextRef.current.transcript,
            context_id: ctx.context_id,
          });
          demoContextRef.current.contextId = ctx.context_id;
          demoContextRef.current.response = chat.response;
          updateStage('reasoning', 'completed', chat.response);
          setEvents((prev) => [
            ...prev,
            {
              id: `evt-${Date.now()}-demo-reason`,
              timestamp: now,
              type: 'ai_thought',
              actor: 'assistant',
              title: 'Demo Step 3: Reasoning Complete',
              content: chat.response,
            },
          ]);
        } else if (stepIndex === 3) {
          updateStage('workflow_policy', 'in_progress', 'Checking workflow safety policy...');
          await apiClient
            .recordSessionEvent(activeSid, {
              event_type: 'policy_checked',
              payload: { risk_level: 'A', requires_approval: false },
            })
            .catch(() => null);
          updateStage('workflow_policy', 'completed', 'Category A informational query verified');
          setEvents((prev) => [
            ...prev,
            {
              id: `evt-${Date.now()}-demo-policy`,
              timestamp: now,
              type: 'system_notification',
              actor: 'safety_gate',
              title: 'Demo Step 4: Policy Verified',
              content: 'Policy check passed cleanly without destructive tool side effects.',
            },
          ]);
        } else if (stepIndex === 4) {
          updateStage('backend_processing', 'in_progress', 'Completing backend processing...');
          const responseText =
            demoContextRef.current.response || 'Backend telemetry and response verified.';
          await apiClient
            .recordSessionEvent(activeSid, {
              event_type: 'backend_processing_completed',
              payload: { response: responseText },
            })
            .catch(() => null);
          updateStage('backend_processing', 'completed', 'Backend processing recorded');
          setEvents((prev) => [
            ...prev,
            {
              id: `evt-${Date.now()}-demo-backend`,
              timestamp: now,
              type: 'ai_response',
              actor: 'assistant',
              title: 'Demo Step 5: Backend Response',
              content: responseText,
            },
          ]);
        } else if (stepIndex === 5) {
          updateStage('frontend_ui_update', 'in_progress', 'Updating UI timeline & voice output...');
          const responseText =
            demoContextRef.current.response || 'All 6 workflow stages finished cleanly.';
          handleSimulateVoiceSpeaking();
          updateStage('frontend_ui_update', 'completed', 'Timeline updated (6 of 6 stages Done)');
          setEvents((prev) => [
            ...prev,
            {
              id: `evt-${Date.now()}-demo-ui`,
              timestamp: now,
              type: 'voice_output',
              actor: 'assistant',
              title: 'Demo Step 6: Text-to-Speech Output',
              content: responseText,
              metadata: { audio_duration_seconds: 3.0 },
            },
          ]);
          setAriaAnnouncement('Interactive demo completed all 6 stages.');
        }
      } catch (err) {
        const msg = err instanceof Error ? err.message : 'Demo step execution failed';
        setApiError(msg);
        setWorkflowStages((prev) =>
          prev.map((s) => (s.status === 'in_progress' ? { ...s, status: 'failed', error: msg } : s))
        );
      }
    },
    [contextData.screenContextEnabled, mic, session, updateStage]
  );

  // Day 28-29 Demo Mode: Simulated Approval & Rejection Path (Isolated from Live Backend)
  const handleRunApprovalDemo = useCallback(async () => {
    if (session.isLiveMode) {
      handleSwitchToMock();
    }
    setApiError(null);
    resetWorkflow();
    const demoSid = session.isLiveMode ? 'session-001' : session.getActiveSessionId();

    updateStage('audio', 'completed', '[Demo] Sample PCM audio captured');
    updateStage('transcription', 'in_progress', '[Demo] Simulating interim → final speech...');
    const segId = `seg-demo-appr-${Date.now()}`;
    const now = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
    setEvents((prev) => [
      ...prev,
      {
        id: `evt-demo-interim-${Date.now()}`,
        segment_id: segId,
        timestamp: now,
        type: 'user_voice',
        actor: 'user',
        title: 'Demo Voice Input (Interim)',
        content: 'Please update req...',
        is_interim: true,
        metadata: { confidence: 0.84 },
      },
    ]);

    const transcribed = await apiClient.transcribeAudio({
      session_id: demoSid,
      audio_data: 'UklGRiQAAABXQVZFZm10IBAAAAABAAEAgD4AAAB9AAACABAAZGF0YQAAAAA=',
      format: 'pcm',
      spoken_text: 'Please update requirements.txt with fastapi',
    });
    setEvents((prev) =>
      prev.map((e) =>
        e.segment_id === segId
          ? {
              ...e,
              id: `evt-demo-final-${Date.now()}`,
              title: 'Demo Voice Input (Simulated Final)',
              content: transcribed.transcript,
              is_interim: false,
              is_final: true,
              metadata: { confidence: transcribed.confidence },
            }
          : e
      )
    );
    updateStage('transcription', 'completed', `[Demo] "${transcribed.transcript}"`);
    session.incrementTurn();
    await runReasoningAndPolicyForTranscript(transcribed.transcript, demoSid);
  }, [handleSwitchToMock, resetWorkflow, runReasoningAndPolicyForTranscript, session, updateStage]);

  // Day 28-29 Demo Mode: Simulated Timeout Failure -> Reconnect & Recovery Path
  const handleRunFailureRecoveryDemo = useCallback(async () => {
    if (session.isLiveMode) {
      handleSwitchToMock();
    }
    resetWorkflow();
    const demoSid = session.isLiveMode ? 'session-001' : session.getActiveSessionId();
    const recoveryId = `demo-recovery-${Date.now()}`;
    const now = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });

    updateStage('audio', 'completed', '[Demo] Audio frame captured');
    updateStage('transcription', 'in_progress', '[Demo] Sending audio to transcription service...');

    // Simulated timeout interruption (visible error & reconnecting state)
    const timeoutMsg = 'Simulated backend timeout (504). Reconnecting and recovering session...';
    updateStage('transcription', 'failed', 'Connection timed out on attempt 1', timeoutMsg);
    setApiError(timeoutMsg);
    setAppStatus('loading');
    session.setConnectionState('reconnecting');
    setAriaAnnouncement(timeoutMsg);

    const interruptionEvtId = `${recoveryId}-timeout`;
    setEvents((prev) =>
      prev.some((e) => e.id === interruptionEvtId)
        ? prev
        : [
            ...prev,
            {
              id: interruptionEvtId,
              timestamp: now,
              type: 'system_notification',
              actor: 'assistant',
              title: 'Demo Failure: Backend Timeout (Recovering)',
              content: 'Connection lost during transcription. Automatic retry and replay initiated.',
              metadata: { session_id: demoSid },
            },
          ]
    );

    await new Promise((r) => setTimeout(r, 80));

    // Recover automatically without losing session state or duplicating events
    await apiClient.checkHealth().catch(() => null);
    session.setConnectionState('mock');
    setAppStatus('online');
    setApiError(null);
    updateStage('transcription', 'in_progress', '[Demo] Retry succeeded, completing transcription...');

    const recoveredTranscript = await apiClient.transcribeAudio({
      session_id: demoSid,
      audio_data: 'UklGRiQAAABXQVZFZm10IBAAAAABAAEAgD4AAAB9AAACABAAZGF0YQAAAAA=',
      format: 'pcm',
      spoken_text: 'Why is my FastAPI backend failing with this error?',
    });
    const recoveredEvtId = `${recoveryId}-stt`;
    setEvents((prev) =>
      prev.some((e) => e.id === recoveredEvtId)
        ? prev
        : [
            ...prev,
            {
              id: recoveredEvtId,
              timestamp: now,
              type: 'user_voice',
              actor: 'user',
              title: 'Demo Recovered Transcript',
              content: recoveredTranscript.transcript,
              is_final: true,
              metadata: { confidence: recoveredTranscript.confidence },
            },
          ]
    );
    updateStage('transcription', 'completed', `[Recovered] "${recoveredTranscript.transcript}"`);
    session.incrementTurn();
    setAriaAnnouncement('Session recovered cleanly without duplicate actions.');
    await runReasoningAndPolicyForTranscript(recoveredTranscript.transcript, demoSid);
  }, [handleSwitchToMock, resetWorkflow, runReasoningAndPolicyForTranscript, session, updateStage]);

  const handleSimulateVoiceSpeaking = () => {
    mic.setSpeaking();
    setTimeout(() => {
      mic.setIdle();
    }, 3000);
  };

  // Handle Application State Retry via typed ApiClient
  const handleAppStatusRetry = async () => {
    setAppStatus('loading');
    setAriaAnnouncement('Retrying service connection...');
    try {
      const health = await apiClient.checkHealth();
      setAppStatus(health.status === 'ok' ? 'online' : 'offline');
      setApiError(null);
      setAriaAnnouncement('Application reconnected successfully. Service online.');
    } catch (err: unknown) {
      setAppStatus('error');
      const msg = err instanceof Error ? err.message : 'Retry failed';
      setApiError(msg);
      setAriaAnnouncement(`Service retry failed: ${msg}`);
    }
  };

  return (
    <AppShell
      isLiveMode={session.isLiveMode}
      onSimulateErrorChange={(code: ApiStandardError['error']['code'] | null) => {
        if (code) {
          setApiError(`Simulating API Contract Error: ${code}`);
          setAppStatus('error');
          setAriaAnnouncement('Error occurred.');
        } else {
          setApiError(null);
          setAppStatus('online');
          setAriaAnnouncement('Application online.');
        }
      }}
      sidebarControls={
        <>
          {/* Accessible Live Region for Announcements */}
          <div className="sr-only" role="status" aria-live="polite" aria-atomic="true">
            {ariaAnnouncement}
          </div>

          {apiError && (
            <div className="api-error-alert" role="alert">
              <AlertCircle size={16} aria-hidden="true" />
              <span>{apiError}</span>
            </div>
          )}

          {/* Days 8-9: System & Capture Status */}
          <CaptureStatus
            micPermission={mic.permission}
            micActivity={mic.activity}
            isMuted={mic.isMuted}
            sessionStatus={session.status}
            screenContextStatus={contextData.screenContextStatus}
            appStatus={appStatus}
            onRetry={handleAppStatusRetry}
            onSetAppStatus={(status) => {
              setAppStatus(status);
              if (status === 'loading') setAriaAnnouncement('Loading started.');
              else if (status === 'offline') setAriaAnnouncement('Application offline.');
              else if (status === 'online') setAriaAnnouncement('Application online.');
              else if (status === 'error') setAriaAnnouncement('Error occurred.');
            }}
          />

          {/* Days 8-9 & Day 15: Session Controls with Functional Pause/Resume and Truthful Live/Mock State */}
          <SessionControls
            sessionId={session.sessionId}
            status={session.status}
            durationFormatted={session.formatDuration(session.durationSeconds)}
            turnCount={session.turnCount}
            activeApp={session.activeApp}
            backendState={session.backendState}
            connectionState={session.connectionState}
            isLiveMode={session.isLiveMode}
            isLoading={session.isLoading}
            sessionError={session.sessionError}
            onStart={handleStartSession}
            onPause={handlePauseSession}
            onResume={handleResumeSession}
            onEnd={handleEndSession}
            onReset={handleResetSession}
            onConnectBackend={async () => {
              if (session.sessionId.startsWith('session-live-')) {
                const ok = await session.connectBackendSession();
                if (ok) startSessionEventStream(session.getActiveSessionId());
              } else {
                await handleConnectLive();
              }
            }}
            onToggleLiveMode={async () => {
              if (session.isLiveMode) {
                handleSwitchToMock();
              } else {
                await handleConnectLive();
              }
            }}
          />

          {/* Microphone Permission Demo Select */}
          <div
            className="demo-mic-perm-container"
            style={{
              background: 'var(--bg-surface)',
              border: '1px solid var(--border-subtle)',
              borderRadius: 'var(--radius-lg)',
              padding: '12px 16px',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: '10px',
            }}
          >
            <label
              htmlFor="demo-mic-perm-select"
              style={{
                fontSize: '0.8125rem',
                fontWeight: 600,
                color: 'var(--text-main)',
              }}
            >
              Demo: set microphone permission
            </label>
            <select
              id="demo-mic-perm-select"
              value={mic.permission}
              onChange={(e) => {
                const val = e.target.value as MicrophonePermissionState;
                mic.setPermission(val);
                if (val === 'denied') {
                  mic.setUnavailable();
                  setAriaAnnouncement('Microphone unavailable.');
                } else if (val === 'granted') {
                  mic.setIdle();
                  setAriaAnnouncement('Microphone permission granted.');
                }
              }}
              style={{
                background: 'var(--bg-surface-elevated)',
                border: '1px solid var(--border-subtle)',
                color: 'var(--text-main)',
                padding: '4px 10px',
                borderRadius: 'var(--radius-md)',
                fontSize: '0.8125rem',
              }}
              aria-label="Demo: set microphone permission"
            >
              <option value="prompt">prompt</option>
              <option value="granted">granted</option>
              <option value="denied">denied</option>
            </select>
          </div>

          {/* Microphone & Voice Input Control */}
          <MicrophoneControl
            permission={mic.permission}
            activity={mic.activity}
            isMuted={mic.isMuted}
            onRequestPermission={(grant) => {
              mic.requestPermission(grant);
              if (grant) {
                setAriaAnnouncement('Microphone permission granted.');
              } else {
                setAriaAnnouncement('Microphone unavailable.');
              }
            }}
            onToggleMute={mic.toggleMute}
            onStartListening={() => {
              void handleStartLiveMic();
            }}
            onStopListening={() => {
              void handleStopLiveMic();
            }}
            onInterruptAi={mic.interruptAi}
            onTestVoiceInput={handleSimulateVoiceInput}
          />

          {/* Days 12-13: Professional Context & Sources Panel */}
          <ContextPanel
            contextData={contextData}
            onToggleScreenContext={handleToggleScreenContext}
            onRefreshContext={handleRefreshContext}
            onClearContext={handleClearContext}
            onClearError={handleClearScreenError}
          />

          {/* Week 3: Functional Privacy Settings Panel (OFF by default) */}
          <PrivacySettings
            screenContextEnabled={contextData.screenContextEnabled}
            screenContextStatus={contextData.screenContextStatus}
            onToggleScreenContext={handleToggleScreenContext}
            errorMessage={contextData.errorMessage}
            onClearError={handleClearScreenError}
          />

          {/* Week 3: End-to-End Workflow & Policy Gate Demos */}
          <div
            className="week3-actions-card"
            style={{
              background: 'var(--bg-surface)',
              border: '1px solid var(--border-subtle)',
              borderRadius: 'var(--radius-lg)',
              padding: '14px 16px',
              display: 'flex',
              flexDirection: 'column',
              gap: '10px',
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <Workflow size={14} color="var(--color-primary)" aria-hidden="true" />
              <h3 style={{ fontSize: '0.875rem', fontWeight: 600, color: 'var(--text-main)', margin: 0 }}>
                Week 3 Workflow & Policy Actions
              </h3>
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              <button
                type="button"
                className="btn-mic-action"
                onClick={handleRunCompletePipeline}
                aria-label="Run Complete Session Pipeline from Audio to UI Update"
              >
                <Workflow size={14} color="var(--color-primary)" aria-hidden="true" />
                <span>Run Full Session Pipeline (E2E)</span>
              </button>
              <button
                type="button"
                className="btn-mic-action"
                onClick={handleTriggerApprovalPrompt}
                aria-label="Prompt Action Authorization Dialog for Category D"
              >
                <ShieldCheck size={14} aria-hidden="true" />
                <span>Prompt Approval Dialog (Category D)</span>
              </button>
            </div>
          </div>

          {/* Days 10-11: Interactive Demo Actions for Interim & Revisions */}
          <div
            className="week2-actions-card"
            style={{
              background: 'var(--bg-surface)',
              border: '1px solid var(--border-subtle)',
              borderRadius: 'var(--radius-lg)',
              padding: '14px 16px',
              display: 'flex',
              flexDirection: 'column',
              gap: '10px',
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <Radio size={14} color="var(--color-primary)" aria-hidden="true" />
              <h3 style={{ fontSize: '0.875rem', fontWeight: 600, color: 'var(--text-main)', margin: 0 }}>
                Week 2 Speech & Revision Demos
              </h3>
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              <button
                type="button"
                className="btn-mic-action"
                onClick={() => handleStartLiveBackendStream('A')}
                aria-label="Stream Live Backend STT Events"
              >
                <Radio size={14} color="var(--color-primary)" aria-hidden="true" />
                <span>Stream Live Backend STT</span>
              </button>
              <button
                type="button"
                className="btn-mic-action"
                onClick={() => handleSimulateInterimAndFinalSpeech()}
                aria-label="Simulate Interim to Final Speech Recognition"
              >
                <span>Simulate Interim → Final Transcript</span>
              </button>
              <button
                type="button"
                className="btn-mic-action"
                onClick={handleSimulateTranscriptRevision}
                aria-label="Simulate Transcript Revision with History"
              >
                <Sparkles size={14} aria-hidden="true" />
                <span>Simulate Transcript Revision</span>
              </button>
            </div>
          </div>

          {/* Day 7 / Week 4 Demo Mode Runner */}
          <DemoRunner
            onLoadEvents={(newEvents) => setEvents(newEvents)}
            onAddEvent={(newEvt) => setEvents((prev) => [...prev, newEvt])}
            onClearEvents={() => setEvents([])}
            onSimulateVoiceSpeaking={handleSimulateVoiceSpeaking}
            onExecuteStep={handleExecuteDemoStep}
            onResetDemo={handleResetDemo}
            onRunApprovalDemo={handleRunApprovalDemo}
            onRunFailureRecoveryDemo={handleRunFailureRecoveryDemo}
            totalSteps={6}
          />
        </>
      }
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
        {/* Week 3: Six-Stage Workflow Progress Pipeline */}
        <WorkflowProgress
          stages={workflowStages}
          sessionId={session.sessionId}
          isLiveMode={session.isLiveMode}
        />
        <TranscriptTimeline
          events={events}
          sessionId={session.sessionId}
          onClearEvents={() => setEvents([])}
          onApprovalDecision={handleApprovalDecision}
        />
      </div>

      {/* Week 3: Human Authorization Modal Dialog */}
      <ApprovalDialog
        isOpen={approvalDialogOpen}
        actionDetails={activeApproval}
        isLoading={approvalLoading}
        errorMessage={approvalError}
        onApprove={handleApproveFromDialog}
        onReject={handleRejectFromDialog}
        onClose={() => {
          if (!approvalLoading) {
            setApprovalDialogOpen(false);
          }
        }}
      />
    </AppShell>
  );
};

export default App;
