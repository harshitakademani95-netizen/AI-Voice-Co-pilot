import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, act, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { renderHook } from '@testing-library/react';
import { useSession } from '../hooks/useSession';
import { apiClient } from '../api/apiClient';
import { SessionControls } from '../components/SessionControls/SessionControls';
import App from '../App';

describe('Day 15: Live Backend Session Integration & Event Stream', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    apiClient.setMockMode(true);
  });

  describe('useSession Hook - Live Backend Session Lifecycle', () => {
    it('initializes truthfully with mock connection state when in mock mode', () => {
      const { result } = renderHook(() => useSession('session-test-01'));
      expect(result.current.sessionId).toBe('session-test-01');
      expect(result.current.status).toBe('active');
      expect(result.current.backendState).toBe('active');
      expect(result.current.connectionState).toBe('mock');
      expect(result.current.isLiveMode).toBe(false);
      expect(result.current.sessionError).toBeNull();
    });

    it('creates a new backend session and transitions it to active when started', async () => {
      const createSpy = vi.spyOn(apiClient, 'createSession');
      const transitionSpy = vi.spyOn(apiClient, 'transitionSession');

      const { result } = renderHook(() => useSession('session-test-02'));

      await act(async () => {
        await result.current.startSession();
      });

      expect(createSpy).toHaveBeenCalledTimes(1);
      expect(transitionSpy).toHaveBeenCalledWith(
        expect.stringMatching(/^session-/),
        expect.objectContaining({ to_state: 'active' })
      );
      expect(result.current.status).toBe('active');
      expect(result.current.backendState).toBe('active');
    });

    it('pauses and resumes session updating backend state machine', async () => {
      const transitionSpy = vi.spyOn(apiClient, 'transitionSession');
      const { result } = renderHook(() => useSession('session-test-03'));

      // Pause session
      await act(async () => {
        await result.current.pauseSession();
      });

      expect(result.current.status).toBe('paused');
      expect(result.current.backendState).toBe('paused');
      expect(transitionSpy).toHaveBeenCalledWith('session-test-03', expect.objectContaining({ to_state: 'paused' }));

      // Resume session
      await act(async () => {
        await result.current.resumeSession();
      });

      expect(result.current.status).toBe('active');
      expect(result.current.backendState).toBe('active');
      expect(transitionSpy).toHaveBeenCalledWith('session-test-03', expect.objectContaining({ to_state: 'active' }));
    });

    it('ends session transitioning to stopping then completed', async () => {
      const transitionSpy = vi.spyOn(apiClient, 'transitionSession');
      const { result } = renderHook(() => useSession('session-test-04'));

      await act(async () => {
        await result.current.endSession();
      });

      expect(result.current.status).toBe('ended');
      expect(result.current.backendState).toBe('completed');
      expect(transitionSpy).toHaveBeenCalledWith('session-test-04', expect.objectContaining({ to_state: 'stopping' }));
      expect(transitionSpy).toHaveBeenCalledWith('session-test-04', expect.objectContaining({ to_state: 'completed' }));
    });

    it('truthfully handles switching to live mode when backend server is unreachable', async () => {
      // Live backend health check throws when server is offline
      vi.spyOn(apiClient, 'checkHealth').mockRejectedValueOnce(
        new Error('Failed to fetch: Connection refused at http://localhost:8000')
      );
      const { result } = renderHook(() => useSession('session-live-switch'));

      let success = true;
      await act(async () => {
        success = await result.current.switchToLiveMode();
      });

      expect(success).toBe(false);
      expect(result.current.connectionState).toBe('error');
      expect(result.current.isLiveMode).toBe(false);
      expect(result.current.sessionError).toContain('unreachable');
    });

    it('connects to live backend when server is reachable and active', async () => {
      vi.spyOn(apiClient, 'checkHealth').mockResolvedValueOnce({
        status: 'ok',
        version: '1.0.0',
        service: 'FastAPI Backend',
        timestamp: new Date().toISOString(),
      });
      vi.spyOn(apiClient, 'createSession').mockResolvedValueOnce({
        session_id: 'session-live-999',
        state: 'created',
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
        metadata: {},
        events_count: 1,
        events: [],
      });
      vi.spyOn(apiClient, 'transitionSession').mockResolvedValueOnce({
        session_id: 'session-live-999',
        state: 'active',
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
        metadata: {},
        events_count: 2,
        events: [],
      });

      const { result } = renderHook(() => useSession('session-test-live'));

      let success = false;
      await act(async () => {
        success = await result.current.switchToLiveMode();
      });

      expect(success).toBe(true);
      expect(result.current.connectionState).toBe('connected');
      expect(result.current.isLiveMode).toBe(true);
      expect(result.current.backendState).toBe('active');
    });

    it('handles backend connection failure gracefully with error state', async () => {
      vi.spyOn(apiClient, 'getBackendSession').mockRejectedValueOnce(new Error('Network error: connection refused'));
      const { result } = renderHook(() => useSession('session-err'));

      await act(async () => {
        await result.current.connectBackendSession('session-err');
      });

      expect(result.current.connectionState).toBe('error');
      expect(result.current.sessionError).toContain('connection refused');
    });
  });

  describe('SessionControls UI - Live Connection State Indicators', () => {
    it('renders truthful mock mode badge when in mock mode', () => {
      render(
        <SessionControls
          sessionId="session-mock-01"
          status="active"
          durationFormatted="01:23"
          turnCount={2}
          activeApp="VS Code"
          connectionState="mock"
          backendState="active"
          onStart={vi.fn()}
          onPause={vi.fn()}
          onResume={vi.fn()}
          onEnd={vi.fn()}
          onReset={vi.fn()}
        />
      );

      expect(screen.getByRole('status', { name: /mode is mock \(simulated\)/i })).toBeInTheDocument();
      expect(screen.getByText(/mode: mock \(simulated\)/i)).toBeInTheDocument();
    });

    it('renders live backend badge and connected status only when connected', () => {
      render(
        <SessionControls
          sessionId="session-live-01"
          status="active"
          durationFormatted="01:23"
          turnCount={2}
          activeApp="VS Code"
          connectionState="connected"
          backendState="active"
          onStart={vi.fn()}
          onPause={vi.fn()}
          onResume={vi.fn()}
          onEnd={vi.fn()}
          onReset={vi.fn()}
        />
      );

      expect(screen.getByRole('status', { name: /backend connection status is connected/i })).toBeInTheDocument();
      expect(screen.getByText(/live backend: connected \(active\)/i)).toBeInTheDocument();
    });

    it('renders session error message banner when error is present', () => {
      render(
        <SessionControls
          sessionId="session-live-02"
          status="active"
          durationFormatted="00:10"
          turnCount={0}
          activeApp="VS Code"
          connectionState="error"
          sessionError="Failed to reach backend localhost:8000"
          onStart={vi.fn()}
          onPause={vi.fn()}
          onResume={vi.fn()}
          onEnd={vi.fn()}
          onReset={vi.fn()}
        />
      );

      expect(screen.getByRole('alert')).toHaveTextContent(/failed to reach backend localhost:8000/i);
    });
  });

  describe('Backend Event Stream Integration in App', () => {
    it('streams real-time events, updating interim and replacing with final transcript', async () => {
      const user = userEvent.setup();
      render(<App />);

      const streamBtn = screen.getByRole('button', { name: /stream live backend stt events/i });
      expect(streamBtn).toBeInTheDocument();

      // Trigger backend event stream
      await user.click(streamBtn);

      // Verify final transcript arrives on timeline, replaces interim, and increments turns
      const timeline = screen.getByRole('region', { name: /transcript & execution timeline/i });
      await waitFor(
        () => {
          expect(
            within(timeline).getByText(/explain the live backend event stream architecture\./i)
          ).toBeInTheDocument();
        },
        { timeout: 4000 }
      );

      // Verify interim event was replaced on timeline (no duplicate timeline entries)
      const matches = within(timeline).queryAllByText(/explain the live backend event stream architecture/i);
      expect(matches.length).toBe(1);
    });

    it('dispatches backend event stream subscription with fixture options', async () => {
      const streamSpy = vi.spyOn(apiClient, 'subscribeVoiceStream');
      const user = userEvent.setup();
      render(<App />);

      const streamBtn = screen.getByRole('button', { name: /stream live backend stt events/i });
      await user.click(streamBtn);

      expect(streamSpy).toHaveBeenCalledWith(
        expect.objectContaining({
          fixture: 'A',
          onEvent: expect.any(Function),
        })
      );
    });

    it('stops active stream and cleans up when user pauses session', async () => {
      const user = userEvent.setup();
      render(<App />);

      const streamBtn = screen.getByRole('button', { name: /stream live backend stt events/i });
      await user.click(streamBtn);

      // Pause session immediately
      const pauseBtn = screen.getByRole('button', { name: /pause current session/i });
      await user.click(pauseBtn);

      expect(screen.getByRole('status', { name: /session status is paused/i })).toBeInTheDocument();

      // Attempting to stream while paused is blocked with alert
      await user.click(streamBtn);
      expect(screen.getByRole('alert')).toHaveTextContent(/session is currently paused/i);
    });

    it('switches between Live Backend Mode and Mock Mode, updating UI banners truthfully', async () => {
      const user = userEvent.setup();
      vi.spyOn(apiClient, 'checkHealth').mockResolvedValueOnce({
        status: 'healthy',
        service: 'AI Voice Co-Pilot Backend',
        version: '1.0.0',
        timestamp: new Date().toISOString(),
      });
      vi.spyOn(apiClient, 'createSession').mockResolvedValueOnce({
        session_id: 'session-live-test-01',
        state: 'created',
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
        metadata: {},
        events_count: 1,
        events: [{ event_id: 'evt-1', event_type: 'session_created', payload: {}, timestamp: new Date().toISOString() }],
      });
      vi.spyOn(apiClient, 'transitionSession').mockResolvedValueOnce({
        session_id: 'session-live-test-01',
        state: 'active',
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
        metadata: {},
        events_count: 2,
        events: [],
      });

      render(<App />);

      // Initially in Mock Mode
      expect(screen.getByText(/mock workspace/i)).toBeInTheDocument();

      // Click Connect Live Backend
      const connectBtn = screen.getByRole('button', { name: /connect.*live backend/i });
      await user.click(connectBtn);

      await waitFor(() => {
        expect(screen.getByLabelText(/live backend active badge/i)).toBeInTheDocument();
        expect(screen.getByText(/live backend workspace/i)).toBeInTheDocument();
      });

      // Switch back to Mock Mode
      const mockToggleBtn = screen.getByRole('button', { name: /switch to mock mode/i });
      await user.click(mockToggleBtn);

      await waitFor(() => {
        expect(screen.getByText(/mock workspace/i)).toBeInTheDocument();
      });
    });

    it('records real voice_transcription events into the backend session upon final transcript', async () => {
      const recordSpy = vi.spyOn(apiClient, 'recordSessionEvent');
      const user = userEvent.setup();
      render(<App />);

      const streamBtn = screen.getByRole('button', { name: /stream live backend stt events/i });
      await user.click(streamBtn);

      await waitFor(
        () => {
          expect(recordSpy).toHaveBeenCalledWith(
            expect.any(String),
            expect.objectContaining({
              event_type: 'voice_transcription',
              payload: expect.objectContaining({
                confidence: expect.any(Number),
              }),
            })
          );
        },
        { timeout: 4000 }
      );
    });

    it('safely validates and parses incoming SSE event payloads using isSTTStreamEvent', async () => {
      const { isSTTStreamEvent } = await import('../api/types');
      expect(isSTTStreamEvent({ type: 'done' })).toBe(true);
      expect(isSTTStreamEvent({ type: 'interim', text: 'hello', confidence: 0.9, start_time: 0, end_time: 1 })).toBe(true);
      expect(isSTTStreamEvent({ type: 'final', segment_id: 'seg-1', text: 'final test', confidence: 0.98, start_time: 0, end_time: 2 })).toBe(true);
      expect(isSTTStreamEvent({ type: 'error_event', error: { code: 'ERR', message: 'failure' } })).toBe(true);
      expect(isSTTStreamEvent(null)).toBe(false);
      expect(isSTTStreamEvent({ type: 'unknown_type' })).toBe(false);
      expect(isSTTStreamEvent({ type: 'interim' })).toBe(false);
    });

    it('transcribes voice audio through backend POST /api/v1/voice/transcribe in live mode', async () => {
      const liveClient = new (await import('../api/apiClient')).MockApiClient({ mockMode: false });
      const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            request_id: 'req-stt-1234',
            transcript: 'Why is my FastAPI backend failing with this error?',
            confidence: 0.98,
            is_final: true,
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        )
      );

      const res = await liveClient.transcribeAudio({
        session_id: 'session-live-test-01',
        format: 'pcm',
      });

      expect(fetchSpy).toHaveBeenCalledWith(
        'http://localhost:8000/api/v1/voice/transcribe',
        expect.objectContaining({
          method: 'POST',
          body: JSON.stringify({ session_id: 'session-live-test-01', format: 'pcm' }),
        })
      );
      expect(res.transcript).toContain('FastAPI backend');
      expect(res.is_final).toBe(true);
    });
  });
});
