export interface ScreenFrameResult {
  dataUrl: string;
  changed: boolean;
}

export class ScreenWatcher {
  private stream: MediaStream | null = null;
  private timer: number | null = null;
  private generation = 0;
  private acquisitions = 0;
  private starting: number | null = null;
  private pushing: number | null = null;
  private retrying = false;
  private inputQueue: Promise<void> = Promise.resolve();
  private readonly ending = new Set<MediaStreamTrack>();
  private lastLuma: Uint8Array | null = null;
  private onFrameCallback: ((frame: ScreenFrameResult) => void) | null = null;
  private onStateChange: ((watching: boolean) => void) | null = null;

  isOn(): boolean {
    return Boolean(this.stream && this.stream.getVideoTracks().some((t) => t.readyState === "live"));
  }

  isStarting(): boolean {
    return this.starting !== null;
  }

  // The backend only emits this event for a direct owner invitation.
  requestFromChat(current: () => boolean, start: () => void, needsFrame = false): void {
    if (current() && (needsFrame || !this.isOn())) start();
  }

  // A new desktop track can be live before its first decoded frame. Retry
  // briefly, and never borrow a frame from a subsequent capture session.
  async firstFrame(): Promise<ScreenFrameResult | null> {
    const generation = this.generation;
    for (const delay of [0, 100, 260, 480]) {
      if (delay) await new Promise<void>(resolve => window.setTimeout(resolve, delay));
      if (generation !== this.generation || !this.isOn()) return null;
      const frame = await this.captureFrame(1280, .78);
      if (generation !== this.generation || !this.isOn()) return null;
      if (frame) return frame;
    }
    return null;
  }

  // Revoking access is immediate. Confirmation must also account for pending
  // getUserMedia calls and a driver that throws or leaves its track live.
  private release(stream?: MediaStream | null): boolean {
    for (const track of stream?.getTracks() ?? []) this.ending.add(track);
    for (const track of this.ending) {
      if (track.readyState !== "ended") {
        try { track.stop(); } catch { /* retry during confirmation */ }
      }
      if (track.readyState === "ended") this.ending.delete(track);
    }
    // Manual stops, disconnects and late grants must also retry. A new
    // stream is never added here until that stream itself is revoked.
    if (this.ending.size && !this.retrying) void this.retryRelease();
    return this.acquisitions === 0 && this.ending.size === 0;
  }

  private async retryRelease(): Promise<void> {
    this.retrying = true;
    try {
      for (const ms of [100, 250, 500, 1200, 2500]) {
        await new Promise<void>(resolve => window.setTimeout(resolve, ms));
        if (!this.ending.size) break;
        this.release();
      }
    } finally {
      this.retrying = false;
    }
  }

  async confirmStopped(): Promise<boolean> {
    const generation = this.generation;
    for (const delay of [0, 80, 200, 400]) {
      if (delay) await new Promise<void>(resolve => window.setTimeout(resolve, delay));
      if (generation !== this.generation || this.stream) return false;
      if (this.release()) return true;
    }
    return false;
  }

  async start(
    onFrame: (frame: ScreenFrameResult) => void,
    onStateChange: (watching: boolean) => void
  ): Promise<boolean> {
    this.onFrameCallback = onFrame;
    this.onStateChange = onStateChange;
    if (this.isOn()) {
      // Re-sync after a backend watch session timed out while a track stayed live.
      onStateChange(true);
      return true;
    }
    const generation = ++this.generation;
    this.starting = generation;

    try {
      let capture: Promise<MediaStream>;
      if (window.petApi?.getScreenSourceId) {
        const sourceId = await window.petApi.getScreenSourceId();
        if (generation !== this.generation) return false;
        if (!sourceId) {
          this.stop();
          return false;
        }
        capture = navigator.mediaDevices.getUserMedia({
          audio: false,
          video: {
            mandatory: {
              chromeMediaSource: "desktop",
              chromeMediaSourceId: sourceId,
              maxFrameRate: 15,
            },
          } as unknown as MediaTrackConstraints,
        });
      } else {
        capture = navigator.mediaDevices.getDisplayMedia({
          video: true,
          audio: false,
        });
      }

      ++this.acquisitions;
      let mediaStream: MediaStream;
      try {
        mediaStream = await capture;
      } finally {
        --this.acquisitions;
      }
      if (generation !== this.generation) {
        this.release(mediaStream);
        return false;
      }
      this.stream = mediaStream;
      this.starting = null;
      this.lastLuma = null;
      const track = mediaStream.getVideoTracks()[0];
      if (!track || track.readyState !== "live") {
        this.stop();
        return false;
      }
      track.onended = () => { if (generation === this.generation) this.stop(); };
      this.onStateChange?.(true);

      // Local sampling is independent of the backend's model interval.
      const sample = () => { if (generation === this.generation) void this.pushLowResFrame(); };
      window.setTimeout(sample, 2000);
      this.timer = window.setInterval(sample, 6000);
      return true;
    } catch (err) {
      if (generation !== this.generation) return false;
      console.error("Failed to start screen capture:", err);
      this.stop();
      return false;
    }
  }

  stop(): void {
    ++this.generation;
    this.starting = null;
    this.pushing = null;
    this.inputQueue = Promise.resolve();
    if (this.timer !== null) {
      window.clearInterval(this.timer);
      this.timer = null;
    }
    const stream = this.stream;
    this.stream = null;
    for (const track of stream?.getVideoTracks() ?? []) track.onended = null;
    this.release(stream);
    this.lastLuma = null;
    this.onStateChange?.(false);
    this.onStateChange = null;
    this.onFrameCallback = null;
  }

  // A desktop capture driver can hang while an application is full-screen.
  // Never hold a user's "stop watching" command behind that frame.
  inputFrame(): Promise<ScreenFrameResult | null> {
    // Two rapid inputs may finish grabbing their frames in reverse order.
    // Run captures concurrently but release input events in speaking order.
    const generation = this.generation;
    const result = Promise.all([this.inputQueue, this.captureInput()])
      .then(([, frame]) => generation === this.generation && this.isOn() ? frame : null);
    this.inputQueue = result.then(() => {}, () => {});
    return result;
  }

  private async captureInput(): Promise<ScreenFrameResult | null> {
    const generation = this.generation;
    let timer: number | undefined;
    try {
      const frame = await Promise.race([
        this.captureFrame(960, .70),
        new Promise<null>(resolve => { timer = window.setTimeout(() => resolve(null), 420); }),
      ]);
      return generation === this.generation && this.isOn() ? frame : null;
    } finally {
      window.clearTimeout(timer);
    }
  }

  private async decode(bitmap: Promise<ImageBitmap>): Promise<ImageBitmap | null> {
    let expired = false;
    let timer: number | undefined;
    try {
      return await Promise.race([
        bitmap.then(frame => {
          if (!expired) return frame;
          frame.close();
          return null;
        }),
        new Promise<null>(resolve => {
          timer = window.setTimeout(() => { expired = true; resolve(null); }, 380);
        }),
      ]);
    } finally {
      window.clearTimeout(timer);
    }
  }

  async captureFrame(maxWidth = 1280, quality = 0.78, withDiff = false): Promise<ScreenFrameResult | null> {
    if (!this.stream) return null;
    const generation = this.generation;
    const track = this.stream.getVideoTracks()[0];
    if (!track || track.readyState !== "live") return null;

    const ImageCaptureCtor = (window as unknown as { ImageCapture?: new (t: MediaStreamTrack) => { grabFrame: () => Promise<ImageBitmap> } }).ImageCapture;
    let bitmap: ImageBitmap | null = null;
    try {
      if (ImageCaptureCtor) {
        try {
          bitmap = await this.decode(new ImageCaptureCtor(track).grabFrame());
        } catch {
          // A desktop track may support video playback but not ImageCapture.
        }
      }
      if (!bitmap && generation === this.generation && this.stream && this.isOn()) {
        const video = document.createElement("video");
        video.muted = true;
        video.playsInline = true;
        video.srcObject = this.stream;
        let timer: number | undefined;
        try {
          await Promise.race([
            video.play(),
            new Promise<void>(resolve => { timer = window.setTimeout(resolve, 500); }),
          ]);
          if (video.videoWidth && video.videoHeight && generation === this.generation) {
            bitmap = await this.decode(createImageBitmap(video));
          }
        } finally {
          window.clearTimeout(timer);
          video.pause();
          video.srcObject = null;
        }
      }
      if (!bitmap) return null;
      if (generation !== this.generation || !this.isOn()) return null;
      let w = bitmap.width;
      let h = bitmap.height;
      if (maxWidth && w > maxWidth) {
        h = Math.max(1, Math.round((h * maxWidth) / w));
        w = maxWidth;
      }
      const cv = document.createElement("canvas");
      cv.width = w;
      cv.height = h;
      const ctx = cv.getContext("2d");
      if (!ctx) return null;
      ctx.drawImage(bitmap, 0, 0, w, h);
      const dataUrl = cv.toDataURL("image/jpeg", quality);

      let changed = true;
      if (withDiff) {
        const sc = document.createElement("canvas");
        sc.width = 16;
        sc.height = 9;
        const sctx = sc.getContext("2d");
        if (sctx) {
          sctx.drawImage(bitmap, 0, 0, 16, 9);
          const px = sctx.getImageData(0, 0, 16, 9).data;
          const luma = new Uint8Array(16 * 9);
          for (let i = 0, j = 0; i < px.length; i += 4, j++) {
            luma[j] = (px[i] * 77 + px[i + 1] * 150 + px[i + 2] * 29) >> 8;
          }
          if (this.lastLuma && this.lastLuma.length === luma.length) {
            let sum = 0;
            for (let k = 0; k < luma.length; k++) sum += Math.abs(luma[k] - this.lastLuma[k]);
            changed = sum / luma.length > 2.5;
          }
          this.lastLuma = luma;
        }
      }
      return { dataUrl, changed };
    } catch {
      return null;
    } finally {
      if (bitmap && typeof bitmap.close === "function") {
        bitmap.close();
      }
    }
  }

  private async pushLowResFrame(): Promise<void> {
    const generation = this.generation;
    if (!this.isOn() || this.pushing === generation) return;
    this.pushing = generation;
    try {
      const frame = await this.captureFrame(896, 0.74, true);
      if (frame && generation === this.generation && this.isOn()) {
        this.onFrameCallback?.(frame);
      }
    } finally {
      if (this.pushing === generation) this.pushing = null;
    }
  }
}
