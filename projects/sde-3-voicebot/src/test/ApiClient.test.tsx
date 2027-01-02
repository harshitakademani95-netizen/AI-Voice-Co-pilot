import { describe, it, expect, beforeEach, vi } from 'vitest';
import { MockApiClient, ApiClientError } from '../api/apiClient';

describe('MockApiClient & Contract Testing', () => {
  let client: MockApiClient;

  beforeEach(() => {
    client = new MockApiClient({ mockMode: true, simulatedLatencyMs: 0 });
  });

  it('checks service health endpoint GET /api/v1/health', async () => {
    const res = await client.checkHealth();
    expect(res.status).toBe('ok');
    expect(res.service).toContain('Gateway');
    expect(res.version).toBe('1.0.0-mock');
  });

  it('transcribes voice audio POST /api/v1/voice/transcribe', async () => {
    const res = await client.transcribeAudio({
      session_id: 'session-001',
      format: 'pcm',
    });
    expect(res.transcript).toBeDefined();
    expect(res.confidence).toBeGreaterThan(0.9);
    expect(res.is_final).toBe(true);
  });

  it('submits workspace application context POST /api/v1/context', async () => {
    const res = await client.submitContext({
      session_id: 'session-001',
      application: 'VS Code',
      visible_code: 'import fastapi',
    });
    expect(res.context_id).toBeDefined();
    expect(res.application).toBe('VS Code');
    expect(res.relevant_context).toContain('VS Code');
  });

  it('sends chat request to AI reasoning engine POST /api/v1/ai/chat', async () => {
    const res = await client.sendChatMessage({
      session_id: 'session-001',
      message: 'Explain this error',
    });
    expect(res.status).toBe('completed');
    expect(res.response).toBeDefined();
    expect(res.requires_approval).toBe(false);
  });

  it('flags sensitive actions for human approval in POST /api/v1/ai/chat', async () => {
    const res = await client.sendChatMessage({
      session_id: 'session-001',
      message: 'Please update requirements.txt and delete old log files',
    });
    expect(res.requires_approval).toBe(true);
    expect(res.approval_id).toBeDefined();
  });

  it('generates agentic action plan POST /api/v1/agent/plan', async () => {
    const res = await client.generateAgentPlan({
      session_id: 'session-001',
      user_request: 'Find requirements.txt and add fastapi',
    });
    expect(res.plan_id).toBeDefined();
    expect(res.steps.length).toBeGreaterThan(0);
    expect(res.steps[2].risk_level).toBe('C');
    expect(res.steps[2].requires_approval).toBe(true);
  });

  it('executes controlled tool POST /api/v1/tools/execute', async () => {
    const res = await client.executeTool({
      session_id: 'session-001',
      tool: 'write_file',
      parameters: { path: './requirements.txt' },
    });
    expect(res.status).toBe('success');
    expect(res.tool).toBe('write_file');
  });

  it('submits user approval decision POST /api/v1/approvals', async () => {
    const res = await client.submitApproval({
      session_id: 'session-001',
      approval_id: 'appr-901',
      decision: 'approved',
    });
    expect(res.status).toBe('confirmed');
    expect(res.decision).toBe('approved');
  });

  it('retrieves session details GET /api/v1/sessions/{session_id}', async () => {
    const res = await client.getSession('session-001');
    expect(res.session_id).toBe('session-001');
    expect(res.status).toBe('active');
  });

  it('enforces standardized error format on invalid request', async () => {
    try {
      await client.transcribeAudio({ session_id: '' });
      expect.fail('Should have thrown ApiClientError');
    } catch (err: any) {
      expect(err).toBeInstanceOf(ApiClientError);
      expect(err.code).toBe('INVALID_REQUEST');
      expect(err.toJSON()).toEqual({
        error: {
          code: 'INVALID_REQUEST',
          message: expect.any(String),
          request_id: expect.any(String),
        },
      });
    }
  });

  it('handles simulated server and permission errors', async () => {
    client.setSimulatedError('PERMISSION_DENIED');
    try {
      await client.checkHealth();
      expect.fail('Should have thrown PERMISSION_DENIED');
    } catch (err: any) {
      expect(err.code).toBe('PERMISSION_DENIED');
      expect(err.statusCode).toBe(403);
    }
  });

  it('posts live audio with the existing voice contract when mock mode is disabled', async () => {
    const live = new MockApiClient({ mockMode: false, baseUrl: 'http://localhost:8000' });
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ request_id: 'req-live', session_id: 'session-live', status: 'completed', transcript: 'hello', confidence: 0.8 }),
    });
    vi.stubGlobal('fetch', fetchMock);
    const response = await live.transcribeAudio({ session_id: 'session-live', audio_data: 'd2Vi', format: 'webm' });
    expect(fetchMock).toHaveBeenCalledWith('http://localhost:8000/api/v1/voice/transcribe', expect.objectContaining({ method: 'POST', signal: expect.any(AbortSignal) }));
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toMatchObject({ session_id: 'session-live', audio_data: 'd2Vi', format: 'webm' });
    expect(response.transcript).toBe('hello');
    vi.unstubAllGlobals();
  });

  it('creates and activates one backend session and returns its server ID', async () => {
    const live = new MockApiClient({ mockMode: false, baseUrl: 'http://localhost:8000' });
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, json: async () => ({ session_id: 'backend-123', state: 'created', created_at: 'now', metadata: {}, events_count: 1 }) })
      .mockResolvedValueOnce({ ok: true, json: async () => ({ session_id: 'backend-123', state: 'active' }) });
    vi.stubGlobal('fetch', fetchMock);
    const session = await live.createSession();
    expect(session.session_id).toBe('backend-123');
    expect(session.status).toBe('active');
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls[1][0]).toContain('/sessions/backend-123/transition');
    vi.unstubAllGlobals();
  });

  it('retrieves existing live sessions and rejects invalid IDs', async () => {
    const live = new MockApiClient({ mockMode: false, baseUrl: 'http://localhost:8000' });
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => ({ session_id: 'backend-123', state: 'expired', created_at: 'now' }) }));
    await expect(live.getSession('backend-123')).resolves.toMatchObject({ session_id: 'backend-123', status: 'ended' });
    const fetchMock = vi.fn().mockResolvedValue({ ok: false, status: 404, json: async () => ({}) });
    vi.stubGlobal('fetch', fetchMock);
    await expect(live.getSession('missing')).rejects.toMatchObject({ statusCode: 404, code: 'NOT_FOUND' });
    vi.unstubAllGlobals();
  });

  it('completes an active backend session when closing it', async () => {
    const live = new MockApiClient({ mockMode: false, baseUrl: 'http://localhost:8000' });
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, json: async () => ({ session_id: 'backend-123', state: 'active', created_at: 'now' }) })
      .mockResolvedValueOnce({ ok: true, status: 200 });
    vi.stubGlobal('fetch', fetchMock);
    await live.closeSession('backend-123');
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls[1][0]).toContain('/sessions/backend-123/transition');
    expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toMatchObject({ to_state: 'completed' });
    vi.unstubAllGlobals();
  });

  it('posts context through the existing ContextRequest contract in live mode', async () => {
    const live = new MockApiClient({ mockMode: false, baseUrl: 'http://localhost:8000' });
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ context_id: 'ctx-live', relevant_context: 'editor context', confidence_score: 0.9, timestamp: 'now' }),
    });
    vi.stubGlobal('fetch', fetchMock);
    const response = await live.submitContext({ session_id: 'session-live', application: 'VS Code', user_query: 'why?' });
    expect(fetchMock).toHaveBeenCalledWith('http://localhost:8000/api/v1/context', expect.objectContaining({ method: 'POST' }));
    expect(response.application).toBe('VS Code');
    vi.unstubAllGlobals();
  });
});
