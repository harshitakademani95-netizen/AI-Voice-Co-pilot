/** Browser-owned microphone capture. Audio stays in memory until the user stops. */
export class BrowserMicrophoneCapture {
  onDeviceLost?: () => void;
  onCaptureError?: (message: string) => void;
  private stream: MediaStream | null = null;
  private recorder: MediaRecorder | null = null;
  private chunks: Blob[] = [];
  private chunkBytes = 0;

  constructor(private readonly maxBytes = 15 * 1024 * 1024) {}

  get isCapturing(): boolean {
    return this.recorder?.state === 'recording';
  }

  async requestPermission(): Promise<void> {
    if (!navigator.mediaDevices?.getUserMedia) {
      throw new Error('This browser does not support microphone capture. Use HTTPS or localhost.');
    }
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    stream.getTracks().forEach((track) => track.stop());
  }

  async start(): Promise<void> {
    if (this.isCapturing) return;
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
      throw new Error('This browser does not support microphone recording. Use HTTPS or localhost.');
    }

    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
    });
    this.stream.getTracks().forEach((track) => {
      track.onended = () => {
        if (this.recorder?.state === 'recording') {
          this.cancel();
          this.onDeviceLost?.();
        }
      };
    });
    this.chunks = [];
    this.chunkBytes = 0;
    try {
      const mimeType = MediaRecorder.isTypeSupported('audio/webm;codecs=opus')
        ? 'audio/webm;codecs=opus'
        : '';
      this.recorder = new MediaRecorder(this.stream, mimeType ? { mimeType } : undefined);
      this.recorder.ondataavailable = (event) => {
        if (event.data.size === 0) return;
        if (this.chunkBytes + event.data.size > this.maxBytes) {
          this.cancel();
          this.onCaptureError?.('Recording reached the 15 MiB audio limit. Start a shorter recording.');
          return;
        }
        this.chunkBytes += event.data.size;
        this.chunks.push(event.data);
      };
      this.recorder.start(250);
    } catch (error) {
      this.releaseTracks();
      throw error;
    }
  }

  async stop(): Promise<Blob | null> {
    const recorder = this.recorder;
    if (!recorder || recorder.state === 'inactive') {
      this.releaseTracks();
      return null;
    }

    const result = await new Promise<Blob>((resolve, reject) => {
      recorder.onstop = () => resolve(new Blob(this.chunks, { type: recorder.mimeType || 'audio/webm' }));
      recorder.onerror = () => reject(new Error('Microphone recording failed.'));
      recorder.stop();
    }).finally(() => this.releaseTracks());
    return result.size > 0 ? result : null;
  }

  cancel(): void {
    if (this.recorder && this.recorder.state !== 'inactive') {
      this.recorder.ondataavailable = null;
      this.recorder.stop();
    }
    this.chunks = [];
    this.chunkBytes = 0;
    this.releaseTracks();
  }

  private releaseTracks(): void {
    this.stream?.getTracks().forEach((track) => track.stop());
    this.stream = null;
    this.recorder = null;
  }
}
