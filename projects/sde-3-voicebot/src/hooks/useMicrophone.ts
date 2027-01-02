import { useCallback, useEffect, useRef, useState } from 'react';
import {
  AudioCaptureIndicatorState,
  MicrophonePermissionState,
  MicrophoneActivityState,
} from '../api/types';
import { apiClient } from '../api/apiClient';
import { BrowserMicrophoneCapture } from '../audio/browserCapture';

export interface UseMicrophoneReturn {
  permission: MicrophonePermissionState;
  activity: MicrophoneActivityState;
  captureState: AudioCaptureIndicatorState;
  captureError: string | null;
  isMuted: boolean;
  syncCaptureState: (sessionId: string) => Promise<AudioCaptureIndicatorState>;
  requestPermission: (grantOrDeny?: boolean) => Promise<boolean>;
  setPermission: (perm: MicrophonePermissionState) => void;
  toggleMute: () => void;
  startListening: () => Promise<void>;
  stopListening: () => Promise<Blob | null>;
  setProcessing: () => void;
  setSpeaking: () => void;
  setIdle: () => void;
  interruptAi: () => void;
  simulateAudioInput: (spokenPhrase: string) => Promise<string>;
}

export const useMicrophone = (
  initialPermission: MicrophonePermissionState = 'prompt',
): UseMicrophoneReturn => {
  const [permission, setPermission] = useState<MicrophonePermissionState>(initialPermission);
  const [activity, setActivity] = useState<MicrophoneActivityState>('idle');
  const [captureState, setCaptureState] = useState<AudioCaptureIndicatorState>('STOPPED');
  const [captureError, setCaptureError] = useState<string | null>(null);
  const [isMuted, setIsMuted] = useState(false);
  const captureRef = useRef<BrowserMicrophoneCapture | null>(null);
  if (!captureRef.current) {
    captureRef.current = new BrowserMicrophoneCapture();
    captureRef.current.onDeviceLost = () => {
      setCaptureState('STOPPED');
      setActivity('idle');
    };
    captureRef.current.onCaptureError = (message) => {
      setCaptureError(message);
      setCaptureState('STOPPED');
      setActivity('idle');
    };
  }

  useEffect(() => () => captureRef.current?.cancel(), []);

  const syncCaptureState = useCallback(async (sessionId: string): Promise<AudioCaptureIndicatorState> => {
    try {
      const res = await apiClient.getCaptureState(sessionId);
      const state = captureRef.current?.isCapturing ? 'RECORDING' : res.capture_state;
      setCaptureState(state);
      return state;
    } catch {
      const state = captureRef.current?.isCapturing ? 'RECORDING' : 'STOPPED';
      setCaptureState(state);
      return state;
    }
  }, []);

  const requestPermission = useCallback(async (grantOrDeny = true): Promise<boolean> => {
    if (!grantOrDeny) {
      setPermission('denied');
      return false;
    }
    try {
      await captureRef.current?.requestPermission();
      setCaptureError(null);
      setPermission('granted');
      return true;
    } catch (error) {
      const name = error instanceof DOMException ? error.name : '';
      setPermission(name === 'NotAllowedError' || name === 'SecurityError' ? 'denied' : 'prompt');
      throw error;
    }
  }, []);

  const toggleMute = useCallback(() => {
    setIsMuted((prev) => {
      const next = !prev;
      if (next) {
        captureRef.current?.cancel();
        setCaptureState('STOPPED');
        setActivity((act) => (act === 'listening' ? 'idle' : act));
      }
      return next;
    });
  }, []);

  const startListening = useCallback(async () => {
    if (permission !== 'granted' || isMuted) return;
    setCaptureError(null);
    await captureRef.current?.start();
    setCaptureState('RECORDING');
    setActivity('listening');
  }, [permission, isMuted]);

  const stopListening = useCallback(async (): Promise<Blob | null> => {
    const audio = await captureRef.current?.stop() ?? null;
    setCaptureState('STOPPED');
    setActivity('idle');
    return audio;
  }, []);

  const setProcessing = useCallback(() => setActivity('processing'), []);
  const setSpeaking = useCallback(() => setActivity('speaking'), []);
  const setIdle = useCallback(() => setActivity('idle'), []);

  const interruptAi = useCallback(() => {
    if (typeof window !== 'undefined') window.speechSynthesis?.cancel();
    captureRef.current?.cancel();
    setCaptureState('STOPPED');
    setActivity('idle');
  }, []);

  const simulateAudioInput = useCallback(async (spokenPhrase: string): Promise<string> => {
    if (permission !== 'granted') throw new Error('Microphone permission is not granted');
    if (isMuted) throw new Error('Microphone is muted');
    setActivity('listening');
    await new Promise((resolve) => setTimeout(resolve, 600));
    setActivity('processing');
    await new Promise((resolve) => setTimeout(resolve, 500));
    setActivity('idle');
    return spokenPhrase;
  }, [permission, isMuted]);

  return {
    permission, activity, captureState, captureError, isMuted, syncCaptureState, requestPermission,
    setPermission, toggleMute, startListening, stopListening, setProcessing, setSpeaking,
    setIdle, interruptAi, simulateAudioInput,
  };
};
