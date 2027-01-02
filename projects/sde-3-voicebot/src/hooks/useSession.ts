import { useState, useEffect, useCallback, useRef } from 'react';
import { SessionStatus } from '../api/types';
import { apiClient, IApiClient } from '../api/apiClient';

export interface UseSessionReturn {
  sessionId: string;
  status: SessionStatus;
  durationSeconds: number;
  turnCount: number;
  activeApp: string;
  startSession: () => Promise<void>;
  ensureSession: () => Promise<string>;
  pauseSession: () => void;
  resumeSession: () => void;
  endSession: () => void;
  resetSession: () => void;
  incrementTurn: () => void;
  formatDuration: (seconds: number) => string;
}

export const useSession = (initialSessionId = 'session-001', client: IApiClient = apiClient): UseSessionReturn => {
  const [sessionId, setSessionId] = useState(initialSessionId);
  const [status, setStatus] = useState<SessionStatus>('active');
  const [durationSeconds, setDurationSeconds] = useState(185); // 3m 5s elapsed in mock
  const [turnCount, setTurnCount] = useState(3);
  const [activeApp, setActiveApp] = useState('VS Code');
  const backendSessionId = useRef<string | null>(client.getMockMode() ? initialSessionId : null);
  const pendingSession = useRef<Promise<string> | null>(null);

  const ensureSession = useCallback(async (): Promise<string> => {
    if (backendSessionId.current && client.getMockMode()) return backendSessionId.current;
    if (backendSessionId.current && !pendingSession.current) {
      const existing = await client.getSession(backendSessionId.current);
      if (existing.status === 'active') return existing.session_id;
      if (existing.status === 'paused') throw new Error('The current backend session is paused. Resume or reset the session before recording.');
      backendSessionId.current = null;
    }
    if (!pendingSession.current) {
      pendingSession.current = client.createSession().then((created) => {
        backendSessionId.current = created.session_id;
        setSessionId(created.session_id);
        setStatus(created.status);
        setDurationSeconds(0);
        setTurnCount(0);
        return created.session_id;
      }).finally(() => { pendingSession.current = null; });
    }
    return pendingSession.current;
  }, [client]);

  useEffect(() => {
    if (!client.getMockMode()) void ensureSession().catch(() => setStatus('idle'));
  }, [client, ensureSession]);

  // Duration timer when active
  useEffect(() => {
    let timer: any = null;
    if (status === 'active') {
      timer = setInterval(() => {
        setDurationSeconds((prev) => prev + 1);
      }, 1000);
    }
    return () => {
      if (timer) clearInterval(timer);
    };
  }, [status]);

  const startSession = useCallback(async () => {
    if (!client.getMockMode()) {
      await ensureSession();
    } else {
      const newId = `session-${Math.floor(100 + Math.random() * 900)}`;
      backendSessionId.current = newId;
      setSessionId(newId);
      setStatus('active');
      setDurationSeconds(0);
      setTurnCount(0);
      setActiveApp('VS Code');
    }
  }, [client, ensureSession]);

  const pauseSession = useCallback(() => {
    setStatus('paused');
  }, [client]);

  const resumeSession = useCallback(() => {
    setStatus('active');
  }, []);

  const endSession = useCallback(() => {
    const endingId = backendSessionId.current;
    if (endingId) void client.closeSession(endingId).catch(() => undefined);
    backendSessionId.current = null;
    setStatus('ended');
  }, [client]);

  const resetSession = useCallback(() => {
    const endingId = backendSessionId.current;
    if (endingId) void client.closeSession(endingId).catch(() => undefined);
    backendSessionId.current = client.getMockMode() ? 'session-001' : null;
    setSessionId(`session-001`);
    setStatus('idle');
    setDurationSeconds(0);
    setTurnCount(0);
    setActiveApp('VS Code');
  }, [client]);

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
    durationSeconds,
    turnCount,
    activeApp,
    startSession,
    ensureSession,
    pauseSession,
    resumeSession,
    endSession,
    resetSession,
    incrementTurn,
    formatDuration,
  };
};
