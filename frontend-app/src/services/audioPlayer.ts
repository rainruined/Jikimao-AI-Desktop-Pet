import type { AudioPayload } from "../types/pet";

export interface AudioPlayerCallbacks {
  onPlayStart: (payload: AudioPayload) => void;
  onVolume: (value: number) => void;
  onQueueEmpty: () => void;
}

export class AudioQueuePlayer {
  private queue: AudioPayload[] = [];
  private playing = false;
  private generation = 0;
  private currentAudio: HTMLAudioElement | null = null;
  private currentUrl: string | null = null;
  private lipTimer: number | null = null;
  private volume = 1.0;
  private callbacks: AudioPlayerCallbacks;

  constructor(callbacks: AudioPlayerCallbacks) {
    this.callbacks = callbacks;
  }

  setVolume(vol: number): void {
    this.volume = Math.max(0, Math.min(1, vol));
    if (this.currentAudio) {
      this.currentAudio.volume = this.volume;
    }
  }

  isBusy(): boolean {
    return this.playing || this.queue.length > 0;
  }

  enqueue(payload: AudioPayload): void {
    this.queue.push(payload);
    if (!this.playing) {
      void this.playNext();
    }
  }

  stopAll(): void {
    this.generation++;
    this.queue = [];
    this.playing = false;
    this.clearCurrentAudio();
    this.callbacks.onVolume(0);
  }

  private clearCurrentAudio(): void {
    if (this.lipTimer !== null) {
      window.clearInterval(this.lipTimer);
      this.lipTimer = null;
    }
    if (this.currentAudio) {
      try {
        this.currentAudio.onended = null;
        this.currentAudio.onerror = null;
        this.currentAudio.pause();
        // An empty src is a new invalid media load in Chromium. Detach the
        // finished resource before the next queued line takes its place.
        this.currentAudio.removeAttribute("src");
        this.currentAudio.load();
      } catch {
        // ignore
      }
      this.currentAudio = null;
    }
    if (this.currentUrl) {
      URL.revokeObjectURL(this.currentUrl);
      this.currentUrl = null;
    }
  }

  private async playNext(): Promise<void> {
    const generation = this.generation;
    const next = this.queue.shift();
    if (!next) {
      this.playing = false;
      this.callbacks.onVolume(0);
      this.callbacks.onQueueEmpty();
      return;
    }
    this.playing = true;
    this.callbacks.onPlayStart(next);

    if (!next.audio) {
      // Silent payload (e.g. image bubble or subtitle-only line)
      window.setTimeout(() => {
        // A silent picture from an interrupted turn must not drain the new queue.
        if (generation === this.generation && this.playing) void this.playNext();
      }, 150);
      return;
    }

    try {
      const bin = atob(next.audio);
      const bytes = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
      const blob = new Blob([bytes], { type: "audio/wav" });
      const objUrl = URL.createObjectURL(blob);
      this.currentUrl = objUrl;

      const el = new Audio(objUrl);
      el.volume = this.volume;
      this.currentAudio = el;

      const vols = next.volumes || [];
      const sliceMs = Math.max(10, next.slice_length || 20);
      if (vols.length > 0) {
        this.lipTimer = window.setInterval(() => {
          if (!this.currentAudio || this.currentAudio.paused) return;
          const idx = Math.floor((this.currentAudio.currentTime * 1000) / sliceMs);
          const v = idx >= 0 && idx < vols.length ? vols[idx] : 0;
          this.callbacks.onVolume(Math.min(1, Math.max(0, v)));
        }, sliceMs);
      }

      await new Promise<void>((resolve) => {
        el.onended = () => resolve();
        el.onerror = () => resolve();
        el.play().catch(() => resolve());
      });
    } catch {
      // ignore playback failure and continue queue
    } finally {
      if (generation === this.generation) {
        this.clearCurrentAudio();
        this.callbacks.onVolume(0);
        if (this.playing) void this.playNext();
      }
    }
  }
}
