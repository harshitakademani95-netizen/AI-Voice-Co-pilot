import { afterEach, describe, expect, it, vi } from 'vitest';
import { BrowserMicrophoneCapture } from '../audio/browserCapture';

class FakeRecorder {
  static isTypeSupported = () => true;
  static last: FakeRecorder;
  state: RecordingState = 'inactive';
  mimeType = 'audio/webm;codecs=opus';
  ondataavailable: ((event: BlobEvent) => void) | null = null;
  onstop: (() => void) | null = null;
  onerror: (() => void) | null = null;
  constructor(_stream: MediaStream) { FakeRecorder.last = this; }
  start() { this.state = 'recording'; }
  stop() {
    this.ondataavailable?.({ data: new Blob(['captured-audio']) } as BlobEvent);
    this.state = 'inactive';
    this.onstop?.();
  }
}

describe('BrowserMicrophoneCapture', () => {
  const stopTrack = vi.fn();
  const getUserMedia = vi.fn(async () => ({ getTracks: () => [{ stop: stopTrack }] }) as unknown as MediaStream);

  afterEach(() => {
    vi.restoreAllMocks();
    stopTrack.mockClear();
    getUserMedia.mockClear();
    Object.defineProperty(globalThis, 'MediaRecorder', { configurable: true, value: undefined });
    Object.defineProperty(navigator, 'mediaDevices', { configurable: true, value: undefined });
  });

  it('requests browser permission, records in memory and releases the device on stop', async () => {
    Object.defineProperty(navigator, 'mediaDevices', { configurable: true, value: { getUserMedia } });
    Object.defineProperty(globalThis, 'MediaRecorder', { configurable: true, value: FakeRecorder });
    const capture = new BrowserMicrophoneCapture();

    await capture.requestPermission();
    await capture.start();
    expect(capture.isCapturing).toBe(true);
    const audio = await capture.stop();

    expect(audio?.type).toBe('audio/webm;codecs=opus');
    expect(audio?.size).toBeGreaterThan(0);
    expect(stopTrack).toHaveBeenCalled();
    expect(capture.isCapturing).toBe(false);
  });

  it('propagates browser permission denial', async () => {
    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      value: { getUserMedia: vi.fn().mockRejectedValue(new DOMException('denied', 'NotAllowedError')) },
    });
    const capture = new BrowserMicrophoneCapture();
    await expect(capture.requestPermission()).rejects.toThrow('denied');
  });

  it('stops and reports an over-limit recording instead of growing without bound', async () => {
    Object.defineProperty(navigator, 'mediaDevices', { configurable: true, value: { getUserMedia } });
    Object.defineProperty(globalThis, 'MediaRecorder', { configurable: true, value: FakeRecorder });
    const capture = new BrowserMicrophoneCapture(4);
    const onCaptureError = vi.fn();
    capture.onCaptureError = onCaptureError;
    await capture.start();
    FakeRecorder.last.ondataavailable?.({ data: new Blob(['too-large']) } as BlobEvent);
    expect(capture.isCapturing).toBe(false);
    expect(onCaptureError).toHaveBeenCalledWith(expect.stringContaining('15 MiB'));
  });
});
