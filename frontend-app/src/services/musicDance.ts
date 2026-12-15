// A heartbeat extends playback, not the choreography. The renderers ask for a
// turn only when their current gesture, dialogue and pointer state allow it.
type Sender = (message: Record<string, unknown>) => void;

export class MusicDance {
  private send?: Sender;
  private enabled = false;
  private expires = 0;
  private nextTurn = 0;

  connect(send: Sender) {
    this.disconnect();
    this.send = send;
    if (this.enabled) send({ type: "music-dance-toggle", enabled: true });
  }

  disconnect() {
    this.send = undefined;
    this.expires = 0;
  }

  enable(enabled: boolean) {
    if (enabled === this.enabled) return;
    this.enabled = enabled;
    this.expires = 0;
    this.send?.({ type: "music-dance-toggle", enabled });
  }

  receive(message: Record<string, unknown>) {
    const { source, ttl_ms: ttl } = message;
    if (!this.enabled || !this.send || message.active !== true ||
        source !== "player" ||
        typeof ttl !== "number" || !Number.isFinite(ttl) || ttl <= 0) {
      this.expires = 0;
      return;
    }
    const now = performance.now();
    if (now >= this.expires) this.nextTurn = Math.max(this.nextTurn, now + 350);
    this.expires = now + Math.min(3_000, ttl);
  }

  playing() {
    return performance.now() < this.expires;
  }

  begin() {
    const now = performance.now();
    if (now >= this.expires || now < this.nextTurn) return false;
    // Keep a shared cooldown across song changes, outfit swaps and reconnects.
    // A full StarBeat takes 6.6 s. Leave a short rest between full turns.
    this.nextTurn = now + 9_000 + Math.random() * 5_000;
    return true;
  }
}

export type MusicCue = Pick<MusicDance, "playing" | "begin">;
