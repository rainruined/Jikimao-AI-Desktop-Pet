import { MicVAD } from "@ricky0123/vad-web";

export interface VadMicOptions {
  positiveSpeechThreshold: number; // 0-100
  negativeSpeechThreshold: number; // 0-100
  redemptionFrames: number;
  waitForSpeakerCheck: () => boolean;
  onSpeechRealStart: () => void;
  onSpeechProbe?: (samples: Float32Array) => void;
  onSpeechEnd: (audio: Float32Array) => void;
}

function stopTracks(stream: MediaStream) {
  for (const track of stream.getTracks()) {
    try { track.stop(); } catch { /* release the other tracks too */ }
  }
}

export class VadMicController {
  private vad: MicVAD | null = null;
  private stream: MediaStream | null = null;
  private running = false;
  private generation = 0;
  private starting: Promise<boolean> | null = null;
  private cancelStart: (() => void) | null = null;
  private opts: VadMicOptions;

  constructor(opts: VadMicOptions) {
    this.opts = opts;
  }

  isRunning(): boolean {
    return this.running;
  }

  private thresholds() {
    const positive = Math.max(20, Math.min(90, this.opts.positiveSpeechThreshold));
    const negative = Math.max(0, Math.min(positive - 5, this.opts.negativeSpeechThreshold));
    return {
      positiveSpeechThreshold: positive / 100,
      negativeSpeechThreshold: negative / 100,
      redemptionFrames: this.opts.redemptionFrames,
    };
  }

  updateOptions(next: Partial<VadMicOptions>): void {
    this.opts = { ...this.opts, ...next };
    this.vad?.setOptions(this.thresholds());
  }

  isStarting(): boolean {
    return this.starting !== null;
  }

  start(): Promise<boolean> {
    if (this.starting) return this.starting;
    if (this.running) return Promise.resolve(true);
    const generation = ++this.generation;
    // getUserMedia cannot be aborted. Unblock the caller on mute while the
    // original task remains responsible for closing a late permission grant.
    const cancelled = new Promise<false>(resolve => {
      this.cancelStart = () => resolve(false);
    });
    const pending = Promise.race([this.initialize(generation), cancelled]).finally(() => {
      if (this.starting === pending) {
        this.starting = null;
        this.cancelStart = null;
      }
    });
    this.starting = pending;
    return pending;
  }

  private async initialize(generation: number): Promise<boolean> {
    try {
      // Match MicVAD's constraints, but own the stream before loading its
      // worklet/model. A failed constructor never hands us a destroyable VAD.
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, autoGainControl: true, noiseSuppression: true },
      });
      if (generation !== this.generation) {
        stopTracks(stream);
        return false;
      }
      this.stream = stream;
      // v5 emits a 512-sample frame before its speech-start event. Keep
      // only a bounded prefix/window, never the VAD's 640 ms pre-roll.
      const frames: Float32Array[] = [];
      let checking = false;
      let active = false;
      let lastFrame: Float32Array | undefined;
      let nextProbe = 0;
      const reset = () => {
        active = checking = false;
        lastFrame = undefined;
        frames.length = 0;
      };
      const probe = () => {
        if (!this.opts.onSpeechProbe || frames.length < 9) return;
        const samples = new Float32Array(frames.length * 512);
        frames.forEach((frame, index) => samples.set(frame, index * 512));
        this.opts.onSpeechProbe(samples);
        nextProbe = frames.length < 18 ? 9 : 18;
      };
      const vad = await MicVAD.new({
        stream,
        model: "v5",
        preSpeechPadFrames: 20,
        ...this.thresholds(),
        baseAssetPath: "./libs/",
        onnxWASMBasePath: "./libs/",
        onFrameProcessed: (probability, frame) => {
          if (generation !== this.generation || frame.length !== 512) return;
          lastFrame = frame;
          if (!active) return;
          frames.push(frame);
          if (frames.length > 36) frames.shift();
          if (checking && --nextProbe <= 0 && probability.isSpeech >= this.opts.positiveSpeechThreshold / 100) probe();
        },
        onSpeechStart: () => {
          if (generation !== this.generation) return;
          active = true;
          if (lastFrame) frames.push(lastFrame);
        },
        onVADMisfire: reset,
        onSpeechRealStart: () => {
          if (generation !== this.generation) return;
          checking = this.opts.waitForSpeakerCheck();
          if (checking) probe();
          else this.opts.onSpeechRealStart();
        },
        onSpeechEnd: (audio: Float32Array) => {
          reset();
          if (generation === this.generation) this.opts.onSpeechEnd(audio);
        },
      });
      if (generation !== this.generation) {
        vad.destroy();
        return false;
      }
      this.vad = vad;
      vad.setOptions(this.thresholds());
      vad.start();
      this.running = true;
      return true;
    } catch (err) {
      if (generation === this.generation) {
        console.error("Failed to start Silero VAD:", err);
        this.stop();
      }
      return false;
    }
  }

  stop(): void {
    ++this.generation;
    this.cancelStart?.();
    this.cancelStart = null;
    this.starting = null;
    this.running = false;
    const vad = this.vad;
    const stream = this.stream;
    this.vad = null;
    this.stream = null;
    // MicVAD.destroy leaves an externally supplied stream to its owner.
    if (stream) stopTracks(stream);
    try { vad?.destroy(); } catch { /* already detached */ }
  }

  async restart(): Promise<boolean> {
    this.stop();
    return this.start();
  }
}
