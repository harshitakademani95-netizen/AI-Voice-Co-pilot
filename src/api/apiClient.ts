import type {
  SessionId,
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
  BackendSessionState,
  BackendSessionEvent,
  BackendSessionResponse,
  CreateSessionRequest,
  TransitionSessionRequest,
  SessionEventCreateRequest,
  SessionListResponse,
  StreamSubscription,
  VoiceStreamOptions,
  SessionStreamOptions,
  AudioStreamOptions,
  ApprovalActionDetails,
  RiskLevel,
} from './types';
import { isSTTStreamEvent } from './types';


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
  transcribeAudio(req: TranscribeRequest): Promise<TranscribeResponse>;
  submitContext(req: ContextRequest): Promise<ContextResponse>;
  sendChatMessage(req: ChatRequest): Promise<ChatResponse>;
  generateAgentPlan(req: AgentPlanRequest): Promise<AgentPlanResponse>;
  executeTool(req: ToolExecuteRequest): Promise<ToolExecuteResponse>;
  submitApproval(req: ApprovalRequest): Promise<ApprovalResponse>;
  getSession(sessionId: SessionId): Promise<SessionInfoResponse>;
  checkHealth(): Promise<HealthResponse>;
  setMockLatency(ms: number): void;
  setSimulatedError(code: ApiStandardError['error']['code'] | null): void;
  setMockMode(mock: boolean): void;
  getMockMode(): boolean;
  setBaseUrl(url: string): void;
  getBaseUrl(): string;
  createSession(req?: CreateSessionRequest): Promise<BackendSessionResponse>;
  getBackendSession(sessionId: SessionId): Promise<BackendSessionResponse>;
  transitionSession(sessionId: SessionId, req: TransitionSessionRequest): Promise<BackendSessionResponse>;
  recordSessionEvent(sessionId: SessionId, req: SessionEventCreateRequest): Promise<BackendSessionEvent>;
  listSessions(state?: BackendSessionState): Promise<SessionListResponse>;
  subscribeVoiceStream(options: VoiceStreamOptions): StreamSubscription;
  subscribeAudioStream(options: AudioStreamOptions): StreamSubscription;
  subscribeSessionEvents(sessionId: SessionId, options: SessionStreamOptions): StreamSubscription;
  createApprovalRequest(req: {
    session_id: string;
    tool_name: string;
    risk_level: RiskLevel;
    parameters?: Record<string, unknown>;
    change_summary?: string;
    target?: string;
  }): Promise<ApprovalActionDetails>;
  getApproval(approvalId: string): Promise<ApprovalActionDetails>;
  isApprovalRejected(approvalId: string): boolean;
}

export class MockApiClient implements IApiClient {
  private config: ApiClientConfig;
  private mockSessions: Map<string, BackendSessionResponse> = new Map();
  private rejectedApprovals: Set<string> = new Set();
  private approvedApprovals: Set<string> = new Set();
  private executedApprovals: Set<string> = new Set();
  private mockApprovalRecords: Map<string, ApprovalActionDetails> = new Map();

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

  public setMockMode(mock: boolean): void {
    this.config.mockMode = mock;
  }

  public getMockMode(): boolean {
    return this.config.mockMode;
  }

  public setBaseUrl(url: string): void {
    this.config.baseUrl = url;
  }

  public getBaseUrl(): string {
    return this.config.baseUrl ?? 'http://localhost:8000';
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

  public async checkHealth(forceLiveProbe = false): Promise<HealthResponse> {
    if ((!this.config.mockMode || forceLiveProbe) && typeof fetch !== 'undefined') {
      try {
        let res: Response | null = null;
        try {
          res = await fetch(`${this.getBaseUrl()}/api/v1/health`);
        } catch {
          res = null;
        }

        if ((!res || !res.ok) && typeof window !== 'undefined') {
          const candidates = [
            { base: '', url: '/api/v1/health' },
            { base: 'http://127.0.0.1:8000', url: 'http://127.0.0.1:8000/api/v1/health' },
            { base: 'http://localhost:8000', url: 'http://localhost:8000/api/v1/health' },
          ];
          for (const candidate of candidates) {
            try {
              const probe = await fetch(candidate.url);
              if (probe && probe.ok) {
                res = probe;
                this.setBaseUrl(candidate.base);
                break;
              }
            } catch {
              // Continue probing fallback URLs
            }
          }
        }

        if (!res || !res.ok) {
          throw new ApiClientError(
            'INTERNAL_ERROR',
            `Backend health check failed with HTTP ${res ? res.status : 'No response'}`,
            `req-health-${Date.now()}`,
            res ? res.status : 503
          );
        }
        const data = await res.json();
        return {
          status: data.status === 'healthy' || data.status === 'ok' ? 'ok' : 'degraded',
          version: data.version || '1.0.0',
          service: data.service || 'AI Voice Co-Pilot Live Backend',
          timestamp: new Date().toISOString(),
        };
      } catch (err) {
        if (err instanceof ApiClientError) throw err;
        throw new ApiClientError(
          'INTERNAL_ERROR',
          `Backend server unreachable at ${this.getBaseUrl() || 'local proxy'}: ${(err as Error).message}`,
          `req-health-err-${Date.now()}`,
          503
        );
      }
    }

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
    if (!this.config.mockMode && typeof fetch !== 'undefined') {
      try {
        const res = await fetch(`${this.getBaseUrl()}/api/v1/voice/transcribe`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(req),
        });
        if (!res.ok) {
          const errData = await res.json().catch(() => ({}));
          throw new ApiClientError(
            errData.error?.code || 'INTERNAL_ERROR',
            errData.error?.message || `Voice transcription failed with HTTP ${res.status}`,
            errData.error?.request_id || `req-stt-err-${Date.now()}`,
            res.status
          );
        }
        return await res.json();
      } catch (err) {
        if (err instanceof ApiClientError) throw err;
        throw new ApiClientError('INTERNAL_ERROR', (err as Error).message, `req-stt-err-${Date.now()}`, 500);
      }
    }

    await this.simulateNetwork();
    return {
      ...MOCK_TRANSCRIBE_RESPONSE,
      transcript: req.spoken_text?.trim() || MOCK_TRANSCRIBE_RESPONSE.transcript,
      request_id: `req-transcribe-${Date.now()}`,
    };
  }

  public async submitContext(req: ContextRequest): Promise<ContextResponse> {
    if (!req.session_id || !req.application) {
      throw new ApiClientError('INVALID_REQUEST', 'session_id and application are mandatory', 'req-err-ctx', 400);
    }
    if (!this.config.mockMode && typeof fetch !== 'undefined') {
      try {
        const res = await fetch(`${this.getBaseUrl()}/api/v1/context`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(req),
        });
        if (!res.ok) {
          const errData = await res.json().catch(() => ({}));
          throw new ApiClientError(
            errData.error?.code || 'INTERNAL_ERROR',
            errData.error?.message || `Context submission failed with HTTP ${res.status}`,
            errData.error?.request_id || `req-ctx-err-${Date.now()}`,
            res.status
          );
        }
        return await res.json();
      } catch (err) {
        if (err instanceof ApiClientError) throw err;
        throw new ApiClientError('INTERNAL_ERROR', (err as Error).message, `req-ctx-err-${Date.now()}`, 500);
      }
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
    if (!this.config.mockMode && typeof fetch !== 'undefined') {
      try {
        const res = await fetch(`${this.getBaseUrl()}/api/v1/ai/chat`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(req),
        });
        if (!res.ok) {
          const errData = await res.json().catch(() => ({}));
          throw new ApiClientError(
            errData.error?.code || 'INTERNAL_ERROR',
            errData.error?.message || `AI reasoning failed with HTTP ${res.status}`,
            errData.error?.request_id || `req-chat-err-${Date.now()}`,
            res.status
          );
        }
        return await res.json();
      } catch (err) {
        if (err instanceof ApiClientError) throw err;
        throw new ApiClientError('INTERNAL_ERROR', (err as Error).message, `req-chat-err-${Date.now()}`, 500);
      }
    }

    await this.simulateNetwork();

    const isSensitive = req.message.toLowerCase().includes('delete') || req.message.toLowerCase().includes('update');
    const approvalId = isSensitive ? `appr-${Date.now()}` : undefined;
    if (isSensitive && approvalId) {
      const actionType = req.message.toLowerCase().includes('delete') ? 'delete_files' : 'write_file';
      this.mockApprovalRecords.set(approvalId, {
        approval_id: approvalId,
        session_id: req.session_id,
        tool_name: actionType,
        action_type: actionType,
        risk_level: req.message.toLowerCase().includes('delete') ? 'D' : 'C',
        parameters: { query: req.message, context_id: req.context_id },
        change_summary: `Requested execution of ${actionType}`,
        status: 'pending',
        created_at: new Date().toISOString(),
      });
    }

    return {
      request_id: `req-chat-${Date.now()}`,
      status: 'completed',
      response: `[Mock AI Response to: "${req.message}"] I analyzed the context. The issue can be resolved with standard dependency configuration.`,
      requires_approval: isSensitive,
      approval_id: approvalId,
      risk_level: isSensitive ? (req.message.toLowerCase().includes('delete') ? 'D' : 'C') : 'A',
      action_type: isSensitive ? (req.message.toLowerCase().includes('delete') ? 'delete_files' : 'write_file') : undefined,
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

    // Critical Safety Gate: Check if action/approval was explicitly rejected
    if (req.approval_id && this.rejectedApprovals.has(req.approval_id)) {
      throw new ApiClientError(
        'PERMISSION_DENIED',
        `Cannot execute action '${req.tool}': action was rejected by user. Safety policy enforced; tool execution blocked.`,
        'req-err-rejected-blocked',
        403
      );
    }

    // Critical Safety Gate: Prevent duplicate execution of the same approval token
    if (req.approval_id && this.executedApprovals.has(req.approval_id)) {
      throw new ApiClientError(
        'INVALID_REQUEST',
        `Duplicate execution prevented: approval '${req.approval_id}' has already been executed.`,
        'req-err-duplicate-exec',
        409
      );
    }

    if (!this.config.mockMode && typeof fetch !== 'undefined') {
      try {
        const res = await fetch(`${this.getBaseUrl()}/api/v1/tools/execute`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            session_id: req.session_id,
            tool_name: req.tool,
            parameters: req.parameters || {},
            approval_id: req.approval_id,
          }),
        });

        if (!res.ok) {
          const errData = await res.json().catch(() => ({}));
          throw new ApiClientError(
            res.status === 403 ? 'PERMISSION_DENIED' : res.status === 409 ? 'INVALID_REQUEST' : 'TOOL_EXECUTION_FAILED',
            errData.detail || errData.message || `Execution of tool '${req.tool}' failed`,
            'req-err-tool-exec',
            res.status
          );
        }

        const data = await res.json();
        if (req.approval_id) {
          this.executedApprovals.add(req.approval_id);
        }
        return {
          execution_id: data.execution_id || `exec-${Date.now()}`,
          status: 'success',
          tool: req.tool,
          result: data.result || {},
          message: data.message || `Tool '${req.tool}' executed successfully.`,
        };
      } catch (err) {
        if (err instanceof ApiClientError) throw err;
        throw new ApiClientError(
          'TOOL_EXECUTION_FAILED',
          err instanceof Error ? err.message : `Failed to execute tool '${req.tool}' on backend`,
          'req-err-tool-internal',
          500
        );
      }
    }

    await this.simulateNetwork();
    if (req.approval_id) {
      this.executedApprovals.add(req.approval_id);
    }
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

    if (!this.config.mockMode && typeof fetch !== 'undefined') {
      // Safety-first: record rejection locally immediately so network failure never permits execution
      if (req.decision === 'rejected') {
        this.rejectedApprovals.add(req.approval_id);
        this.approvedApprovals.delete(req.approval_id);
      }
      try {
        const endpoint = req.decision === 'approved' ? 'approve' : 'reject';
        const bodyPayload =
          req.decision === 'approved'
            ? { user_id: 'user' }
            : { user_id: 'user', reason: req.user_notes || 'User rejected action via safety dialog' };

        const res = await fetch(`${this.getBaseUrl()}/api/v1/approvals/${encodeURIComponent(req.approval_id)}/${endpoint}`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(bodyPayload),
        });

        if (!res.ok) {
          const errData = await res.json().catch(() => ({}));
          throw new ApiClientError(
            'INVALID_REQUEST',
            errData.detail || errData.message || `Approval ${endpoint} failed`,
            'req-err-approval',
            res.status
          );
        }

        if (req.decision === 'rejected') {
          this.rejectedApprovals.add(req.approval_id);
          this.approvedApprovals.delete(req.approval_id);
        } else {
          this.approvedApprovals.add(req.approval_id);
          this.rejectedApprovals.delete(req.approval_id);
        }

        return {
          approval_id: req.approval_id,
          status: 'confirmed',
          decision: req.decision,
          timestamp: new Date().toISOString(),
        };
      } catch (err) {
        if (err instanceof ApiClientError) throw err;
        throw new ApiClientError(
          'INTERNAL_ERROR',
          err instanceof Error ? err.message : 'Failed to submit approval to backend',
          'req-err-approval-internal',
          500
        );
      }
    }

    await this.simulateNetwork();
    if (req.decision === 'rejected') {
      this.rejectedApprovals.add(req.approval_id);
      this.approvedApprovals.delete(req.approval_id);
      const rec = this.mockApprovalRecords.get(req.approval_id);
      if (rec) rec.status = 'rejected';
    } else {
      this.approvedApprovals.add(req.approval_id);
      this.rejectedApprovals.delete(req.approval_id);
      const rec = this.mockApprovalRecords.get(req.approval_id);
      if (rec) rec.status = 'approved';
    }

    return {
      approval_id: req.approval_id,
      status: 'confirmed',
      decision: req.decision,
      timestamp: new Date().toISOString(),
    };
  }

  public isApprovalRejected(approvalId: string): boolean {
    return this.rejectedApprovals.has(approvalId);
  }

  public async createApprovalRequest(req: {
    session_id: string;
    tool_name: string;
    risk_level: RiskLevel;
    parameters?: Record<string, unknown>;
    change_summary?: string;
    target?: string;
  }): Promise<ApprovalActionDetails> {
    if (!this.config.mockMode && typeof fetch !== 'undefined') {
      try {
        const res = await fetch(`${this.getBaseUrl()}/api/v1/approvals/request`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            session_id: req.session_id,
            action_type: req.tool_name,
            risk_level: req.risk_level,
            parameters: req.parameters || {},
          }),
        });
        if (!res.ok) {
          const err = await res.json().catch(() => ({}));
          throw new ApiClientError('INVALID_REQUEST', err.detail || 'Failed to create approval request', 'req-appr-req-fail', res.status);
        }
        const data = await res.json();
        return {
          approval_id: data.approval_id,
          session_id: data.session_id,
          tool_name: data.action_type,
          action_type: data.action_type,
          risk_level: data.risk_level,
          parameters: data.parameters,
          change_summary: req.change_summary || `Requested execution of ${req.tool_name}`,
          target: req.target,
          status: data.status,
          created_at: data.created_at,
        };
      } catch (err) {
        if (err instanceof ApiClientError) throw err;
      }
    }

    const approvalId = `appr-${Math.floor(1000 + Math.random() * 9000)}`;
    const record: ApprovalActionDetails = {
      approval_id: approvalId,
      session_id: req.session_id,
      tool_name: req.tool_name,
      action_type: req.tool_name,
      risk_level: req.risk_level,
      parameters: req.parameters || {},
      change_summary: req.change_summary || `Execution of ${req.tool_name}`,
      target: req.target,
      status: 'pending',
      created_at: new Date().toISOString(),
    };
    this.mockApprovalRecords.set(approvalId, record);
    return record;
  }

  public async getApproval(approvalId: string): Promise<ApprovalActionDetails> {
    if (!this.config.mockMode && typeof fetch !== 'undefined') {
      try {
        const res = await fetch(`${this.getBaseUrl()}/api/v1/approvals/${encodeURIComponent(approvalId)}`);
        if (res.ok) {
          const data = await res.json();
          const enforcedStatus = this.rejectedApprovals.has(approvalId) ? 'rejected' : data.status;
          return {
            approval_id: data.approval_id,
            session_id: data.session_id,
            tool_name: data.action_type,
            action_type: data.action_type,
            risk_level: data.risk_level,
            parameters: data.parameters,
            change_summary: `Execution of ${data.action_type}`,
            status: enforcedStatus,
            created_at: data.created_at,
          };
        }
      } catch {
        // Fallback to local
      }
    }

    const existing = this.mockApprovalRecords.get(approvalId);
    if (existing) {
      return {
        ...existing,
        status: this.rejectedApprovals.has(approvalId) ? 'rejected' : existing.status,
      };
    }
    return {
      approval_id: approvalId,
      session_id: 'session-001',
      tool_name: 'controlled_file_ops',
      risk_level: 'C',
      change_summary: 'Controlled modification to project dependencies',
      status: this.rejectedApprovals.has(approvalId) ? 'rejected' : this.approvedApprovals.has(approvalId) ? 'approved' : 'pending',
    };
  }

  public async getSession(sessionId: string): Promise<SessionInfoResponse> {
    if (!sessionId) {
      throw new ApiClientError('INVALID_REQUEST', 'session_id cannot be empty', 'req-err-session', 400);
    }
    await this.simulateNetwork();
    return getMockSessionResponse(sessionId);
  }

  // --- Live & Mock Backend Session Integration (W5 Workstream) ---

  public async createSession(req?: CreateSessionRequest): Promise<BackendSessionResponse> {
    if (!this.config.mockMode && typeof fetch !== 'undefined') {
      try {
        const res = await fetch(`${this.getBaseUrl()}/api/v1/sessions`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(req || {}),
        });
        if (!res.ok) {
          const errData = await res.json().catch(() => ({}));
          throw new ApiClientError(
            errData.error?.code || 'INTERNAL_ERROR',
            errData.error?.message || `Failed to create session: HTTP ${res.status}`,
            errData.error?.request_id || `req-create-${Date.now()}`,
            res.status
          );
        }
        return await res.json();
      } catch (err) {
        if (err instanceof ApiClientError) throw err;
        throw new ApiClientError('INTERNAL_ERROR', (err as Error).message, `req-err-${Date.now()}`, 500);
      }
    }

    // Mock Mode in-memory session initialization
    await this.simulateNetwork();
    const sid = req?.session_id?.trim() || `session-${Math.floor(100 + Math.random() * 900)}`;
    if (this.mockSessions.has(sid)) {
      throw new ApiClientError('INVALID_REQUEST', `Session with ID '${sid}' already exists.`, `req-err-${Date.now()}`, 409);
    }
    const nowIso = new Date().toISOString();
    const newSession: BackendSessionResponse = {
      session_id: sid,
      state: 'created',
      created_at: nowIso,
      updated_at: nowIso,
      metadata: req?.metadata || { client: 'w6-frontend-mock' },
      events_count: 1,
      events: [
        {
          event_id: `evt-${Date.now()}-created`,
          event_type: 'session_created',
          payload: { initial_state: 'created' },
          timestamp: nowIso,
        },
      ],
    };
    this.mockSessions.set(sid, newSession);
    return newSession;
  }

  public async getBackendSession(sessionId: string): Promise<BackendSessionResponse> {
    if (!sessionId) {
      throw new ApiClientError('INVALID_REQUEST', 'session_id cannot be empty', 'req-err-session', 400);
    }
    if (!this.config.mockMode && typeof fetch !== 'undefined') {
      try {
        const res = await fetch(`${this.getBaseUrl()}/api/v1/sessions/${encodeURIComponent(sessionId)}`);
        if (!res.ok) {
          const errData = await res.json().catch(() => ({}));
          throw new ApiClientError(
            errData.error?.code || 'NOT_FOUND',
            errData.error?.message || `Session not found: ${sessionId}`,
            errData.error?.request_id || `req-get-${Date.now()}`,
            res.status
          );
        }
        return await res.json();
      } catch (err) {
        if (err instanceof ApiClientError) throw err;
        throw new ApiClientError('INTERNAL_ERROR', (err as Error).message, `req-err-${Date.now()}`, 500);
      }
    }

    await this.simulateNetwork();
    const existing = this.mockSessions.get(sessionId);
    if (!existing) {
      const defaultSession: BackendSessionResponse = {
        session_id: sessionId,
        state: 'active',
        created_at: new Date(Date.now() - 1000 * 60 * 5).toISOString(),
        updated_at: new Date().toISOString(),
        metadata: { client: 'w6-frontend-mock' },
        events_count: 2,
        events: [
          {
            event_id: `evt-${sessionId}-created`,
            event_type: 'session_created',
            payload: { initial_state: 'created' },
            timestamp: new Date(Date.now() - 1000 * 60 * 5).toISOString(),
          },
          {
            event_id: `evt-${sessionId}-active`,
            event_type: 'state_transition',
            payload: { from_state: 'created', to_state: 'active' },
            timestamp: new Date(Date.now() - 1000 * 60 * 4).toISOString(),
          },
        ],
      };
      this.mockSessions.set(sessionId, defaultSession);
      return defaultSession;
    }
    return existing;
  }

  public async transitionSession(sessionId: string, req: TransitionSessionRequest): Promise<BackendSessionResponse> {
    if (!sessionId) {
      throw new ApiClientError('INVALID_REQUEST', 'session_id cannot be empty', 'req-err-trans', 400);
    }
    if (!this.config.mockMode && typeof fetch !== 'undefined') {
      try {
        const res = await fetch(`${this.getBaseUrl()}/api/v1/sessions/${encodeURIComponent(sessionId)}/transition`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(req),
        });
        if (!res.ok) {
          const errData = await res.json().catch(() => ({}));
          throw new ApiClientError(
            errData.error?.code || 'INVALID_REQUEST',
            errData.error?.message || `State transition failed to ${req.to_state}`,
            errData.error?.request_id || `req-trans-${Date.now()}`,
            res.status
          );
        }
        return await res.json();
      } catch (err) {
        if (err instanceof ApiClientError) throw err;
        throw new ApiClientError('INTERNAL_ERROR', (err as Error).message, `req-err-${Date.now()}`, 500);
      }
    }

    await this.simulateNetwork();
    const session = await this.getBackendSession(sessionId);
    const currentState = session.state;
    if (currentState === req.to_state) {
      throw new ApiClientError(
        'INVALID_REQUEST',
        `Session is already in state '${currentState}'.`,
        `req-err-${Date.now()}`,
        409
      );
    }

    const allowedTransitions: Record<BackendSessionState, BackendSessionState[]> = {
      created: ['active', 'failed', 'expired'],
      active: ['paused', 'stopping', 'completed', 'failed', 'expired'],
      paused: ['active', 'stopping', 'failed', 'expired'],
      stopping: ['completed', 'failed'],
      completed: [],
      failed: [],
      expired: [],
    };

    if (!allowedTransitions[currentState]?.includes(req.to_state)) {
      throw new ApiClientError(
        'INVALID_REQUEST',
        `Illegal transition from '${currentState}' to '${req.to_state}'.`,
        `req-err-${Date.now()}`,
        409
      );
    }

    const nowIso = new Date().toISOString();
    session.state = req.to_state;
    session.updated_at = nowIso;
    session.events.push({
      event_id: `evt-${Date.now()}-transition`,
      event_type: 'state_transition',
      payload: { from_state: currentState, to_state: req.to_state, reason: req.reason },
      timestamp: nowIso,
    });
    session.events_count = session.events.length;
    this.mockSessions.set(sessionId, session);
    return session;
  }

  public async recordSessionEvent(sessionId: string, req: SessionEventCreateRequest): Promise<BackendSessionEvent> {
    if (!sessionId || !req.event_type) {
      throw new ApiClientError('INVALID_REQUEST', 'session_id and event_type are required', 'req-err-evt', 400);
    }
    if (!this.config.mockMode && typeof fetch !== 'undefined') {
      try {
        const res = await fetch(`${this.getBaseUrl()}/api/v1/sessions/${encodeURIComponent(sessionId)}/events`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(req),
        });
        if (!res.ok) {
          const errData = await res.json().catch(() => ({}));
          throw new ApiClientError(
            errData.error?.code || 'INVALID_REQUEST',
            errData.error?.message || 'Failed to record event in session',
            errData.error?.request_id || `req-evt-${Date.now()}`,
            res.status
          );
        }
        return await res.json();
      } catch (err) {
        if (err instanceof ApiClientError) throw err;
        throw new ApiClientError('INTERNAL_ERROR', (err as Error).message, `req-err-${Date.now()}`, 500);
      }
    }

    await this.simulateNetwork();
    const session = await this.getBackendSession(sessionId);
    const nowIso = new Date().toISOString();
    const newEvt: BackendSessionEvent = {
      event_id: `evt-${Date.now()}-${session.events.length + 1}`,
      event_type: req.event_type,
      payload: req.payload || {},
      timestamp: nowIso,
    };
    session.events.push(newEvt);
    session.events_count = session.events.length;
    session.updated_at = nowIso;
    this.mockSessions.set(sessionId, session);
    return newEvt;
  }

  public async listSessions(state?: BackendSessionState): Promise<SessionListResponse> {
    if (!this.config.mockMode && typeof fetch !== 'undefined') {
      try {
        const url = `${this.getBaseUrl()}/api/v1/sessions${state ? `?state=${encodeURIComponent(state)}` : ''}`;
        const res = await fetch(url);
        if (!res.ok) {
          throw new ApiClientError('INTERNAL_ERROR', `Failed to list sessions: HTTP ${res.status}`, `req-list-${Date.now()}`, res.status);
        }
        return await res.json();
      } catch (err) {
        if (err instanceof ApiClientError) throw err;
        throw new ApiClientError('INTERNAL_ERROR', (err as Error).message, `req-err-${Date.now()}`, 500);
      }
    }

    await this.simulateNetwork();
    let sessions = Array.from(this.mockSessions.values());
    if (state) {
      sessions = sessions.filter((s) => s.state === state);
    }
    return {
      total: sessions.length,
      sessions,
    };
  }

  // --- Backend Event Stream Subscriptions (SSE / Streams) ---

  public subscribeVoiceStream(options: VoiceStreamOptions): StreamSubscription {
    const fixture = options.fixture || 'A';
    const speed = options.speed ?? 80;
    const sessionQuery = options.sessionId ? `&session_id=${encodeURIComponent(options.sessionId)}` : '';
    const maxRetries = options.maxRetries ?? 3;
    const retryDelayMs = options.retryDelayMs ?? 1000;
    let isClosed = false;
    let reconnectAttempts = 0;
    let hasDisconnected = false;
    let activeEvtSource: EventSource | null = null;
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
    let currentLastEventId: string | undefined = options.lastEventId;
    const seenEventIds = new Set<string>();

    const connectLive = () => {
      if (isClosed) return;
      if (reconnectTimer) {
        clearTimeout(reconnectTimer);
        reconnectTimer = null;
      }
      if (activeEvtSource) {
        activeEvtSource.close();
        activeEvtSource = null;
      }

      const lastIdQuery = currentLastEventId ? `&last_event_id=${encodeURIComponent(currentLastEventId)}` : '';
      const streamUrl = `${this.getBaseUrl()}/api/v1/voice/stream?fixture=${encodeURIComponent(fixture)}&speed=${speed}${sessionQuery}${lastIdQuery}`;

      try {
        activeEvtSource = new EventSource(streamUrl);

        activeEvtSource.onopen = () => {
          if (hasDisconnected || reconnectAttempts > 0) {
            hasDisconnected = false;
            reconnectAttempts = 0;
            options.onReconnected?.();
          }
        };

        activeEvtSource.onmessage = (event) => {
          if (isClosed) return;
          try {
            const parsed = JSON.parse(event.data);
            if (!isSTTStreamEvent(parsed)) {
              options.onError?.(new Error('Invalid STT event payload received from backend SSE stream.'));
              return;
            }

            const eventId = event.lastEventId || ('event_id' in parsed ? parsed.event_id : undefined);
            if (eventId) {
              currentLastEventId = eventId;
            }

            // De-duplicate if event has event_id
            if ((parsed.type === 'interim' || parsed.type === 'final') && parsed.event_id) {
              if (seenEventIds.has(parsed.event_id)) return;
              seenEventIds.add(parsed.event_id);
            }

            if (parsed.type === 'done') {
              options.onEvent(parsed);
              options.onComplete?.();
              if (activeEvtSource) {
                activeEvtSource.close();
                activeEvtSource = null;
              }
              isClosed = true;
            } else {
              options.onEvent(parsed);
            }
          } catch (e) {
            options.onError?.(e instanceof Error ? e : new Error(String(e)));
          }
        };

        activeEvtSource.onerror = () => {
          if (isClosed) return;
          hasDisconnected = true;
          if (activeEvtSource) {
            activeEvtSource.close();
            activeEvtSource = null;
          }

          if (reconnectAttempts < maxRetries) {
            reconnectAttempts += 1;
            options.onReconnecting?.(reconnectAttempts, maxRetries);
            const delay = retryDelayMs * Math.min(reconnectAttempts, 4);
            reconnectTimer = setTimeout(() => {
              reconnectTimer = null;
              connectLive();
            }, delay);
          } else {
            isClosed = true;
            options.onError?.(new Error('Backend voice stream connection error or disconnected.'));
          }
        };
      } catch (err) {
        options.onError?.(err instanceof Error ? err : new Error(String(err)));
      }
    };

    // Live Server-Sent Events (SSE) mode
    if (!this.config.mockMode && typeof window !== 'undefined' && typeof window.EventSource !== 'undefined') {
      connectLive();
      return {
        close: () => {
          isClosed = true;
          if (reconnectTimer) {
            clearTimeout(reconnectTimer);
            reconnectTimer = null;
          }
          if (activeEvtSource) {
            activeEvtSource.close();
            activeEvtSource = null;
          }
        },
      };
    }

    // Mock Mode or Test Environment Paced SSE Simulation
    const timers: ReturnType<typeof setTimeout>[] = [];

    // Step 1: Interim Hypothesis
    timers.push(
      setTimeout(() => {
        if (isClosed) return;
        const evt = {
          type: 'interim' as const,
          text: 'Streaming live speech from microphone...',
          confidence: 0.86,
          start_time: 0.0,
          end_time: 1.2,
          event_id: `evt-stt-interim-${Date.now()}`,
          segment_id: `seg-${Date.now()}`,
          telemetry: { chunks_processed: 1, chunks_streamed: 1, events_processed: 1 },
        };
        seenEventIds.add(evt.event_id);
        options.onEvent(evt);
      }, Math.max(10, speed))
    );

    // Step 2: Final Committed Segment
    timers.push(
      setTimeout(() => {
        if (isClosed) return;
        const evt = {
          type: 'final' as const,
          segment_id: `seg-final-${Date.now()}`,
          text: 'Explain the live backend event stream architecture.',
          confidence: 0.98,
          start_time: 0.0,
          end_time: 2.8,
          event_id: `evt-stt-final-${Date.now()}`,
          telemetry: { chunks_processed: 2, chunks_streamed: 2, events_processed: 2, duplicates_suppressed: 0 },
        };
        seenEventIds.add(evt.event_id);
        options.onEvent(evt);
      }, Math.max(30, speed * 2))
    );

    // Step 3: Stream Done Delimiter
    timers.push(
      setTimeout(() => {
        if (isClosed) return;
        options.onEvent({
          type: 'done' as const,
          telemetry: { chunks_processed: 2, events_processed: 2, duplicates_suppressed: 0 },
        });
        options.onComplete?.();
      }, Math.max(50, speed * 3))
    );

    return {
      close: () => {
        isClosed = true;
        timers.forEach((t) => clearTimeout(t));
      },
    };
  }

  public subscribeSessionEvents(sessionId: SessionId, options: SessionStreamOptions): StreamSubscription {
    const maxRetries = options.maxRetries ?? 5;
    const retryDelayMs = options.retryDelayMs ?? 1000;
    let isClosed = false;
    let reconnectAttempts = 0;
    let hasDisconnected = false;
    let activeEvtSource: EventSource | null = null;
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
    let currentLastEventId: string | undefined = options.lastEventId;
    const seenEventIds = new Set<string>();

    const connectLive = () => {
      if (isClosed) return;
      if (reconnectTimer) {
        clearTimeout(reconnectTimer);
        reconnectTimer = null;
      }
      if (activeEvtSource) {
        activeEvtSource.close();
        activeEvtSource = null;
      }

      const lastIdQuery = currentLastEventId ? `?last_event_id=${encodeURIComponent(currentLastEventId)}` : '';
      const streamUrl = `${this.getBaseUrl()}/api/v1/sessions/${encodeURIComponent(sessionId)}/events/stream${lastIdQuery}`;

      try {
        activeEvtSource = new EventSource(streamUrl);

        activeEvtSource.onopen = () => {
          if (hasDisconnected || reconnectAttempts > 0) {
            hasDisconnected = false;
            reconnectAttempts = 0;
            options.onReconnected?.();
          }
        };

        activeEvtSource.onmessage = (event) => {
          if (isClosed) return;
          try {
            const parsed = JSON.parse(event.data) as BackendSessionEvent;
            const eventId = event.lastEventId || parsed.event_id;
            if (eventId) {
              currentLastEventId = eventId;
            }

            // Replay de-duplication: skip if already seen
            if (parsed.event_id && seenEventIds.has(parsed.event_id)) {
              return;
            }
            if (parsed.event_id) {
              seenEventIds.add(parsed.event_id);
            }

            options.onEvent(parsed);
          } catch (err) {
            options.onError?.(err instanceof Error ? err : new Error(String(err)));
          }
        };

        activeEvtSource.onerror = () => {
          if (isClosed) return;
          hasDisconnected = true;
          if (activeEvtSource) {
            activeEvtSource.close();
            activeEvtSource = null;
          }

          if (reconnectAttempts < maxRetries) {
            reconnectAttempts += 1;
            options.onReconnecting?.(reconnectAttempts, maxRetries);
            const delay = retryDelayMs * Math.min(reconnectAttempts, 4);
            reconnectTimer = setTimeout(() => {
              reconnectTimer = null;
              connectLive();
            }, delay);
          } else {
            isClosed = true;
            options.onError?.(new Error(`Session events stream disconnected. Reconnection failed after ${maxRetries} attempts.`));
          }
        };
      } catch (err) {
        options.onError?.(err instanceof Error ? err : new Error(String(err)));
      }
    };

    if (!this.config.mockMode && typeof window !== 'undefined' && typeof window.EventSource !== 'undefined') {
      connectLive();
      return {
        close: () => {
          isClosed = true;
          if (reconnectTimer) {
            clearTimeout(reconnectTimer);
            reconnectTimer = null;
          }
          if (activeEvtSource) {
            activeEvtSource.close();
            activeEvtSource = null;
          }
          options.onComplete?.();
        },
      };
    }

    // Mock Mode Event Stream with Replay & De-duplication Support
    const mockEvents: BackendSessionEvent[] = [
      {
        event_id: `evt-${sessionId}-created`,
        event_type: 'session_created',
        payload: { initial_state: 'created', session_id: sessionId },
        timestamp: new Date().toISOString(),
      },
      {
        event_id: `evt-${sessionId}-active`,
        event_type: 'state_transition',
        payload: { from_state: 'created', to_state: 'active', reason: 'Session activated' },
        timestamp: new Date().toISOString(),
      },
      {
        event_id: `evt-${sessionId}-voice-transcription`,
        event_type: 'voice_transcription',
        payload: {
          transcript: 'Why is my FastAPI backend failing with this error?',
          confidence: 0.98,
          is_final: true,
        },
        timestamp: new Date().toISOString(),
      },
    ];

    let initialEvents = mockEvents;
    if (options.lastEventId) {
      const idx = mockEvents.findIndex((e) => e.event_id === options.lastEventId);
      if (idx >= 0) {
        initialEvents = mockEvents.slice(idx + 1);
      }
    }

    const timers: ReturnType<typeof setTimeout>[] = [];
    initialEvents.forEach((evt, i) => {
      timers.push(
        setTimeout(() => {
          if (isClosed) return;
          if (!seenEventIds.has(evt.event_id)) {
            seenEventIds.add(evt.event_id);
            currentLastEventId = evt.event_id;
            options.onEvent(evt);
          }
          if (i === initialEvents.length - 1) {
            options.onComplete?.();
          }
        }, (i + 1) * 50)
      );
    });

    return {
      close: () => {
        isClosed = true;
        timers.forEach((t) => clearTimeout(t));
      },
    };
  }

  public subscribeAudioStream(options: AudioStreamOptions): StreamSubscription {
    if (!this.config.mockMode && typeof window !== 'undefined' && typeof window.EventSource !== 'undefined') {
      const url = `${this.getBaseUrl()}/api/v1/stream?sample_rate=${options.sample_rate || 16000}&channels=${options.channels || 1}&chunk_ms=${options.chunk_ms || 20}&duration=${options.duration || 10}`;
      const evtSource = new EventSource(url);

      evtSource.onmessage = (event) => {
        try {
          const parsed = JSON.parse(event.data);
          options.onChunk(parsed);
          if (parsed.done) {
            options.onComplete?.();
            evtSource.close();
          }
        } catch (e) {
          options.onError?.(e as Error);
        }
      };

      evtSource.onerror = () => {
        options.onError?.(new Error('Backend audio stream connection error.'));
        evtSource.close();
      };

      return {
        close: () => {
          evtSource.close();
        },
      };
    }

    // Mock Audio stream simulation
    let isClosed = false;
    const timer = setTimeout(() => {
      if (isClosed) return;
      options.onChunk({
        sequence_id: 1,
        timestamp: 0.02,
        size_bytes: 640,
        duration_ms: 20.0,
        num_samples: 320,
        samples: [0.1, 0.25, 0.4, 0.15, -0.1, -0.3],
        done: false,
      });
      options.onChunk({ done: true });
      options.onComplete?.();
    }, 20);

    return {
      close: () => {
        isClosed = true;
        clearTimeout(timer);
      },
    };
  }
}

// Export singleton instance initialized in Mock Mode as required
export const apiClient = new MockApiClient({ mockMode: true });
export { MockApiClient as ApiClient };
