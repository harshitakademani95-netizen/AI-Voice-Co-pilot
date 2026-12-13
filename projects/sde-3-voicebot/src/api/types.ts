/**
 * AI Voice Co-Pilot - API Interface Types
 * Compliant with 04. API Specifications & Interface Contracts
 */

export type RiskLevel = 'A' | 'B' | 'C' | 'D';

export interface ApiStandardError {
  error: {
    code: 'INVALID_REQUEST' | 'PERMISSION_DENIED' | 'NOT_FOUND' | 'INTERNAL_ERROR' | 'TOOL_EXECUTION_FAILED' | 'MICROPHONE_DENIED';
    message: string;
    request_id: string;
  };
}

// 1. POST /api/v1/voice/transcribe
export interface TranscribeRequest {
  session_id: string;
  audio_data?: string; // base64 or mock blob
  format?: 'pcm' | 'wav' | 'webm';
  spoken_text?: string;
}

export interface TranscribeResponse {
  request_id: string;
  transcript: string;
  confidence: number;
  is_final: boolean;
  event_id?: string;
  audio_bytes_received?: number;
}

// 2. POST /api/v1/context
export interface ContextRequest {
  session_id: string;
  application: string;
  window_title?: string;
  visible_code?: string;
  user_query?: string;
  screen_summary?: string;
}

export interface ContextResponse {
  context_id: string;
  application: string;
  relevant_context: string;
  confidence_score: number;
  timestamp: string;
}

// 3. POST /api/v1/ai/chat
export interface ChatRequest {
  session_id: string;
  message: string;
  context_id?: string;
}

export interface ChatResponse {
  request_id: string;
  status: 'completed' | 'processing' | 'failed';
  response: string;
  requires_approval: boolean;
  approval_id?: string;
  risk_level?: RiskLevel;
  action_type?: string;
}

// 4. POST /api/v1/agent/plan
export interface AgentPlanStep {
  step_number: number;
  description: string;
  tool: string;
  parameters: Record<string, unknown>;
  risk_level: RiskLevel;
  requires_approval: boolean;
}

export interface AgentPlanRequest {
  session_id: string;
  user_request: string;
  context_id?: string;
}

export interface AgentPlanResponse {
  plan_id: string;
  goal: string;
  steps: AgentPlanStep[];
}

// 5. POST /api/v1/tools/execute
export interface ToolExecuteRequest {
  session_id: string;
  tool: string;
  parameters: Record<string, unknown>;
  approval_id?: string;
}

export interface ToolExecuteResponse {
  execution_id: string;
  tool: string;
  status: 'success' | 'failed';
  result: Record<string, unknown>;
  message: string;
}

// 6. POST /api/v1/approvals
export interface ApprovalRequest {
  session_id: string;
  approval_id: string;
  decision: 'approved' | 'rejected';
  user_notes?: string;
}

export interface ApprovalResponse {
  approval_id: string;
  status: 'confirmed';
  decision: 'approved' | 'rejected';
  timestamp: string;
}

// 7. GET /api/v1/sessions/{session_id}
export type SessionId = string;
export type SessionStatus = 'idle' | 'active' | 'paused' | 'ended';

export interface SessionInfoResponse {
  session_id: string;
  status: SessionStatus;
  created_at: string;
  turn_count: number;
  active_application?: string;
  duration_seconds: number;
}

// Live Backend Session Schemas (W5 Session Management)
export type BackendConnectionState = 'mock' | 'connecting' | 'connected' | 'reconnecting' | 'disconnected' | 'error';

export type BackendSessionState =
  | 'created'
  | 'active'
  | 'paused'
  | 'stopping'
  | 'completed'
  | 'failed'
  | 'expired';

export interface BackendSessionEvent {
  event_id: string;
  event_type: string;
  payload: Record<string, unknown>;
  timestamp: string;
}

export interface BackendSessionResponse {
  session_id: string;
  state: BackendSessionState;
  created_at: string;
  updated_at: string;
  metadata: Record<string, unknown>;
  events_count: number;
  events: BackendSessionEvent[];
}

export interface CreateSessionRequest {
  session_id?: string;
  metadata?: Record<string, unknown>;
}

export interface TransitionSessionRequest {
  to_state: BackendSessionState;
  reason?: string;
}

export interface SessionEventCreateRequest {
  event_type: string;
  payload: Record<string, unknown>;
}

export interface SessionListResponse {
  total: number;
  sessions: BackendSessionResponse[];
}

// Live Backend Event Stream Schemas (W1/W2 Audio and STT Event Streaming)
export interface STTStreamTelemetry {
  chunks_processed?: number;
  chunks_streamed?: number;
  events_processed?: number;
  duplicates_suppressed?: number;
  [key: string]: unknown;
}

export type STTStreamEvent =
  | {
      type: 'interim';
      text: string;
      confidence: number;
      start_time: number;
      end_time: number;
      event_id?: string;
      segment_id?: string;
      telemetry?: STTStreamTelemetry;
    }
  | {
      type: 'final';
      segment_id: string;
      text: string;
      confidence: number;
      start_time: number;
      end_time: number;
      event_id?: string;
      telemetry?: STTStreamTelemetry;
    }
  | {
      type: 'error_event';
      error: {
        code: string;
        message: string;
        retryable?: boolean;
      };
      telemetry?: STTStreamTelemetry;
    }
  | {
      type: 'done';
      telemetry?: STTStreamTelemetry;
    };

export interface AudioStreamChunk {
  sequence_id?: number;
  timestamp?: number;
  size_bytes?: number;
  duration_ms?: number;
  num_samples?: number;
  sample_rate?: number;
  channels?: number;
  encoding?: string;
  samples?: number[];
  done?: boolean;
}

export interface StreamSubscription {
  close: () => void;
}

export interface VoiceStreamOptions {
  fixture?: string;
  speed?: number;
  sessionId?: string;
  lastEventId?: string;
  maxRetries?: number;
  retryDelayMs?: number;
  onEvent: (event: STTStreamEvent) => void;
  onError?: (error: Error) => void;
  onReconnecting?: (attempt: number, maxRetries: number) => void;
  onReconnected?: () => void;
  onComplete?: () => void;
}

export interface SessionStreamOptions {
  lastEventId?: string;
  limit?: number;
  timeout?: number;
  live?: boolean;
  replayOnly?: boolean;
  maxRetries?: number;
  retryDelayMs?: number;
  onEvent: (event: BackendSessionEvent) => void;
  onError?: (error: Error) => void;
  onReconnecting?: (attempt: number, maxRetries: number) => void;
  onReconnected?: () => void;
  onComplete?: () => void;
}

// Week 3 Workflow Progress Types
export type WorkflowStageId =
  | 'audio'
  | 'transcription'
  | 'reasoning'
  | 'workflow_policy'
  | 'backend_processing'
  | 'frontend_ui_update';

export type WorkflowStageStatus = 'pending' | 'in_progress' | 'completed' | 'failed';

export interface WorkflowStage {
  id: WorkflowStageId;
  label: string;
  status: WorkflowStageStatus;
  durationMs?: number;
  error?: string;
  details?: string;
}

// Week 3 Approval Dialog & Safety Types
export interface ApprovalActionDetails {
  approval_id: string;
  session_id: string;
  tool_name: string;
  action_type?: string;
  risk_level: RiskLevel;
  target?: string;
  change_summary: string;
  parameters?: Record<string, unknown>;
  status?: 'pending' | 'approved' | 'rejected' | 'expired';
  created_at?: string;
}

// Week 3 Privacy Settings Types
export interface PrivacySettingsState {
  screenContextEnabled: boolean;
  audioRetentionPolicy: 'ephemeral' | 'session_only';
  redactSensitiveKeys: boolean;
  localOnlyProcessing: boolean;
}

/**
 * Validates whether an incoming unknown SSE payload conforms to STTStreamEvent.
 */
export function isSTTStreamEvent(data: unknown): data is STTStreamEvent {
  if (!data || typeof data !== 'object') return false;
  const obj = data as Record<string, unknown>;
  if (obj.type === 'done') return true;
  if (obj.type === 'error_event') {
    return Boolean(obj.error && typeof (obj.error as Record<string, unknown>).message === 'string');
  }
  if (obj.type === 'interim' || obj.type === 'final') {
    return typeof obj.text === 'string';
  }
  return false;
}

export interface AudioStreamOptions {
  sample_rate?: number;
  channels?: number;
  chunk_ms?: number;
  duration?: number;
  onChunk: (chunk: AudioStreamChunk) => void;
  onError?: (error: Error) => void;
  onComplete?: () => void;
}

// 8. GET /api/v1/health
export interface HealthResponse {
  status: 'ok' | 'degraded' | 'healthy';
  version: string;
  service: string;
  timestamp: string;
  mock_mode?: boolean;
}

// Frontend UX Types for Timeline and UI State
export type MicrophonePermissionState = 'prompt' | 'granted' | 'denied';
export type MicrophoneActivityState =
  | 'idle'
  | 'listening'
  | 'processing'
  | 'speaking'
  | 'muted'
  | 'paused'
  | 'unavailable';

export type ApplicationStatusState = 'online' | 'offline' | 'loading' | 'error';
export type ScreenContextStatus = 'disabled' | 'active' | 'loading' | 'unavailable' | 'denied';

export interface TimelineRevision {
  revision_number: number;
  timestamp: string;
  content: string;
  confidence?: number;
  reason?: string;
}

export type ContextSourceType =
  | 'user_voice'
  | 'active_app'
  | 'screen_context'
  | 'document_context'
  | 'conversation_history';

export interface ContextSourceInfo {
  id: ContextSourceType;
  label: string;
  description: string;
  active: boolean;
  lastUpdated?: string;
}

export interface AppContextData {
  activeApp: string;
  windowTitle: string;
  sessionId: string;
  screenContextEnabled: boolean;
  screenContextStatus: ScreenContextStatus;
  lastUpdated: string;
  freshnessState: 'fresh' | 'stale' | 'loading' | 'unavailable';
  details?: string;
  terminalOutput?: string;
  sources: ContextSourceInfo[];
  errorMessage?: string;
}

export type TimelineEventType =
  | 'user_voice'
  | 'system_context'
  | 'ai_thought'
  | 'ai_response'
  | 'agent_plan'
  | 'approval_request'
  | 'tool_execution'
  | 'voice_output'
  | 'system_notification';

export interface TimelineEvent {
  id: string;
  timestamp: string;
  type: TimelineEventType;
  actor: 'user' | 'assistant' | 'context_engine' | 'safety_gate' | 'tool';
  title: string;
  content: string;
  is_interim?: boolean;
  is_final?: boolean;
  segment_id?: string;
  is_revised?: boolean;
  revision_history?: TimelineRevision[];
  metadata?: {
    confidence?: number;
    risk_level?: RiskLevel;
    approval_id?: string;
    approval_status?: 'pending' | 'approved' | 'rejected';
    application?: string;
    window_title?: string;
    tool_name?: string;
    tool_params?: Record<string, unknown>;
    tool_result?: Record<string, unknown>;
    plan_steps?: AgentPlanStep[];
    duration_ms?: number;
    audio_duration_seconds?: number;
    [key: string]: unknown;
  };
}
