import { useState, useEffect, useCallback, useRef } from 'react';
import { SessionStatus, BackendSessionState, BackendConnectionState } from '../api/types';
import { apiClient } from '../api/apiClient';

export interface UseSessionReturn {
  sessionId: string;
  status: SessionStatus;
  backendState: BackendSessionState;
  connectionState: BackendConnectionState;
  isLiveMode: boolean;
  isLoading: boolean;
  sessionError: string | null;
  durationSeconds: number;
  turnCount: number;
  activeApp: string;
  startSession: () => Promise<void>;
  pauseSession: () => Promise<void> | void;
  resumeSession: () => Promise<void> | void;
  endSession: () => Promise<void> | void;
  resetSession: () => Promise<void> | void;
  connectBackendSession: (sid?: string) => Promise<boolean>;
  switchToLiveMode: () => Promise<boolean>;
  switchToMockMode: () => void;
  getActiveSessionId: () => string;
  setConnectionState: (state: BackendConnectionState) => void;
  clearSessionError: () => void;
  incrementTurn: () => void;
  formatDuration: (seconds: number) => string;
}

export const useSession = (initialSessionId = 'session-001'): UseSessionReturn => {
  const [sessionId, setSessionId] = useState(initialSessionId);
  const activeSessionIdRef = useRef<string>(initialSessionId);
  const [status, setStatus] = useState<SessionStatus>('active');
  const [backendState, setBackendState] = useState<BackendSessionState>('active');
  const [isLiveMode, setIsLiveMode] = useState<boolean>(!apiClient.getMockMode());
  const [connectionState, setConnectionState] = useState<BackendConnectionState>(
    apiClient.getMockMode() ? 'mock' : 'disconnected'
  );
  const [isLoading, setIsLoading] = useState(false);
  const [sessionError, setSessionError] = useState<string | null>(null);
  const [durationSeconds, setDurationSeconds] = useState(185); // 3m 5s elapsed in mock
  const [turnCount, setTurnCount] = useState(3);
  const [activeApp, setActiveApp] = useState('VS Code');

  // Duration timer when active
  useEffect(() => {
    let timer: ReturnType<typeof setInterval> | null = null;
    if (status === 'active') {
      timer = setInterval(() => {
        setDurationSeconds((prev) => prev + 1);
      }, 1000);
    }
    return () => {
      if (timer) clearInterval(timer);
    };
  }, [status]);

  const clearSessionError = useCallback(() => {
    setSessionError(null);
  }, []);

  const switchToMockMode = useCallback(() => {
    apiClient.setMockMode(true);
    setIsLiveMode(false);
    setConnectionState('mock');
    setSessionError(null);
  }, []);

  const switchToLiveMode = useCallback(async (): Promise<boolean> => {
    setIsLoading(true);
    setSessionError(null);
    setConnectionState('connecting');
    apiClient.setMockMode(false);

    try {
      // 1. Check live health on localhost:8000
      await apiClient.checkHealth();

      // 2. Initialize live session on backend
      const liveSession = await apiClient.createSession({
        session_id: `session-live-${Date.now().toString().slice(-4)}`,
        metadata: { client: 'w6-frontend-live', app: 'VS Code' },
      });

      // 3. Transition to active
      const transitioned = await apiClient.transitionSession(liveSession.session_id, {
        to_state: 'active',
        reason: 'User activated live backend session in UI',
      });

      activeSessionIdRef.current = transitioned.session_id;
      setSessionId(transitioned.session_id);
      setBackendState(transitioned.state);
      setStatus('active');
      setConnectionState('connected');
      setIsLiveMode(true);
      setSessionError(null);
      return true;
    } catch (err) {
      apiClient.setMockMode(true);
      setIsLiveMode(false);
      setConnectionState('error');
      setSessionError(
        `Live backend at ${apiClient.getBaseUrl()} is unreachable. Please verify the Python server is running on port 8000, or switch to Mock Mode.`
      );
      return false;
    } finally {
      setIsLoading(false);
    }
  }, []);

  const connectBackendSession = useCallback(async (sid?: string): Promise<boolean> => {
    const targetId = sid || sessionId;
    setIsLoading(true);
    setSessionError(null);
    setConnectionState('connecting');
    try {
      const backendSession = await apiClient.getBackendSession(targetId);
      activeSessionIdRef.current = backendSession.session_id;
      setSessionId(backendSession.session_id);
      setBackendState(backendSession.state);
      if (backendSession.state === 'active') {
        setStatus('active');
      } else if (backendSession.state === 'paused') {
        setStatus('paused');
      } else if (
        backendSession.state === 'completed' ||
        backendSession.state === 'failed' ||
        backendSession.state === 'expired'
      ) {
        setStatus('ended');
      } else {
        setStatus('idle');
      }
      setConnectionState(apiClient.getMockMode() ? 'mock' : 'connected');
      return true;
    } catch (err) {
      setConnectionState('error');
      setSessionError(err instanceof Error ? err.message : `Failed to connect to backend session ${targetId}`);
      return false;
    } finally {
      setIsLoading(false);
    }
  }, [sessionId]);

  const startSession = useCallback(async () => {
    setIsLoading(true);
    setSessionError(null);
    setConnectionState('connecting');

    const newId = `session-${Math.floor(100 + Math.random() * 900)}`;
    activeSessionIdRef.current = newId;
    setSessionId(newId);
    setStatus('active');
    setDurationSeconds(0);
    setTurnCount(0);
    setActiveApp('VS Code');

    try {
      // 1. Create session in backend
      await apiClient.createSession({
        session_id: newId,
        metadata: { app: 'VS Code', client: 'w6-frontend' },
      });
      // 2. Transition to active state
      const transitioned = await apiClient.transitionSession(newId, {
        to_state: 'active',
        reason: 'User started session via UI controls',
      });
      setBackendState(transitioned.state);
      setConnectionState(apiClient.getMockMode() ? 'mock' : 'connected');
    } catch (err) {
      if (apiClient.getMockMode()) {
        setBackendState('active');
        setConnectionState('mock');
      } else {
        setConnectionState('error');
        setSessionError(err instanceof Error ? err.message : 'Failed to initialize live backend session.');
      }
    } finally {
      setIsLoading(false);
    }
  }, []);

  const pauseSession = useCallback(async () => {
    const targetId = activeSessionIdRef.current || sessionId;
    setStatus('paused');
    setBackendState('paused');
    try {
      await apiClient.transitionSession(targetId, {
        to_state: 'paused',
        reason: 'User paused session via UI controls',
      });
    } catch (err) {
      if (!apiClient.getMockMode()) {
        setSessionError(err instanceof Error ? err.message : 'Failed to pause backend session.');
      }
    }
  }, [sessionId]);

  const resumeSession = useCallback(async () => {
    const targetId = activeSessionIdRef.current || sessionId;
    setStatus('active');
    setBackendState('active');
    try {
      await apiClient.transitionSession(targetId, {
        to_state: 'active',
        reason: 'User resumed session via UI controls',
      });
    } catch (err) {
      if (!apiClient.getMockMode()) {
        setSessionError(err instanceof Error ? err.message : 'Failed to resume backend session.');
      }
    }
  }, [sessionId]);

  const endSession = useCallback(async () => {
    const targetId = activeSessionIdRef.current || sessionId;
    setStatus('ended');
    try {
      await apiClient.transitionSession(targetId, {
        to_state: 'stopping',
        reason: 'User requested session end',
      });
      const completed = await apiClient.transitionSession(targetId, {
        to_state: 'completed',
        reason: 'Session lifecycle terminated cleanly',
      });
      setBackendState(completed.state);
    } catch (err) {
      setBackendState('completed');
      if (!apiClient.getMockMode()) {
        setSessionError(err instanceof Error ? err.message : 'Failed to end backend session.');
      }
    }
  }, [sessionId]);

  const resetSession = useCallback(async () => {
    const defaultId = `session-001`;
    activeSessionIdRef.current = defaultId;
    setSessionId(defaultId);
    setStatus('idle');
    setBackendState('created');
    setDurationSeconds(0);
    setTurnCount(0);
    setActiveApp('VS Code');
    setSessionError(null);
    setConnectionState(apiClient.getMockMode() ? 'mock' : 'disconnected');
  }, []);

  const getActiveSessionId = useCallback(() => {
    return activeSessionIdRef.current;
  }, []);

  const incrementTurn = useCallback(() => {
    setTurnCount((prev) => prev + 1);
  }, []);

  const formatDuration = useCallback((seconds: number): string => {
    const mins = Math.floor(seconds / 60);
    const secs = seconds % 60;
    return `${mins.toString().padStart(2, '0')}:${secs.toString().padStart(2, '0')}`;
  }, []);

  return {
    sessionId,
    status,
    backendState,
    connectionState,
    isLiveMode,
    isLoading,
    sessionError,
    durationSeconds,
    turnCount,
    activeApp,
    startSession,
    pauseSession,
    resumeSession,
    endSession,
    resetSession,
    connectBackendSession,
    switchToLiveMode,
    switchToMockMode,
    getActiveSessionId,
    setConnectionState,
    clearSessionError,
    incrementTurn,
    formatDuration,
  };
};
