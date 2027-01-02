import { afterEach, beforeEach, describe, it, expect, vi } from 'vitest';
import { renderHook, act } from '@testing-library/react';
import { useMicrophone } from '../hooks/useMicrophone';

describe('useMicrophone Hook', () => {
  beforeEach(() => {
    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      value: { getUserMedia: vi.fn(async () => ({ getTracks: () => [{ stop: vi.fn() }] }) as unknown as MediaStream) },
    });
    class TestRecorder {
      static isTypeSupported = () => false;
      state: RecordingState = 'inactive';
      mimeType = 'audio/webm';
      ondataavailable: ((event: BlobEvent) => void) | null = null;
      onstop: (() => void) | null = null;
      onerror: (() => void) | null = null;
      constructor(_stream: MediaStream) {}
      start() { this.state = 'recording'; }
      stop() { this.ondataavailable?.({ data: new Blob(['test']) } as BlobEvent); this.state = 'inactive'; this.onstop?.(); }
    }
    Object.defineProperty(globalThis, 'MediaRecorder', { configurable: true, value: TestRecorder });
  });
  afterEach(() => {
    Object.defineProperty(navigator, 'mediaDevices', { configurable: true, value: undefined });
    Object.defineProperty(globalThis, 'MediaRecorder', { configurable: true, value: undefined });
  });

  it('starts a real browser capture and stops it with a memory-only recording', async () => {
    const trackStop = vi.fn();
    const getUserMedia = vi.fn(async () => ({ getTracks: () => [{ stop: trackStop }] }) as unknown as MediaStream);
    class Recorder {
      static isTypeSupported = () => true;
      state: RecordingState = 'inactive';
      mimeType = 'audio/webm';
      ondataavailable: ((event: BlobEvent) => void) | null = null;
      onstop: (() => void) | null = null;
      onerror: (() => void) | null = null;
      constructor(_stream: MediaStream) {}
      start() { this.state = 'recording'; }
      stop() {
        this.ondataavailable?.({ data: new Blob(['voice']) } as BlobEvent);
        this.state = 'inactive';
        this.onstop?.();
      }
    }
    Object.defineProperty(navigator, 'mediaDevices', { configurable: true, value: { getUserMedia } });
    Object.defineProperty(globalThis, 'MediaRecorder', { configurable: true, value: Recorder });
    const { result, unmount } = renderHook(() => useMicrophone('granted'));

    await act(async () => { await result.current.startListening(); });
    expect(result.current.captureState).toBe('RECORDING');
    const blobs: Blob[] = [];
    await act(async () => {
      const audio = await result.current.stopListening();
      if (audio) blobs.push(audio);
    });
    expect(blobs[0]?.size).toBeGreaterThan(0);
    expect(result.current.captureState).toBe('STOPPED');
    expect(trackStop).toHaveBeenCalled();
    unmount();
  });

  it('startListening then stopListening returns activity to idle', async () => {
    const { result } = renderHook(() => useMicrophone('granted'));

    expect(result.current.activity).toBe('idle');

    await act(async () => { await result.current.startListening(); });
    expect(result.current.activity).toBe('listening');

    await act(async () => { await result.current.stopListening(); });
    expect(result.current.activity).toBe('idle');
  });

  it('setSpeaking then interruptAi returns to idle', () => {
    const { result } = renderHook(() => useMicrophone('granted'));

    act(() => {
      result.current.setSpeaking();
    });
    expect(result.current.activity).toBe('speaking');

    act(() => {
      result.current.interruptAi();
    });
    expect(result.current.activity).toBe('idle');
  });

  it('setProcessing then setIdle returns to idle', () => {
    const { result } = renderHook(() => useMicrophone('granted'));

    act(() => {
      result.current.setProcessing();
    });
    expect(result.current.activity).toBe('processing');

    act(() => {
      result.current.setIdle();
    });
    expect(result.current.activity).toBe('idle');
  });

  it('startListening does nothing when permission is denied or when muted', () => {
    // Permission denied
    const { result: deniedResult } = renderHook(() => useMicrophone('denied'));
    expect(deniedResult.current.activity).toBe('idle');

    act(() => {
      deniedResult.current.startListening();
    });
    expect(deniedResult.current.activity).toBe('idle');

    // Muted
    const { result: mutedResult } = renderHook(() => useMicrophone('granted'));
    act(() => {
      mutedResult.current.toggleMute();
    });
    expect(mutedResult.current.isMuted).toBe(true);

    act(() => {
      mutedResult.current.startListening();
    });
    expect(mutedResult.current.activity).toBe('idle');
  });
});

