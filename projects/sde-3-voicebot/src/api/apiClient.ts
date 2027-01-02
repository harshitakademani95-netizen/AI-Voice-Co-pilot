import {
  TranscribeRequest,
  TranscribeResponse,
  ContextRequest,
  ContextResponse,
  ChatRequest,
  ChatResponse,
  AgentPlanRequest,
  AgentPlanResponse,
  ToolExecuteRequest,
  ToolExecuteResponse,
  ApprovalRequest,
  ApprovalResponse,
  SessionInfoResponse,
  HealthResponse,
  ApiStandardError,
  AudioCaptureIndicatorState,
  CaptureStateResponse,
} from './types';
import {
  MOCK_HEALTH_RESPONSE,
  MOCK_TRANSCRIBE_RESPONSE,
  MOCK_CONTEXT_RESPONSE,
  MOCK_PLAN_RESPONSE,
  MOCK_TOOL_EXECUTE_RESPONSE,
  getMockSessionResponse,
} from './mockResponses';

export class ApiClientError extends Error {
  code: ApiStandardError['error']['code'];
  requestId: string;
  statusCode: number;

  constructor(code: ApiStandardError['error']['code'], message: string, requestId: string, statusCode = 400) {
    super(message);
    this.name = 'ApiClientError';
    this.code = code;
    this.requestId = requestId;
    this.statusCode = statusCode;
  }

  toJSON(): ApiStandardError {
    return {
      error: {
        code: this.code,
        message: this.message,
        request_id: this.requestId,
      },
    };
  }
}

export interface ApiClientConfig {
  mockMode: boolean;
  baseUrl?: string;
  simulatedLatencyMs?: number;
  simulatedErrorCode?: ApiStandardError['error']['code'] | null;
}

export interface IApiClient {
  getMockMode(): boolean;
  transcribeAudio(req: TranscribeRequest): Promise<TranscribeResponse>;
  submitContext(req: ContextRequest): Promise<ContextResponse>;
  sendChatMessage(req: ChatRequest): Promise<ChatResponse>;
  generateAgentPlan(req: AgentPlanRequest): Promise<AgentPlanResponse>;
  executeTool(req: ToolExecuteRequest): Promise<ToolExecuteResponse>;
  submitApproval(req: ApprovalRequest): Promise<ApprovalResponse>;
  getSession(sessionId: string): Promise<SessionInfoResponse>;
  createSession(): Promise<SessionInfoResponse>;
  closeSession(sessionId: string): Promise<void>;
  getCaptureState(sessionId: string): Promise<CaptureStateResponse>;
  pauseAudioCapture(sessionId: string): Promise<CaptureStateResponse>;
  resumeAudioCapture(sessionId: string): Promise<CaptureStateResponse>;
  stopAudioCapture(sessionId: string): Promise<CaptureStateResponse>;
  checkHealth(): Promise<HealthResponse>;
  setMockLatency(ms: number): void;
  setSimulatedError(code: ApiStandardError['error']['code'] | null): void;
}

export class MockApiClient implements IApiClient {
  private config: ApiClientConfig;
  private mockCaptureStates: Record<string, AudioCaptureIndicatorState> = {};
  private pendingBackendSessionId: string | null = null;

  constructor(config: Partial<ApiClientConfig> = {}) {
    this.config = {
      mockMode: config.mockMode ?? true,
      baseUrl: config.baseUrl ?? 'http://localhost:8000',
      simulatedLatencyMs: config.simulatedLatencyMs ?? 80,
      simulatedErrorCode: config.simulatedErrorCode ?? null,
    };
  }

  public setMockLatency(ms: number): void {
    this.config.simulatedLatencyMs = Math.max(0, ms);
  }

  public setSimulatedError(code: ApiStandardError['error']['code'] | null): void {
    this.config.simulatedErrorCode = code;
  }

  public getMockMode(): boolean {
    return this.config.mockMode;
  }

  private async simulateNetwork(): Promise<void> {
    if (this.config.simulatedLatencyMs && this.config.simulatedLatencyMs > 0) {
      await new Promise((resolve) => setTimeout(resolve, this.config.simulatedLatencyMs));
    }

    if (this.config.simulatedErrorCode) {
      const code = this.config.simulatedErrorCode;
      const reqId = `err-${Date.now()}`;
      switch (code) {
        case 'INVALID_REQUEST':
          throw new ApiClientError('INVALID_REQUEST', 'The request is invalid.', reqId, 400);
        case 'PERMISSION_DENIED':
          throw new ApiClientError('PERMISSION_DENIED', 'Missing required permissions for this action.', reqId, 403);
        case 'NOT_FOUND':
          throw new ApiClientError('NOT_FOUND', 'Requested resource was not found.', reqId, 404);
        case 'TOOL_EXECUTION_FAILED':
          throw new ApiClientError('TOOL_EXECUTION_FAILED', 'Tool execution failed or was denied.', reqId, 422);
        default:
          throw new ApiClientError('INTERNAL_ERROR', 'An unexpected mock server error occurred.', reqId, 500);
      }
    }
  }

  public async checkHealth(): Promise<HealthResponse> {
    await this.simulateNetwork();
    return {
      ...MOCK_HEALTH_RESPONSE,
      timestamp: new Date().toISOString(),
    };
  }

  public async transcribeAudio(req: TranscribeRequest): Promise<TranscribeResponse> {
    if (!req.session_id) {
      throw new ApiClientError('INVALID_REQUEST', 'Session ID is required for audio transcription', 'req-err-transcribe', 400);
    }
    if (!this.config.mockMode && typeof fetch === 'function') {
      if (!req.audio_data) {
        throw new ApiClientError('INVALID_REQUEST', 'Audio data is required for live transcription', 'req-err-transcribe', 400);
      }
      const controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(), 120_000);
      let response: Response;
      try {
        response = await fetch(`${this.config.baseUrl}/api/v1/voice/transcribe`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            session_id: req.session_id,
            audio_data: req.audio_data,
            format: req.format ?? 'webm',
            language_code: 'en',
          }),
          signal: controller.signal,
        });
      } catch (error) {
        if (error instanceof DOMException && error.name === 'AbortError') {
          throw new ApiClientError('INTERNAL_ERROR', 'Speech transcription timed out.', `transcribe-${Date.now()}`, 504);
        }
        throw new ApiClientError('INTERNAL_ERROR', 'Could not reach the local transcription service.', `transcribe-${Date.now()}`, 503);
      } finally {
        clearTimeout(timeout);
      }
      if (!response.ok) {
        const payload = await response.json().catch(() => ({}));
        const message = typeof payload.detail === 'string' ? payload.detail : 'Speech transcription request failed.';
        throw new ApiClientError(response.status === 403 ? 'PERMISSION_DENIED' : 'INTERNAL_ERROR', message, `transcribe-${Date.now()}`, response.status);
      }
      const payload = await response.json();
      return {
        request_id: payload.request_id,
        transcript: payload.transcript,
        confidence: payload.confidence,
        is_final: payload.status === 'completed',
      } as TranscribeResponse;
    }
    await this.simulateNetwork();
    return {
      ...MOCK_TRANSCRIBE_RESPONSE,
      request_id: `req-transcribe-${Date.now()}`,
    };
  }

  public async submitContext(req: ContextRequest): Promise<ContextResponse> {
    if (!req.session_id || !req.application) {
      throw new ApiClientError('INVALID_REQUEST', 'session_id and application are mandatory', 'req-err-ctx', 400);
    }
    if (!this.config.mockMode && typeof fetch === 'function') {
      const response = await fetch(`${this.config.baseUrl}/api/v1/context`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(req),
      });
      if (!response.ok) {
        const payload = await response.json().catch(() => ({}));
        const message = typeof payload.detail === 'string' ? payload.detail : 'Context submission failed.';
        throw new ApiClientError(response.status === 403 ? 'PERMISSION_DENIED' : 'INTERNAL_ERROR', message, `context-${Date.now()}`, response.status);
      }
      const payload = await response.json();
      return { ...payload, application: payload.application ?? req.application } as ContextResponse;
    }
    await this.simulateNetwork();
    return {
      ...MOCK_CONTEXT_RESPONSE,
      application: req.application,
      context_id: `ctx-${Date.now()}`,
      relevant_context: req.visible_code
        ? `Application: ${req.application}. Window: ${req.window_title ?? 'Active'}. Code context: ${req.visible_code}`
        : MOCK_CONTEXT_RESPONSE.relevant_context,
      timestamp: new Date().toISOString(),
    };
  }

  public async sendChatMessage(req: ChatRequest): Promise<ChatResponse> {
    if (!req.session_id || !req.message) {
      throw new ApiClientError('INVALID_REQUEST', 'session_id and message are mandatory', 'req-err-chat', 400);
    }
    if (!this.config.mockMode && typeof fetch === 'function') {
      const response = await fetch(`${this.config.baseUrl}/api/v1/ai/chat`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(req),
      });
      if (!response.ok) {
        const payload = await response.json().catch(() => ({}));
        const message = typeof payload.detail === 'string' ? payload.detail : 'AI request failed.';
        throw new ApiClientError('INTERNAL_ERROR', message, `chat-${Date.now()}`, response.status);
      }
      return (await response.json()) as ChatResponse;
    }
    await this.simulateNetwork();

    const isSensitive = req.message.toLowerCase().includes('delete') || req.message.toLowerCase().includes('update');

    return {
      request_id: `req-chat-${Date.now()}`,
      status: 'completed',
      response: `[Mock AI Response to: "${req.message}"] I analyzed the context. The issue can be resolved with standard dependency configuration.`,
      requires_approval: isSensitive,
      approval_id: isSensitive ? `appr-${Date.now()}` : undefined,
    };
  }

  public async generateAgentPlan(req: AgentPlanRequest): Promise<AgentPlanResponse> {
    if (!req.session_id || !req.user_request) {
      throw new ApiClientError('INVALID_REQUEST', 'session_id and user_request are required', 'req-err-plan', 400);
    }
    await this.simulateNetwork();
    return {
      ...MOCK_PLAN_RESPONSE,
      plan_id: `plan-${Date.now()}`,
      goal: req.user_request,
    };
  }

  public async executeTool(req: ToolExecuteRequest): Promise<ToolExecuteResponse> {
    if (!req.session_id || !req.tool) {
      throw new ApiClientError('INVALID_REQUEST', 'session_id and tool are required', 'req-err-tool', 400);
    }
    await this.simulateNetwork();
    return {
      ...MOCK_TOOL_EXECUTE_RESPONSE,
      execution_id: `exec-${Date.now()}`,
      tool: req.tool,
      message: `Tool ${req.tool} executed successfully with mock parameters.`,
    };
  }

  public async submitApproval(req: ApprovalRequest): Promise<ApprovalResponse> {
    if (!req.session_id || !req.approval_id || !req.decision) {
      throw new ApiClientError('INVALID_REQUEST', 'session_id, approval_id and decision are required', 'req-err-approval', 400);
    }
    await this.simulateNetwork();
    return {
      approval_id: req.approval_id,
      status: 'confirmed',
      decision: req.decision,
      timestamp: new Date().toISOString(),
    };
  }

  public async getSession(sessionId: string): Promise<SessionInfoResponse> {
    if (!sessionId) {
      throw new ApiClientError('INVALID_REQUEST', 'session_id cannot be empty', 'req-err-session', 400);
    }
    if (!this.config.mockMode && typeof fetch === 'function') {
      const response = await fetch(`${this.config.baseUrl}/api/v1/sessions/${encodeURIComponent(sessionId)}`);
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new ApiClientError(response.status === 404 ? 'NOT_FOUND' : 'INTERNAL_ERROR', 'Could not retrieve session.', `session-${Date.now()}`, response.status);
      }
      const status = ['expired', 'completed', 'failed'].includes(payload.state) ? 'ended' : payload.state === 'paused' ? 'paused' : 'active';
      return { session_id: payload.session_id, status, created_at: payload.created_at, turn_count: payload.events_count ?? 0, active_application: payload.metadata?.application, duration_seconds: 0 };
    }
    await this.simulateNetwork();
    return getMockSessionResponse(sessionId);
  }

  public async createSession(): Promise<SessionInfoResponse> {
    if (this.config.mockMode || typeof fetch !== 'function') {
      await this.simulateNetwork();
      return getMockSessionResponse(`session-${Math.floor(100 + Math.random() * 900)}`);
    }
    if (!this.pendingBackendSessionId) {
      const token = typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
        ? crypto.randomUUID()
        : `${Date.now()}-${Math.random().toString(16).slice(2)}`;
      this.pendingBackendSessionId = `audio-${token}`;
    }
    const sessionId = this.pendingBackendSessionId;
    let response = await fetch(`${this.config.baseUrl}/api/v1/sessions`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: sessionId, metadata: { application: 'VS Code', client: 'ai-voice-copilot' } }),
    });
    let payload = await response.json().catch(() => ({}));
    if (response.status === 409) {
      response = await fetch(`${this.config.baseUrl}/api/v1/sessions/${encodeURIComponent(sessionId)}`);
      payload = await response.json().catch(() => ({}));
    }
    if (!response.ok) {
      throw new ApiClientError(response.status === 409 ? 'INVALID_REQUEST' : 'INTERNAL_ERROR', 'Could not create an audio session.', `session-${Date.now()}`, response.status);
    }
    if (payload.state === 'expired' || payload.state === 'completed' || payload.state === 'failed') {
      this.pendingBackendSessionId = null;
      throw new ApiClientError('NOT_FOUND', 'The backend session has expired or ended. Start a new session.', `session-${Date.now()}`, 410);
    }
    if (payload.state !== 'active') {
      const activate = await fetch(`${this.config.baseUrl}/api/v1/sessions/${encodeURIComponent(payload.session_id)}/transition`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ to_state: 'active', reason: 'Audio capture session started' }),
      });
      if (!activate.ok) {
        const current = await fetch(`${this.config.baseUrl}/api/v1/sessions/${encodeURIComponent(payload.session_id)}`);
        const currentPayload = await current.json().catch(() => ({}));
        if (!current.ok || currentPayload.state !== 'active') {
          throw new ApiClientError('INTERNAL_ERROR', 'Session was created but could not be activated.', `session-${Date.now()}`, activate.status);
        }
        payload = currentPayload;
      }
    }
    this.pendingBackendSessionId = null;
    return { session_id: payload.session_id, status: 'active', created_at: payload.created_at, turn_count: payload.events_count ?? 0, active_application: payload.metadata?.application, duration_seconds: 0 };
  }

  public async closeSession(sessionId: string): Promise<void> {
    if (!sessionId || this.config.mockMode || typeof fetch !== 'function') return;
    const current = await this.getSession(sessionId);
    if (current.status === 'ended') return;
    const transition = async (to_state: 'stopping' | 'completed') => fetch(`${this.config.baseUrl}/api/v1/sessions/${encodeURIComponent(sessionId)}/transition`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ to_state, reason: 'Audio session ended by user' }),
    });
    if (current.status === 'paused') {
      const stopping = await transition('stopping');
      if (!stopping.ok) throw new ApiClientError('INTERNAL_ERROR', 'Could not stop the paused backend session.', `session-${Date.now()}`, stopping.status);
    }
    const completed = await transition('completed');
    if (!completed.ok) throw new ApiClientError('INTERNAL_ERROR', 'Could not complete the backend session.', `session-${Date.now()}`, completed.status);
  }

  public async getCaptureState(sessionId: string): Promise<CaptureStateResponse> {
    if (!sessionId) {
      throw new ApiClientError('INVALID_REQUEST', 'session_id cannot be empty', 'req-err-capture', 400);
    }
    if (!this.config.mockMode && typeof fetch === 'function') {
      const resp = await fetch(`${this.config.baseUrl}/api/v1/sessions/${encodeURIComponent(sessionId)}/audio/capture-state`);
      if (resp.ok) {
        return (await resp.json()) as CaptureStateResponse;
      }
    }
    await this.simulateNetwork();
    const state = this.mockCaptureStates[sessionId] ?? 'STOPPED';
    return {
      session_id: sessionId,
      capture_state: state,
      lifecycle_state: state === 'RECORDING' ? 'RUNNING' : state === 'PAUSED' ? 'PAUSED' : 'STOPPED',
      is_capturing: state === 'RECORDING',
      device_connected: true,
      has_error: false,
      error_code: null,
    };
  }

  public async pauseAudioCapture(sessionId: string): Promise<CaptureStateResponse> {
    if (!this.config.mockMode && typeof fetch === 'function') {
      await fetch(`${this.config.baseUrl}/api/v1/sessions/${encodeURIComponent(sessionId)}/audio/pause`, { method: 'POST' });
    } else {
      await this.simulateNetwork();
      this.mockCaptureStates[sessionId] = 'PAUSED';
    }
    return this.getCaptureState(sessionId);
  }

  public async resumeAudioCapture(sessionId: string): Promise<CaptureStateResponse> {
    if (!this.config.mockMode && typeof fetch === 'function') {
      await fetch(`${this.config.baseUrl}/api/v1/sessions/${encodeURIComponent(sessionId)}/audio/resume`, { method: 'POST' });
    } else {
      await this.simulateNetwork();
      this.mockCaptureStates[sessionId] = 'RECORDING';
    }
    return this.getCaptureState(sessionId);
  }

  public async stopAudioCapture(sessionId: string): Promise<CaptureStateResponse> {
    if (!this.config.mockMode && typeof fetch === 'function') {
      await fetch(`${this.config.baseUrl}/api/v1/sessions/${encodeURIComponent(sessionId)}/audio/stop`, { method: 'POST' });
    } else {
      await this.simulateNetwork();
      this.mockCaptureStates[sessionId] = 'STOPPED';
    }
    return this.getCaptureState(sessionId);
  }
}

// Export singleton instance initialized in Mock Mode as required
const configuredMockMode = import.meta.env.VITE_MOCK_MODE !== 'false';
const configuredBaseUrl = import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000';
export const apiClient = new MockApiClient({ mockMode: configuredMockMode, baseUrl: configuredBaseUrl });
